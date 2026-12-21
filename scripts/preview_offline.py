#!/usr/bin/env python3
"""表示確認のページを、HTML・CSS・画像ごと手元に保存する。保存した index.html は、通信なしでブラウザで開ける。

作業環境のブラウザ（ヘッドレスのChromiumなど）が外へつながらず、表示確認のURLを開けないときに使う。
取得は curl（なければ Python）で行うので、ブラウザは保存したファイルを開くだけでよい。取得するときは道具の名前をそのまま名乗り、
ブラウザに見せかけない。取得を断られたら（HTTP 403 など）、名乗りを変えて取り直さずに、そこで止まる。

  python3 scripts/preview_offline.py --url '<表示確認のURL>' --out <作業票>/preview

  ・表示確認のURL（自前の中継の preview_post が返すURLなど）は、期限つきの合言葉を含む。このスクリプトは、URLを画面にもファイルにも残さない。
  ・保存するのは、ページのHTML、スタイルシート（link の stylesheet と、その中の @import）、画像（img・picture・背景画像）。スクリプトは保存しない（動かさない）。
  ・Playwright が入っていれば、幅390と幅1280のスクリーンショット（shot-390.png・shot-1280.png）も撮る。入っていなければ、index.html を自分のブラウザで開く。
  ・取得に時間がかかるときは、約50秒で区切って保存する（--budget）。同じコマンドをもう一度実行すると、取れた画像はそのまま使い、続きから取る。
  ・保存したHTML・CSS・画像を、機械でも確かめる（静的確認。結果は display_static.json）。ブラウザのない実行環境では、これが表示の確認の代わりになる。

作り直し（公開済みの記事の更新）は、WordPressに下書きがなく、表示確認のURLもない。公開中の同じ記事のページに、上書きする前の本文を入れて保存する：

  python3 scripts/preview_offline.py --url '<公開中の記事のURL>' --body <作業票>/article_final.html --out <作業票>/preview

  ・公開中の記事は書き換えない（読むだけ）。テーマの見た目（CSS）のまま、本文の枠（post_content・entry-content）の中身だけを入れ替えて保存する。
  ・ふきだしなど、WordPressが表示のときに組み立てるブロックは、組み立て前の形で入る。公開の工程で上書きした直後に、公開URLで確かめる。

Python 3.9+。標準ライブラリだけで動く。
"""
import argparse
import hashlib
import html
from html.parser import HTMLParser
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
from concurrent.futures import ThreadPoolExecutor

MAX_HTML, MAX_ASSET, MAX_TOTAL, MAX_ASSETS = 3 * 1024 * 1024, 8 * 1024 * 1024, 60 * 1024 * 1024, 120
CURL_LATER = {5, 6, 7, 18, 28, 35, 52, 55, 56}   # curl の終了コードのうち、つながらない・時間切れ・途中で切れた
WAITS = (2, 6)                                   # 取り直す前に待つ秒数（2回まで）
PARALLEL = 3                                     # ページの画像とスタイルシートを、同時に取る本数。1つずつ取ると、遅い回線（1枚3秒など）では時間の上限までに終わらない。
                                                 # 増やしすぎると、同時に確かめている記事と合わせて、サイトが混雑の応答（HTTP 503）を返す
BUSY = {"429", "502", "503", "504"}              # 混雑・一時的に応じられないという応答。断られたのではないので、少し待って取り直してよい（名乗りは変えない）
BUDGET = 50                                      # 1回の実行で取得に使う秒数の目安。超えたら残りは次の実行に回す（実行環境の時間切れで、何も残らないのを防ぐ）
DEADLINE = [None]                                # この実行の締切（time.monotonic の値）。None は締切なし
UA = "ai-office-preview-offline/1.0"   # 道具の名前を名乗る。ブラウザに見せかけない
IMAGE_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif", "image/svg+xml": ".svg", "image/avif": ".avif", "image/x-icon": ".ico"}


class Stop(Exception):
    pass


class Later(Stop):
    """時間切れ・接続の失敗。相手に断られたのではないので、少し待って取り直してよい。"""


