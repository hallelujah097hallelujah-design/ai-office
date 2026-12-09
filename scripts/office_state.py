#!/usr/bin/env python3
"""Private single-host ledger helper. No scheduler, authentication, or remote publishing is included."""
import argparse
import contextlib
import json
import re
import sqlite3
import time
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS floors (
 id TEXT PRIMARY KEY, mode TEXT NOT NULL, article_cap INTEGER,
 baseline_articles INTEGER NOT NULL DEFAULT 0, stopped INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, floor_id TEXT NOT NULL REFERENCES floors(id),
 task_type TEXT NOT NULL, intent_id TEXT, rules_version TEXT NOT NULL,
 content_commit TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
 lease_owner TEXT, lease_until REAL, attempts INTEGER NOT NULL DEFAULT 0,
 external_id TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_new_article_per_intent
 ON jobs(floor_id,intent_id) WHERE task_type='editorial_create' AND state!='cancelled';
CREATE TABLE IF NOT EXISTS operations (
 id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
 kind TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'prepared', external_id TEXT,
 updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_unresolved_operation
 ON operations(job_id,kind) WHERE status IN ('prepared','outcome_unknown','succeeded');
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, at REAL NOT NULL,
 kind TEXT NOT NULL, details TEXT NOT NULL
);
"""


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def event(self, job_id, kind, details):
        self.db.execute("INSERT INTO events(job_id,at,kind,details) VALUES(?,?,?,?)", (job_id, time.time(), kind, json.dumps(details, ensure_ascii=False)))

    def configure_floor(self, floor_id, mode, cap=None, baseline=0):
        if mode not in {"traffic", "asp_focused", "asp_broad"}:
            raise ValueError("Unknown floor mode")
        if mode == "asp_focused" and cap is None:
            cap = 50
        if baseline < 0 or (cap is not None and cap < 1):
            raise ValueError("Invalid article counts")
        with self.transaction():
            old = self.db.execute("SELECT * FROM floors WHERE id=?", (floor_id,)).fetchone()
            if old:
                if old["baseline_articles"] != baseline:
                    raise ValueError("Do not rewrite the imported baseline; reconcile counts explicitly")
                self.db.execute("UPDATE floors SET mode=?,article_cap=? WHERE id=?", (mode, cap, floor_id))
            else:
                self.db.execute("INSERT INTO floors(id,mode,article_cap,baseline_articles) VALUES(?,?,?,?)", (floor_id, mode, cap, baseline))

    def reserve(self, job_id, floor_id, task_type, intent_id, version, commit):
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("A pinned content commit is required")
        if task_type == "editorial_create" and not intent_id:
            raise ValueError("New articles require a search-intent ID")
        with self.transaction():
            existing = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            values = (floor_id, task_type, intent_id, version, commit)
            if existing:
                if tuple(existing[k] for k in ("floor_id", "task_type", "intent_id", "rules_version", "content_commit")) != values:
                    raise ValueError("Job ID reused for different work")
                return dict(existing)
            floor = self.db.execute("SELECT * FROM floors WHERE id=?", (floor_id,)).fetchone()
            if floor is None or floor["stopped"]:
                raise ValueError("Floor missing or stopped")
            if task_type == "editorial_create":
                used = self.db.execute("SELECT count(*) FROM jobs WHERE floor_id=? AND task_type='editorial_create' AND state!='cancelled'", (floor_id,)).fetchone()[0]
                if floor["article_cap"] is not None and floor["baseline_articles"] + used >= floor["article_cap"]:
                    raise ValueError("New-article cap reached; maintenance remains available")
            now = time.time()
            try:
                self.db.execute("INSERT INTO jobs(id,floor_id,task_type,intent_id,rules_version,content_commit,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (job_id, *values, now, now))
            except sqlite3.IntegrityError as exc:
                raise ValueError("This search intent already has an active article") from exc
            self.event(job_id, "reserved", {"task_type": task_type, "intent_id": intent_id})
            return self.get(job_id)

    def get(self, job_id):
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Job does not exist")
        return dict(row)

    def claim(self, job_id, worker_id, lease_seconds=900, now=None):
        now = time.time() if now is None else now
        if not worker_id or not 1 <= lease_seconds <= 3600:
            raise ValueError("Invalid worker/lease")
        with self.transaction():
            job = self.get(job_id)
            if self.db.execute("SELECT stopped FROM floors WHERE id=?", (job["floor_id"],)).fetchone()[0]:
                raise ValueError("Floor is stopped")
            if self.db.execute("SELECT 1 FROM operations WHERE job_id=? AND status IN ('prepared','outcome_unknown')", (job_id,)).fetchone():
                raise ValueError("Reconcile the pending external operation before claiming")
            if job["state"] not in {"queued", "retry_wait", "working"}:
                raise ValueError("Job is not runnable")
            if job["lease_until"] is not None and job["lease_until"] > now:
                raise ValueError("Job already has an active worker")
            self.db.execute("UPDATE jobs SET state='working',lease_owner=?,lease_until=?,attempts=attempts+1,updated_at=? WHERE id=?", (worker_id, now + lease_seconds, now, job_id))
            self.event(job_id, "claimed", {"worker": worker_id})
            return self.get(job_id)

    def prepare_operation(self, operation_id, job_id, kind, payload_sha256, worker_id):
        if not re.fullmatch(r"[0-9a-f]{64}", payload_sha256):
            raise ValueError("Operation requires the exact payload hash")
        with self.transaction():
            job = self.get(job_id)
            if self.db.execute("SELECT stopped FROM floors WHERE id=?", (job["floor_id"],)).fetchone()[0]:
                raise ValueError("Floor is stopped")
            if job["lease_owner"] != worker_id or (job["lease_until"] or 0) <= time.time():
                raise ValueError("An active worker lease is required")
            existing = self.db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
            if existing:
                if (existing["job_id"], existing["kind"], existing["payload_sha256"]) != (job_id, kind, payload_sha256):
                    raise ValueError("Operation ID reused for different work")
                raise ValueError("Operation already recorded; inspect/reconcile instead of repeating")
            try:
                self.db.execute("INSERT INTO operations(id,job_id,kind,payload_sha256,updated_at) VALUES(?,?,?,?,?)", (operation_id, job_id, kind, payload_sha256, time.time()))
            except sqlite3.IntegrityError as exc:
                raise ValueError("An operation of this kind is already pending or completed") from exc
            self.event(job_id, "operation_prepared", {"operation_id": operation_id, "kind": kind})

    def reconcile_operation(self, operation_id, result, evidence_ref, external_id=None):
        if result not in {"outcome_unknown", "succeeded", "confirmed_not_applied"} or not evidence_ref:
            raise ValueError("Reconciliation requires a result and observed evidence")
        if result == "succeeded" and not external_id:
            raise ValueError("Success requires an external result identifier")
        with self.transaction():
            old = self.db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
            if old is None:
                raise ValueError("Operation does not exist")
            if old["status"] == "succeeded" and (result != "succeeded" or old["external_id"] != external_id):
                raise ValueError("Do not turn a successful operation into permission to repeat it")
            self.db.execute("UPDATE operations SET status=?,external_id=?,updated_at=? WHERE id=?", (result, external_id, time.time(), operation_id))
            if result == "succeeded":
                self.db.execute("UPDATE jobs SET external_id=?,state='ready_next',lease_owner=NULL,lease_until=NULL,updated_at=? WHERE id=?", (external_id, time.time(), old["job_id"]))
            elif result == "confirmed_not_applied":
                self.db.execute("UPDATE jobs SET state='retry_wait',lease_owner=NULL,lease_until=NULL,updated_at=? WHERE id=?", (time.time(), old["job_id"]))
            self.event(old["job_id"], "operation_reconciled", {"operation_id": operation_id, "result": result, "evidence_ref": evidence_ref})

    def stop_floor(self, floor_id):
        with self.transaction():
            self.db.execute("UPDATE floors SET stopped=1 WHERE id=?", (floor_id,))
            self.event(None, "floor_stopped", {"floor_id": floor_id, "note": "Also stop the actual agents and saved schedules"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--show-job")
    args = parser.parse_args()
    ledger = Ledger(args.db)
    try:
        print(json.dumps(ledger.get(args.show_job) if args.show_job else {"status": "initialized", "remote_operations": False}, ensure_ascii=False, indent=2))
    finally:
        ledger.close()
