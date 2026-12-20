"""表示確認のページを、通信なしで開ける形に保存する（作業環境のブラウザが外へつながらないときの確認方法）。"""
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("preview_offline", ROOT / "scripts" / "preview_offline.py")
po = importlib.util.module_from_spec(spec)
spec.loader.exec_module(po)

TOKEN = "a" * 64
URL = f"https://gateway.example-workers.dev/preview/{TOKEN}"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
PAGE = """<!doctype html><html><head><meta charset="utf-8"><base href="https://shop.example.jp/">
<link rel="stylesheet" href="/wp-content/themes/swell/style.css?ver=2">
<link rel="preload" href="https://shop.example.jp/font.woff2" as="font">
<link rel="icon" href="/favicon.ico">
<link rel='stylesheet' id='print-css' href='/wp-content/themes/swell/print.css' media='print' />
<style>.hero{background:url('/img/bg.png')} .x{background:url(data:image/gif;base64,AAAA)}</style>
<script>location.href="https://evil.example.com/"</script>
</head><body>
<h1>下書きの題</h1>
<img src="/img/eyecatch.png" srcset="/img/eyecatch-300.png 300w, /img/eyecatch.png 1200w" sizes="100vw" alt="アイキャッチ">
<img src="data:image/gif;base64,R0lGOD" data-src="https://cdn.example.net/lazy.webp" class="lazyload" alt="遅延">
<picture><source srcset="/img/pic.avif" type="image/avif"><img src="/img/pic.png" alt="絵"></picture>
<img src="/img/missing.png" alt="ない画像">
<img src="http://insecure.example.jp/a.png" alt="httpの画像">
<div style="background-image:url(&quot;/img/bg.png&quot;)">背景</div>
<iframe src="https://www.youtube.com/embed/x"></iframe>
<p>本文の段落</p>
</body></html>"""
CSS = """@import "base.css";
@import url("https://shop.example.jp/wp-content/themes/swell/base.css");
@font-face{font-family:icomoon;src:url(fonts/icomoon.woff2) format("woff2")}
body{background:url(../../../img/bg.png)}
.a{background:url("#frag")}"""
FILES = {
    URL: (PAGE.encode(), "text/html; charset=utf-8"),
    "https://shop.example.jp/wp-content/themes/swell/style.css?ver=2": (CSS.encode(), "text/css"),
    "https://shop.example.jp/wp-content/themes/swell/base.css": (b"p{color:#333;background:url(dot.png)}", "text/css"),
    "https://shop.example.jp/wp-content/themes/swell/dot.png": (PNG, "image/png"),
    "https://shop.example.jp/img/bg.png": (PNG, "image/png"),
    "https://shop.example.jp/img/eyecatch.png": (PNG, "image/png"),
    "https://cdn.example.net/lazy.webp": (b"RIFF0000WEBP" + b"1" * 40, "image/webp"),
    "https://shop.example.jp/img/pic.png": (PNG, "image/png"),
}