def time_left():
    """この実行で、あと何秒取得に使えるか。締切がなければ None。"""
    return None if DEADLINE[0] is None else DEADLINE[0] - time.monotonic()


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
            left = time_left()
            if left is not None and left < WAITS[n] + 5:
                raise Stop(f"{e}（この実行の時間の上限。もう一度実行すると取り直す）")
            time.sleep(WAITS[n])


def fetch_once(url, limit):
    curl = shutil.which("curl")
    if curl:
        left = time_left()
        wait = 40 if left is None else max(8, min(40, int(left) + 8))
        done = subprocess.run([curl, "-sS", "-L", "--proto", "=https", "--proto-redir", "=https", "--max-time", str(wait), "--max-filesize", str(limit),
                               "-o", "-", "-w", "\n%{http_code} %{content_type}", "--", url], capture_output=True)
        body, _, tail = done.stdout.rpartition(b"\n")
        code, _, kind = tail.decode("utf-8", "replace").partition(" ")
        if done.returncode == 63:
            raise Stop("大きすぎます")
        if done.returncode in CURL_LATER:
            raise Later("時間切れ・接続の失敗")
        if done.returncode == 0 and code.isdigit():
            if code in BUSY:
                raise Later(f"HTTP {code}（サイトが混雑）")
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
        if str(e.code) in BUSY:
            raise Later(f"HTTP {e.code}（サイトが混雑）")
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
        self.out, self.assets, self.total, self.failed, self.fresh, self.reused, self.late = out, {}, 0, [], fresh, 0, 0
        self.ready = {}                              # 先に同時に取っておいた素材。URL → (中身, Content-Type) か、取れなかった理由（Stop）

    def kept(self, url, kind_hint):
        """前の実行で保存できた素材。画像はそのファイル、スタイルシートは取得したままの中身（中の参照は、毎回たどり直す）。"""
        if self.fresh:
            return None
        key = hashlib.sha256(url.encode()).hexdigest()[:16]
        if kind_hint == "css":
            raw = self.out / "assets" / f"{key}.rawcss"
            return raw if raw.is_file() and raw.stat().st_size > 0 else None
        return next((f for f in sorted((self.out / "assets").glob(key + ".*")) if f.suffix not in (".css", ".rawcss") and f.stat().st_size > 0), None)

    def prefetch(self, wanted):
        """ページの画像とスタイルシートを、数本ずつ同時に取っておく。前の実行で取れたものは取らない。時間の上限を過ぎたら、残りは取りに行かない。"""
        todo = []
        for url, kind_hint in wanted:
            if url and url not in todo and url not in self.ready and not self.kept(url, kind_hint):
                todo.append(url)
        todo = todo[:MAX_ASSETS]
        if PARALLEL < 2 or len(todo) < 2:
            return

        def one(url):
            left = time_left()
            if left is not None and left <= 0:
                return url, None                     # 時間の上限。keep が「取りに行っていない」と数える
            try:
                return url, fetch(url, MAX_ASSET)
            except Stop as e:
                return url, e
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            for url, got in pool.map(one, todo):
                if got is not None:
                    self.ready[url] = got

    def keep(self, url, kind_hint):
        """素材を保存して、index.html からの相対パスを返す。取れないものは元のURLのまま残さず、空にする（通信させない）。"""
        if url in self.assets:
            return self.assets[url]
        if len(self.assets) >= MAX_ASSETS or self.total >= MAX_TOTAL:
            self.failed.append((host_of(url), "上限に達したため保存しない"))
            self.assets[url] = ""
            return ""
        key = hashlib.sha256(url.encode()).hexdigest()[:16]
        had, got = self.kept(url, kind_hint), self.ready.pop(url, None)
        if had and kind_hint != "css":
            # 前の実行で取れた画像は、そのまま使う
            self.assets[url] = f"assets/{had.name}"
            self.total += had.stat().st_size
            self.reused += 1
            return self.assets[url]
        if had:
            # 前の実行で取れたスタイルシートは、取り直さない（毎回取り直すと、遅い回線では、それだけで時間の上限に達し、画像まで進まない）。中の参照は、下でたどり直す
            data, ctype = had.read_bytes(), "text/css"
        elif isinstance(got, Stop):
            self.failed.append((host_of(url) + "/…" + urllib.parse.urlsplit(url).path[-30:].lstrip("/"), str(got)))
            self.assets[url] = ""
            return ""
        elif got is not None:
            data, ctype = got
        else:
            left = time_left()
            if left is not None and left <= 0:
                self.late += 1                       # 時間の上限。取りに行かない（次の実行で続きから取る）
                self.failed.append((host_of(url) + "/…" + urllib.parse.urlsplit(url).path[-30:].lstrip("/"), "この実行の時間の上限"))
                self.assets[url] = ""
                return ""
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
            if not had:
                (self.out / "assets" / f"{key}.rawcss").write_bytes(data)       # 取得したままの中身。次の実行で取り直さないため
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


