import copy
import hashlib
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from office_state import Ledger
from validate_handoff import validate

spec = importlib.util.spec_from_file_location("fetch_rules", ROOT / "bootstrap/ai-office/scripts/fetch_rules.py")
loader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loader)


def completed_record():
    record = json.loads((ROOT / "templates/handoff.json").read_text())
    record.update(is_template=False, job_id="test-job", floor_id="test-floor", task_type="editorial_create", stage="prepublish", rules_version="3.0.0", content_commit="a" * 40, read_sources=["rules/article-production.md"], updated_at="2026-12-09T00:00:00Z", permission_ref="test-grant", permission_checked_at="2026-12-09T00:00:00Z", next_check_at="2027-01-09T00:00:00Z")
    record["artifact"] = {"ref": "test-only-artifact", "sha256": "b" * 64}
    record["roles"] = [{"role": role, "agent_id": "test-agent-" + role, "run_id": "test-run-" + role, "artifact_sha256": "b" * 64, "verdict": "pass", "evidence_refs": ["test-evidence"], "rule_ids": ["test-rule"]} for role in ("worker", "peer", "supervisor", "auditor")]
    record["required_checks"] = [{"rule_id": "test-rule", "status": "pass", "evidence_ref": "test-evidence"}]
    return record


class HandoffTests(unittest.TestCase):
    def test_invalid_types_fail_without_crashing(self):
        for value in (None, [], "record"):
            self.assertTrue(validate(value, True))
        for field, value in (("artifact", []), ("roles", "worker"), ("roles", [1]), ("required_checks", ["pass"])):
            record = completed_record()
            record[field] = value
            self.assertTrue(validate(record, True))

    def test_valid_structure_does_not_assert_content_truth(self):
        self.assertEqual(validate(completed_record(), True), [])

    def test_reject_same_agent_with_different_role_names(self):
        record = completed_record()
        record["roles"][1]["agent_id"] = record["roles"][0]["agent_id"]
        self.assertTrue(validate(record, True))

    def test_reject_old_review_after_artifact_change(self):
        record = completed_record()
        record["artifact"]["sha256"] = "c" * 64
        self.assertTrue(validate(record, True))

    def test_protected_handoff_requires_decision(self):
        record = completed_record()
        record["protected_reasons"] = ["structure-origin-new-hub"]
        self.assertTrue(validate(record, True))
        record["decision_ref"] = "test-decision"
        self.assertEqual(validate(record, True), [])

    def test_unresolved_evidence_and_templates_do_not_pass(self):
        record = completed_record()
        record["open_issues"] = ["Unconfirmed price"]
        self.assertTrue(validate(record, True))
        self.assertTrue(validate(json.loads((ROOT / "templates/handoff.json").read_text()), True))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "private.db"
        self.ledger = Ledger(self.path)
        self.ledger.configure_floor("floor", "asp_focused", baseline=49)

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def reserve(self, identifier, intent, kind="editorial_create"):
        return self.ledger.reserve(identifier, "floor", kind, intent, "3.0.0", "a" * 40)

    def test_cap_includes_reserved_work_and_keeps_maintenance(self):
        self.reserve("article-50", "intent-50")
        with self.assertRaises(ValueError):
            self.reserve("article-51", "intent-51")
        self.reserve("maintenance", None, "editorial_freshness")

    def test_duplicate_intent_and_job_id_are_not_new_articles(self):
        self.ledger.configure_floor("floor", "traffic", baseline=49)
        self.reserve("one", "same-intent")
        self.assertEqual(self.reserve("one", "same-intent")["id"], "one")
        with self.assertRaises(ValueError):
            self.reserve("two", "same-intent")

    def test_parallel_reservations_do_not_exceed_cap(self):
        results = []
        barrier = threading.Barrier(2)
        def reserve(index):
            ledger = Ledger(self.path)
            try:
                barrier.wait()
                ledger.reserve(f"parallel-{index}", "floor", "editorial_create", f"intent-{index}", "3.0.0", "a" * 40)
                results.append("ok")
            except ValueError:
                results.append("blocked")
            finally:
                ledger.close()
        threads = [threading.Thread(target=reserve, args=(n,)) for n in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertCountEqual(results, ["ok", "blocked"])

    def test_active_lease_and_unresolved_operation_prevent_duplicate_publish(self):
        self.reserve("one", "intent")
        self.ledger.claim("one", "worker")
        with self.assertRaises(ValueError):
            self.ledger.claim("one", "other-worker")
        self.ledger.prepare_operation("publish-1", "one", "publish", "b" * 64, "worker")
        with self.assertRaises(ValueError):
            self.ledger.claim("one", "other-worker", now=time.time() + 2000)
        self.ledger.reconcile_operation("publish-1", "succeeded", "observed-test-wp-state", "post-123")
        with self.assertRaises(ValueError):
            self.ledger.reconcile_operation("publish-1", "confirmed_not_applied", "contradictory-test-state")

    def test_floor_stop_is_checked_before_external_operation(self):
        self.reserve("one", "intent")
        self.ledger.claim("one", "worker")
        self.ledger.stop_floor("floor")
        with self.assertRaises(ValueError):
            self.ledger.prepare_operation("publish-1", "one", "publish", "b" * 64, "worker")


class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "source"
        self.cache = Path(self.tmp.name) / "cache"
        self.root.mkdir()
        entries = []
        for name in ("operating-model", "knowledge-priority", "permissions", "orchestration", "onboarding"):
            rel = f"rules/{name}.md"
            path = self.root / rel
            path.parent.mkdir(exist_ok=True)
            data = ("test-only " + name).encode()
            path.write_bytes(data)
            entries.append({"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        self.release = {"schema_version": 1, "repository": loader.REPOSITORY, "version": "3.0.0", "files": entries}
        self.pointer = {"schema_version": 1, "repository": loader.REPOSITORY, "version": "3.0.0", "min_loader_version": "3.0.0", "content_commit": "a" * 40, "release_manifest_path": "releases/3.0.0.json"}
        self.write_manifest()

    def write_manifest(self):
        release_bytes = json.dumps(self.release).encode()
        (self.root / "releases").mkdir(exist_ok=True)
        (self.root / "releases/3.0.0.json").write_bytes(release_bytes)
        self.pointer["release_manifest_sha256"] = hashlib.sha256(release_bytes).hexdigest()
        (self.root / "manifest.json").write_text(json.dumps(self.pointer))

    def tearDown(self):
        self.tmp.cleanup()

    def test_complete_bundle_is_pinned_and_verified_on_reuse(self):
        result = loader.fetch_bundle(self.cache, self.root)
        self.assertEqual(result["content_commit"], "a" * 40)
        self.assertEqual(result["transport"], "local-verification")
        target = Path(result["directory"]) / "rules/permissions.md"
        target.write_text("tampered")
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)

    def test_locked_job_resumes_from_verified_cache_without_network(self):
        result = loader.fetch_bundle(self.cache, self.root)
        lock = Path(result["directory"]) / ".manifest.lock.json"
        with patch.object(loader, "read_source", side_effect=OSError("network unavailable")) as network:
            resumed = loader.fetch_bundle(self.cache, locked_manifest=lock)
            self.assertEqual(resumed["transport"], "verified-cache")
            network.assert_not_called()
            (Path(result["directory"]) / "rules/permissions.md").write_text("tampered")
            with self.assertRaises(ValueError):
                loader.fetch_bundle(self.cache, locked_manifest=lock)
            network.assert_not_called()

    def test_failure_never_creates_completed_bundle(self):
        (self.root / "rules/orchestration.md").write_text("modified")
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)
        self.assertEqual(list(self.cache.glob("*/.complete.json")), [])

    def test_path_escape_and_duplicate_inventory_are_rejected(self):
        for path in ("../outside.md", "/absolute.md", "rules/../outside.md"):
            with self.assertRaises(ValueError):
                loader.safe_path(path)
        self.release["files"].append(copy.deepcopy(self.release["files"][0]))
        self.write_manifest()
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)

    def test_loader_upgrade_and_repository_substitution_are_rejected(self):
        self.pointer["min_loader_version"] = "99.0.0"
        self.write_manifest()
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)
        self.pointer["min_loader_version"] = "3.0.0"
        self.pointer["repository"] = "different-owner/ai-office"
        self.write_manifest()
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)


if __name__ == "__main__":
    unittest.main()
