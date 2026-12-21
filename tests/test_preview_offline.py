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
        # サイトが混雑の応答（HTTP 503）を返したときも、断られたのではない。少し待って取り直す（403 は、これまでどおりそこで止まる）
        calls.clear(); waits.clear()

        def busy_then_ok(cmd, capture_output=True):
            calls.append(cmd)
            class Done:
                returncode = 0
                stdout = b"Service Unavailable\n503 text/html" if len(calls) < 2 else b"PNGDATA\n200 image/png"
            return Done()
        po.subprocess.run = busy_then_ok
        self.assertEqual(po.fetch("https://shop.example.jp/img/a.png", 1000), (b"PNGDATA", "image/png"))
        self.assertEqual((len(calls), waits), (2, [2]))
        calls.clear(); waits.clear()

        def always_busy(cmd, capture_output=True):
            calls.append(cmd)
            class Done:
                returncode = 0
                stdout = b"Service Unavailable\n503 text/html"
            return Done()
        po.subprocess.run = always_busy
        with self.assertRaises(po.Stop) as stop:
            po.fetch("https://shop.example.jp/img/a.png", 1000)
        self.assertEqual(str(stop.exception), "HTTP 503（サイトが混雑）（3回試した）")
        self.assertFalse(any("-A" in c for c in calls))                  # 名乗りは変えない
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


