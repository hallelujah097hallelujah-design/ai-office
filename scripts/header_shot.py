#!/usr/bin/env python3
"""公式サイトのヘッダー（ページを開いて最初に見える範囲）を、ブラウザなしで画像に保存する。

作業環境にブラウザ（Chromium・Playwright）がなく、スクリーンショットを撮れないときに使う。
ページの見た目をそのまま写した画像を、PC表示とスマホ表示の2枚、作業票の images フォルダに保存する。

  python3 scripts/header_shot.py --url '<公式ページのURL>' --out <作業票>/images/shot-header

  ・<out>-pc.jpg（横1280×縦800）と <out>-sp.jpg（スマホ表示。横390×縦780）ができる。
  ・結果は <out>.json に残る。作業票（article_job.py）は、この記録で「ヘッダーの保存を試したか・保存できたか」を確かめる。
  ・記事の内容に合う公式ページ（商品ページ・手続きのページ・料金表のページ）を選ぶ。2ページ撮るときは、--out の名前を変える。
  ・通販サイト・比較サイトのページは撮らない（公式サイト・プレスリリース・公式アプリのストアページだけ）。
  ・保存できた画像は、images.json の screenshots に書いて、本文にそのまま載せる（書き方は、実行すると表示される）。

画面の画像は、WordPress.com が公開しているページ画像の仕組み（mShots）に、URLを渡して作ってもらう。
このスクリプトは道具の名前をそのまま名乗り、ブラウザに見せかけない。作れなかったページは、名乗りを変えて取り直さずに、記録に残して終える。

Python 3.9+。標準ライブラリだけで動く。
"""
import argparse
import hashlib
import json
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SERVICE = "https://s0.wp.com/mshots/v1/"
UA = "ai-office-header-shot/1.0"   # 道具の名前を名乗る。ブラウザに見せかけない
VIEWS = {"pc": {"w": 1280, "h": 800}, "sp": {"w": 390, "h": 780, "vpw": 390, "vph": 780}}
LABEL = {"pc": "PC表示", "sp": "スマホ表示"}
WAIT, TRIES, BUDGET = 5, 8, 80     # 画像ができるまで待つ秒数・回数と、この実行で使う秒数の目安
GAP = 3                             # PC表示のあと、スマホ表示を頼むまでの間（続けて頼むと、混んでいる扱い（HTTP 429）になることがある）
MAX_BYTES = 6 * 1024 * 1024
BLANK = 0.012                       # 1画素あたりのバイト数がこれより小さい画像は、ほとんど何も写っていない
SHOPS = ("rakuten.co.jp", "amazon.co.jp", "amazon.com", "amzn.to", "amzn.asia", "shopping.yahoo.co.jp", "paypaymall.yahoo.co.jp",
         "kakaku.com", "qoo10.jp", "wowma.jp", "mercari.com")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """画像がまだできていないとき、仕組みは「作成中」の絵へ転送する。その絵を保存しないように、転送を追わない。"""

    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, timeout=20):
    """(状態, 種類, 中身)。つながらないときの状態は None で、中身は理由。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/jpeg,image/*"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as res:
            return res.status, res.headers.get_content_type(), res.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, "", b""
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, "", str(getattr(e, "reason", e))[:80].encode("utf-8", "replace")


def jpeg_size(b):
    """JPEGの実寸 (横, 縦)。読めなければ None。"""
    if b[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(b):
        if b[i] != 0xFF:
            i += 1
            continue
        marker = b[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", b[i + 5:i + 9])
            return w, h
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    return None


def shot_url(page, view):
    return SERVICE + urllib.parse.quote(page, safe="") + "?" + urllib.parse.urlencode(VIEWS[view])


def take(page, view, deadline):
    """1枚作ってもらう。(画像のバイト列, 横, 縦) か、(None, 理由)。"""
    want, why = VIEWS[view], "画像ができませんでした"
    for n in range(TRIES):
        status, kind, body = fetch(shot_url(page, view))
        if status == 200 and kind == "image/jpeg":
            size = jpeg_size(body)
            if size is None or len(body) > MAX_BYTES:
                return None, "受け取った画像を読めませんでした"
            if abs(size[0] - want["w"]) > 4:
                return None, f"頼んだ横幅（{want['w']}px）と違う画像が返りました（{size[0]}×{size[1]}）"
            if len(body) < size[0] * size[1] * BLANK:
                return None, "ほとんど何も写っていません（ページが表示を断ったか、真っ白のページです）"
            return body, size[0], size[1]
        if status is None:
            why = "画像を作る仕組みにつながりません（" + body.decode("utf-8", "replace") + "）"
        elif status in (301, 302, 303, 307, 308) or (status == 200 and kind != "image/jpeg"):
            why = "時間内に画像ができませんでした（作成中のまま）"
        elif status in (429, 502, 503, 504):
            why = f"画像を作る仕組みが混んでいます（HTTP {status}）"
        else:
            return None, f"画像を作れませんでした（HTTP {status}）"
        if n + 1 < TRIES and time.monotonic() + WAIT < deadline:
            time.sleep(WAIT)
        else:
            break
    return None, why


def main(argv=None):
    p = argparse.ArgumentParser(description="公式サイトのヘッダーを、ブラウザなしで画像に保存する")
    p.add_argument("--url", required=True, help="公式ページのURL（商品ページ・手続きのページ・トップページ）")
    p.add_argument("--out", required=True, help="保存先の名前（拡張子なし）。例：<作業票>/images/shot-header")
    p.add_argument("--view", choices=["both", "pc", "sp"], default="both", help="撮る表示（既定は両方）")
    p.add_argument("--budget", type=int, default=BUDGET, help="この実行で使う秒数の目安")
    a = p.parse_args(argv)
    parts = urllib.parse.urlsplit(a.url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or "." not in host:
        print("--url に、公式ページのURL（https://…）を指定してください。")
        return 2
    if any(host == s or host.endswith("." + s) for s in SHOPS):
        print(f"通販サイト・比較サイトのページ（{host}）は撮りません。公式サイト（メーカー・ブランド・提供元）、プレスリリース、公式アプリのストアページのURLを指定してください。")
        return 2
    out = Path(a.out).expanduser()
    out = out.with_suffix("") if out.suffix.lower() in (".jpg", ".jpeg", ".png", ".json") else out
    out.parent.mkdir(parents=True, exist_ok=True)
    page = urllib.parse.urlunsplit(parts)
    deadline = time.monotonic() + max(10, a.budget)
    record = {"kind": "aio-header-shot", "url": page, "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "service": "mshots", "shots": [], "failed": []}
    for n, view in enumerate(["pc", "sp"] if a.view == "both" else [a.view]):
        if n:
            time.sleep(GAP)
        got = take(page, view, deadline)
        if got[0] is None:
            record["failed"].append({"view": view, "why": got[1]})
            print(f"✗ {LABEL[view]}：{got[1]}")
            continue
        body, w, h = got
        target = out.with_name(f"{out.name}-{view}.jpg")
        target.write_bytes(body)
        record["shots"].append({"view": view, "file": target.name, "width": w, "height": h, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()})
        print(f"✓ {LABEL[view]}：{target}（{w}×{h}）")
    out.with_name(out.name + ".json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not record["shots"]:
        print("\n保存できませんでした。別の公式ページ（商品ページ・トップページ・プレスリリース）のURLで、もう一度試します。"
              "\nどのページでも保存できないときだけ、images.json の as_is_skip に理由と試した方法を書いて進めます（この記録が、試した証拠になります）。")
        return 1
    print("\nimages.json の screenshots に、次の形で書きます（h2 は載せる見出しの文、alt は「どの公式ページの、何の画面か」）。開いて見て、記事の内容に合うほうを使います。2枚とも載せてよい。")
    folder = out.parent.name
    for s in record["shots"]:
        row = {"file": f"{folder}/{s['file']}", "source_url": page, "show": "as_is", "kind": "visual", "h2": "<載せる見出し（H2）の文>", "alt": "<サイト名>公式サイトの<ページ名>（最初に見える範囲）"}
        if s["view"] == "sp":
            row["css_width"] = s["width"]
        print("  " + json.dumps(row, ensure_ascii=False))
    print("同じ画像を、画像生成の素材（ロゴ・商品の見た目）に渡してもよい（materials か inputs に書く）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
