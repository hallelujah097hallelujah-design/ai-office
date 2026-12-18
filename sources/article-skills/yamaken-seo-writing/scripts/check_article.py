#!/usr/bin/env python3
"""yamaken-seo-writing 記事チェック（v1.2.0）。

使い方:
  python3 check_article.py --file article.html --names "ケノン公式ショップ,ケノン,エムロック"

--names には、リサーチDB事実表の正式名称（と通称）をカンマ区切りで渡す。
結果をJSONで出力する。errors は必ず直す。warnings は内容を見て判断する。
見出しの数・CTAの数・文字数は info に出すだけで、多い少ないは判定しない。
"""
import argparse
import json
import re
import sys

# 導入文の型。寄り添う一言（共感）は1文目に1回だけ置いてよい。予告は、答えを言わないので置かない
EMPATHY = re.compile(
    r"(ではないでしょうか|と思っていませんか|気になりますよね|悩んでいませんか|迷っていませんか"
    r"|という(方|人)も多い|方も多い(はず|でしょう|です))"
)
ANNOUNCE = re.compile(
    r"(この記事では|本記事では|今回は"
    r"|について(詳しく)?(解説|紹介|説明)|を(詳しく)?(解説|紹介|説明)(します|していきます)"
    r"|をまとめました|ぜひ(参考|最後まで))"
)
# 答えが入っていそうな手がかり（数字・名前のほかに見る語）
SIGNAL = re.compile(r"(おすすめ|正解|一番|ベスト|選べば|お得|最安|できます|できません|必要|不要|ありません)")
# 名前の代わりに使われがちな指示語
POINTER_HEAD = re.compile(r"^(こちら|これは|これが|これなら|この商品|このサービス|同サービス|同社|同店|同商品|上記|前述)")
POINTER_ANY = re.compile(r"(同サービス|同社|同店|同商品|上記の|前述の)")
# 実体験の情報につけがちな前置き
SOURCE_PREFACE = re.compile(r"(コメント欄|口コミ|SNS|知恵袋|動画)(によると|によれば|では[^。]{0,20}(そうです|とのこと))")


def strip_tags(s):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", "", s)


def sentences(text):
    # 半角の ! ? は「Yahoo!」のような名前に含まれるので、文の区切りにしない
    return [s for s in re.split(r"(?<=[。！？])", text) if s]


