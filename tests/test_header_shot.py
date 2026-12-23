"""公式サイトのヘッダーを、ブラウザなしで画像に保存する（スクリーンショットを撮る道具がない実行環境の手当て）。"""
import importlib.util
import io
import json
import os
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hs = load("header_shot")
aj = load("article_job")
PAGE = "https://www.example.co.jp/products/bottle?color=white"


def jpeg(width, height, fill=60000):
    """寸法だけ本物のJPEG（中身は乱数）。fill が小さいと、何も写っていない画像のまねになる。"""
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof + os.urandom(fill) + b"\xff\xd9"


def run(args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = hs.main(args)
    return code, buf.getvalue()


class HeaderShotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "job" / "images" / "shot-header"
        self.addCleanup(setattr, hs, "fetch", hs.fetch)
        self.addCleanup(setattr, hs.time, "sleep", hs.time.sleep)
        self.slept = []
        hs.time.sleep = self.slept.append
        self.calls = []

    def serve(self, answers):
        """表示（pc・sp）ごとに、返事を順に返す。最後の返事は繰り返す。"""
        def fetch(url, timeout=20):
            self.calls.append(url)
            view = "sp" if "vpw=390" in url else "pc"
            rows = answers[view]
            return rows.pop(0) if len(rows) > 1 else rows[0]
        hs.fetch = fetch

    def test_header_is_saved_in_both_views_without_a_browser(self):
        self.serve({"pc": [(307, "", b""), (307, "", b""), (200, "image/jpeg", jpeg(1280, 800))], "sp": [(200, "image/jpeg", jpeg(390, 780, 9000))]})
        code, out = run(["--url", PAGE, "--out", str(self.out)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.slept, [hs.WAIT, hs.WAIT, hs.GAP])   # 作成中の間は、待って取り直す。スマホ表示は、間をあけて頼む
        self.assertTrue(self.calls[0].startswith("https://s0.wp.com/mshots/v1/https%3A%2F%2Fwww.example.co.jp%2Fproducts%2Fbottle%3Fcolor%3Dwhite?w=1280&h=800"), self.calls[0])
        self.assertIn("vpw=390&vph=780", self.calls[-1])
        pc, sp = self.out.with_name("shot-header-pc.jpg"), self.out.with_name("shot-header-sp.jpg")
        self.assertEqual((hs.jpeg_size(pc.read_bytes()), hs.jpeg_size(sp.read_bytes())), ((1280, 800), (390, 780)))
        record = json.loads(self.out.with_name("shot-header.json").read_text(encoding="utf-8"))
        self.assertEqual((record["kind"], record["url"], [s["view"] for s in record["shots"]], record["failed"]), ("aio-header-shot", PAGE, ["pc", "sp"], []))
        # images.json に書く形を、そのまま表示する。スマホ表示は css_width つき
        self.assertIn('{"file": "images/shot-header-pc.jpg", "source_url": "' + PAGE + '", "show": "as_is", "kind": "visual"', out)
        self.assertIn('"css_width": 390', out)
        # 作業票は、この記録で「保存できた」ことを確かめる
        self.assertEqual(aj.header_tries(self.out.parent.parent), (1, ["images/shot-header-pc.jpg", "images/shot-header-sp.jpg"]))

    def test_the_tool_names_itself_and_does_not_follow_the_placeholder(self):
        self.assertEqual(hs.UA, "ai-office-header-shot/1.0")
        self.assertIsNone(hs.NoRedirect().redirect_request(None, None, 307, "Temporary Redirect", {}, "https://s0.wp.com/mshots/v1/default"))

    def test_shop_and_comparison_sites_are_not_captured(self):
        hs.fetch = lambda url, timeout=20: self.fail("通販サイトは、画像を作る仕組みに渡さない")
        for url in ("https://item.rakuten.co.jp/shop/item/", "https://www.amazon.co.jp/dp/B000000000", "https://kakaku.com/item/K0000000000/"):
            code, out = run(["--url", url, "--out", str(self.out)])
            self.assertEqual(code, 2)
            self.assertIn("通販サイト・比較サイトのページ", out)
        self.assertEqual(run(["--url", "official", "--out", str(self.out)])[0], 2)
        self.assertFalse(self.out.parent.exists() and any(self.out.parent.iterdir()))

    def test_blank_refused_or_unreachable_pages_leave_a_record_instead_of_a_picture(self):
        # 何も写っていない画像は、保存しない
        self.serve({"pc": [(200, "image/jpeg", jpeg(1280, 800, 300))], "sp": [(403, "", b"")]})
        code, out = run(["--url", PAGE, "--out", str(self.out)])
        self.assertEqual(code, 1)
        self.assertIn("✗ PC表示：ほとんど何も写っていません", out)
        self.assertIn("✗ スマホ表示：画像を作れませんでした（HTTP 403）", out)
        self.assertEqual(len(self.calls), 2)   # 断られたら、取り直さない
        self.assertEqual(sorted(p.name for p in self.out.parent.iterdir()), ["shot-header.json"])
        record = json.loads(self.out.with_name("shot-header.json").read_text(encoding="utf-8"))
        self.assertEqual((record["shots"], [f["view"] for f in record["failed"]]), ([], ["pc", "sp"]))
        self.assertEqual(aj.header_tries(self.out.parent.parent), (1, []))   # 試したが、保存できなかった
        # つながらない・作成中のままのときは、決めた回数で切り上げる
        self.calls.clear()
        self.serve({"pc": [(None, "", "timed out".encode())], "sp": [(307, "", b"")]})
        code, out = run(["--url", PAGE, "--out", str(self.out), "--view", "both"])
        self.assertEqual(code, 1)
        self.assertIn("画像を作る仕組みにつながりません（timed out）", out)
        self.assertIn("時間内に画像ができませんでした（作成中のまま）", out)
        self.assertEqual(len(self.calls), hs.TRIES * 2)

    def test_a_picture_of_another_size_is_not_taken_as_the_page(self):
        self.serve({"pc": [(200, "image/jpeg", jpeg(400, 300))]})
        code, out = run(["--url", PAGE, "--out", str(self.out) + ".jpg", "--view", "pc"])
        self.assertEqual(code, 1)
        self.assertIn("頼んだ横幅（1280px）と違う画像が返りました（400×300）", out)


if __name__ == "__main__":
    unittest.main()
