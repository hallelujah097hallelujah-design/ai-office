#!/usr/bin/env python3
"""表示確認のページを、HTML・CSS・画像ごと手元に保存する。保存した index.html は、通信なしでブラウザで開ける。

作業環境のブラウザ（ヘッドレスのChromiumなど）が外へつながらず、表示確認のURLを開けないときに使う。
取得は curl（なければ Python）で行うので、ブラウザは保存したファイルを開くだけでよい。取得するときは道具の名前をそのまま名乗り、
ブラウザに見せかけない。取得を断られたら（HTTP 403 など）、名乗りを変えて取り直さずに、そこで止まる。

  python3 scripts/preview_offline.py --url '<表示確認のURL>' --out <作業票>/preview

  ・表示確認のURL（自前の中継の preview_post が返すURLなど）は、期限つきの合言葉を含む。このスクリプトは、URLを画面にもファイルにも残さない。
  ・保存するのは、ページのHTML、スタイルシート（link の stylesheet と、その中の @import）、画像（img・picture・背景画像）。スクリプトは保存しない（動かさない）。
  ・Playwright が入っていれば、幅390と幅1280のスクリーンショット（shot-390.png・shot-1280.png）も撮る。入っていなければ、index.html を自分のブラウザで開く。

Python 3.9+。標準ライブラリだけで動く。
"""
import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_HTML, MAX_ASSET, MAX_TOTAL, MAX_ASSETS = 3 * 1024 * 1024, 8 * 1024 * 1024, 60 * 1024 * 1024, 120
CURL_LATER = {5, 6, 7, 18, 28, 35, 52, 55, 56}   # curl の終了コードのうち、つながらない・時間切れ・途中で切れた
WAITS = (2, 6)                                   # 取り直す前に待つ秒数（2回まで）
UA = "ai-office-preview-offline/1.0"   # 道具の名前を名乗る。ブラウザに見せかけない
IMAGE_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif", "image/svg+xml": ".svg", "image/avif": ".avif", "image/x-icon": ".ico"}


class Stop(Exception):
    pass