class PreviewOfflineTests(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.real = po.fetch

        def fake(url, limit):
            self.asked.append(url)
            if url not in FILES:
                raise po.Stop("HTTP 404")
            data, kind = FILES[url]
            if len(data) > limit:
                raise po.Stop("大きすぎます")
            return data, kind
        po.fetch = fake
        self.addCleanup(lambda: setattr(po, "fetch", self.real))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "preview"

    def run_main(self, *extra):
        buf = io.StringIO()
        argv = sys.argv
        sys.argv = ["preview_offline.py", "--url", URL, "--out", str(self.out), *extra]
        try:
            with redirect_stdout(buf):
                code = po.main()
        finally:
            sys.argv = argv
        return code, buf.getvalue()

    def test_page_is_saved_so_that_a_browser_needs_no_network(self):
        code, out = self.run_main("--widths", "390,1280")
        self.assertEqual(code, 0, out)
        page = (self.out / "index.html").read_text(encoding="utf-8")
        # スクリプト・base・埋め込み・先読みは残さない
        self.assertFalse(any(u.endswith("print.css") for u in self.asked), "印刷用のスタイルシートは取らない")
        for gone in ("<script", "<base", "<iframe", "evil.example.com", "preload", "favicon", "srcset", "sizes=", "print"):
            self.assertNotIn(gone, page)
        # 残っている参照は、保存したファイルか data: だけ（外へつながる参照がない）
        import html as _html
        refs = re.findall(r"""(?:src|href)\s*=\s*["']([^"']*)["']""", page) + re.findall(r"url\(\s*[\"']?([^\"')]*)", _html.unescape(page))
        self.assertTrue(refs)
        for r in refs:
            self.assertTrue(r == "" or r.startswith(("assets/", "data:")), r)
            if r.startswith("assets/"):
                self.assertTrue((self.out / r).is_file(), r)
        self.assertEqual(page.count('alt="アイキャッチ"'), 1)
        self.assertIn("下書きの題", page)
        self.assertIn("本文の段落", page)
        # 遅延読み込みの画像は、本当の画像（data-src）を使う。picture は img の src で表示する
        lazy = re.search(r'<img src="(assets/[0-9a-f]{16}\.webp)" class="lazyload"', page)
        self.assertTrue(lazy and (self.out / lazy.group(1)).read_bytes().startswith(b"RIFF"))
        self.assertNotIn("<source", page)
        self.assertRegex(page, r'<div style="background-image:url\(&quot;assets/[0-9a-f]{16}\.png&quot;\)">背景</div>')
        # 取れない画像・https でない画像は、空にする（ブラウザに取りに行かせない）
        self.assertIn('<img src="" alt="ない画像">', page)
        self.assertIn('<img src="" alt="httpの画像">', page)
        self.assertNotIn("http://insecure.example.jp/a.png", self.asked)
        self.assertIn("取れなかった素材：1個", out)
        # スタイルシート：@import と url() を保存したファイルへ書き換える。フォントは保存しない。書き換えた参照を、もう一度たどらない
        sheet = next(p for p in (self.out / "assets").glob("*.css") if "@font-face" in p.read_text(encoding="utf-8"))
        css = sheet.read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'@import url\("\.\./assets/[0-9a-f]{16}\.css"\)', css)), 2)
        self.assertIn('src:url("") format("woff2")', css)
        self.assertRegex(css, r'body\{background:url\("\.\./assets/[0-9a-f]{16}\.png"\)\}')
        self.assertIn('.a{background:url("#frag")}', css)
        self.assertFalse(any("woff" in u for u in self.asked))
        self.assertEqual(len([u for u in self.asked if u.endswith("/base.css")]), 1, "同じファイルは1回だけ取る")
        self.assertFalse(any("/assets/" in u for u in self.asked), "保存先のパスを、もう一度URLとして取りに行かない")
        # 表示確認のURL（合言葉）は、画面にもファイルにも残さない
        self.assertNotIn(TOKEN, out)
        self.assertIn("取得元 gateway.example-workers.dev", out)
        for path in self.out.rglob("*"):
            if path.is_file() and path.suffix in (".html", ".css", ".json"):
                self.assertNotIn(TOKEN, path.read_text(encoding="utf-8", errors="replace"), path.name)
        saved = json.loads((self.out / "saved.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["host"], saved["failed"]), ("gateway.example-workers.dev", 1))

    def test_expired_link_and_non_https_are_refused_without_showing_the_link(self):
        FILES_BACKUP = FILES.pop(URL)
        self.addCleanup(lambda: FILES.__setitem__(URL, FILES_BACKUP))
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("表示確認のページを取得できません：HTTP 404（URLの期限切れなら、新しいURLをもらってください）", out)
        self.assertNotIn(TOKEN, out)
        po.fetch = self.real
        with self.assertRaises(po.Stop):
            po.fetch("http://shop.example.jp/a.css", 1000)
        with self.assertRaises(po.Stop):
            po.fetch("file:///etc/passwd", 1000)

    def test_fetching_names_the_tool_honestly_and_stops_when_refused(self):
        # 取得は curl（なければ Python）。ブラウザに見せかけない。断られたら、名乗りを変えて取り直さない
        po.fetch = self.real
        import urllib.error
        calls, opened = [], []

        def fake_run(cmd, capture_output=True):
            calls.append(cmd)
            class Done:
                returncode = 0
                stdout = b"<html>ok</html>\n200 text/html; charset=utf-8"
            return Done()

        class Never:
            def open(self, req, timeout=0):
                opened.append(req)
                raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        real_opener, real_run, real_which = po.OPENER, po.subprocess.run, po.shutil.which
        po.OPENER, po.subprocess.run, po.shutil.which = Never(), fake_run, lambda name: "/usr/bin/curl"
        self.addCleanup(lambda: (setattr(po, "OPENER", real_opener), setattr(po.subprocess, "run", real_run), setattr(po.shutil, "which", real_which)))
        self.assertEqual(po.fetch(URL, 1000), (b"<html>ok</html>", "text/html; charset=utf-8"))
        cmd = calls[0]
        self.assertEqual(cmd[-1], URL)
        self.assertIn("=https", cmd)                                   # https だけ
        self.assertNotIn("-A", cmd)                                    # curl の名乗りを変えない
        self.assertFalse(any("Mozilla" in str(x) for x in cmd))
        self.assertNotIn("Mozilla", po.UA)
        self.assertIn("ai-office-preview-offline", po.UA)
        self.assertEqual(opened, [])
        # 断られたら（403）、そこで止まる。Python で取り直さない
        def refused(cmd, capture_output=True):
            calls.append(cmd)
            class Done:
                returncode = 0
                stdout = b"error code: 1010\n403 text/plain"
            return Done()
        po.subprocess.run = refused
        with self.assertRaises(po.Stop) as stop:
            po.fetch(URL, 1000)
        self.assertEqual(str(stop.exception), "HTTP 403")
        self.assertEqual(opened, [])
        # curl がない環境では Python で取る。名乗りは道具の名前
        po.shutil.which = lambda name: None
        with self.assertRaises(po.Stop):
            po.fetch(URL, 1000)
        self.assertEqual(opened[0].get_header("User-agent"), po.UA)

    def test_timeouts_are_retried_and_a_second_run_only_fetches_what_is_missing(self):
        # サイトの応答が遅くて時間切れになることがある。断られたのではないので、少し待って取り直す。もう一度実行すれば、取れた画像はそのまま使う
        po.fetch = self.real
        waits, calls = [], []

        def slow_then_ok(cmd, capture_output=True):
            calls.append(cmd)
            class Done:
                returncode = 28 if len(calls) < 3 else 0
                stdout = b"" if len(calls) < 3 else b"body{}\n200 text/css"
            return Done()
        real_run, real_which, real_sleep = po.subprocess.run, po.shutil.which, po.time.sleep
        po.subprocess.run, po.shutil.which, po.time.sleep = slow_then_ok, (lambda name: "/usr/bin/curl"), waits.append
        self.addCleanup(lambda: (setattr(po.subprocess, "run", real_run), setattr(po.shutil, "which", real_which), setattr(po.time, "sleep", real_sleep)))
        self.assertEqual(po.fetch("https://shop.example.jp/a.css", 1000), (b"body{}", "text/css"))
        self.assertEqual((len(calls), waits), (3, [2, 6]))
        calls.clear(); waits.clear()

        def always_slow(cmd, capture_output=True):
            calls.append(cmd)
            class Done:
                returncode = 28
                stdout = b""
            return Done()
        po.subprocess.run = always_slow
        with self.assertRaises(po.Stop) as stop:
            po.fetch("https://shop.example.jp/a.css", 1000)
        self.assertEqual(str(stop.exception), "時間切れ・接続の失敗（3回試した）")
        self.assertEqual(len(calls), 3)
        # 2回目の実行：取れた画像は取り直さない。取れなかった画像だけ取りに行く。スタイルシートは毎回取る
        po.subprocess.run, po.shutil.which, po.time.sleep = real_run, real_which, real_sleep
        missing = dict(FILES)
        late = missing.pop("https://shop.example.jp/img/pic.png")

        def fake(url, limit):
            self.asked.append(url)
            if url not in missing:
                raise po.Stop("時間切れ・接続の失敗（3回試した）")
            return missing[url]
        po.fetch = fake
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("pic.png：時間切れ・接続の失敗（3回試した）", out)
        self.assertIn("時間切れの素材があります。少し待って、同じコマンドをもう一度実行してください", out)
        missing["https://shop.example.jp/img/pic.png"] = late
        self.asked.clear()
        code, out = self.run_main()
        self.assertEqual(code, 0)
        images = [u for u in self.asked if not u.endswith(".css") and "style.css" not in u and u != URL]
        self.assertEqual(sorted(images), ["https://shop.example.jp/img/missing.png", "https://shop.example.jp/img/pic.png"])
        self.assertIn("うち前の実行の画像", out)
        self.assertNotIn("pic.png：", out)
        page = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertRegex(page, r'<img src="assets/[0-9a-f]{16}\.png" alt="絵">')

    def test_saved_page_opens_offline_at_phone_and_pc_widths(self):
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except Exception:
            self.skipTest("Playwright が入っていない環境")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        if "スクリーンショットは撮れませんでした" in out:
            self.skipTest("ブラウザを起動できない環境")
        for w in (390, 1280):
            shot = self.out / f"shot-{w}.png"
            self.assertTrue(shot.is_file(), out)
            data = shot.read_bytes()
            self.assertEqual(int.from_bytes(data[16:20], "big"), w)      # PNGの横幅


if __name__ == "__main__":
    unittest.main()