BODY_BOX = re.compile(r"<(div|article|section|main)\b[^>]*\bclass\s*=\s*(['\"])(?:(?!\2).)*?(?<![\w-])(?:post_content|entry-content|entry_content)(?![\w-])(?:(?!\2).)*\2[^>]*>", re.I | re.S)
BUILT_LATER = re.compile(r"<!--\s*wp:loos/balloon\b|<!--\s*wp:[a-z0-9/-]+(?:\s+\{.*?\})?\s*/-->", re.I | re.S)   # WordPressが表示のときに組み立てるブロック（ふきだし・自己完結のブロック）


def swap_body(page, new):
    """ページの本文の枠（post_content・entry-content）の中身を、new に入れ替える。枠が見つからなければ None。

    同じ名前の枠が複数あるとき（記事の上に置いた部品など）は、中身がいちばん長い枠を本文とする。
    """
    best = None
    for m in BODY_BOX.finditer(page):
        tag, depth = m.group(1).lower(), 1
        for t in re.finditer(rf"<!--.*?-->|<(/?){tag}\b[^>]*>", page[m.end():], flags=re.I | re.S):
            if t.group(0).startswith("<!--"):
                continue                              # コメントの中のタグは数えない
            depth += -1 if t.group(1) else 1
            if depth == 0:
                if best is None or t.start() > best[1] - best[0]:
                    best = (m.end(), m.end() + t.start())
                break
    return None if best is None else page[:best[0]] + "\n" + new + "\n" + page[best[1]:]


def save_page(url, out, fresh=False, body=None):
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
    if body is not None:
        body = re.sub(r"<script\b.*?</script\s*>", "", body, flags=re.I | re.S)
        body = re.sub(r"<(?:iframe|object|embed)\b.*?(?:</(?:iframe|object)\s*>|/?>)", "", body, flags=re.I | re.S)
        page = swap_body(page, body)
        if page is None:
            raise Stop("公開中のページに、本文の枠（post_content・entry-content）が見つかりません。--url に、同じ記事の公開ページのURLを渡しているか確かめてください")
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

    wanted = []
    for tag in re.findall(r"<link\b[^>]*>", page, flags=re.I):
        href = re.search(r"\bhref\s*=\s*(['\"])(.*?)\1", tag, flags=re.I | re.S)
        if href and re.search(r"\brel\s*=\s*['\"]?[^'\">]*stylesheet", tag, flags=re.I) and not re.search(r"\bmedia\s*=\s*(['\"])\s*print\s*\1", tag, flags=re.I):
            wanted.append((absolute(href.group(2)), "css"))
    for tag in re.findall(r"<img\b[^>]*>", page, flags=re.I | re.S):
        attrs = {a.group(1).lower(): a.group(2)[1:-1] for a in ATTR.finditer(tag)}
        src = attrs.get("data-src") or attrs.get("data-lazy-src") or attrs.get("src") or ""
        if not src or (src.startswith("data:") and (attrs.get("data-srcset") or attrs.get("srcset"))):
            src = (attrs.get("data-srcset") or attrs.get("srcset") or "").split(",")[0].strip().split(" ")[0]
        if src and not src.startswith("data:"):
            wanted.append((absolute(src), "image"))
    saver.prefetch(wanted)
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


VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
PHONE = 360            # スマホ（幅390）で本文に使える横幅の目安（px）


class Node:
    __slots__ = ("tag", "attrs", "kids", "parent")

    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.kids, self.parent = tag, attrs, [], parent

    def walk(self):
        for k in self.kids:
            if isinstance(k, Node):
                yield k
                yield from k.walk()

    def text(self):
        if self.tag in ("style", "script", "noscript"):
            return ""
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids)

    def classes(self):
        return self.attrs.get("class", "").split()


class Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.at = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: (v or "") for k, v in attrs}, self.at)
        self.at.kids.append(node)
        if tag not in VOID:
            self.at = node

    def handle_startendtag(self, tag, attrs):
        self.at.kids.append(Node(tag, {k: (v or "") for k, v in attrs}, self.at))

    def handle_endtag(self, tag):
        node = self.at
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:
            self.at = node.parent

    def handle_data(self, data):
        self.at.kids.append(data)


def body_of(root):
    """記事の本文が入っている要素。テーマの本文の枠（post_content・entry-content）、なければ article・main・body。

    同じ名前の枠が複数あるとき（記事の上に置いた部品など）は、文章がいちばん長い枠を本文とする。
    """
    for want in ("post_content", "entry-content", "entry_content"):
        found = [node for node in root.walk() if want in node.classes()]
        if found:
            return max(found, key=lambda node: len(node.text()))
    for tag in ("article", "main", "body"):
        for node in root.walk():
            if node.tag == tag:
                return node
    return root


