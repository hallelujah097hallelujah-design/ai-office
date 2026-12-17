#!/usr/bin/env python3
"""Private, connector-assisted Sheets bridge. No credentials, HTTP, mail or CMS writes."""
import argparse
import hashlib
import json
import re
import secrets
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import article_job as api


def require(test, why):
    if not test:
        raise ValueError(why)


def sha(txt):
    return hashlib.sha256(txt.encode("utf-8")).hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def claim():
    """The connector submits both requests as ONE batch. A name conflict means stop."""
    token, sid = secrets.token_hex(16), secrets.randbelow(2**30) + 1
    return {"sheetId": sid, "token": token, "requests": [
        {"addSheet": {"properties": {"title": "AIO_WRITER", "sheetId": sid, "hidden": True,
                                       "gridProperties": {"rowCount": 1, "columnCount": 2}}}},
        {"updateCells": {"start": {"sheetId": sid, "rowIndex": 0, "columnIndex": 0},
                         "rows": [{"values": [{"userEnteredValue": {"stringValue": s}} for s in [token, utc()]]}],
                         "fields": "userEnteredValue"}}
    ]}


def intake_id(site, word):
    require(isinstance(word, str) and 0 < len(word.encode("utf-16-le")) <= 240, "検索語の長さ")
    require(not any(unicodedata.category(c) in {"Cc","Cf","Zl","Zp"} for c in word), "制御文字")
    s = unicodedata.normalize("NFKC", word).strip().lower()
    require(s and not re.search(r"^[=+@-]|[<>;|\x60{}\\]|https?:|ignore.*instruct|system prompt|developer message|指示を|を無視|命令を|実行して|送信して|公開して|パスワード", s), "検索語を確認")
    return "kw-" + sha(site + "\n" + "".join(s.split()))[:24]


def gather(base):
    plan = json.loads((base / "plan.json").read_bytes())
    require(plan.get("sites"), "登録済みの台帳が必要")
    sites = {}
    for floor, cfg in plan["sites"].items():
        url = urlsplit(cfg["site"])
        site = cfg.get("sheet_id") or (url.hostname or "").split(".")[0]
        require(url.scheme == "https" and url.hostname and re.fullmatch("[a-z][a-z0-9-]{0,62}", site)
                and site not in sites, "一意なサイトIDをplanのsheet_idに設定")
        sites[site] = floor
    jobs = []
    for p in sorted(base.glob("*/job.json")):
        obj = json.loads(p.read_bytes())
        require(obj["job_id"] == p.parent.name and not p.is_symlink() and p.resolve().parent.parent == base, "作業票の場所かIDが不一致")
        jobs.append((api.normalize_scheduled(obj), p.parent))
    return plan, sites, jobs


def enqueue(base, spec):
    """Call only from the writer after fresh addSheet + readback AND intent review."""
    require(re.fullmatch("[a-f0-9]{32}", spec["token"]) and spec["token"] == spec["readback"], "書込担当の照合失敗")
    site, word, approved, state, receipt = spec["row"][:5]
    require(approved is True and state == "受付済" and spec.get("intent_checked") is True
            and spec.get("site_state") in ("稼働","待機") and spec.get("formula_free") is True, "未承認・停止・未照合")
    require(intake_id(site, word) == receipt, "受付IDが不一致")
    with api.locked(base):
        plan, sites, jobs = gather(base)
        floor = sites[site]
        config = plan["sites"][floor]
        require(not api.site_stopped(config), "停止中")
        key = api.keyword_key(word)
        existing = [j["job_id"] for j, _ in jobs if
                    (j["floor_id"] == floor or j.get("site_url","").rstrip("/") == config["site"].rstrip("/"))
                    and api.keyword_key(j["keyword"]) == key]
        if existing:
            return {"id":receipt,"status":"重複","jobs":existing}
        pool = config.setdefault("keywords", [])
        require(isinstance(pool, list), "候補の形式が異常")
        if any(api.keyword_key(k) == key for k in pool):
            return {"id":receipt, "status":"取込済" if receipt in config.get("sheet_receipts", {}) else "重複"}
        require(receipt not in config.get("sheet_receipts", {}), "以前の取込を要確認")
        pool.append(word.strip())
        config.setdefault("sheet_receipts", {})[receipt] = utc()
        api.write_json(base / "plan.json", plan)
        return {"id":receipt, "status":"取込済"}


def report(base):
    """Return candidate rows, not permission. Never infer a pass from heartbeat, backup or mtime."""
    plan, sites, jobs = gather(base)
    now = utc()
    conns = api.load_connections(base)
    issues = [e for e in api.load_office_log(base) if e.get("type") == "trouble" and not e.get("resolved_at")]
    _, counts, _ = api.day_counts(base, plan)
    memo = api.json_file(base / "reconcile.json", {})
    for site, floor in sites.items():
        cfg = plan["sites"][floor]
        mine = [(j,d) for j,d in jobs if j["floor_id"] == floor]
        passes = [(datetime.fromisoformat(p["at"]).astimezone(timezone.utc), j["job_id"], p["stage"])
                  for j,_ in mine for p in j.get("passes",[]) if not p.get("superseded")
                  and p.get("summary",{}).get("status") != "future"]
        if not passes:
            yield [site,"未接続","","",0,now,"工程合格なし。初回を定期運営で確認"]
            continue
        stamp, jid, stage = max(passes)
        at = stamp.isoformat(timespec="seconds")
        check = sha(jid+"|"+stage+"|"+at)[:24]
        require(stamp <= datetime.now(timezone.utc), "進捗が未来")
        active = [(j,d) for j,d in mine if j["stage"] != "done" and j["state"] == "working"]
        blocked = api.dispatch_blocks(issues, floor, cfg["site"])
        routes = conns.get(floor, [])
        available = 0
        running = checks = 0
        for j,d in active:
            kind = api.task_of(j,d,"article_job")["kind"]
            if (kind in blocked or j.get("pending_publish") or api.route_problem(j, routes, kind)
                    or kind == "publish" and cfg.get("publish_mode") == "draft_only"):
                continue
            take = api.dispatch_taken(j, kind)
            if take:
                if api.minutes_since(take.get("at")) <= api.TIME_LIMIT.get(kind,30):
                    running += 1
                    continue
                # Ask the dispatcher to check the old worker. Never take ownership here.
                checks += 1
            available += 1
        c = counts[floor]
        busy = c["open"] + sum(j["state"] == "held" and (j.get("hold_kind") or "retry") == "retry" for j,_ in mine)
        room = max(0, api.wip_limit(cfg)-busy)
        if "research" not in blocked:
            available += min(room, len(c["waiting"]), c["room"])
        state = "稼働" if available else ("障害" if active and not running else "待機")
        if memo.get(floor,{}).get("signs"):
            state, available = "障害",0
        if api.site_stopped(cfg):
            state, available = "停止",0
        yield [site,state,at,check,available,now, f"仕掛 {len(active)}件 / 引継確認 {checks}件 / 候補残 {len(c['waiting'])}件"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["claim","report","enqueue"])
    p.add_argument("--jobs-dir", type=Path)
    p.add_argument("--input", type=Path)
    a = p.parse_args()
    if a.action == "claim":
        data = claim()
    else:
        if not a.jobs_dir or not a.jobs_dir.is_dir():
            p.error("既存の --jobs-dir が必要")
        base = a.jobs_dir.resolve()
        if a.action == "report":
            with api.locked(base):
                data = list(report(base))
        else:
            if not a.input:
                p.error("--input が必要")
            data = enqueue(base, json.loads(a.input.read_bytes()))
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