class Later(Stop):
    """時間切れ・接続の失敗。相手に断られたのではないので、少し待って取り直してよい。"""


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """転送先も https だけにする。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.HTTPError(newurl, code, "https 以外への転送", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(HttpsOnly)
CSS_REF = re.compile(r"@import\s+(['\"])(?P<imp>.*?)\1|url\(\s*(['\"]?)(?P<url>.*?)\3\s*\)", re.I | re.S)
ATTR = re.compile(r"\s([a-zA-Z_:][-\w:.]*)\s*=\s*(\"[^\"]*\"|'[^']*')")


def host_of(url):
    return urllib.parse.urlsplit(url).hostname or "（不明）"


def fetch(url, limit):
    """https のURLを取得する。(中身, Content-Type)。URLは表示しない。

    取得は curl（なければ Python）で行い、道具の名前をそのまま名乗る。ブラウザに見せかけない。断られたとき（HTTP 403 など）は、
    名乗りを変えて取り直さず、そこで止める。時間切れ・接続の失敗だけ、少し待って2回まで取り直す。
    """
    if urllib.parse.urlsplit(url).scheme != "https":
        raise Stop("https 以外のURLは取得しません")
    for n in range(len(WAITS) + 1):
        try:
            return fetch_once(url, limit)
        except Later as e:
            if n == len(WAITS):
                raise Stop(f"{e}（{n + 1}回試した）")
            time.sleep(WAITS[n])


def fetch_once(url, limit):
    curl = shutil.which("curl")
    if curl:
        done = subprocess.run([curl, "-sS", "-L", "--proto", "=https", "--proto-redir", "=https", "--max-time", "40", "--max-filesize", str(limit),
                               "-o", "-", "-w", "\n%{http_code} %{content_type}", "--", url], capture_output=True)
        body, _, tail = done.stdout.rpartition(b"\n")
        code, _, kind = tail.decode("utf-8", "replace").partition(" ")
        if done.returncode == 63:
            raise Stop("大きすぎます")
        if done.returncode in CURL_LATER:
            raise Later("時間切れ・接続の失敗")
        if done.returncode == 0 and code.isdigit():
            if code != "200":
                raise Stop(f"HTTP {code}")
            if len(body) > limit:
                raise Stop("大きすぎます")
            return body, kind
        # curl 自体が動かなかったとき（つながらない・証明書の設定がない）だけ、Python で試す
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
        with OPENER.open(req, timeout=30) as res:
            data = res.read(limit + 1)
            kind = res.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raise Stop(f"HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        raise Later("時間切れ・接続の失敗")
    except Exception as e:
        raise Stop(f"取得できません（{type(e).__name__}）")
    if len(data) > limit:
        raise Stop("大きすぎます")
    return data, kind


class Saver:
    def __init__(self, out, fresh=False):
        self.out, self.assets, self.total, self.failed, self.fresh, self.reused = out, {}, 0, [], fresh, 0

    def keep(self, url, kind_hint):
        """素材を保存して、index.html からの相対パスを返す。取れないものは元のURLのまま残さず、空にする（通信させない）。"""
        if url in self.assets:
            return self.assets[url]
        if len(self.assets) >= MAX_ASSETS or self.total >= MAX_TOTAL:
            self.failed.append((host_of(url), "上限に達したため保存しない"))
            self.assets[url] = ""
            return ""
        key = hashlib.sha256(url.encode()).hexdigest()[:16]
        if kind_hint != "css" and not self.fresh:
            # 前の実行で取れた画像は、そのまま使う（スタイルシートは、中の参照をたどり直すので毎回取る）
            had = next((f for f in sorted((self.out / "assets").glob(key + ".*")) if f.suffix != ".css" and f.stat().st_size > 0), None)
            if had:
                self.assets[url] = f"assets/{had.name}"
                self.total += had.stat().st_size
                self.reused += 1
                return self.assets[url]
        try:
            data, ctype = fetch(url, MAX_ASSET)
        except Stop as e:
            self.failed.append((host_of(url) + "/…" + urllib.parse.urlsplit(url).path[-30:].lstrip("/"), str(e)))
            self.assets[url] = ""
            return ""
        ctype = ctype.split(";")[0].strip().lower()
        ext = ".css" if kind_hint == "css" else IMAGE_EXT.get(ctype) or (os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()[:6] or ".bin")
        if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext) or ext in (".js", ".mjs", ".html", ".htm", ".php"):
            ext = ".bin"
        name = f"assets/{key}{ext}"
        self.assets[url] = name                      # CSSの中の参照が自分を指していても、止まらないよう先に登録する
        if kind_hint == "css":
            data = self.css(data.decode("utf-8", "replace"), url, inside=True).encode("utf-8")
        (self.out / name).write_bytes(data)
        self.total += len(data)
        return name

    def css(self, text, base, inside=False):
        """スタイルシートの中の url(…) と @import を、保存したファイルへ書き換える。フォントは保存しない。"""
        def one(m):
            imported = m.group("imp") is not None
            raw, lead = (m.group("imp") if imported else m.group("url")).strip(), "@import " if imported else ""
            if not raw or raw.startswith(("data:", "#")):
                return m.group(0)
            target = urllib.parse.urljoin(base, html.unescape(raw))
            if urllib.parse.urlsplit(target).scheme != "https":
                return lead + 'url("")'
            if re.search(r"\.(woff2?|ttf|otf|eot)(\?|#|$)", target, flags=re.I):
                return lead + 'url("")'              # フォントは既定の書体で代用する。見た目の確認には足りる
            local = self.keep(target, "css" if imported or re.search(r"\.css(\?|#|$)", target, flags=re.I) else "image")
            return lead + 'url("' + (("../" if inside else "") + local if local else "") + '")'
        return CSS_REF.sub(one, text)                # 1回で書き換える（書き換えた参照を、もう一度たどらない）


def save_page(url, out, fresh=False):
    out = Path(out).expanduser().resolve()
    (out / "assets").mkdir(parents=True, exist_ok=True)
    try:
        raw, _ = fetch(url, MAX_HTML)
    except Stop as e:
        raise Stop(f"表示確認のページを取得できません：{e}（URLの期限切れなら、新しいURLをもらってください）")
    page = raw.decode("utf-8", "replace")
    base = url
    m = re.search(r"<base\b[^>]*\bhref\s*=\s*(['\"])(.*?)\1", page, flags=re.I | re.S)
    if m:
        base = urllib.parse.urljoin(url, html.unescape(m.group(2)))
    page = re.sub(r"<base\b[^>]*>", "", page, flags=re.I)
    page = re.sub(r"<script\b.*?</script\s*>", "", page, flags=re.I | re.S)          # スクリプトは保存しない・動かさない
    page = re.sub(r"<(?:iframe|object|embed)\b.*?(?:</(?:iframe|object)\s*>|/?>)", "", page, flags=re.I | re.S)
    page = re.sub(r"<link\b(?=[^>]*\brel\s*=\s*['\"]?(?:preload|prefetch|preconnect|dns-prefetch|modulepreload|manifest)\b)[^>]*>", "", page, flags=re.I)
    saver = Saver(out, fresh)

    def absolute(value):
        target = urllib.parse.urljoin(base, html.unescape(value.strip()))
        return target if urllib.parse.urlsplit(target).scheme == "https" else ""

    def link(m):
        tag = m.group(0)
        if not re.search(r"\brel\s*=\s*['\"]?[^'\">]*stylesheet", tag, flags=re.I) or re.search(r"\bmedia\s*=\s*(['\"])\s*print\s*\1", tag, flags=re.I):
            return ""                                 # アイコン・別形式の案内・印刷用のスタイルシートは、表示の確認に要らない
        href = re.search(r"\bhref\s*=\s*(['\"])(.*?)\1", tag, flags=re.I | re.S)
        target = absolute(href.group(2)) if href else ""
        local = saver.keep(target, "css") if target else ""
        return f'<link rel="stylesheet" href="{local}">' if local else ""

    def picture(m):
        tag = m.group(0)
        if tag[:7].lower() == "<source":
            return ""                                 # picture・video の候補は外し、img の src だけで表示する
        attrs = {a.group(1).lower(): a.group(2)[1:-1] for a in ATTR.finditer(tag)}
        src = attrs.get("data-src") or attrs.get("data-lazy-src") or attrs.get("src") or ""       # 遅延読み込みの画像は、本当の画像のほうを使う
        if not src or (src.startswith("data:") and (attrs.get("data-srcset") or attrs.get("srcset"))):
            src = (attrs.get("data-srcset") or attrs.get("srcset") or "").split(",")[0].strip().split(" ")[0]
        tag = re.sub(r"\s(?:src|data-src|data-lazy-src|srcset|data-srcset|sizes|loading)\s*=\s*(\"[^\"]*\"|'[^']*')", "", tag, flags=re.I)
        local = src if src.startswith("data:") else saver.keep(absolute(src), "image") if src and absolute(src) else ""
        return tag[:4] + f' src="{html.escape(local, quote=True)}"' + tag[4:]

    page = re.sub(r"<link\b[^>]*>", link, page, flags=re.I)
    page = re.sub(r"<(?:img|source)\b[^>]*>", picture, page, flags=re.I | re.S)
    page = re.sub(r"(<style\b[^>]*>)(.*?)(</style\s*>)", lambda m: m.group(1) + saver.css(m.group(2), base) + m.group(3), page, flags=re.I | re.S)
    # style 属性の中身は、HTMLの書き方（&quot; など）を元に戻してから書き換え、戻すときに書き直す
    page = re.sub(r"(\sstyle\s*=\s*)(['\"])(.*?)\2", lambda m: m.group(1) + '"' + html.escape(saver.css(html.unescape(m.group(3)), base), quote=True) + '"', page, flags=re.I | re.S)
    (out / "index.html").write_text(page, encoding="utf-8")
    return out, saver


def shots(index, widths):
    """Playwright が入っていれば、通信を止めた状態でスクリーンショットを撮る。入っていなければ何もしない。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return []
    made = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            for w in widths:
                ctx = browser.new_context(viewport={"width": w, "height": 844 if w < 600 else 900}, offline=True, java_script_enabled=False)
                page = ctx.new_page()
                page.goto(index.as_uri(), wait_until="load", timeout=30000)
                target = index.parent / f"shot-{w}.png"
                page.screenshot(path=str(target), full_page=True)
                made.append(target)
                ctx.close()
            browser.close()
    except Exception as e:
        print(f"スクリーンショットは撮れませんでした（{type(e).__name__}）。保存した index.html を、ブラウザで幅ごとに開いて確かめてください。")
    return made