def image_size(path):
    """画像の横・縦（px）。読めなければ None。SVG は (0, 0)。"""
    try:
        b = Path(path).read_bytes()
    except OSError:
        return None
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
    if b[:6] in (b"GIF87a", b"GIF89a") and len(b) >= 10:
        return int.from_bytes(b[6:8], "little"), int.from_bytes(b[8:10], "little")
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and len(b) >= 30:
        kind = b[12:16]
        if kind == b"VP8X":
            return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
        if kind == b"VP8 ":
            return int.from_bytes(b[26:28], "little") & 0x3FFF, int.from_bytes(b[28:30], "little") & 0x3FFF
        if kind == b"VP8L":
            v = int.from_bytes(b[21:25], "little")
            return (v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1
        return None
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF:
                i += 1
                continue
            m = b[i + 1]
            if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(b[i + 7:i + 9], "big"), int.from_bytes(b[i + 5:i + 7], "big")
            if m in (0xD8, 0x01, 0xFF) or 0xD0 <= m <= 0xD7:
                i += 2 if m != 0xFF else 1
                continue
            i += 2 + int.from_bytes(b[i + 2:i + 4], "big")
        return None
    if re.match(rb"\s*(<\?xml|<svg\b)", b[:200]):
        return 0, 0
    return None


def can_scroll(node):
    """その表が、横にスクロールできる枠に入っているか（表そのものと、4つ上の親まで）。"""
    for _ in range(5):
        if node is None:
            return False
        marks = " ".join(list(node.attrs) + [node.attrs.get("class", "")]).lower()
        if "scroll" in marks or re.search(r"overflow(-x)?\s*:\s*(auto|scroll)", node.attrs.get("style", ""), flags=re.I):
            return True
        node = node.parent
    return False


def table_width(table):
    """(列の数, スマホで要る最小の横幅の見積り px)。日本語は1文字ずつ折り返せるが、英数字の並び（URL・型番）は折り返せない。"""
    cols, need = 0, []
    for row in (n for n in table.walk() if n.tag == "tr"):
        at = 0
        for cell in (k for k in row.kids if isinstance(k, Node) and k.tag in ("td", "th")):
            span = int(cell.attrs.get("colspan")) if cell.attrs.get("colspan", "").isdigit() else 1
            text = re.sub(r"\s+", " ", cell.text()).strip()
            run = max((len(x) for x in re.findall(r"[!-~]+", text)), default=0)
            picture = any(n.tag == "img" for n in cell.walk())
            width = max(run * 8, 34 if text else 0, 64 if picture else 0) + 18
            if span == 1:
                need += [0] * (at + 1 - len(need))
                need[at] = max(need[at], width)
            at += span
        cols = max(cols, at)
    need += [52] * (cols - len(need))
    return cols, sum(need)


def static_check(out, made=(), source="page"):
    """保存したページを、ブラウザなしで確かめる。見た目そのものは見られないので、崩れの原因になるものを数えて調べる。

    errors：そのままでは表示が崩れる・欠けるもの。warnings：崩れてはいないが、読んで判断するもの。
    """
    out = Path(out)
    page = (out / "index.html").read_text(encoding="utf-8", errors="replace")
    tree = Tree()
    tree.feed(page)
    body = body_of(tree.root)
    errors, warnings = [], []
    words = re.sub(r"\s+", "", body.text())

    sheets = [f for f in (out / "assets").glob("*.css") if f.stat().st_size > 0]
    css = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in sheets) + "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style\s*>", page, flags=re.I | re.S))
    if not sheets and len(css) < 200:
        errors.append("テーマのスタイルシートが1つも保存できていません。この状態では表示の確認になりません（少し待って、もう一度実行する）")
    elif not re.search(r"max-width\s*:\s*100%", css):
        warnings.append("保存したスタイルシートに、画像を画面の幅に収める指定（max-width:100%）が見当たりません。大きい画像がはみ出さないか、公開後に確かめてください")

    images = [n for n in body.walk() if n.tag == "img"]
    gone = [n for n in images if not n.attrs.get("src", "").strip()]
    if gone:
        errors.append(f"本文の画像が{len(gone)}枚、表示されません（保存できなかった・URLがない）：" + "、".join((n.attrs.get("alt") or "altなし")[:16] for n in gone[:4]))
    for n in images:
        src = n.attrs.get("src", "")
        if not src.startswith("assets/"):
            continue
        size = image_size(out / src)
        if size is None:
            warnings.append(f"画像として読めないファイルがあります（alt：{(n.attrs.get('alt') or 'なし')[:16]}）")
        elif 0 < size[0] < 300 and not re.search(r"icon|avatar|emoji|balloon|logo", " ".join(n.classes() + (n.parent.classes() if n.parent else [])), flags=re.I):
            warnings.append(f"横幅が{size[0]}pxの小さい画像があります（alt：{(n.attrs.get('alt') or 'なし')[:16]}）。スマホで粗く見えないか確かめてください")
        fixed = re.search(r"(?<![-\w])width\s*:\s*(\d{3,})px", n.attrs.get("style", ""))
        if fixed and int(fixed.group(1)) > PHONE and "max-width" not in n.attrs.get("style", ""):
            errors.append(f"画像に、スマホの幅を超える固定の横幅（{fixed.group(1)}px）が付いています（alt：{(n.attrs.get('alt') or 'なし')[:16]}）")

    tables = [n for n in body.walk() if n.tag == "table"]
    for t in tables:
        cols, need = table_width(t)
        if cols < 2 or can_scroll(t):
            continue
        if need > PHONE:
            errors.append(f"表（{cols}列）が、スマホの幅からはみ出す見込みです（要る横幅の見積り {need}px＞{PHONE}px）。横にスクロールできる表にするか、列・英数字の長い並びを減らしてください")
        elif cols >= 5:
            warnings.append(f"{cols}列の表があります。スマホでは1列が細くなります（横スクロールの設定を勧めます）")

    buttons = []
    for a in (n for n in body.walk() if n.tag == "a"):
        marks = " ".join(a.classes() + (a.parent.classes() if a.parent else []))
        if re.search(r"btn|button", marks, flags=re.I):
            buttons.append(a)
            href = a.attrs.get("href", "").strip()
            if not href or href == "#" or "AFF_LINK" in href:
                errors.append(f"ボタン「{' '.join(a.text().split())[:20]}」に、リンク先が入っていません")

    for mark, label in (("AFF_LINK", "仮の広告リンク（AFF_LINK）"), ("<!--wp:", "ブロックの目印（<!-- wp:…）"), ("[caption", "ショートコード（[caption…）")):
        if mark in words:
            errors.append(f"{label}が、本文に文字のまま出ています")
    loose = " ".join(" ".join(n.text().split()) for n in body.walk() if n.tag in ("p", "li", "figcaption"))     # 表の外の文章
    runs = sorted({x for x in re.findall(r"[!-~]{48,}", loose)}, key=len, reverse=True)
    if runs and not re.search(r"overflow-wrap\s*:\s*(anywhere|break-word)|word-break\s*:\s*break-(all|word)|word-wrap\s*:\s*break-word", css):
        warnings.append(f"折り返せない英数字の長い並び（{len(runs[0])}文字：{runs[0][:24]}…）があります。スマホで横にはみ出さないか確かめてください")

    balloons = [n for n in body.walk() if any(c == "c-balloon" or c.startswith("c-balloon") and "__" not in c for c in n.classes())]
    left = sum(1 for n in balloons if "-bln-left" in n.classes())
    right = sum(1 for n in balloons if "-bln-right" in n.classes())
    if len(balloons) >= 2 and (left == 0 or right == 0) and left + right:
        warnings.append(f"会話の吹き出し{len(balloons)}個が、全部同じ側に出ています（読者役が左、案内役が右）")

    final, final_sha = out.parent / "article_final.html", ""
    h2 = len([n for n in body.walk() if n.tag == "h2"])
    if final.is_file():
        raw = final.read_bytes()
        final_sha = hashlib.sha256(raw).hexdigest()
        text = raw.decode("utf-8", "replace")
        want = [re.sub(r"\s+", "", html.unescape(re.sub(r"<[^>]+>", "", x))) for x in re.findall(r"<h2\b[^>]*>(.*?)</h2>", text, flags=re.I | re.S)]
        lost = [x for x in want if x and x not in words]
        if lost:
            errors.append(f"本文の見出し（H2）{len(lost)}本が、表示確認のページに出ていません（「{lost[0][:20]}」など）。保存した下書きが古いか、表示確認のURLが別の投稿のものです")
        need = len(re.findall(r"<img\b", text, flags=re.I))
        if need > len(images):
            warnings.append(f"本文の画像は{need}枚ですが、表示確認のページの本文には{len(images)}枚しか出ていません")
        later = len(BUILT_LATER.findall(text)) if source == "body" else 0
        if later:
            warnings.append(f"WordPressが表示のときに組み立てるブロック（ふきだしなど）が{later}個あります。この確認では組み立て前の形です。"
                            "公開の工程で上書きした直後に、公開URLで見え方を確かめてください（崩れていたら live_before.html の本文へ戻す）")
    return {"method": "static", "source": source, "final_sha256": final_sha, "shots": [Path(t).name for t in made],
            "counts": {"images": len(images), "tables": len(tables), "buttons": len(buttons), "balloons": len(balloons), "h2": h2, "stylesheets": len(sheets)},
            "errors": errors, "warnings": warnings}


