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
        share = aj.image_share(5)
        self.assertEqual(out.count("［枠］画像の係（新しいサブエージェント）が実行する"), share)   # たまった画像は、枠を使って同時に進める
        self.assertEqual(out.count(f"［順番待ち］同じサイトの画像は同時に{share}件まで"), 25 - share)
        self.assertEqual(self.starts(out), ["B", "C"])    # 画像がたまったサイトは、枠を使い切らない。残りの枠で、ほかのサイトの新しい記事が始まる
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

    def redo(self, floor, key, stage, new_image=False):
        """公開済みの記事の作り直し。前回の作業票の画像を引き継ぎ、new_image のときだけ1枚を差し替える。"""
        old = self.job(floor, key + "-old", "done")
        (old / "images").mkdir()
        (old / "images" / "hero.png").write_bytes(b"old hero")
        (old / "images" / "h2-01.png").write_bytes(b"old body")
        aj.write_json(old / "wordpress.json", dict(post_id=7, slug=key, status="publish"))
        new = self.job(floor, key, stage, redo_of=str(old))
        (new / "images").mkdir()
        (new / "images" / "hero.png").write_bytes(b"new hero" if new_image else b"old hero")
        (new / "images" / "h2-01.png").write_bytes(b"old body")
        aj.write_json(new / "images.json", dict(hero=dict(file="images/hero.png"), body=[dict(h2="見出し", file="images/h2-01.png")]))
        return new

    def take(self, folder):
        self.invoke("today")     # ノルマ表と接続を書き出す
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                aj.main(["next", "--job", str(folder), "--run-id", "worker-1"])
        except SystemExit as stop:
            return "止まった：" + str(stop)
        return buf.getvalue()

    def test_a_text_only_redo_is_not_stopped_by_a_picture_upload_incident(self):
        self.site("A")
        self.routes["A"] = [dict(name="本文だけ", operations=["update"], verified_at=aj.now())]
        text_only = self.redo("A", "7now-receipt", "draft")
        self.invoke("trouble", "--kind", "connection", "--floor", "A", "--note", "アイキャッチを登録できない。画像の入口がない", "--block", "media")
        self.assertEqual(aj.redo_new_images(aj.load_job(text_only), text_only), [])
        out = self.invoke("today")
        self.assertIn(" next --job ", out)
        self.assertNotIn("［待機］", out)
        got = self.take(text_only)
        self.assertNotIn("止まった", got)
        self.assertIn("差し替える画像がないので、この工程ではアップロードをしない", got)

    def test_a_redo_with_a_new_picture_waits_for_the_upload_route(self):
        self.site("A")
        self.routes["A"] = [dict(name="本文だけ", operations=["update"], verified_at=aj.now())]
        with_picture = self.redo("A", "h2onest", "draft", new_image=True)
        self.assertEqual(aj.redo_new_images(aj.load_job(with_picture), with_picture), ["images/hero.png"])
        out = self.invoke("today")
        self.assertIn("［待機］差し替える画像1枚をアップロードできる接続を確認", out)
        self.assertIn("止まった：差し替える画像1枚", self.take(with_picture))
        self.routes["A"].append(dict(name="画像", operations=["media"], verified_at=aj.now()))
        self.assertIn(" next --job ", self.invoke("today"))
        self.invoke("trouble", "--kind", "connection", "--floor", "A", "--note", "画像アップロードが 403 で返る。原因は調査中", "--block", "media")
        self.assertIn("［待機］障害 T001", self.invoke("today"))
        self.assertIn("止まった：障害 T001", self.take(with_picture))

    def test_a_redo_goes_live_through_a_route_that_can_update_and_respects_a_stopped_site(self):
        self.site("A")
        self.routes["A"] = [dict(name="本文だけ", operations=["update"], verified_at=aj.now())]
        going_live = self.redo("A", "dr-deodorant", "publish")
        self.assertIn(" next --job ", self.invoke("today"))      # 公開・関所つきの接続がなくても、公開済みの更新ができれば進む
        self.routes["A"][0].pop("verified_at")
        self.assertIn("［待機］公開済みの本文を更新できる接続を確認", self.invoke("today"))
        self.routes["A"][0]["verified_at"] = aj.now()
        self.sites["A"]["paused"] = True
        self.assertIn("サイト停止中", self.take(going_live))

    def test_a_take_that_went_quiet_past_its_time_is_handed_to_a_new_worker(self):
        self.site("A")
        long_ago = (datetime.now(timezone.utc) - timedelta(minutes=aj.TIME_LIMIT["write"] + 45)).isoformat()
        stuck = self.job("A", "stuck", "write", events=[dict(kind="take", stage="write", at=long_ago, run_id="gone-1")])
        (stuck / "article.html").write_text("<p>途中</p>", encoding="utf-8")
        out = self.invoke("today")
        self.assertIn("［受取済］再配布しない", out)                     # 保存が動いたばかりなら、まだ動いている扱い
        old = (datetime.now() - timedelta(minutes=aj.QUIET_MINUTES + 5)).timestamp()
        import os
        os.utime(stuck / "article.html", (old, old))
        out = self.invoke("today")
        self.assertIn(" next --job ", out)
        self.assertIn("--takeover-from gone-1", out)
        self.assertIn("［引き継ぎ］前担当 gone-1 は", out)
        self.assertIn("保存済みのファイルは残っているので、続きから進める", out)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            aj.main(["next", "--job", str(stuck), "--run-id", "fresh-1", "--takeover-from", "gone-1"])
        self.assertEqual(aj.current_take(aj.load_job(stuck))["run_id"], "fresh-1")
        self.assertIn("［受取済］再配布しない。前担当 fresh-1", self.invoke("today"))

    def ago(self, minutes):
        return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()

    def receive(self, folder, run_id):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(aj.main(["next", "--job", str(folder), "--run-id", run_id]), 0)

    def test_pictures_of_one_site_are_made_side_by_side_by_sub_agents(self):
        """画像の工程に何本もたまったサイトで、1本ずつしか進まず、何日も待つ票が出た。画像も枠の仕事として、同時に配る。"""
        self.site("A")
        self.site("B")
        for key in ("a1", "a2", "a3", "a4"):
            self.job("A", key, created_at=self.ago(600))
        self.job("B", "b1")
        out = self.invoke("today")
        share = aj.image_share(5)
        self.assertEqual(share, 3)
        self.assertEqual(out.count("［枠］画像の係（新しいサブエージェント）が実行する"), share + 1)   # Aは上限まで、Bも待たせない
        self.assertEqual(out.count(f"［順番待ち］同じサイトの画像は同時に{share}件まで（ほかのサイトの枠を空けておく）"), 1)
        self.assertNotIn("運営Dot本体が、新規チャットで生成する", out)
        self.assertNotIn("［順番待ち］同じサイトの同じ作業は1件ずつ", out)
        self.assertIn(f"画像も［枠］の仕事で、同じサイトの記事でも同時に進める（1サイト{share}件まで）", out)

    def test_pictures_in_hand_use_slots_and_count_toward_the_share_of_their_site(self):
        self.site("A")
        self.site("B")
        folders = [self.job("A", key) for key in ("a1", "a2", "a3", "a4", "a5")]
        self.job("B", "b1", "research")
        self.receive(folders[0], "painter-1")
        self.receive(folders[1], "painter-2")
        out = self.invoke("today")
        self.assertEqual(out.count("［受取済］再配布しない"), 2)
        self.assertEqual(out.count("［枠］画像の係（新しいサブエージェント）が実行する"), 1)     # 受け取り済み2件と合わせて、上限の3件
        self.assertEqual(out.count("［順番待ち］同じサイトの画像は同時に3件まで"), 2)
        self.assertIn("［枠］調べる係（新しいサブエージェント）が実行する", out)                  # ほかのサイトの仕事は、残りの枠で進む
        out = self.invoke("today", "--parallel", "2")                                           # 枠が2つなら、1サイトの画像は1件まで。受け取り済みで枠は埋まっている
        self.assertNotIn(" next --job ", out)
        self.assertEqual(aj.image_share(2), 1)
        self.assertEqual(aj.image_share(8), 4)

    def test_a_picture_job_nobody_takes_is_handed_out_again_and_does_not_block_its_site(self):
        self.site("A")
        self.job("A", "old", created_at=self.ago(60 * 24 * 6))        # 6日前に画像の工程に入り、だれも受け取っていない票
        self.job("A", "new")
        out = self.invoke("today")
        self.assertEqual(out.count("［枠］画像の係（新しいサブエージェント）が実行する"), 2)
        self.assertIn("渡したつもりで届いていない。担当を立てて、上のコマンドを実行させる", out)

    def test_a_job_nobody_takes_does_not_hold_back_the_rest_of_its_site(self):
        self.site("A")
        self.job("A", "a-stuck", "draft", created_at=self.ago(aj.LANE_IDLE + 300))
        for key in ("b", "c", "d"):
            self.job("A", key, "draft")
        out = self.invoke("today")
        self.assertEqual(out.count(" next --job "), 2)                 # 進まない先頭と、その次の1本
        self.assertEqual(out.count("［進んでいない］"), 1)
        self.assertIn("hold（--kind retry＝次の起動で見直す。本人待ちにしない）", out)
        self.assertEqual(out.count("［順番待ち］同じサイトの同じ作業は1件ずつ"), 2)
        self.assertIn(f"先頭の票が{aj.LANE_IDLE}分進まなければ、次の票も配る", out)

    def test_only_a_few_idle_jobs_are_passed_over_and_a_job_in_hand_still_keeps_the_site_serial(self):
        self.site("A")
        for key in ("a", "b", "c", "d", "e"):
            self.job("A", key, "draft", created_at=self.ago(aj.LANE_IDLE + 60))
        out = self.invoke("today")
        self.assertEqual(out.count(" next --job "), aj.LANE_YIELD + 1)  # 飛ばすのは上限まで。その次の票が先頭になる
        self.assertEqual(out.count("［進んでいない］"), aj.LANE_YIELD)
        self.assertEqual(out.count("［順番待ち］同じサイトの同じ作業は1件ずつ"), 5 - aj.LANE_YIELD - 1)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            aj.main(["next", "--job", str(self.root / "b"), "--run-id", "painter-1"])
        out = self.invoke("today")                                      # 1本が受け取られたら、同じサイトのほかの票は待つ
        self.assertNotIn(" next --job ", out)
        self.assertEqual(out.count("［順番待ち］同じサイトの同じ作業は1件ずつ"), 4)

    def test_a_wordpress_job_left_in_dead_hands_does_not_stop_another_article_of_the_site(self):
        self.site("A")
        dead = [dict(kind="take", stage="draft", at=self.ago(aj.LANE_IDLE + 300), run_id="gone-1")]
        self.job("A", "p", "draft", events=dead)
        waiting = self.job("A", "q", "draft")
        out = self.invoke("today")
        self.assertIn("--takeover-from gone-1", out)
        self.assertIn("0件なら届いていないと決めて送り直す", out)
        self.assertEqual(out.count("［進んでいない］"), 1)
        self.assertEqual(out.count(" next --job "), 2)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(aj.main(["next", "--job", str(waiting), "--run-id", "wp-2"]), 0)
        self.assertIn("0件なら届いていないと決めて、送り直す", buf.getvalue())
        self.assertIn("照合をしないまま作成・更新・公開を再送しない", buf.getvalue())

    def test_a_wordpress_job_taken_a_moment_ago_still_keeps_the_site_serial(self):
        self.site("A")
        self.job("A", "p", "draft", events=[dict(kind="take", stage="draft", at=self.ago(3), run_id="busy-1")])
        waiting = self.job("A", "q", "draft")
        self.assertNotIn(" next --job ", self.invoke("today"))
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stdout(io.StringIO()):
            aj.main(["next", "--job", str(waiting), "--run-id", "wp-2"])
        self.assertIn("同じサイトのWordPress作業が進行中です", str(stop.exception))

    def test_the_picture_brief_follows_the_setting_of_today_over_an_older_request_sheet(self):
        self.site("A")
        folder = self.job("A", "a", assets="official_ok")
        (folder / "image_requests.md").write_text("素材：この票は no_official。独自図解と背景のみ。", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(aj.main(["next", "--job", str(folder), "--run-id", "painter-1"]), 0)
        self.assertIn("前の設定の文（「公式素材なし」「独自図解のみ」「no_official」など）が残っていても、いまの設定で作る", buf.getvalue())
        self.assertIn("上司の合格の取り直しも、本人への確認も要らない", buf.getvalue())

    def test_a_take_left_for_hours_passes_to_the_next_worker_without_naming_the_old_one(self):
        self.site("A")
        stuck = self.job("A", "stuck", "write", events=[dict(kind="take", stage="write", at=self.ago(aj.AUTO_TAKEOVER + 30), run_id="gone-1")])
        out = self.invoke("today")
        self.assertIn("前の担当が動いているかは、確かめなくてよい", out)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(aj.main(["next", "--job", str(stuck), "--run-id", "fresh-1"]), 0)   # --takeover-from なし
        job = aj.load_job(stuck)
        self.assertEqual(aj.current_take(job)["run_id"], "fresh-1")
        self.assertEqual(job["events"][-1].get("replaces"), "gone-1")

    def test_a_take_is_not_passed_on_while_it_is_recent_or_still_saving(self):
        self.site("A")
        recent = self.job("A", "recent", "write", events=[dict(kind="take", stage="write", at=self.ago(aj.TIME_LIMIT["write"] + 10), run_id="slow-1")])
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stdout(io.StringIO()):
            aj.main(["next", "--job", str(recent), "--run-id", "fresh-1"])
        self.assertIn("受け取り済みです（実行 slow-1）", str(stop.exception))
        self.assertIn(f"受け取りから{aj.AUTO_TAKEOVER}分を超え、保存も止まっていれば、付けなくても引き継がれます", str(stop.exception))
        alive = self.job("A", "alive", "write", events=[dict(kind="take", stage="write", at=self.ago(aj.AUTO_TAKEOVER + 30), run_id="busy-1")])
        (alive / "article.html").write_text("<p>書いている途中</p>", encoding="utf-8")       # 保存が動いたばかり＝まだ動いている
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stdout(io.StringIO()):
            aj.main(["next", "--job", str(alive), "--run-id", "fresh-2"])
        self.assertIn("受け取り済みです（実行 busy-1）", str(stop.exception))

    def test_today_can_hand_out_work_without_touching_the_network(self):
        """実行環境が外への接続を拒否して today がコマンドごと中断されるときは、--offline で、接続せずに配る。"""
        import importlib.util
        spec = importlib.util.spec_from_file_location("article_job_real", Path(aj.__file__))   # ほかのテストが差し替えていない、本物の接続の関数で確かめる
        real = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(real)
        self.site("A")
        self.job("A", "a")
        aj.write_json(self.root / "plan.json", {"sites": self.sites, "parallel": 5})
        aj.write_json(self.root / "connections.json", {"floors": self.routes})
        calls = []

        def today(*extra):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(real.main(["today", "--jobs-dir", str(self.root), *extra]), 0)
            return buf.getvalue()

        with patch("urllib.request.urlopen", side_effect=lambda *x, **k: calls.append(x) or (_ for _ in ()).throw(OSError("denied"))):
            today()                                       # 付けなければ、いつもどおり接続を試す（つながらなくても止まらない）
            self.assertTrue(calls)
            for memo in self.root.glob("*.json"):         # 接続を試した記録を消して、まっさらな状態に戻す
                if memo.name not in ("plan.json", "connections.json"):
                    memo.unlink()
            calls.clear()
            out = today("--offline")
            self.assertEqual(calls, [])
            self.assertIn("（--offline：サイトへ接続せずに、仕事を配ります", out)
            self.assertEqual(out.count(" next --job "), 1)

    def test_a_camera_take_that_went_quiet_is_handed_to_a_new_camera(self):
        self.site("A")
        long_ago = (datetime.now(timezone.utc) - timedelta(minutes=aj.TIME_LIMIT["shots"] + 40)).isoformat()
        d = self.job("A", "shots-stuck", "write", assets="official", events=[dict(kind="side_take", stage="shots", at=long_ago, run_id="cam-gone")])
        self.assertTrue(aj.wants_shots(aj.load_job(d), d))
        (d / "article.html").write_text("<p>書く係は動いている</p>", encoding="utf-8")   # 書く係の保存では、撮る係が動いている扱いにしない
        out = self.invoke("today")
        self.assertIn(" shots --job ", out)
        self.assertIn("--takeover-from cam-gone", out)
        self.assertIn("［引き継ぎ］撮る係 cam-gone は", out)
        self.assertNotIn("［撮影受取済］", out)
        job = aj.load_job(d)
        self.assertTrue(aj.check_take(job, "cam-new", "shots", "cam-gone"))               # 出たコマンドのとおりに、新しい撮る係が受け取れる
        with self.assertRaises(SystemExit):
            aj.check_take(job, "cam-new", "shots", "")                                    # 前担当を示さない受け取りは、これまでどおり止める
        (d / "images").mkdir(exist_ok=True)
        (d / "images" / "shot-01.png").write_bytes(b"fresh")                              # 撮る係の保存が動いたばかりなら、まだ動いている扱い
        self.assertIn("［撮影受取済］再配布しない", self.invoke("today"))

    def test_articles_waiting_on_an_incident_do_not_use_up_the_site_work_limit(self):
        self.site("A", "new1", "new2")
        self.job("A", "img1")
        self.job("A", "img2")
        self.assertEqual(self.starts(self.invoke("today")), [])                 # 進行中2本で、上限（2）
        self.invoke("trouble", "--kind", "connection", "--floor", "A", "--note", "画像ファイルを受け取れない。生成はできるが保存に渡せない", "--block", "images")
        out = self.invoke("today")
        self.assertIn("接続・障害の解決を待っている記事", out)
        self.assertIn("A 2本", out)
        self.assertEqual(self.starts(out), ["A", "A"])                         # 待っている2本は数えず、調査・執筆を進める
        self.invoke("trouble", "--resolve", "T001", "--note", "受け取れることを確かめた")
        self.assertEqual(self.starts(self.invoke("today")), [])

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

    def seen(self, floor, **facts):
        memo = aj.json_file(self.root / "reconcile.json", {})
        memo[floor] = dict(checked_at=aj.now(), signs=0, **facts)
        aj.write_json(self.root / "reconcile.json", memo)

    def test_a_site_without_the_gate_publishes_inspected_articles_without_a_refusal_test(self):
        self.site("A")
        self.routes["A"][0].pop("gate_checked_at")
        folder = self.job("A", "p", "publish")
        self.seen("A", reach=True, gate=False)          # サイトを開いて、関所が入っていないことを確かめた
        out = self.invoke("today")
        self.assertIn(" next --job ", out)
        self.assertNotIn("関所の拒否テストを確認", out)
        self.assertIsNone(aj.route_problem(aj.json_file(folder / "job.json", {}), self.routes["A"], "publish", self.root))
        self.routes["A"][0].pop("verified_at")          # 使って確かめていない接続では、関所がなくても公開しない
        self.assertIn("関所の拒否テストを確認", self.invoke("today"))

    def test_a_site_with_the_gate_or_an_unknown_site_still_needs_the_refusal_test(self):
        self.site("A")
        self.site("B")
        for floor in ("A", "B"):
            self.routes[floor][0].pop("gate_checked_at")
            self.job(floor, "p" + floor, "publish")
        self.seen("A", reach=True, gate=True, gate_passed=0, local=0)   # 関所が動いているサイト
        self.seen("B", reach=False)                                      # 作業票からサイトを開けなかった
        out = self.invoke("today")
        self.assertNotIn(" next --job ", out)
        self.assertEqual(out.count("関所の拒否テストを確認"), 2)
        self.assertIn("connect --no-gate", out)
        self.routes["B"][0]["no_gate_at"] = aj.now()    # 開けない環境では、Web取得で確かめて記録する
        out = self.invoke("today")
        self.assertEqual(out.count(" next --job "), 1)
        self.assertIn("pB", [line for line in out.splitlines() if " next --job " in line][0])

    def test_connect_records_that_a_site_has_no_gate_only_on_the_publish_route(self):
        self.site("A")
        self.routes["A"] = [dict(name="中継", operations=["publish", "draft"], verified_at=aj.now()), dict(name="画像", operations=["media"], verified_at=aj.now())]
        self.invoke("today")
        self.invoke("connect", "--floor", "A", "--name", "中継", "--no-gate")
        saved = aj.json_file(self.root / "connections.json", {})["floors"]["A"]
        self.assertTrue(saved[0]["no_gate_at"])
        with self.assertRaises(SystemExit) as stop:
            aj.main(["connect", "--jobs-dir", str(self.root), "--floor", "A", "--name", "画像", "--no-gate"])
        self.assertIn("公開に使う接続", str(stop.exception))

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
