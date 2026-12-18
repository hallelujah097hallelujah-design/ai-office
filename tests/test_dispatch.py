"""オフラインの配布試験。作業票は旧版からの引き継ぎを含む。"""
import contextlib
import io
import json
import shlex
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import article_job as aj


class DispatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="dispatch test ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        offline = patch.object(aj, "fetch_public", return_value=(None, ""))
        offline.start()
        self.addCleanup(offline.stop)
        self.sites = {}
        self.routes = {}

    def invoke(self, cmd, *args):
        aj.write_json(self.root / "plan.json", {"sites": self.sites, "parallel": 5})
        aj.write_json(self.root / "connections.json", {"floors": self.routes})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(aj.main([cmd, "--jobs-dir", str(self.root), *args]), 0)
        return buf.getvalue()

    def site(self, floor, *keywords, daily=1, pace="continuous", host=None):
        url = "https://" + (host or floor.lower() + ".example.org")
        self.sites[floor] = dict(site=url, daily=daily, pace=pace, keywords=list(keywords))
        self.routes[floor] = [dict(name="test", operations=["publish", "media", "draft"],
                                   verified_at=aj.now(), gate_checked_at=aj.now())]

    def job(self, floor, key, stage="images", **fields):
        folder = self.root / key
        folder.mkdir()
        job = dict(job_id=key, keyword=key, floor_id=floor, site_url=self.sites[floor]["site"],
                   stage=stage, state="working", publish_mode="auto", assets="no_official",
                   created_at=aj.now(), updated_at=aj.now(), passes=[], events=[])
        job.update(fields)
        aj.write_json(folder / "job.json", job)
        return folder

    def starts(self, out):
        return [line.split("：")[0].strip() for line in out.splitlines() if " start --jobs-dir " in line]

    def test_backlog_is_local_daily_and_work_limits_still_apply(self):
        self.site("A", "new")
        self.site("B", "B1", "B2", "B3")
        self.site("C", "C1", "C2", daily=1, pace="daily")
        self.site("D", "D1", "D2", "D3", "D4", daily=3)
        for n in range(25):
            self.job("A", f"old{n}")
        self.job("B", "B0", state="held", hold_kind="retry", held_at=aj.now())
        out = self.invoke("today")
        self.assertCountEqual(self.starts(out), ["B", "C", "D", "D", "D"])
        self.assertEqual(out.count("［枠なし］画像の係"), 1)
        self.assertIn("A 25/2", out)

    def test_distribution_rotates_across_sites_before_second_work_item(self):
        self.site("A")
        self.site("B")
        self.job("A", "aa", "inspect")
        self.job("A", "ab", "inspect")
        self.job("B", "bb", "research")
        out = self.invoke("today", "--parallel", "2")
        self.assertLess(out.index("｜bb｜"), out.index("｜ab｜"))
        self.assertEqual(out.count(" next --job "), 2)

    def test_media_incident_skips_only_group_drafts_and_reopens_after_resolution(self):
        self.site("A")
        self.site("B")
        self.site("C", host="outside-example.org")
        self.job("A", "draftA", "draft")
        self.job("B", "imageB")
        self.job("C", "draftC", "draft")
        self.invoke("trouble", "--kind", "connection", "--note", "正式な接続の復旧まで入稿操作を保留します")
        self.invoke("trouble", "--bind", "T001", "--floor", "*.example.org", "--block", "media")
        self.assertIsNotNone(aj.operation_blocked(self.root, "A", "", "draft"))
        self.assertIsNone(aj.operation_blocked(self.root, "C", "", "draft"))
        out = self.invoke("today")
        self.assertEqual(out.count(" next --job "), 2)
        self.assertIn("［待機］障害 T001", out)
        self.invoke("trouble", "--resolve", "T001", "--note", "試験専用の障害を解消")
        self.assertEqual(self.invoke("today").count(" next --job "), 3)

    def test_claimed_article_is_not_reassigned_or_treated_as_completed(self):
        self.site("A")
        self.job("A", "taken", "research", events=[dict(kind="take", stage="research", at=aj.now(), run_id="x1")])
        out = self.invoke("today")
        self.assertIn("前担当 x1", out)
        self.assertIn("完了扱いにせず", out)
        self.assertNotIn(" next --job ", out)

    def test_busy_camera_uses_a_slot_but_is_not_reassigned(self):
        self.site("A")
        self.site("B", "new")
        self.job("A", "writer", "write", assets="official_ok",
                 events=[dict(kind="side_take", stage="write", at=aj.now(), run_id="camera")])
        out = self.invoke("today", "--parallel", "2")
        self.assertIn("［撮影受取済］", out)
        self.assertNotIn(" shots --job ", out)
        self.assertEqual(self.starts(out), [])

    def test_publish_and_draft_are_serial_and_require_verified_routes(self):
        self.site("A")
        self.job("A", "p", "publish")
        self.job("A", "d", "draft")
        self.assertEqual(self.invoke("today").count(" next --job "), 1)
        self.routes["A"][0].pop("gate_checked_at")
        self.routes["A"][0]["operations"].remove("media")
        out = self.invoke("today")
        self.assertNotIn(" next --job ", out)
        self.assertIn("本文だけの入稿はしない", out)
        self.assertIn("関所の拒否テストを確認", out)

    def test_future_is_not_republished_and_does_not_block_unrelated_work(self):
        self.site("A")
        later = datetime.now(timezone.utc) + timedelta(days=1)
        self.job("A", "future", "publish", pending_publish={"scheduled_for": later.isoformat()})
        self.job("A", "another", "draft")
        out = self.invoke("today")
        self.assertIn("予約時刻後に確認", out)
        self.assertEqual(out.count(" next --job "), 1)
        self.assertIn("下書き保存する", out)

    def test_research_incident_blocks_new_dispatch_only_for_affected_floor(self):
        self.site("A", "new-a")
        self.site("B", "new-b")
        self.job("A", "not_started", "research")
        self.invoke("trouble", "--block", "research", "--floor", "A", "--note", "担当の調査用サービスが応答しない")
        out = self.invoke("today")
        self.assertEqual(self.starts(out), ["B"])
        self.assertNotIn(" next --job ", out)

    def test_keyword_is_one_literal_argument(self):
        keyword = """カフェ "限定" $HOME $(echo x) | /path '予約'"""
        self.site("A", keyword)
        out = self.invoke("today")
        line = next(line for line in out.splitlines() if " start --jobs-dir " in line)
        args = shlex.split(line.split("：", 1)[1])
        self.assertEqual(args[args.index("--keyword") + 1], keyword)
        self.assertEqual(args[args.index("--jobs-dir") + 1], str(self.root))
        self.assertIn(shlex.quote(keyword), line)

    def test_unknown_scope_fails_without_creating_global_block(self):
        self.site("A", "new")
        with self.assertRaises(SystemExit):
            self.invoke("trouble", "--block", "research", "--floor", "*.other.example", "--note", "範囲を間違えても全体に広げない")
        self.assertEqual(self.starts(self.invoke("today")), ["A"])


if __name__ == "__main__":
    unittest.main()