def main():
    ap = argparse.ArgumentParser(description="表示確認のページを、HTML・CSS・画像ごと手元に保存する（通信なしで開ける）")
    ap.add_argument("--url", required=True, help="表示確認のURL（https）。画面にもファイルにも残さない")
    ap.add_argument("--out", required=True, help="保存先のフォルダー（例：<作業票>/preview）")
    ap.add_argument("--widths", default="390,1280", help="スクリーンショットを撮る幅（Playwright があるときだけ）。既定は 390,1280")
    ap.add_argument("--fresh", action="store_true", help="前の実行で保存した画像を使わず、すべて取り直す")
    a = ap.parse_args()
    try:
        widths = [int(x) for x in a.widths.split(",") if x.strip()]
        out, saver = save_page(a.url.strip(), a.out, a.fresh)
    except Stop as e:
        print(f"保存できませんでした：{e}")
        return 1
    except ValueError:
        print("--widths は、390,1280 のように数字で指定してください")
        return 1
    index = out / "index.html"
    saved = sum(1 for v in saver.assets.values() if v)
    print(f"保存しました：{index}（取得元 {host_of(a.url)}｜スタイルシートと画像 {saved}個・{saver.total // 1024}KB" + (f"｜うち前の実行の画像 {saver.reused}個" if saver.reused else "") + "）")
    if saver.failed:
        print(f"取れなかった素材：{len(saver.failed)}個（表示の確認では、その部分が出ません）")
        for where, why in saver.failed[:20]:
            print(f"  ・{where}：{why}")
        if any("時間切れ" in why for _, why in saver.failed):
            print("時間切れの素材があります。少し待って、同じコマンドをもう一度実行してください（表示確認のURLが期限内なら同じURLで）。取れた画像はそのまま使い、取れなかったものだけ取り直します。")
    made = shots(index, widths)
    for target in made:
        print(f"スクリーンショット：{target}")
    if not made:
        print("このファイルを、通信なしでブラウザで開けます。幅" + "と幅".join(str(w) for w in widths) + "で開いて、表示を確かめてください。")
    (out / "saved.json").write_text(json.dumps({"host": host_of(a.url), "assets": saved, "failed": len(saver.failed), "bytes": saver.total,
                                                "shots": [t.name for t in made]}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
