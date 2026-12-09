#!/usr/bin/env python3
"""yamaken-seo-finish 装飾チェック（v1.3.0）。

使い方:
  python3 check_decoration.py --file finished.html [--requests slug_画像依頼.md] [--red e60033]

--requests  画像依頼リスト。本文の「画像：GPT依頼 No.n」とリストの「## No.n」の対応を調べる
--red       赤太字の色（#なしの16進）。サイト設定で強調色を変えている場合に渡す
--names     （任意）画像ブロックがすでに入っている場合、altに正式名称が入っているかを調べる
"""
import argparse
import json
import re
import sys


def strip_tags(s):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", "", s)


def norm_hex(c):
    c = c.lower().lstrip("#")
    return "".join(ch * 2 for ch in c) if len(c) == 3 else c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--requests", default="")
    ap.add_argument("--names", default="")
    ap.add_argument("--red", default="e60033")
    ap.add_argument("--max-red-per-1000", type=float, default=1.0)
    ap.add_argument("--max-marker-per-1000", type=float, default=1.0)
    ap.add_argument("--max-bold-per-1000", type=float, default=3.0)
    a = ap.parse_args()
    html = open(a.file, encoding="utf-8").read()
    names = [x.strip() for x in re.split(r"[,、]", a.names) if x.strip()]
    red_hex = norm_hex(a.red)
    errors, warnings, info = [], [], {}

    # ブロックの対応
    opens = re.findall(r"<!--\s*wp:([a-z0-9/-]+)(?:\s+\{.*?\})?\s*(/)?-->", html, flags=re.S)
    oc, cc = {}, {}
    for n, sc in opens:
        if not sc:
            oc[n] = oc.get(n, 0) + 1
    for n in re.findall(r"<!--\s*/wp:([a-z0-9/-]+)\s*-->", html):
        cc[n] = cc.get(n, 0) + 1
    for n in sorted(set(oc) | set(cc)):
        if oc.get(n, 0) != cc.get(n, 0):
            errors.append(f"ブロック wp:{n} の開始と終了の数が合いません")

    # CTA（ボタンの色など）は装飾の数に含めない
    body = re.sub(r"<!--\s*▼CTA.*?▲CTA\s*-->", "", html, flags=re.S)
    n = max(len(strip_tags(body)), 1)
    k = n / 1000
    info["本文文字数（参考）"] = n

    # 文字の装飾（border-color / background-color は除く）
    text_colors = [norm_hex(c) for c in re.findall(r"(?<![-\w])color:\s*#([0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?)\b", body)]
    red = sum(1 for c in text_colors if c == red_hex) + len(re.findall(r"has-swl-deep-01-color", body))
    other = sorted({c for c in text_colors if c != red_hex})
    marker = len(re.findall(r"<mark\b|swl-marker", body))
    bold = len(re.findall(r"<strong>", body))
    info.update({"赤太字": red, "マーカー": marker, "太字": bold})

    if other:
        warnings.append("赤以外の文字色が使われています（#" + "、#".join(other) + "）。文字の装飾は赤太字・太字・黄色マーカーだけにしてください")
    if re.search(r"mark_(?!yellow)[a-z]+", body):
        warnings.append("黄色以外のマーカーが使われています。マーカーは黄色だけにしてください")
    if red > a.max_red_per_1000 * k + 1:
        warnings.append(f"赤太字が{red}か所あります（目安 {int(a.max_red_per_1000*k)+1} まで）。結論と注意だけに絞ってください")
    if marker > a.max_marker_per_1000 * k + 1:
        warnings.append(f"マーカーが{marker}か所あります（目安 {int(a.max_marker_per_1000*k)+1} まで）")
    if bold > a.max_bold_per_1000 * k + 2:
        warnings.append(f"太字が{bold}か所あります（目安 {int(a.max_bold_per_1000*k)+2} まで）")
    if red == 0 and marker == 0:
        warnings.append("赤太字もマーカーもありません。結論の1文に装飾を入れてください（強調色を変えている場合は --red で色を渡す）")

    red_pat = re.compile(r"(?<![-\w])color:\s*#" + re.escape(a.red.lstrip("#")), re.I)
    for p in re.findall(r"<p[^>]*>(.*?)</p>", body, flags=re.S):
        if red_pat.search(p) and re.search(r"<mark\b|swl-marker", p):
            warnings.append("同じ段落に赤太字とマーカーが両方あります")
            break
    for h in re.findall(r"<h[23][^>]*>(.*?)</h[23]>", html, flags=re.S):
        if re.search(r"<(strong|mark|span)", h):
            warnings.append("見出しの中に装飾があります。見出しは装飾しないでください")
            break

    # すでに入っている画像ブロック（ChatGPTで作った画像を後から入れた場合）
    imgs = re.findall(r"<figure class=\"wp-block-image[^\"]*\">(.*?)</figure>", html, flags=re.S)
    info["画像ブロック"] = len(imgs)
    for f in imgs:
        alt = re.search(r'alt="([^"]*)"', f)
        alt_text = alt.group(1).strip() if alt else ""
        if not alt_text:
            errors.append("altが空の画像があります")
        elif names and not any(x in alt_text for x in names):
            warnings.append("altに正式名称が入っていない画像があります")
        if re.search(r'src=""', f):
            errors.append("srcが空の画像があります")

    # 画像の目印（画像はChatGPTで作る）
    marks = [int(x) for x in re.findall(r"<!--\s*画像：GPT依頼\s*No\.?\s*(\d+)", html)]
    info["画像の目印（GPT依頼）"] = len(marks)
    if len(marks) != len(set(marks)):
        errors.append("画像：GPT依頼 の番号が重複しています")
    left = re.findall(r"<!--\s*(画像候補|装飾候補)[^>]*-->", html)
    if left:
        errors.append(f"②の目印が{len(left)}個残っています（画像候補は「画像：GPT依頼 No.n」に置き換え、装飾候補は消す）")

    if a.requests:
        try:
            req = open(a.requests, encoding="utf-8").read()
        except OSError:
            errors.append(f"画像依頼リストが開けません：{a.requests}")
            req = ""
        if req:
            nos = [int(x) for x in re.findall(r"^##\s*No\.?\s*(\d+)", req, flags=re.M)]
            info["画像依頼リストの件数"] = len(nos)
            missing = sorted(set(marks) - set(nos))
            if missing:
                errors.append("本文に目印があるのに、依頼リストにない番号：" + "、".join(f"No.{x}" for x in missing))
            extra = sorted(set(nos) - set(marks) - {1})
            if extra:
                warnings.append("依頼リストにあるのに、本文に目印がない番号：" + "、".join(f"No.{x}" for x in extra) + "（アイキャッチ以外は置く場所に目印が必要）")
            if not re.search(r"^##\s*No\.?\s*1\b[^\n]*アイキャッチ", req, flags=re.M):
                warnings.append("依頼リストの No.1 がアイキャッチになっていません")
            blocks = re.split(r"^##\s*No\.", req, flags=re.M)[1:]
            no_src = sum(1 for bl in blocks if not re.search(r"https?://|公式サイトのヘッダー", bl))
            if no_src:
                warnings.append(f"素材（ロゴ・公式ページ）のURLが書かれていない依頼が{no_src}件あります")
            long_req = sum(1 for bl in blocks for m in re.findall(r"依頼文：([^\n]*)", bl) if len(m) > 120)
            if long_req:
                warnings.append(f"依頼文が長すぎるものが{long_req}件あります（1〜2文にする）")
    else:
        warnings.append("--requests が指定されていないため、画像依頼リストとの対応を調べていません")

    # ボックスの連続
    if re.search(r"</div>\s*<!-- /wp:(group|loos/cap-block) -->\s*<!-- wp:(group|loos/cap-block)", body):
        warnings.append("ボックスが連続している所があります。間に本文をはさんでください（冒頭のボックスは「この記事でわかること」の1つだけ）")

    print(json.dumps({"errors": errors, "warnings": warnings, "info": info}, ensure_ascii=False, indent=2))
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