def first_text_paragraph(region):
    """見出しの直後にある、最初の本文段落の文字列を返す（CTA・吹き出し・注記は飛ばす）。"""
    region = re.sub(r"<!--\s*▼CTA.*?▲CTA\s*-->", "", region, flags=re.S)
    region = re.sub(r"<!--\s*wp:loos/balloon.*?<!--\s*/wp:loos/balloon\s*-->", "", region, flags=re.S)
    for p in re.findall(r"<p[^>]*>(.*?)</p>", region, flags=re.S):
        t = strip_tags(p)
        if t and not t.startswith(("※", "＼")):
            return t
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--names", default="", help="正式名称・通称をカンマ区切りで")
    args = ap.parse_args()
    html = open(args.file, encoding="utf-8").read()
    names = [n.strip() for n in re.split(r"[,、]", args.names) if n.strip()]

    errors, warnings, info = [], [], {}

    # 1. ブロックコメントの対応
    opens = re.findall(r"<!--\s*wp:([a-z0-9/-]+)(?:\s+\{.*?\})?\s*(/)?-->", html, flags=re.S)
    closes = re.findall(r"<!--\s*/wp:([a-z0-9/-]+)\s*-->", html)
    open_count, close_count = {}, {}
    for name, selfclose in opens:
        if not selfclose:
            open_count[name] = open_count.get(name, 0) + 1
    for name in closes:
        close_count[name] = close_count.get(name, 0) + 1
    for name in sorted(set(open_count) | set(close_count)):
        if open_count.get(name, 0) != close_count.get(name, 0):
            errors.append(f"ブロック wp:{name} の開始({open_count.get(name,0)})と終了({close_count.get(name,0)})の数が合いません")

    # CTA・キャンペーンを除いた本文
    body = re.sub(r"<!--\s*▼CTA.*?▲CTA\s*-->", "", html, flags=re.S)
    body_no_campaign = re.sub(r"<!--\s*▼キャンペーン.*?▲キャンペーン\s*-->", "", body, flags=re.S)
    text = strip_tags(body_no_campaign)
    n = len(text)
    info["本文文字数（CTA・キャンペーン除く・参考）"] = n

    # 2. 見出し（数は判定しない）
    heads = list(re.finditer(r"<h([23])[^>]*>(.*?)</h\1>", html, flags=re.S))
    h2s = [strip_tags(m.group(2)) for m in heads if m.group(1) == "2"]
    info["H2数（参考）"] = len(h2s)
    info["H3数（参考）"] = len(heads) - len(h2s)
    if not h2s:
        errors.append("H2がありません")
    elif "まとめ" not in h2s[-1]:
        errors.append("最後のH2に「まとめ」が入っていません")

    # 3. 冒頭（最初のH2より前）で答えているか
    first_h2 = html.find("<h2")
    intro = html[:first_h2] if first_h2 > 0 else html[:1500]
    intro = re.sub(r"<!--\s*▼CTA.*?▲CTA\s*-->", "", intro, flags=re.S)
    intro_paras = [strip_tags(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", intro, flags=re.S)]
    intro_paras = [p for p in intro_paras if p and not p.startswith("※") and "この記事でわかること" not in p]
    if not intro_paras:
        errors.append("最初のH2の前に導入文がありません")
    else:
        lead = sentences("".join(intro_paras))[:3]
        s1 = lead[0] if lead else ""
        s2 = lead[1] if len(lead) > 1 else ""

        def answers(sentence):
            return bool(re.search(r"\d", sentence) or SIGNAL.search(sentence) or any(x in sentence for x in names))

        # 読者の悩みに寄り添う一言は、1文目に1回だけ置いてよい。そのすぐ後（2文目）で答えを言い切る
        opens_with_empathy = bool(EMPATHY.search(s1)) and not ANNOUNCE.search(s1)
        if ANNOUNCE.search(s1):
            errors.append(f"導入文の1文目が予告になっていて、答えを言っていません：「{s1[:40]}…」")
        elif opens_with_empathy:
            if not s2 or EMPATHY.search(s2) or ANNOUNCE.search(s2):
                errors.append(f"導入文が共感・予告だけで続いていて、答えを言っていません。寄り添う一言は1文までにし、2文目で答えを言い切ってください：「{(s2 or s1)[:40]}…」")
            elif not answers(s2):
                errors.append("寄り添う一言のすぐ後（2文目）に、答えの手がかり（商品名・店名・数字・「おすすめ」など）がありません。2文目で答えを言い切ってください")
        else:
            if s2 and (EMPATHY.search(s2) or ANNOUNCE.search(s2)):
                errors.append(f"導入文の2文目が共感・予告になっています。2文目には理由（数字つき）を書いてください：「{s2[:40]}…」")
            if not answers(s1 + s2):
                errors.append("導入文の最初の2文に、答えの手がかり（商品名・店名・数字・「おすすめ」など）が1つもありません。1文目で答えを言い切ってください")
        named_in = s1 + s2 if opens_with_empathy else s1
        if names and not any(x in named_in for x in names):
            warnings.append("導入文の答えの文に正式名称が入っていません")
    if not re.search(r"<p[^>]*>※[^<]*(時点)", html):
        errors.append("情報の確認日（※〜時点）の段落がありません")

    # 4. 見出し直下の1文目に正式名称があるか
    missing, pointer = [], []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(html)
        para = first_text_paragraph(html[m.end():end])
        if not para:
            continue  # 直下が別の見出し・表・リストだけの場合は対象外
        s1 = sentences(para)[0]
        title = strip_tags(m.group(2))
        if names and not any(x in s1 for x in names):
            missing.append(title)
        if POINTER_HEAD.search(s1):
            pointer.append(title)
    if names:
        info["見出し直下に正式名称がない見出し"] = len(missing)
        if missing:
            shown = "／".join(missing[:6]) + (f" ほか{len(missing)-6}件" if len(missing) > 6 else "")
            errors.append(f"見出し直下の1文目に正式名称が入っていない見出しが{len(missing)}個あります：{shown}")
    else:
        warnings.append("--names が指定されていないため、正式名称のチェックをしていません（事実表の正式名称を渡して再実行）")
    if pointer:
        warnings.append("見出し直下の1文目が「こちら」「同サービス」などの指示語で始まっています：" + "／".join(pointer[:6]))
    p_any = len(POINTER_ANY.findall(text))
    if p_any:
        warnings.append(f"「同サービス」「同社」「上記の」などが{p_any}回あります。正式名称に言い換えてください")

    # 5. CTA（数は判定しない。並び方だけ見る）
    cta_spans = [(m.start(), m.end()) for m in re.finditer(r"<!--\s*▼CTA.*?▲CTA\s*-->", html, flags=re.S)]
    info["CTA数（参考）"] = len(cta_spans)
    if not cta_spans:
        warnings.append("CTAがありません（案件がない記事なら問題ありません）")
    for (_, e1), (s2_, _) in zip(cta_spans, cta_spans[1:]):
        if len(strip_tags(html[e1:s2_])) < 80:
            warnings.append("CTAが、ほとんど本文をはさまずに続けて並んでいる所があります")
            break
    aff = re.findall(r'<a[^>]+href="AFF_LINK[^"]*"[^>]*>', html)
    info["AFF_LINK仮置き"] = len(aff)
    for a in aff:
        if "sponsored" not in a:
            errors.append("AFF_LINKのリンクに rel=\"noopener sponsored\" がありません")
            break

    # 6. 読みやすさ・言い切り
    kakunin = len(re.findall(r"(ご?確認(して|ください|しましょう|します|しておき|が必要)|確かめ(てください|ましょう))", text))
    info["「確認して」系の数"] = kakunin
    if kakunin > max(4, n // 1500):
        warnings.append(f"「確認してください」系が{kakunin}回あります。AIが確認して答えを書けないか見直してください")
    hedge = len(re.findall(r"(場合があります|とは限りません|可能性があります|ことがあります)", text))
    info["ぼかし表現の数"] = hedge
    if hedge > max(5, n // 1200):
        warnings.append(f"「〜場合があります」などのぼかし表現が{hedge}回あります。言い切れる所は言い切ってください")
    if re.search(r"詳しくは(公式|各)?(サイト|ページ)(を|で)ご?確認", text):
        errors.append("「詳しくは公式サイトをご確認ください」型の丸投げがあります")
    nado = len(re.findall(r"など", text))
    if nado > max(6, n // 800):
        warnings.append(f"「など」が{nado}回あります。確認できた具体名を書き切れないか見直してください")
    if SOURCE_PREFACE.search(text):
        warnings.append("「コメント欄によると」「口コミでは〜そうです」型の前置きがあります。調べた事実として書いてください（声を載せる記事の引用部分なら問題ありません）")
    if re.search(r"いかがでし(た|ょう)か", text):
        warnings.append("「いかがでしたか」があります。まとめは具体的な結論で終えてください")

    # 7. その日限りの情報が本文にないか
    if re.search(r"\d{1,2}時(\d{2}分)?[〜～から]+\d{1,2}時", text):
        warnings.append("本文に時刻つきの期間（例：0時〜23時59分）があります。期間限定情報はキャンペーンボックスへ移してください")

    # 8. 段落の長さ
    paras = [strip_tags(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", body_no_campaign, flags=re.S)]
    long_paras = [p for p in paras if len(p) > 160]
    if long_paras:
        warnings.append(f"160字を超える段落が{len(long_paras)}個あります。2〜3文で区切ってください")

    # 9. テーブル
    table_bad = False
    for t in re.findall(r"<tbody>(.*?)</tbody>", html, flags=re.S):
        for row in re.findall(r"<tr>(.*?)</tr>", t, flags=re.S):
            if not row.strip().startswith("<th"):
                table_bad = True
    if table_bad:
        errors.append("テーブルのtbody内1列目が<th scope=\"row\">になっていない行があります")

    # 10. ③仕上げへの目印
    img_marks = len(re.findall(r"<!--\s*画像候補", html))
    deco_marks = len(re.findall(r"<!--\s*装飾候補", html))
    info["画像候補の目印"] = img_marks
    info["装飾候補の目印"] = deco_marks
    if img_marks == 0:
        warnings.append("画像候補の目印がありません。③仕上げで画像を入れる場所を残してください")
    if deco_marks == 0:
        warnings.append("装飾候補の目印がありません。結論・注意の段落の前に残してください")

    if "href=\"\"" in html:
        errors.append("空のhrefがあります")

    print(json.dumps({"errors": errors, "warnings": warnings, "info": info}, ensure_ascii=False, indent=2))
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