def main():
    ap = argparse.ArgumentParser(description="表示確認のページを、HTML・CSS・画像ごと手元に保存する（通信なしで開ける）")
    ap.add_argument("--url", required=True, help="表示確認のURL（https）。画面にもファイルにも残さない")
    ap.add_argument("--out", required=True, help="保存先のフォルダー（例：<作業票>/preview）")
    ap.add_argument("--body", default="", help="作り直し（公開済みの記事の更新）のときだけ。--url に公開中の同じ記事のURLを渡し、その本文の枠に、このファイル（作業票の article_final.html）を入れて保存する")
    ap.add_argument("--widths", default="390,1280", help="スクリーンショットを撮る幅（Playwright があるときだけ）。既定は 390,1280")
    ap.add_argument("--fresh", action="store_true", help="前の実行で保存した画像を使わず、すべて取り直す")
    ap.add_argument("--budget", type=int, default=BUDGET, help=f"取得に使う秒数の目安（既定 {BUDGET}）。超えたら残りは取らずに保存し、次の実行で続きから取る。0 は上限なし")
    a = ap.parse_args()
    DEADLINE[0] = time.monotonic() + a.budget if a.budget > 0 else None
    body = None
    if a.body:
        final = Path(a.out).expanduser().resolve().parent / "article_final.html"
        given = Path(a.body).expanduser().resolve()
        if given != final:
            print(f"--body には、作業票の article_final.html を指定してください（--out は、その作業票の preview フォルダー。いまの --out だと {final}）")
            return 1
        try:
            body = given.read_bytes()[:MAX_HTML + 1].decode("utf-8", "replace")
        except OSError:
            body = ""
        if len(re.sub(r"<[^>]+>|\s+", "", body)) < 50 or len(body) > MAX_HTML:
            print(f"--body のファイルを読めないか、本文が入っていません：{given}")
            return 1
    try:
        widths = [int(x) for x in a.widths.split(",") if x.strip()]
        out, saver = save_page(a.url.strip(), a.out, a.fresh, body)
    except Stop as e:
        print(f"保存できませんでした：{e}")
        return 1
    except ValueError:
        print("--widths は、390,1280 のように数字で指定してください")
        return 1
    index = out / "index.html"
    saved = sum(1 for v in saver.assets.values() if v)
    if body is not None:
        print("公開中のページの本文の枠に、上書きする前の本文（article_final.html）を入れました。公開中の記事は書き換えていません。")
    print(f"保存しました：{index}（取得元 {host_of(a.url)}｜スタイルシートと画像 {saved}個・{saver.total // 1024}KB" + (f"｜うち前の実行の画像 {saver.reused}個" if saver.reused else "") + "）")
    if saver.failed:
        print(f"取れなかった素材：{len(saver.failed)}個（表示の確認では、その部分が出ません）")
        for where, why in saver.failed[:20]:
            print(f"  ・{where}：{why}")
        if saver.late:
            print(f"時間の上限（{a.budget}秒）に達したので、{saver.late}個は取りに行っていません。同じコマンドをもう一度実行してください（表示確認のURLが期限内なら同じURLで）。"
                  "取れた画像はそのまま使い、続きから取ります。全部取れるまで繰り返します。")
        elif any("時間切れ" in why or "混雑" in why for _, why in saver.failed):
            print("時間切れの素材があります。少し待って、同じコマンドをもう一度実行してください（表示確認のURLが期限内なら同じURLで）。取れた画像はそのまま使い、取れなかったものだけ取り直します。"
                  "サイトが混雑の応答（HTTP 503 など）を返したものも、断られたのではないので、同じように取り直します。")
    made = shots(index, widths)
    for target in made:
        print(f"スクリーンショット：{target}")
    if not made:
        print("このファイルを、通信なしでブラウザで開けます。幅" + "と幅".join(str(w) for w in widths) + "で開いて、表示を確かめてください。")
    report = static_check(out, made, "body" if body is not None else "page")
    (out / "display_static.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    c = report["counts"]
    print(f"静的確認（保存したHTML・CSS・画像を機械で確かめた）：エラー{len(report['errors'])}件・注意{len(report['warnings'])}件"
          f"｜本文の画像{c['images']}枚・表{c['tables']}つ・ボタン{c['buttons']}個・吹き出し{c['balloons']}個・H2 {c['h2']}本")
    for line in report["errors"]:
        print(f"  ✗ {line}")
    for line in report["warnings"]:
        print(f"  ・{line}")
    if saver.late:
        pass                                          # 取り終わっていない。上の案内どおり、もう一度実行する
    elif report["errors"]:
        print("エラーを直してから（本文の直しは、検品の return で制作の工程へ戻す）、もう一度実行してください。")
    elif not made:
        print("この実行環境でスクリーンショットが作れず、ほかにブラウザもないときは、静的確認がエラー0件なので、検品の display を pass にできます。"
              "note に「静的確認」と、上の数（画像・表・ボタン）を書いてください（check が display_static.json と照らし合わせます）。")
    (out / "saved.json").write_text(json.dumps({"host": host_of(a.url), "assets": saved, "failed": len(saver.failed), "bytes": saver.total,
                                                "shots": [t.name for t in made]}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
