"""並行起動・旧担当・再開・復元を、隔離した台帳と公開ページの固定データで確認する。"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import article_job as aj


class JobRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name)
        self.base = self.top / "jobs"
        fake = patch.object(aj, "fetch_public", return_value=(None, "offline"))
        fake.start()
        self.addCleanup(fake.stop)
        self.start = ["start", "--jobs-dir", str(self.base), "--floor", "A", "--keyword", "ＡＢＣ 料金", "--publish-mode", "draft_only"]
        self.invoke(*self.start)
        self.d = next(self.base.glob("*/job.json")).parent
        self.arg = ["--job", str(self.d)]

    def invoke(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(aj.main(list(args)), 0)
        return buf.getvalue()

    def job(self):
        return aj.load_job(self.d)

    def parallel(self, commands):
        procs = [subprocess.Popen([sys.executable, "-B", str(Path(aj.__file__)), *args],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for args in commands]
        results = [p.communicate(timeout=30) for p in procs]
        for _, err in results:
            self.assertNotIn(b"Traceback", err)
        return [p.returncode for p in procs]

    def test_confirmed_reviewer_takeover_keeps_worker_and_fences_old_review(self):
        j = self.job()
        j["supervision"]="on"
        aj.log(j, "take", run_id="worker")
        aj.log(j, "review_wait", run_id="worker")
        aj.log(j, "take", run_id="old-review", role="supervisor")
        with self.assertRaises(SystemExit):
            aj.handover_review(j,self.d,"new-review","worker","old-review")
        j["events"][-1]["at"]=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()
        with self.assertRaises(SystemExit):
            aj.handover_review(j,self.d,"new-review","other","old-review")
        aj.write_json(self.d/"job.json", j)
        with self.assertRaises(SystemExit):
            self.invoke("next", *self.arg, "--run-id", "new-review", "--takeover-from", "old-review")
        self.assertEqual(aj.current_take(self.job(),"supervisor")["run_id"],"old-review")
        aj.handover_review(j,self.d,"new-review","worker","old-review")
        self.assertEqual(aj.current_take(self.job(),"supervisor")["run_id"],"new-review")
        self.assertEqual(aj.current_take(self.job())["run_id"],"worker")
        with self.assertRaises(SystemExit):
            aj.check_submitter(self.job(),"old-review","worker")

    def test_at_most_one_claim_per_stage_across_processes(self):
        commands = [["next", *self.arg, "--run-id", f"run{n}"] for n in range(6)]
        codes = self.parallel(commands)
        self.assertEqual(codes.count(0), 1, codes)
        self.invoke(*commands[codes.index(0)])
        self.assertEqual([e["kind"] for e in self.job()["events"]], ["start", "take"])

    def test_hold_is_not_lost_to_parallel_claim(self):
        self.parallel([["next", *self.arg, "--run-id", "w"], ["hold", *self.arg, "--reason", "接続状況を次回確認します"]])
        self.assertEqual(self.job()["state"], "held")
        self.assertIsNone(aj.current_take(self.job()))

    def test_unicode_keywords_start_once_even_if_requested_in_parallel(self):
        codes = self.parallel([self.start[:6] + [word] for word in ("Ｎｅｗ 価格", "new価格", "NEW　価格")])
        self.assertEqual(codes, [0] * 3)
        self.assertEqual(len(aj.all_jobs(self.base)), 2)
        self.assertIn("既にあります", self.invoke(*self.start[:6], "abc料金"))

    def test_takeover_requires_expected_id_and_timeout_then_fences_old_submit(self):
        self.invoke("next", *self.arg, "--run-id", "w")
        args = ["next", *self.arg, "--run-id", "w2", "--takeover-from"]
        with self.assertRaises(SystemExit):
            self.invoke(*args, "w")
        job = self.job()
        job["events"][-1]["at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        aj.write_json(self.d / "job.json", job)
        with self.assertRaises(SystemExit):
            self.invoke(*args, "wrong")
        self.invoke(*args, "w")
        before = self.job()
        self.assertEqual(aj.current_take(before)["run_id"], "w2")
        with self.assertRaises(SystemExit):
            self.invoke("submit", *self.arg, "--run-id", "w")
        with self.assertRaises(SystemExit):
            self.invoke("next", *self.arg, "--run-id", "w")
        self.assertEqual(self.job(), before)

    def test_a_worker_that_could_not_save_anything_is_replaced_without_waiting_for_the_time_limit(self):
        # 担当の実行環境が読み取り専用で、何も保存できずに終わることがある。時間の目安（15〜60分）を待つと、その間その記事が止まる
        self.invoke("next", *self.arg, "--run-id", "readonly-1")
        job = self.job()
        job["events"][-1]["at"] = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat(timespec="seconds")
        aj.write_json(self.d / "job.json", job)
        old = (datetime.now(timezone.utc) - timedelta(minutes=3)).timestamp()
        for f in self.d.rglob("*"):                                      # 受け取りのときに置かれたひな形（3分前のもの）
            if f.is_file() and f.name != "job.json":
                os.utime(f, (old, old))
        args = ["next", *self.arg, "--run-id", "writer-2", "--takeover-from", "readonly-1"]
        with self.assertRaises(SystemExit) as stop:                      # 理由なしでは、これまでどおり時間を待つ
            self.invoke(*args)
        self.assertIn("--prev-ended <終了した理由> を足すと、時間を待たずに引き継げます", str(stop.exception))
        with self.assertRaises(SystemExit) as stop:                      # 理由は具体的に
            self.invoke(*args, "--prev-ended", "だめ")
        self.assertIn("前の実行が終了した理由を具体的に", str(stop.exception))
        with self.assertRaises(SystemExit):                              # 引き継ぐ相手のIDが違う
            self.invoke("next", *self.arg, "--run-id", "writer-2", "--takeover-from", "someone", "--prev-ended", "担当の実行環境が読み取り専用で、保存できずに終了した")
        self.invoke(*args, "--prev-ended", "担当の実行環境が読み取り専用で、保存できずに終了した")
        job = self.job()
        self.assertEqual(aj.current_take(job)["run_id"], "writer-2")
        take = job["events"][-1]
        self.assertEqual((take["replaces"], take["prev_ended"]), ("readonly-1", "担当の実行環境が読み取り専用で、保存できずに終了した"))
        with self.assertRaises(SystemExit):                              # 古い担当は、もう提出できない
            self.invoke("submit", *self.arg, "--run-id", "readonly-1")

    def test_early_takeover_is_refused_when_the_previous_worker_already_saved_something(self):
        self.invoke("next", *self.arg, "--run-id", "w")
        job = self.job()
        job["events"][-1]["at"] = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat(timespec="seconds")
        aj.write_json(self.d / "job.json", job)
        (self.d / "research.json").write_text("{}", encoding="utf-8")   # 受け取りのあとに保存がある＝途中まで進んでいる
        with self.assertRaises(SystemExit) as stop:
            self.invoke("next", *self.arg, "--run-id", "w2", "--takeover-from", "w", "--prev-ended", "担当の実行環境が読み取り専用で、保存できずに終了した")
        self.assertIn("前の実行は、受け取ったあとに成果物を保存しています", str(stop.exception))
        self.assertIn(f"保存が{aj.EARLY_QUIET}分以上止まってから、同じコマンドで引き継いでください", str(stop.exception))
        self.assertEqual(aj.current_take(self.job())["run_id"], "w")
        self.assertIn("--prev-ended", aj.HANDOFF_NOTE)

    def test_a_worker_that_returned_before_submitting_is_replaced_once_its_saving_has_stopped(self):
        """担当が数分で返ってきて提出まで進まないと、時間の目安（40〜60分）を過ぎるまで、その票をだれも続けられなかった。"""
        self.invoke("next", *self.arg, "--run-id", "w")
        job = self.job()
        job["events"][-1]["at"] = (datetime.now(timezone.utc) - timedelta(minutes=12)).isoformat(timespec="seconds")
        aj.write_json(self.d / "job.json", job)
        (self.d / "research.json").write_text("{}", encoding="utf-8")   # 途中まで保存して、提出の前に終わった
        quiet = (datetime.now(timezone.utc) - timedelta(minutes=aj.EARLY_QUIET + 1)).timestamp()
        for f in self.d.rglob("*"):
            if f.is_file() and f.name != "job.json":
                os.utime(f, (quiet, quiet))
        args = ["next", *self.arg, "--run-id", "w2", "--takeover-from", "w"]
        with self.assertRaises(SystemExit) as stop:                      # 終了を確かめた理由がなければ、これまでどおり時間を待つ
            self.invoke(*args)
        self.assertIn("提出の前に担当が返ってきた・保存できない環境だった", str(stop.exception))
        self.invoke(*args, "--prev-ended", "担当が素材の確認だけで返ってきた。提出していない")
        job = self.job()
        self.assertEqual(aj.current_take(job)["run_id"], "w2")
        self.assertEqual(job["events"][-1]["replaces"], "w")
        self.assertTrue((self.d / "research.json").is_file())           # 保存したファイルは残り、続きから進める
        with self.assertRaises(SystemExit):                              # 古い担当は、もう提出できない
            self.invoke("submit", *self.arg, "--run-id", "w")
        self.assertIn("担当が提出（submit）の前に終了したと分かったとき", aj.HANDOFF_NOTE)
        self.assertIn("同じ担当に続けさせるか、新しい担当に", aj.HANDOFF_NOTE)
        # 担当が全員、保存できない（読むだけ）ときは止めない：運営Dot本体が、自分の実行IDで1本ずつ進める。担当が実行したとは記録しない
        self.assertIn("担当を新しく立てても全員が保存できないとき（実行環境が読むだけ）は、「サブエージェントを使えない環境」として進める", aj.HANDOFF_NOTE)
        self.assertIn("運営Dot本体が自分の実行IDで next・submit を実行し、1本ずつ制作する", aj.HANDOFF_NOTE)
        self.assertIn("担当が実行したとは記録しない", aj.HANDOFF_NOTE)
        self.assertIn("保存できたら plan --parallel を元の数に戻す", aj.HANDOFF_NOTE)

    def test_owner_and_draft_only_hold_remain_protected(self):
        self.invoke("plan", "--jobs-dir", str(self.base), "--floor", "A", "--publish-mode", "auto")
        self.invoke("hold", *self.arg, "--kind", "owner", "--reason", "接続の再認証を本人に依頼")
        with self.assertRaises(SystemExit):
            self.invoke("resume", *self.arg)
        with self.assertRaises(SystemExit):
            self.invoke("drop", *self.arg, "--kind", "other", "--reason", "翌日に変わったため見送り")
        self.invoke("resume", *self.arg, "--owner-decision", "本人が再認証を完了した")
        self.assertEqual(self.job()["publish_mode"], "draft_only")
        self.invoke("next", *self.arg, "--run-id", "w")
        with self.assertRaises(SystemExit):
            self.invoke("resume", *self.arg)
        self.assertEqual(aj.current_take(self.job())["run_id"], "w")

    def test_idle_site_and_site_capacity_checked_again_on_start(self):
        self.invoke("plan", "--jobs-dir", str(self.base), "--floor", "A", "--daily", "0")
        with self.assertRaises(SystemExit):
            self.invoke(*self.start[:6], "2本目")
        with self.assertRaises(SystemExit):
            self.invoke("next", *self.arg, "--run-id", "w")
        self.invoke("plan", "--jobs-dir", str(self.base), "--floor", "A", "--daily", "1")
        self.invoke(*self.start[:6], "2本目")
        with self.assertRaises(SystemExit):
            self.invoke(*self.start[:6], "3本目")

    def test_site_restrictions_do_not_relax_on_start(self):
        aj.write_json(self.base / "plan.json", {"sites": {"A": {"daily": 1, "mode": "asp_focused", "publish_mode": "draft_only", "assets": "no_official"}}})
        self.invoke(*self.start[:6], "2本目", "--supervise", "off")
        second = next(j for j,_ in aj.all_jobs(self.base) if j["keyword"] == "2本目")
        self.assertEqual((second["review_level"], second["supervision"], second["publish_mode"], second["assets"]),
                         ("full", "on", "draft_only", "no_official"))

    def test_backup_restores_original_mtime_without_dispatch_to_old_board_path(self):
        file = self.d / "research.json"
        original = file.stat().st_mtime_ns
        aj.write_json(self.base / "board.json", {"out_dir": str(self.top / "external")})
        self.invoke("backup", "--jobs-dir", str(self.base))
        src = next((self.top / "aio-backup").glob("*.zip"))
        target = self.top / "new"
        self.invoke("restore", "--jobs-dir", str(target), "--from", str(src))
        self.assertFalse((self.top / "external").exists())
        self.assertEqual(original, (target / self.d.name / file.name).stat().st_mtime_ns)
        self.assertEqual(aj.board_data(target)["totals"]["doing"], 0)
        self.invoke("next", *self.arg, "--run-id", "w")
        self.assertEqual(aj.backup_gap(self.base)[0], 1)

    def test_bad_archive_changes_nothing_and_retry_with_good_archive_works(self):
        self.invoke("backup", "--jobs-dir", str(self.base))
        src = next((self.top / "aio-backup").glob("*.zip"))
        target, bad = self.top / "other", self.top / "bad.zip"
        target.mkdir()
        sentinel = target / "plan.json"
        sentinel.write_text('{"sites":{}}', encoding="utf-8")
        with zipfile.ZipFile(src) as z, zipfile.ZipFile(bad, "w") as out:
            for n in z.namelist():
                out.writestr(n, z.read(n) + (b" " if n.endswith("/job.json") else b""))
        with self.assertRaises(SystemExit):
            self.invoke("restore", "--jobs-dir", str(target), "--from", str(bad))
        self.assertEqual(list(target.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), '{"sites":{}}')
        self.invoke("restore", "--jobs-dir", str(target), "--from", str(src))
        self.assertEqual(len(aj.all_jobs(target)), 1)
        self.assertFalse(sentinel.exists())

    def test_switch_failure_rolls_original_back(self):
        self.invoke("backup", "--jobs-dir", str(self.base))
        src = next((self.top / "aio-backup").glob("*.zip"))
        target = self.top / "old"
        target.mkdir()
        (target / "keep").write_text("old")
        replace = os.replace

        def fail_once(source, dest):
            if dest == target and Path(source).name.startswith(".aio-restore-"):
                raise OSError("模擬切替失敗")
            replace(source, dest)

        with patch.object(aj.os, "replace", side_effect=fail_once), self.assertRaises(OSError):
            self.invoke("restore", "--jobs-dir", str(target), "--from", str(src))
        self.assertEqual((target / "keep").read_text(), "old")
        self.assertFalse(list(target.glob("*/job.json")))

    def test_missing_images_even_with_matching_body_are_not_accepted(self):
        body = "<h2>公開ページの照合</h2><p>" + "記事の本文を確認" * 10 + "</p>"
        images = "".join(f'<img src="https://example.org/wp-content/uploads/photo-{n}.png">' for n in range(5))
        (self.d / "article_final.html").write_text(body + images)
        for page, count in ((body, 0), (body + images.replace("src=", "data-src=").replace(".png", "-320x180.png"), 5)):
            errors = []
            with patch.object(aj, "fetch_public", return_value=(200, page)):
                stats = aj.verify_public(self.job(), self.d, {"url": "https://example.org/article/"}, errors, [])
            self.assertEqual(stats["public_images"], count)
            self.assertEqual(bool(errors), count == 0)


if __name__ == "__main__":
    unittest.main()