class StaticCheckTests(unittest.TestCase):
    """ブラウザのない実行環境では、保存したHTML・CSS・画像を機械で確かめる（静的確認）。"""
    HEAD = '<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="assets/aaaaaaaaaaaaaaaa.css"></head><body><header><a class="btn" href="">メニュー</a></header><div class="post_content">'
    TAIL = "</div><footer><table><tr><td>https://example.jp/a-very-long-address-in-the-footer-that-is-not-part-of-the-article</td><td>x</td></tr></table></footer></body></html>"
    GOOD = ('<h2>スシローの予約のやり方</h2><p>本文です。</p><figure><img src="assets/bbbbbbbbbbbbbbbb.png" alt="予約の画面"></figure>'
            '<figure class="wp-block-table" data-table-scrollable="sp"><table><tr><th>方法</th><th>URL</th><th>備考</th><th>締切</th><th>支払い</th></tr>'
            '<tr><td>アプリ</td><td>https://www.example.jp/reserve/very/long/path/index.html</td><td>会員登録</td><td>前日</td><td>店頭</td></tr></table></figure>'
            '<table><tr><th>受付</th><th>時間</th></tr><tr><td>アプリ</td><td>24時間</td></tr></table>'
            '<div class="swell-block-button"><a href="https://www.example.jp/">公式サイトで予約する</a></div>'
            '<div class="swell-block-balloon"><div class="c-balloon -bln-left"><div class="c-balloon__text">予約できる？</div></div></div>'
            '<div class="swell-block-balloon"><div class="c-balloon -bln-right"><div class="c-balloon__text">できますよ！</div></div></div>'
            '<h2>スシローの予約の変更</h2><p>変更の手順です。</p>')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.job = Path(self.tmp.name)
        self.out = self.job / "preview"
        (self.out / "assets").mkdir(parents=True)
        (self.out / "assets" / "aaaaaaaaaaaaaaaa.css").write_text("img{max-width:100%;height:auto}", encoding="utf-8")
        png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1200).to_bytes(4, "big") + (630).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00"
        (self.out / "assets" / "bbbbbbbbbbbbbbbb.png").write_bytes(png)

    def check(self, body, final=None):
        (self.out / "index.html").write_text(self.HEAD + body + self.TAIL, encoding="utf-8")
        if final is not None:
            (self.job / "article_final.html").write_text(final, encoding="utf-8")
        return po.static_check(self.out)

    def test_a_sound_page_passes_and_only_the_article_body_is_judged(self):
        final = "<h2>スシローの予約のやり方</h2><p>本文です。</p><img src='x'><h2>スシローの予約の変更</h2>"
        r = self.check(self.GOOD, final)
        self.assertEqual(r["errors"], [], r)
        self.assertEqual(r["warnings"], [], r)
        # 本文の外（ヘッダーのボタン・フッターの表）は数えない
        self.assertEqual(r["counts"], {"images": 1, "tables": 2, "buttons": 1, "balloons": 2, "h2": 2, "stylesheets": 1})
        self.assertEqual(r["method"], "static")
        import hashlib
        self.assertEqual(r["final_sha256"], hashlib.sha256(final.encode()).hexdigest())
        self.assertEqual(po.image_size(self.out / "assets" / "bbbbbbbbbbbbbbbb.png"), (1200, 630))

    def test_what_breaks_on_a_phone_is_reported_as_an_error(self):
        bad = ('<h2>スシローの予約のやり方</h2><p>仮のリンク AFF_LINK が残っています。</p><img src="" alt="保存できなかった画像">'
               '<table><tr><th>方法</th><th>URL</th><th>備考</th></tr><tr><td>アプリ</td><td>https://www.example.jp/reserve/very/long/path/index.html</td><td>会員登録が必要</td></tr></table>'
               '<div class="swell-block-button"><a href="#">予約する</a></div>'
               '<div class="c-balloon -bln-left"><div class="c-balloon__text">質問</div></div><div class="c-balloon -bln-left"><div class="c-balloon__text">答え</div></div>'
               '<table><tr><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td></tr></table>')
        r = self.check(bad, "<h2>スシローの予約のやり方</h2><h2>公開していない見出し</h2><img src='a'><img src='b'>")
        text = "\n".join(r["errors"])
        self.assertIn("本文の画像が1枚、表示されません", text)
        self.assertIn("表（3列）が、スマホの幅からはみ出す見込みです", text)
        self.assertIn("ボタン「予約する」に、リンク先が入っていません", text)
        self.assertIn("仮の広告リンク（AFF_LINK）が、本文に文字のまま出ています", text)
        self.assertIn("本文の見出し（H2）1本が、表示確認のページに出ていません（「公開していない見出し」など）", text)
        self.assertEqual(len(r["errors"]), 5, r["errors"])
        notes = "\n".join(r["warnings"])
        self.assertIn("会話の吹き出し2個が、全部同じ側に出ています", notes)
        self.assertIn("5列の表があります", notes)
        self.assertIn("本文の画像は2枚ですが、表示確認のページの本文には1枚しか出ていません", notes)

    def test_no_stylesheet_means_the_look_was_not_checked(self):
        (self.out / "assets" / "aaaaaaaaaaaaaaaa.css").unlink()
        r = self.check(self.GOOD)
        self.assertIn("テーマのスタイルシートが1つも保存できていません", r["errors"][0])
        self.assertEqual(r["final_sha256"], "")

    def test_main_writes_the_result_and_says_what_to_do_without_a_browser(self):
        real = po.fetch
        files = dict(FILES)
        page = (self.HEAD.replace('href="assets/aaaaaaaaaaaaaaaa.css"', 'href="https://shop.example.jp/wp-content/themes/swell/base.css"')
                + '<h2>見出し</h2><p>本文</p><img src="https://shop.example.jp/img/pic.png" alt="絵">' + "</div></body></html>")
        files[URL] = (page.encode(), "text/html")
        files["https://shop.example.jp/wp-content/themes/swell/base.css"] = (b"img{max-width:100%}", "text/css")

        def fake(url, limit):
            if url not in files:
                raise po.Stop("HTTP 404")
            return files[url]
        po.fetch = fake
        shots = po.shots
        po.shots = lambda index, widths: []          # ブラウザのない実行環境
        self.addCleanup(lambda: (setattr(po, "fetch", real), setattr(po, "shots", shots)))
        (self.job / "article_final.html").write_text("<h2>見出し</h2><p>本文</p><img src='x'>", encoding="utf-8")
        buf, argv = io.StringIO(), sys.argv
        sys.argv = ["preview_offline.py", "--url", URL, "--out", str(self.out)]
        try:
            with redirect_stdout(buf):
                code = po.main()
        finally:
            sys.argv = argv
        out = buf.getvalue()
        self.assertEqual(code, 0, out)
        self.assertIn("静的確認（保存したHTML・CSS・画像を機械で確かめた）：エラー0件・注意0件｜本文の画像1枚・表0つ・ボタン0個・吹き出し0個・H2 1本", out)
        self.assertIn("静的確認がエラー0件なので、検品の display を pass にできます", out)
        saved = json.loads((self.out / "display_static.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["errors"], saved["shots"]), ([], []))
        self.assertNotIn(TOKEN, out + (self.out / "display_static.json").read_text(encoding="utf-8"))

    def test_a_remade_article_is_shown_inside_the_live_page_before_it_overwrites_it(self):
        # 作り直し（公開済みの記事の更新）は、WordPressに下書きがなく、表示確認のURLもない。
        # 公開中の同じ記事のページ（読むだけ）に、上書きする前の本文を入れて保存し、テーマの見た目で確かめる
        import hashlib
        live_url = "https://shop.example.jp/keio-ekiben/"
        files = dict(FILES)
        # 記事の上に、同じ名前の枠を持つ小さな部品（お知らせ）がある。本文は、中身がいちばん長い枠
        head = self.HEAD.replace('<header>', '<header><div class="p-blogParts post_content"><p>お知らせ</p></div>')
        self.assertIn("p-blogParts", head)
        page = (head.replace('href="assets/aaaaaaaaaaaaaaaa.css"', 'href="https://shop.example.jp/wp-content/themes/swell/base.css"')
                + '<h2>前の見出し</h2><p>公開中の、前の本文です。</p><div class="box"><!-- </div> --><div>入れ子</div></div><img src="https://shop.example.jp/img/bg.png" alt="前の絵">'
                + '</div><aside class="related">関連記事</aside><script>track()</script></body></html>')
        files[live_url] = (page.encode(), "text/html")
        files["https://shop.example.jp/wp-content/themes/swell/base.css"] = (b"img{max-width:100%}", "text/css")
        asked = []

        def fake(url, limit):
            asked.append(url)
            if url not in files:
                raise po.Stop("HTTP 404")
            return files[url]
        real, shots = po.fetch, po.shots
        po.fetch, po.shots = fake, (lambda index, widths: [])
        self.addCleanup(lambda: (setattr(po, "fetch", real), setattr(po, "shots", shots)))
        final = ('<!-- wp:heading --><h2 class="wp-block-heading">京王の駅弁大会は1月7日から</h2><!-- /wp:heading -->'
                 '<!-- wp:paragraph --><p>' + "上書きする前の、新しい本文です。" * 6 + '</p><!-- /wp:paragraph -->'
                 '<!-- wp:image --><figure class="wp-block-image"><img src="https://shop.example.jp/img/pic.png" alt="新しい絵"></figure><!-- /wp:image -->'
                 '<!-- wp:loos/balloon {"balloonAlign":"right"} --><p>会場は7階ですよ！</p><!-- /wp:loos/balloon -->'
                 '<!-- wp:loos/post-link {"postId":34} /--><script>alert(1)</script>')
        (self.job / "article_final.html").write_text(final, encoding="utf-8")

        def main(*args):
            buf, argv = io.StringIO(), sys.argv
            sys.argv = ["preview_offline.py", "--out", str(self.out), *args]
            try:
                with redirect_stdout(buf):
                    code = po.main()
            finally:
                sys.argv = argv
            return code, buf.getvalue()
        code, out = main("--url", live_url, "--body", str(self.job / "article_final.html"))
        self.assertEqual(code, 0, out)
        self.assertIn("公開中のページの本文の枠に、上書きする前の本文（article_final.html）を入れました。公開中の記事は書き換えていません。", out)
        saved = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("京王の駅弁大会は1月7日から", saved)
        for gone in ("前の見出し", "公開中の、前の本文です", "前の絵", "入れ子", "<script", "alert(1)"):
            self.assertNotIn(gone, saved)
        self.assertIn('<aside class="related">関連記事</aside>', saved)            # 本文の枠の外（テーマの部分）は、そのまま
        self.assertIn('<div class="p-blogParts post_content"><p>お知らせ</p></div>', saved)
        self.assertIn("メニュー", saved)
        self.assertRegex(saved, r'<img src="assets/[0-9a-f]{16}\.png" alt="新しい絵">')   # 新しい本文の画像を取って保存する
        self.assertNotIn("https://shop.example.jp/img/bg.png", asked)                # 前の本文の画像は、取りに行かない
        report = json.loads((self.out / "display_static.json").read_text(encoding="utf-8"))
        self.assertEqual((report["source"], report["errors"]), ("body", []), report)
        self.assertEqual(report["final_sha256"], hashlib.sha256(final.encode()).hexdigest())
        self.assertEqual((report["counts"]["h2"], report["counts"]["images"]), (1, 1))
        self.assertTrue(any("WordPressが表示のときに組み立てるブロック（ふきだしなど）が2個あります" in w and "live_before.html" in w for w in report["warnings"]), report["warnings"])
        self.assertIn("静的確認がエラー0件なので、検品の display を pass にできます", out)
        # --body は、その作業票の article_final.html だけ（別の本文を入れて、合格を作れない）
        other = self.job / "other.html"
        other.write_text(final, encoding="utf-8")
        code, out = main("--url", live_url, "--body", str(other))
        self.assertEqual(code, 1)
        self.assertIn("--body には、作業票の article_final.html を指定してください", out)
        # 本文の枠がないページ（記事のページではない）には、入れない。合格の記録も作らない
        (self.out / "display_static.json").unlink()
        files[live_url] = (b"<html><body><main><p>top page</p></main></body></html>", "text/html")
        code, out = main("--url", live_url, "--body", str(self.job / "article_final.html"))
        self.assertEqual(code, 1)
        self.assertIn("公開中のページに、本文の枠（post_content・entry-content）が見つかりません", out)
        self.assertFalse((self.out / "display_static.json").exists())
        # --body を付けなければ、これまでどおり、ページをそのまま確かめる
        files[live_url] = (page.encode(), "text/html")
        code, out = main("--url", live_url)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads((self.out / "display_static.json").read_text(encoding="utf-8"))["source"], "page")

    def test_a_slow_run_stops_at_the_time_budget_and_the_next_run_continues(self):
        real, clock = po.fetch, po.time.monotonic
        files = dict(FILES)
        page = (self.HEAD.replace('href="assets/aaaaaaaaaaaaaaaa.css"', 'href="https://shop.example.jp/wp-content/themes/swell/base.css"')
                + '<h2>見出し</h2><img src="https://shop.example.jp/img/pic.png" alt="1枚目"><img src="https://shop.example.jp/img/bg.png" alt="2枚目">' + "</div></body></html>")
        files[URL] = (page.encode(), "text/html")
        files["https://shop.example.jp/wp-content/themes/swell/base.css"] = (b"img{max-width:100%}", "text/css")
        now, asked = [1000.0], []

        def fake(url, limit):
            asked.append(url)
            now[0] += 30                              # 1つ取るのに30秒かかる実行環境
            return files[url]
        po.fetch, po.time.monotonic = fake, lambda: now[0]
        self.addCleanup(lambda: (setattr(po, "fetch", real), setattr(po.time, "monotonic", clock), po.DEADLINE.__setitem__(0, None)))
        parallel = po.PARALLEL
        po.PARALLEL = 1                               # 1つずつしか取れない実行環境として確かめる（時計を手で進めるので、同時には取らせない）
        self.addCleanup(lambda: setattr(po, "PARALLEL", parallel))
        shots = po.shots
        po.shots = lambda index, widths: []
        self.addCleanup(lambda: setattr(po, "shots", shots))

        def go():
            buf, argv = io.StringIO(), sys.argv
            sys.argv = ["preview_offline.py", "--url", URL, "--out", str(self.out)]
            try:
                with redirect_stdout(buf):
                    code = po.main()
            finally:
                sys.argv = argv
            return code, buf.getvalue()
        code, out = go()                              # ページ・スタイルシートで60秒。画像は取りに行かない
        self.assertEqual(code, 0, out)
        self.assertIn("時間の上限（50秒）に達したので、2個は取りに行っていません。同じコマンドをもう一度実行してください", out)
        self.assertTrue((self.out / "index.html").is_file(), "途中でも index.html を残す")
        self.assertIn("本文の画像が2枚、表示されません", out)
        self.assertNotIn("display を pass にできます", out)
        self.assertEqual(len(asked), 2)
        del asked[:]
        po.fetch = lambda url, limit: (asked.append(url), files[url])[1]          # 次の実行は速い
        code, out = go()
        self.assertEqual(code, 0, out)
        self.assertIn("エラー0件", out)
        self.assertIn("display を pass にできます", out)

    def test_every_run_being_slow_still_reaches_the_pictures_because_the_stylesheet_is_not_fetched_again(self):
        """遅い回線で、毎回スタイルシートを取り直すだけで時間の上限に達し、何回実行しても本文の画像まで進まなかった（下書きが検品で止まり続けた）。"""
        real, clock = po.fetch, po.time.monotonic
        files = dict(FILES)
        sheet = "https://shop.example.jp/wp-content/themes/swell/base.css"
        page = (self.HEAD.replace('href="assets/aaaaaaaaaaaaaaaa.css"', f'href="{sheet}"')
                + '<h2>見出し</h2><img src="https://shop.example.jp/img/pic.png" alt="1枚目"><img src="https://shop.example.jp/img/bg.png" alt="2枚目">' + "</div></body></html>")
        files[URL] = (page.encode(), "text/html")
        files[sheet] = (b"img{max-width:100%}", "text/css")
        now, asked = [1000.0], []

        def fake(url, limit):
            asked.append(url)
            now[0] += 30                              # どの実行でも、1つ取るのに30秒かかる
            return files[url]
        po.fetch, po.time.monotonic = fake, lambda: now[0]
        parallel, shots = po.PARALLEL, po.shots
        po.PARALLEL, po.shots = 1, lambda index, widths: []
        self.addCleanup(lambda: (setattr(po, "fetch", real), setattr(po.time, "monotonic", clock), po.DEADLINE.__setitem__(0, None),
                                 setattr(po, "PARALLEL", parallel), setattr(po, "shots", shots)))

        def go():
            del asked[:]
            buf, argv = io.StringIO(), sys.argv
            sys.argv = ["preview_offline.py", "--url", URL, "--out", str(self.out)]
            try:
                with redirect_stdout(buf):
                    code = po.main()
            finally:
                sys.argv = argv
            return code, buf.getvalue()
        code, out = go()                              # 1回目：ページとスタイルシートで時間の上限
        self.assertEqual(asked, [URL, sheet])
        self.assertIn("2個は取りに行っていません", out)
        code, out = go()                              # 2回目：スタイルシートは取り直さず、画像を1枚取る
        self.assertEqual(asked, [URL, "https://shop.example.jp/img/pic.png"])
        self.assertIn("1個は取りに行っていません", out)
        self.assertIn("本文の画像が1枚、表示されません", out)
        code, out = go()                              # 3回目：残りの1枚。全部そろう
        self.assertEqual(asked, [URL, "https://shop.example.jp/img/bg.png"])
        self.assertIn("エラー0件", out)
        self.assertIn("display を pass にできます", out)
        self.assertIn("max-width:100%", "".join(f.read_text(encoding="utf-8") for f in (self.out / "assets").glob("*.css")))
        asked_fresh = []
        po.fetch = lambda url, limit: (asked_fresh.append(url), files[url])[1]
        sys_argv = sys.argv
        sys.argv = ["preview_offline.py", "--url", URL, "--out", str(self.out), "--fresh"]
        try:
            with redirect_stdout(io.StringIO()):
                po.main()
        finally:
            sys.argv = sys_argv
        self.assertIn(sheet, asked_fresh)             # --fresh のときは、スタイルシートも取り直す

    def test_pictures_and_stylesheets_are_fetched_several_at_a_time(self):
        """1枚に3秒かかる回線では、1つずつ取ると16個で約50秒。数本ずつ同時に取って、1回の実行で取りきる。"""
        import threading
        import time as real_time
        files = dict(FILES)
        pics = [f"https://shop.example.jp/img/p{i}.png" for i in range(8)]
        sheet = "https://shop.example.jp/wp-content/themes/swell/base.css"
        page = (self.HEAD.replace('href="assets/aaaaaaaaaaaaaaaa.css"', f'href="{sheet}"')
                + "<h2>見出し</h2>" + "".join(f'<img src="{u}" alt="{i}枚目">' for i, u in enumerate(pics)) + "</div></body></html>")
        files[URL] = (page.encode(), "text/html")
        files[sheet] = (b"img{max-width:100%}", "text/css")
        for u in pics:
            files[u] = (PNG, "image/png")
        lock, state = threading.Lock(), {"now": 0, "peak": 0}

        def fake(url, limit):
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            real_time.sleep(0.05)
            with lock:
                state["now"] -= 1
            if url not in files:
                raise po.Stop("HTTP 404")
            return files[url]
        real, shots = po.fetch, po.shots
        po.fetch, po.shots = fake, lambda index, widths: []
        self.addCleanup(lambda: (setattr(po, "fetch", real), setattr(po, "shots", shots), po.DEADLINE.__setitem__(0, None)))
        buf, argv = io.StringIO(), sys.argv
        sys.argv = ["preview_offline.py", "--url", URL, "--out", str(self.out)]
        try:
            with redirect_stdout(buf):
                code = po.main()
        finally:
            sys.argv = argv
        out = buf.getvalue()
        self.assertEqual(code, 0, out)
        self.assertGreaterEqual(state["peak"], 2, "画像を同時に取っていません")
        self.assertLessEqual(state["peak"], po.PARALLEL)
        self.assertNotIn("取れなかった素材", out)
        self.assertGreaterEqual(len([f for f in (self.out / "assets").glob("*.png")]), 8)      # 本文の8枚は、1回の実行で全部そろう
        self.assertNotIn("表示されません", out)


if __name__ == "__main__":
    unittest.main()
