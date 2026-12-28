#!/usr/bin/env python3
"""記事1本の作業票。

工程ごとに「今やること・読むもの・保存するもの」を表示し、成果物がそろうまで次の工程へ進めない。
長い共通ルールを毎回読み直す代わりに、この出力に従って1工程ずつ進める。

  start   作業票を作り、最初の工程（リサーチ）の指示を表示する
  next    今の工程の指示をもう一度表示する
  submit  今の工程の成果物を検査する。合格なら次の工程へ進み、その指示を表示する
  status  作業票の状態とリサーチ件数を1行ずつ表示する（1日のまとめに使う）
  hold    進められない作業票を保留にする（理由を残して次の記事へ進むため）。--kind owner は本人待ち、省くと次の起動で見直す
  drop     見送りにする（作らないと決めた記事。同じ検索意図の記事がある・根拠が足りない等）。保留の数に入れず、本人の指示も待たない
  resume  保留を解く
  back    前の工程の成果物に誤りを見つけたとき、その工程へ戻してやり直す（合格の記録は消さずに残す）
  shots   公式画面のスクリーンショットを、執筆と同時に別の担当（撮る係）が撮る。--submit で検査する
  permit  検品に合格した記事の「公開の許可証」を出す（サイトの関所に渡す1行）
  gate-zip  サイトの関所を、WordPressの管理画面からアップロードできるプラグインZIPにする
  board   進行ボード（progress.html）を作り直す。置き場所を --out-dir で覚えさせる
  plan    ノルマ表（サイトごとの1日の記事数とキーワード）を登録・表示する
  today   今日のノルマに対して、先に進める作業票と、新しく始める記事のコマンドを出す
  connect  サイトごとの接続の一覧（どの接続で下書き・画像・公開をするか）を登録・表示する
  trouble  作業票の外で起きた詰まり（接続がない、決まりが矛盾している等）を記録する・解決済みにする
  upkeep   保守（抜き取り再確認・検索語チェック・鮮度の棚卸しなど）を行った記録を残す
  audit    公開済みの記事を、いまの基準（字数・H3・公式の絵・番号リスト）で数え直し、届かない記事と、作り直しのコマンドを出す
  retro    振り返り。不合格・差し戻し・保留を集計し、つまずきの多い順に出す
  doctor   導入チェック。保存先・ノルマ表・接続・サイトの応答・関所を作業票が確かめ、記事を始められるかを出す
  reconcile 作業票とサイトを突き合わせる。保存先が古い状態へ戻っていないか、公開済みなのに途中の作業票がないかを調べる
  adopt    公開済みなのに途中のままの作業票を、公開ページを確かめたうえで「公開済み」として記録する（新しい投稿を作らない）
  backup   保存先の写し（1つのZIP）を作る。作った写しは、消えない場所へ置く。置いた場所は --stored で記録する
  trim     公開済みの記事の作業用の画像を数える。本人の許可（--owner-decision）が記録されると、backup のたびに自動で片づける
  restore  保存先が消えた・古い状態へ戻ったときに、写しから戻す（いまのほうが新しいときは戻さない）

作業票が動くたびに、できごと（開始・不合格・上司の確認待ち・差し戻し・合格・保留）を job.json に記録し、
全サイト・全記事の進み具合を1枚にまとめた進行ボード（progress.html）を自動で作り直す。

役割は3つに分ける。
  作業票（このプログラム）  工程ごとの指示とルールの場所を出し、成果物の形式と件数を検査する
  担当                      渡された1工程の指示どおりに成果物を作る
  上司                      作業票を実行し、指示を言い換えずに担当へ渡し、機械の検査に合格した成果物を
                            自分で開いて確かめる（確かめる対象は作業票が選ぶ）。成果物は作らない

機械の検査は形式と件数を確かめるもので、書かれた内容が事実かどうかまでは保証しない。
内容は、上司の確認（工程1〜4）と、別の実行で行う検品（inspect）が受け持つ。
"""
import argparse
import unicodedata
import contextlib
import errno
import base64
import hashlib
import io
import html as html_lib
import json
import os
import random
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "sources" / "article-skills"
BUILD = "2026-12-28a"
SHORT = {"research": "リサーチ", "write": "執筆", "finish": "装飾", "images": "画像", "draft": "下書き", "inspect": "検品", "publish": "公開"}
JST = timezone(timedelta(hours=9))
STAGES = ["research", "write", "finish", "images", "draft", "inspect", "publish"]
SEARCH_URL = {"youtube": "https://www.youtube.com/results?search_query=", "chiebukuro": "https://chiebukuro.yahoo.co.jp/search?p="}
LABELS = {"research": "リサーチ", "write": "構成・執筆", "finish": "装飾・画像依頼", "images": "画像制作",
          "draft": "下書き保存", "inspect": "検品（別の実行）", "publish": "公開"}
PRODUCTION = ["research", "write", "finish", "images", "draft"]
# 上司が自分で確かめる工程。確かめる対象は、成果物の中から作業票が選ぶ。
SUPERVISED = ["research", "write", "finish", "images"]
HOW = {
    "research": "上のURLを、上司が自分で開く。opened に開けたか（true／false）、seen にそのページで実際に見えた内容（タイトルや該当の一文）、match に担当の記録（claim）と合うか（true／false）を書く。「不足の確認」は、表示された検索ページを上司が自分で開き、found に関係のある結果の件数を書く。担当の一覧より多く見つかったら match を false にする。検索ページがエラーで開けないときは、opened を false、seen に出たエラーと、ほかの検索で見えた内容を書き、担当の記録と食い違いがなければ match は true にする（開けないことだけを理由に差し戻さない）",
    "write": "article.html を上司が自分で読む。quote に、その事実を使っている本文の一文をそのまま写し、match に事実表の内容（fact）と合うか（true／false）を書く。「PAAへの答え」は、その質問に答えている本文の一文を写し、match にきちんと答えになっているかを書く。「外した質問の確認」は、担当が検索の目的と違うとして外した質問。match に外してよいか（この記事で答えるべき質問なら false）、note に理由を書く。questions は answer（true／false）と、根拠（quote＝本文の一文、または note）を書く",
    "finish": "article_finished.html と image_requests.md を上司が自分で読む。quote に、その見出しの画像の計画（image_requests.md の一文）をそのまま写し、match に見出しの内容が一目で伝わる計画か（true／false）を書く。questions は answer（true／false）と note を書く",
    "images": "上の画像ファイルを、上司が自分で開いて見る。opened に開けたか（true／false）、seen に画像に実際に写っているものと入っている文字、match に見出しの内容と合い、正式名称が入り、文字が崩れていないか（true／false）を書く",
}
# 上司の質問のうち、×が付いても差し戻さないもの（仕上がりの指摘。好みが入り、別の実行が読むたびに判定が変わりやすい）。
# note に書かれた指摘を、次に本文を直せる工程と検品へ引き継ぐ。差し戻すのは、間違いに当たる確認（照合の項目と、ここにない質問）だけで、工程ごとに1回まで。
SOFT_POINTS = {"prose", "original", "talk", "concrete", "relevance", "next_search", "title", "structure", "toc", "headings", "decoration"}
CARRY_TO = {"research": "write", "write": "finish", "finish": "draft", "images": "draft"}   # 引き継いだ指摘を直す工程
CARRY_HOW = {"write": "根拠を確かめ直すか、その根拠を本文に使わない",
             "finish": "装飾の前に本文を直し、article.html と article_finished.html の両方に入れる。引き継いだ指摘の分は言い回しを直してよいが、結論・数値・CTAの位置は変えない",
             "draft": "保存する本文（article_final.html）で直す。画像への指摘は、その画像を作り直してから入稿する"}
# 前の工程の成果物（入力）。入力が変わったのに出力が同じままなら、反映漏れとして止める。
INPUTS = {"finish": ("article.html", "article_finished.html"), "draft": ("article_finished.html", "article_final.html")}
MIN = {"serp": 8, "competitors": {"pinpoint": 5, "roundup": 8}, "official": 1, "listed": 40, "deep": 5, "facts": 5}
HERO_SIZE, BODY_SIZE = (1200, 630), (1200, 630)   # 本文の画像も、アイキャッチと同じ寸法・比率（本人の指示）
LENGTH = (3000, 5000)    # 本文の字数。1つ目に届かなければ不合格。2つ目に届かないときは、その字数で検索意図を満たせる理由が要る（標準は5,000〜8,000字。本人の指示）
SECTION_MIN = 300        # 本編のH2（まとめ・よくある質問を除く）1つの本文の、最小の字数
H3_SHARE = 0.5           # 本編のH2のうち、H3（1つのH2に2つ以上）で分けるものの割合。標準の字数に届く記事に求める
OFFICIAL_SHOWN = 2       # 本文にそのまま載せる公式の絵（写真・キービジュアル・商品写真・画面・表）の最小の枚数。文章の切り抜きは数えない
OFFICIAL_MIN_W = 600     # そのまま載せる公式の写真・キービジュアルの、最小の横幅（px）
SHOW_KINDS = {"photo": "写真", "visual": "キービジュアル・バナー", "screen": "アプリや手続きの画面", "table": "料金表・日程表", "text": "文章の切り抜き"}
ORDERED = re.compile(r"手順|やり方|流れ|ステップ")   # 見出しにこの語があれば、番号つきリストで書く
# 本人が、ほかの決まりより先に守らせたいこと。どの工程の指示にも、いちばん上に出す。数えられるものは、下の検査で数える
OWNER_FIRST = """【オーナー最優先ルール】ほかの決まり・原本・前に承認された計画と食い違ったら、この欄が勝つ（本人の指示）
  1. 画像は、公式の絵が主役。文字とアイコンだけの画像を作らない・通さない。型は3つ：①公式の画像をそのまま載せる（公式サイト・プレスリリース・公式アプリのストアページの、
     写真・キービジュアル・商品写真・アプリ画面）②本物のロゴ・画面・商品写真を素材に渡して作る図解 ③写真風の場面＋大きな見出し（アイキャッチ向け。年月は入れない）
  2. キャラクター・実在の人物が写った公式の画像は、加工せず、そのまま載せてよい（AIに描かせない・画像生成の素材に渡さない）。
  3. ロゴ・画面が生成で崩れたら、文字だけの画像に逃げない。①に回すか、本物のロゴ・画面を貼り付ける（貼り付けは、崩れたときだけの例外）。
     ロゴの合否は、公式と並べた見た目で決める：つづり・色・形が同じに見えれば合格。ピクセル単位の一致は求めない（AIは描き直すので一致しない）。
  4. 本文にそのまま載せる公式の絵は2枚以上。文章の切り抜きは数えない（文章で伝わる内容は、本文に書く）。
  5. 記事は5,000〜8,000字が標準。H2とH3の両方を使う。本編のH2は、結論→理由→具体例→結論の順で、1つ300字以上。
     足すのは、同じ人が次に調べる疑問・状況別の答え・具体例。言い換えや一般論で水増ししない。
  6. 手順は番号つきリストと画面、比較は表。実際につまずく点・失敗例を2つ以上、本編に入れる。
  7. 公式の商品写真が手に入らない・保存した画像が合っていない・2倍で撮れないときは、公式サイトのヘッダー（最初に見える範囲。PC表示でも、スマホ表示に切り替えてでも）を
     撮って載せ、応用して先へ進める。画像を理由に止めない・保留にしない。"""
AS_IS_CSS = (280, 560)   # 本文にそのまま載せるスクリーンショット：切り出した範囲の、撮ったときの画面上の横幅（px）。これより広いと、スマホで文字が読めない
AS_IS_MIN_W = 640        # 同じく、画像そのものの横幅の下限（2倍で撮って、にじませない）
ONE_X = (360, 639)      # 2倍でも拡大でも撮れない実行環境で、スマホ表示を等倍で撮った画像の横幅（px）。本人の指示：撮れないことで止めず、スマホ表示のヘッダーを撮って進める
ONE_X_HOW = "2倍でも拡大でも撮れない実行環境では、スマホ表示（横390px前後）を等倍のまま撮り、css_width に画像の横幅と同じ数を書けば通ります（横360〜639px。縦は520px以上が目安）"


def one_x_mobile(item, w):
    """スマホ表示を等倍で撮った、と書いてある画像か（css_width が、画像の横幅と同じ）。"""
    css = item.get("css_width") if isinstance(item, dict) else None
    return isinstance(css, (int, float)) and not isinstance(css, bool) and ONE_X[0] <= w <= ONE_X[1] and abs(w - css) <= 2


AS_IS_SIZE = ("スクリーンショット {rel}：本文にそのまま載せる画像は、スマホで文字が読める形で撮ってください。公式ページをスマホの幅（横390px前後）・表示倍率2倍で開いて撮るのが基本です"
              "（PCの幅で撮った横長の画面は、スマホでは半分以下に縮んで、文字が読めません）。スマホ表示のないページは、切り出す範囲の横幅を、撮ったときの画面上で560px以内にします。"
              "images.json のその画像の css_width に、切り出した範囲の画面上の横幅（px。スマホ幅で撮ったなら390）を書きます（280〜560）。画像そのものの横幅は640px以上にします（いまの画像：{w}×{h}、css_width：{css}）。" + ONE_X_HOW)
SHOT_AREA = 200_000  # スクリーンショットの最小の広さ（横×縦）。1行だけの切り抜きを通さない
# リサーチにだけ使い、本文には引用もリンクもしないページ
REVIEW_LINK = re.compile(r"review\.rakuten\.co\.jp|amazon\.co\.jp/[^\"'\s>]*(?:product-reviews|customer-reviews)|shopping\.yahoo\.co\.jp/[^\"'\s>]*(?:store_rating|review)"
                         r"|://[^\"'\s>/]+/(?:[^\"'\s>]*/)?reviews?/", re.I)
REVIEW_WORDS = re.compile(r"購入確認済み|購入者レビュー|ショップレビュー|(?:楽天|Amazon|アマゾン|Yahoo!?ショッピング)の(?:レビュー|口コミ)")
NO_CATEGORY = ("", "未分類", "uncategorized")
IMAGE_MAX_BYTES = 400 * 1024   # 記事に置く画像1枚の上限
FAQ_BLOCK = re.compile(r"wp:loos/faq|swell-block-faq|FAQPage|faq-block", re.I)
# 会話の吹き出し1つ分。SWELLのふきだしブロックか、ほかのテーマでは前後を <!-- talk:reader -->…<!-- /talk --> で囲んだもの
TALK_BLOCK = re.compile(r"<!--\s*wp:[\w-]+/balloon\b.*?<!--\s*/wp:[\w-]+/balloon\s*-->|<!--\s*talk:(?:reader|guide)\s*-->.*?<!--\s*/talk\s*-->", re.S | re.I)
TALK_MAX = {"reader": 80, "guide": 160}
TALK_WARM = re.compile(r"(よ|ね|よね|な|か)[！!♪]*$|[！!♪]$")   # 話しかける語尾。説明文と同じ「〜です。」「〜ます。」だけの返事を見分ける
DEAD_END = re.compile(r"わかりません|分かりません|不明です|未定です|公式(サイト|ページ)?で(ご)?確認|問い合わせてください")
NOT_MAIN = re.compile(r"まとめ|よくある質問|FAQ|Q&A|Q＆A", re.I)
DECORATION = re.compile(r"<strong\b|swl-marker|mark_yellow|has-inline-color|<mark\b", re.I)
STEPS = re.compile(r"手順|方法|流れ|やり方|使い方|申し込み|手続き")
# キーワードの種類ごとに、検索する人が必ず知りたがる話題。扱わないときは理由を書く
TOPICS = (
    (r"解約|退会|やめ方|停止", ["解約の方法（窓口・連絡先・受付時間）", "解約の締め切り（いつまでに連絡するか）", "解約する前に確認すること", "解約するときの注意点（違約金・回数の縛り・返金・引き止め）",
                          "電話や問い合わせで伝えること・用意するもの（会員情報・注文番号など）",
                          "解約の手順（画面や電話の流れ）", "解約できないとき・連絡がつかないときの対処", "解約以外の選択肢（休止・お届け周期の変更など）",
                          "電話以外の方法（メール・問い合わせフォーム・LINE・マイページ）で解約できるか",
                          "次の発送・更新までの間隔と、初回のあと何日以内に連絡が必要か"]),
    (r"口コミ|評判|レビュー|効果", ["良い口コミから分かること", "悪い口コミから分かること", "向いている人・向いていない人", "買う前に確認すること", "いちばん得な買い方"]),
    (r"どこで売ってる|販売店|売り場|取扱店|市販", ["売っている店", "売っていない店", "通販で買えるか・いちばん安い買い方", "在庫がないときの対処", "買う前に確認すること"]),
    (r"キャンペーン|クーポン|割引|セール|キャッシュバック", ["今いちばん得なキャンペーン", "対象になる人・ならない人", "いつ申し込むと得か", "条件の厳しさ", "対象外になる条件（もらえない失敗例）"]),
)


# 根拠なしに使うと、読む人に誤解を与える強い言い方。使うときは、根拠になる事実か、断定ではない理由を記録する
STRONG = re.compile(r"絶対|必ず|誰でも|業界最安|最安値|No\.?\s?1|ナンバーワン|日本一|デメリットなし|今だけ|100[%％]|確実に|間違いなく")


PROSE = {"single": 0.45, "push": 0.10, "long": 0.28, "name_first": 0.25, "same_start": 0.08, "defer": 0.05, "label": 0.15}
# 読者に「聞いてください」と任せる文。公式に答えがあるのに使うと、記事が判断を助けなくなる
DEFER = re.compile(r"(聞い|聞き|問い合わせ|お問い合わせ|相談し|ご相談)(て|ておき|てみ)?(ましょう|ください)|(聞く|問い合わせる|相談する)のが(先|確実|早い|安心|無難)")
# 「包装の表示を確かめて」「記載に従って」と、答えを読者の手元の表示に任せる文。
# 公開済みの93本で数えると、答えの大半を任せた1本だけが24%、次が12%、残りは8%以下だった
LABEL = re.compile(r"(表示|包装|パッケージ|袋の裏|ラベル|記載|指定|指示|現物|食べ方)[^。]{0,24}(確認し|確認す|確認で|確かめ|を見て|を見る|を見れば|に従|を守|どおり|通り|基準に|優先)")
# 何を採用し、何を外し、何を混ぜなかったかという、調べた側の都合の文。
# 公開済みの128本で数えると、多い1本だけが7文、残りは3文以下だった
BACKSTAGE = re.compile(r"混ぜていません|(比較|表|一覧)から外し(まし|てい)|未確認です|推測で(案内|書|説明|紹介)[^。]{0,8}(ません|ない)|今回照合した|照合しました|(とは|として)扱いません|だけを扱いました"
                       r"|断定(は|し|でき)[^。]{0,4}ません|根拠を得られ|(実例|記録|根拠)を採用|(記録|根拠)に基づきます。|(過去|旧)[^。]{0,24}区別(し|して)")
# 調べきれなかったことを、そのまま本文に書いた文
HEDGE = re.compile(r"(確認|判断|断定)(は)?できません。")
SOFT = re.compile(r"(と|だと|かと)思います|思われます|だそうです|みたいです|かもしれません|でしょう[。か]|おそらく|たぶん|検討してみるのも")
MEMO = re.compile(r"本記事の根拠|根拠に含めて|だけでは判断できません|本記事では[^。]{0,24}(確認|検証)(できて|して)いません")


def prose_check(html, names, kind=""):
    """文章が機械的になっていないかを、数で確かめる。

    基準は、本人が「読みやすい」と選んだ記事（1文だけの段落25%、指示で終わる文0.3%、70字超の文21%、前と同じ書き出しの段落2%）と、
    ぶつ切りと指摘された記事（同77%、32%、31%、13%。見出しの直下を除いた段落の37%が商品名で始まる）を、同じ数え方で比べて決めた。
    """
    body = re.sub(r"<!-- wp:loos/faq.*?<!-- /wp:loos/faq -->|<table\b.*?</table>|<ul\b.*?</ul>|<ol\b.*?</ol>|<dl\b.*?</dl>|<blockquote\b.*?</blockquote>|<figcaption\b.*?</figcaption>",
                  "", TALK_BLOCK.sub("", html), flags=re.S | re.I)
    paras, lead, after = [], [], False
    for m in re.finditer(r"<(h[2-4])\b[^>]*>.*?</\1>|<p\b[^>]*>(.*?)</p>", body, flags=re.S | re.I):
        if m.group(1):
            after = True
            continue
        text = re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", m.group(2)))
        if len(text) >= 30 and not re.match(r"出典|※|引用", text):
            paras.append(text)
            lead.append(after)  # 見出しの直下の段落（正式名称で始めてよい）
            after = False
    if len(paras) < 8:
        return [], {}
    split = [[x for x in re.split(r"(?<=[。！？])", p) if len(x) > 1] for p in paras]
    sents = [x for group in split for x in group]
    single = [p for p, group in zip(paras, split) if len(group) == 1]
    push = [x for x in sents if re.search(r"(ましょう|ください)。?$", x)]
    long = [x for x in sents if len(x) > 70]
    names = [n for n in dict.fromkeys(re.sub(r"\s+", "", text_of(n)) for n in names) if len(n) >= 2]
    rest = [p for p, is_lead in zip(paras, lead) if not is_lead]
    heads = [p for p in rest if kind != "roundup" and any(n in p[:len(n) + 8] for n in names)]
    same = [p for prev, p, is_lead in zip(paras, paras[1:], lead[1:]) if not is_lead and p[:6] == prev[:6]]
    stats = {"paragraphs": len(paras), "sentences": len(sents), "single": round(len(single) / len(paras), 2), "push": round(len(push) / len(sents), 2),
             "long": round(len(long) / len(sents), 2), "name_first": round(len(heads) / max(len(rest), 1), 2), "same_start": round(len(same) / len(paras), 2)}
    defer = [x for x in sents if DEFER.search(x)]
    hedge = [x for x in sents if HEDGE.search(x) or MEMO.search(x)]
    memo = [x for x in sents if MEMO.search(x)]
    stats.update(defer=round(len(defer) / len(sents), 2), hedge=len(hedge))

    def show(items):
        return "／".join("「" + x[:24] + "…」" for x in items[:3])

    def pct(key):
        return f"{round(stats[key] * 100)}%（基準 {round(PROSE[key] * 100)}%以下）"
    errors = []
    if stats["single"] > PROSE["single"]:
        errors.append(f"文章がぶつ切りです：1文だけの段落が{pct('single')}。1文ごとに段落を変えず、1つの段落で「言いたいこと→理由や条件→例外や次の行動」を2〜3文でつなげてください。例：{show(single)}")
    if stats["push"] > PROSE["push"]:
        errors.append(f"指示で終わる文が多すぎます：「〜しましょう」「〜してください」で終わる文が{pct('push')}。調べて分かったことを言い切り、読者にしてほしい行動は番号つきの手順にまとめてください。例：{show(push)}")
    if stats["long"] > PROSE["long"]:
        errors.append(f"長い文が多すぎます：70字を超える文が{pct('long')}。1文に条件を3つ以上詰めず、文を分けるか表にしてください。例：{show(long)}")
    if len(rest) >= 6 and stats["name_first"] > PROSE["name_first"]:
        errors.append(f"段落の頭が商品名・サービス名ばかりです：見出しの直下を除いた段落の{pct('name_first')}。正式名称は見出しの直下の1文目で使えば足ります。2段落目からは、前の文から話をつなげてください。例：{show(heads)}")
    if stats["same_start"] > PROSE["same_start"]:
        errors.append(f"同じ書き出しの段落が続いています：前の段落と同じ語で始まる段落が{pct('same_start')}。同じ主語の話は1つの段落にまとめ、主語を繰り返さないでください。例：{show(same)}")
    if len(defer) > max(2, PROSE["defer"] * len(sents)):
        errors.append(f"読者に任せる文が多すぎます：「聞きましょう」「相談しましょう」「問い合わせてください」が{len(defer)}文（基準：2文、または全体の5%まで）。"
                      f"公式に書いてあることは記事で言い切り、問い合わせを勧めるのは公式に書かれていないことだけにして、何を聞けばよいかを具体的に書いてください。例：{show(defer)}")
    label = [x for x in sents if LABEL.search(x)]
    stats["label"] = round(len(label) / len(sents), 2)
    if len(label) >= 6 and stats["label"] > PROSE["label"]:
        errors.append(f"答えを、読者の手元の表示に任せています：「包装の表示を確かめて」「記載に従って」のような文が{pct('label')}。読者は、その答えを知りたくて検索しています。"
                      "商品・条件ごとの答えを調べて、表にして言い切ってください（公式の商品ページと発売の案内、パッケージの裏が写った写真や動画、買って試した人の声）。"
                      "調べ足すときは back --to research で戻れます。調べても答えが出ない商品は記事から外し、答えられる商品だけで書きます。"
                      f"主な商品の答えがどれも出ないキーワードは、drop --kind evidence で見送ります。表示を見るよう勧めるのは、答えを書いたあとの一言で足ります。例：{show(label)}")
    back = [x for x in sents if BACKSTAGE.search(x)]
    stats["backstage"] = len(back)
    if len(back) > 3:
        errors.append(f"調べた側の都合が本文に多すぎます（{len(back)}文）：何を採用し、何を比較から外し、何を混ぜなかったかは、読者の知りたいことではありません。"
                      f"3文以内にし、残りは消すか、読者が使える答え（この商品なら何分、この条件なら対象）に書き替えてください。例：{show(back)}")
    soft = [x for x in sents if SOFT.search(x)]
    stats["soft"] = len(soft)
    if len(soft) > 2:
        errors.append(f"あいまいな言い方が{len(soft)}文あります（〜と思います／〜だそうです／〜かもしれません／〜でしょう）。読者は、自分で決められなくて調べています。調べて分かったことは「〜です」と言い切ってください。"
                      f"調べても言い切れない所だけ残し、言い切れない理由を同じ段落に書きます。例：{show(soft)}")
    if memo or len(hedge) > 1:
        errors.append(f"調べきれなかったことを本文に書いています（{len(hedge)}か所）。「確認できません」「判断できません」で終えず、公式に書かれていないなら「公式には書かれていません」と言い切り、"
                      f"読者が次に取る行動を書いてください。調査の限界や根拠の範囲は、本文ではなく作業票の不足欄に書きます。例：{show(hedge)}")
    return errors, stats


NOT_WRITTEN = re.compile(r"公式[^。]{0,16}(書かれて|記載されて|案内されて|載って)いません|公式[^。]{0,16}(記載|案内)(が|は)ありません")


def name_and_official_check(html, names, keyword, meta, official_urls):
    """長い正式名称の繰り返しと、「公式に書かれていない」という断言の裏づけを確かめる。"""
    errors = []
    text = strip_tags(html)
    alias = keyword.split()[0] if keyword.split() else ""
    for name in dict.fromkeys(norm(text_of(n)) for n in names):
        if alias and alias in name and len(name) >= len(alias) + 6 and text.count(name) > 4:
            errors.append(f"長い正式名称「{name}」が本文に{text.count(name)}回あります（4回まで）。導入文と、最初に説明する所で書けば足ります。"
                          f"見出しの直下は、検索する人の呼び名「{alias}」で書いてください。長い名前を毎回はさむと、結論が後ろへ押されて読みにくくなります")
    claims = [x + "。" for x in text.split("。") if NOT_WRITTEN.search(x + "。")]
    notes = [n for n in rows((meta or {}).get("not_in_official")) if len(norm(text_of(n.get("quote")))) >= 8]
    need = min(2, len(official_urls))
    loose = []
    for c in claims:
        hit = next((n for n in notes if norm(text_of(n["quote"])).rstrip("。") in c), None)
        seen = {text_of(u).split("#")[0].rstrip("/") for u in (hit or {}).get("checked", []) if is_url(u)} & official_urls if hit and isinstance(hit.get("checked"), list) else set()
        if not hit or len(seen) < need:
            loose.append(c)
    if loose:
        errors.append(f"「公式に書かれていない」と書いた文のうち、確かめた記録のないものが{len(loose)}個あります（{'／'.join('「' + c[-30:] + '」' for c in loose[:3])}）。"
                      f"書く前に公式ページを開いて探し、meta.json の not_in_official に、その文（quote）と、確かめた公式ページのURL（checked。リサーチの official にあるページを{need}つ以上）を書いてください。"
                      "公式に書かれていることを「書かれていない」と書くと、誤った記事になります")
    return errors


# 見出しの文に答えが入っているかを見る手がかり（数字、「〜は〜」「〜なら〜」、区切りの記号、言い切りの語）
ANSWER = re.compile(r"[0-9０-９]|は|なら|まで|のみ|だけ|不要|不可|無料|必要|できる|できない|できません|[:：｜→]")
ASKING = re.compile(r"[？?]$|とは$|(です|ます|の|る|い|た|ない|だ)か$|(どうする|どうなる|なに|何|どこ|いつ|いくら|なぜ|どれ|どっち|どちら)$")
# 見出しの直下の1文目に置かない書き出し（結論ではなく、前置きや質問）
OPENING = re.compile(r"[？?]。?$|でしょうか。$|(解説|紹介|説明|整理)(して(いき|み)?|し)ます。$|(見て|確認して|チェックして)(いき|み)ましょう。$|(次|以下)の(とおり|通り)です。$|について(です|お伝えします|まとめました)。$")
WIDE = str.maketrans("０１２３４５６７８９，．", "0123456789,.")


def heading_answers(html):
    """見出し（H2・H3）に結論が入っているか、直下200字以内に結論が書かれているかを確かめる。

    目次だけを読んでも答えが分かり、見出しの直下を読めば理由まで分かる記事にするため。
    """
    html = TALK_BLOCK.sub("", html)   # 会話の吹き出しは数えない。会話のすぐ下の本文が、結論から始まっていること
    heads = [(int(m.group(1)), strip_tags(m.group(2)), m.start(), m.end()) for m in re.finditer(r"<h([2-4])\b[^>]*>(.*?)</h\1>", html, flags=re.S | re.I)]
    empty, thin = [], []
    for i, (level, text, _, end) in enumerate(heads):
        if level > 3:
            continue
        if FAQ_HEAD.search(text) and len(text) <= 40:
            continue  # よくある質問の入れ物（「〇〇のよくある質問」）。中身はFAQブロックで作る
        bare = bool(re.fullmatch(r".{0,30}まとめ", text))  # 「まとめ」「〇〇の解約まとめ」
        part = re.split(r"[？?]", text)[-1] if re.search(r"[？?].{6,}$", text) else text  # 「質問？答え」の形は、答えの部分を見る
        if not bare and (ASKING.search(text) or not ANSWER.search(part)):
            empty.append(text)
        stop = heads[i + 1][2] if i + 1 < len(heads) else len(html)
        under = strip_tags(re.sub(r"<figcaption\b.*?</figcaption>", "", html[end:stop], flags=re.S | re.I))[:200]
        first = under.split("。")[0] + "。" if "。" in under else ""
        numbers = [n.replace(",", "") for n in re.findall(r"\d[\d,.]*\d|\d", text.translate(WIDE))]
        plain = under.translate(WIDE).replace(",", "")
        if len(under) < 12:
            thin.append(f"「{text[:18]}」：直下に本文がない（見出しのすぐ下に、結論の文を置く）")
        elif not first:
            thin.append(f"「{text[:18]}」：直下200字以内に、言い切った一文がない")
        elif OPENING.search(first):
            thin.append(f"「{text[:18]}」：直下が前置きや質問で始まっている（{first[-14:]}）")
        elif any(n not in plain for n in numbers):
            thin.append(f"「{text[:18]}」：見出しの数字（{'、'.join(n for n in numbers if n not in plain)[:20]}）が直下200字以内にない")
    errors = []
    if empty:
        errors.append(f"結論の入っていない見出しが{len(empty)}個あります（{'／'.join(t[:22] for t in empty[:4])}）。H2とH3は、質問や話題のままにせず、答えを入れてください"
                      "（例：「解約はいつまで？」→「解約は次回お届け予定日の10日前まで」、「解約方法」→「解約方法は電話のみ。受付は平日10〜18時」）。"
                      "目次だけを読んでも、検索した人が答えを得られるようにします。よくある質問は、見出しではなくFAQブロックで作ります")
    if thin:
        errors.append(f"見出しの直下200字以内に結論がない箇所が{len(thin)}個あります（{'／'.join(thin[:4])}）。見出しのすぐ下は、結論→理由→具体例や条件→結論・次の行動の順で書き、"
                      "見出しに入れた数字は直下でも書いてください。「ここでは〜を解説します」「〜を見ていきましょう」で始めません")
    return errors


def structure_check(html, meta=None):
    """見出しの階層を確かめる。H2は検索した人の大きな質問、H3はその答えを分けたもの。H4以降は基本作らない。

    見出しの数は決めない。見るのは、階層が使われているかどうかだけ。
    """
    meta = meta if isinstance(meta, dict) else {}
    html = TALK_BLOCK.sub("", html)
    heads = [(int(m.group(1)), strip_tags(m.group(2)), m.start(), m.end()) for m in re.finditer(r"<h([2-6])\b[^>]*>(.*?)</h\1>", html, flags=re.S | re.I)]
    errors, flags = [], []
    deep = [text for level, text, _, _ in heads if level >= 4]
    if deep:
        if len(text_of(meta.get("h4_reason"))) >= 8:
            flags.append(f"H4以降の見出し {len(deep)}個（理由：{text_of(meta['h4_reason'])[:40]}）")
        else:
            errors.append(f"H4以降の見出しが{len(deep)}個あります（{'、'.join(t[:16] for t in deep[:3])}）。見出しはH2とH3だけにし、それより細かい区切りは太字・番号リスト・表で示してください。"
                          "どうしても必要なときだけ、meta.json の h4_reason に理由を書けば進めます")
    sections = []  # (H2の文, その下のH3の数, その下の段落の字数)
    h2s = [h for h in heads if h[0] == 2]
    for i, (_, text, _, end) in enumerate(h2s):
        stop = h2s[i + 1][2] if i + 1 < len(h2s) else len(html)
        inner = html[end:stop]
        paragraphs = re.sub(r"<table\b.*?</table>|<ul\b.*?</ul>|<ol\b.*?</ol>|<dl\b.*?</dl>", "", inner, flags=re.S | re.I)
        chars = sum(len(strip_tags(p)) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", paragraphs, flags=re.S | re.I))
        sections.append((text, len(re.findall(r"<h3\b", inner, flags=re.I)), chars))
    lonely = [text for text, h3, _ in sections if h3 == 1]
    if lonely:
        errors.append(f"H3が1つだけのH2が{len(lonely)}個あります（{'、'.join(t[:18] for t in lonely[:3])}）。H3は、H2の答えを2つ以上に分けるときに使います。分けないなら、H3をやめて本文に書いてください")
    main = [x for x in sections if not re.search(r"まとめ|よくある質問|FAQ|Q&A|Q＆A", x[0], flags=re.I)]  # まとめと、よくある質問は数えない
    if len(main) >= 5 and not any(h3 for _, h3, _ in main):
        errors.append(f"H3が1つもなく、H2が{len(main)}個（まとめ・よくある質問を除く）並んでいます。H2は検索した人の大きな質問だけにし、場合分け（購入先・支払い方法・状況ごと）、手順のまとまり、"
                      "小さな疑問は、関係するH2の下のH3にまとめてください。条件の違いや小さな疑問を、H2で横に並べません")
    long = [(text, chars) for text, h3, chars in sections if h3 == 0 and chars > 800]
    if long:
        errors.append(f"本文が800字を超えるのにH3で区切っていないH2が{len(long)}個あります（{'、'.join(f'{t[:16]}：{c}字' for t, c in long[:3])}）。話題の切れ目でH3を2つ以上入れてください")
    return errors, flags, {"h2": len(h2s), "h3": sum(h3 for _, h3, _ in sections)}


KEY_VALUE = re.compile(r"\d{1,3}(?:,\d{3})+円|\d+円|\d+(?:日|週間|か月|ヶ月)前|\d{1,2}(?::\d{2}|時)|0\d{1,3}-\d{2,4}-\d{3,4}")   # 金額・期限・受付時間・電話番号
REPEAT_VALUE = re.compile(r"\d{1,3}(?:,\d{3})+円|\d+円|\d+(?:日|週間|か月|ヶ月)前|0\d{1,3}-\d{2,4}-\d{3,4}")
REPEAT_MAX = 7   # 同じ金額・期限・電話番号を書いてよい段落の数（表・見出しは数えない）。くどいと指摘された記事は8〜10、読める記事は7以下


def plain(value):
    """数字の照合用に、全角・半角、空白、桁区切り、波線の違いをならす。"""
    return re.sub(r"[\s,]", "", unicodedata.normalize("NFKC", text_of(value)))


def key_values(value):
    """文に出てくる、間違えると読者が困る値（金額・期限・受付時間・電話番号）。"""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text_of(value)))
    return list(dict.fromkeys(m.group(0) for m in KEY_VALUE.finditer(text)))


def source_check(fact):
    """公式の事実のうち、金額・期限・受付時間・電話番号を含むものは、公式の原文と、だれ・何の窓口についての記載かを求める。"""
    if text_of(fact.get("class")) not in ("official", "shop"):
        return ""
    values = key_values(fact.get("text"))
    if not values:
        return ""
    quote = plain(fact.get("source_quote"))
    if len(quote) < 8 or len(text_of(fact.get("applies_to"))) < 4:
        return ("source_quote に公式ページの一文をそのまま写し、applies_to に、だれ・何についての記載か（例：会員登録していない人の解約／後払いの問い合わせ先）を、"
                "ページの見出しと前後の文を読んで書いてください")
    digits = lambda v: re.findall(r"\d+", plain(v))
    have = re.findall(r"\d+", quote)
    lost = [v for v in values if (plain(v) not in quote if v.endswith("前") else any(n not in have for n in digits(v)))]   # 期限は「10日前」の形のまま、ほかは数字で照らす
    return f"source_quote の原文に、{'・'.join(lost[:3])} の数字がありません。その値が書いてある一文を写すか、text を原文に合わせてください" if lost else ""


def repeat_check(html):
    """同じ金額・期限・電話番号の説明を、記事の中で何度も繰り返していないか。"""
    body = re.sub(r"<script\b.*?</script>|<table\b.*?</table>|<h[1-6]\b.*?</h[1-6]>", "", html, flags=re.S | re.I)
    count = {}
    for m in re.finditer(r"<(p|li|dd)\b[^>]*>(.*?)</\1>", body, flags=re.S | re.I):
        for v in set(REPEAT_VALUE.findall(unicodedata.normalize("NFKC", strip_tags(m.group(2))))):
            count[v] = count.get(v, 0) + 1
    over = sorted(((n, v) for v, n in count.items() if n > REPEAT_MAX), reverse=True)
    if not over:
        return []
    return [f"同じ説明の繰り返しがあります（{'、'.join(f'「{v}」が{n}段落' for n, v in over[:3])}。{REPEAT_MAX}段落まで）。導入文・その話の見出し・まとめに残し、ほかの段落からは削ってください。"
            "削って字数が足りなくなったら、言い換えではなく、まだ答えていない疑問や実際につまずく点を足します"]


def depth_check(html, meta=None):
    """記事の厚み。字数、H3、本編のH2の分量、手順の番号つきリスト。数えられるものだけを見る（本人の指示：5,000〜8,000字、H2とH3の両方、本編を厚く）。"""
    meta = meta if isinstance(meta, dict) else {}
    errors, flags = [], []
    low, standard = LENGTH
    chars = len(strip_tags(html))
    if chars < low:
        errors.append(f"本文が{chars}字です。{low}字に届かない記事は通りません（標準は{standard:,}〜8,000字）。同じ人が次に調べる疑問（LSI・PAA）、状況別の答え（このパターンならこう）、"
                      "具体例、期間や金額の一覧を足してください。同じ内容の言い換えや一般論では増やしません")
    elif chars < standard:
        if len(text_of(meta.get("length_reason"))) >= 30:
            flags.append(f"本文{chars}字（標準の{standard:,}字未満。理由：{text_of(meta['length_reason'])[:50]}）")
        else:
            errors.append(f"本文が{chars}字です。標準は{standard:,}〜8,000字です。同じ人が次に調べる疑問（LSI・PAA）、状況別の答え、具体例、期間や金額の一覧を足してください（言い換えや一般論で増やさない）。"
                          "この字数で検索意図を満たせるときだけ、meta.json の length_reason に、答えた疑問と、足す話題がない根拠を30字以上で書けば進めます")
    body = TALK_BLOCK.sub("", html)
    heads = [(int(m.group(1)), strip_tags(m.group(2)), m.start(), m.end()) for m in re.finditer(r"<h([23])\b[^>]*>(.*?)</h\1>", body, flags=re.S | re.I)]
    h2s = [h for h in heads if h[0] == 2]
    main = []   # (H2の文, その下のH3の数, その下の本文の字数)。まとめ・よくある質問は数えない
    for i, (_, text, _, end) in enumerate(h2s):
        inner = body[end:h2s[i + 1][2] if i + 1 < len(h2s) else len(body)]
        if not NOT_MAIN.search(text):
            main.append((text, len(re.findall(r"<h3\b", inner, flags=re.I)), len(strip_tags(inner))))
    split = [m for m in main if m[1] >= 2]
    if H3_SHARE and main and not split:
        errors.append("H3で分けたH2が1つもありません。H2とH3の両方を使ってください。H2の答えを、場合分け（購入先・支払い方法・状況ごと）、手順のまとまり、関連する小さな疑問に分け、"
                      "その下のH3（1つのH2に2つ以上）にします")
    elif chars >= standard and len(split) < len(main) * H3_SHARE:
        errors.append(f"H3で分けたH2が、本編{len(main)}個のうち{len(split)}個です。半分以上のH2を、H3（1つのH2に2つ以上）で分けてください。H3にするのは、場合分け・手順のまとまり・関連する小さな疑問です")
    thin = [(text, n) for text, _, n in main if n < SECTION_MIN]
    if thin:
        errors.append(f"本文が{SECTION_MIN}字に届かない本編のH2が{len(thin)}個あります（{'、'.join(f'{t[:16]}：{n}字' for t, n in thin[:3])}）。結論→理由→具体例や条件→結論・次の行動の順で、"
                      "読んだ人が納得できる分量にしてください。よくある質問より、本編を厚くします。書くことがない見出しは、関係するH2のH3にまとめます")
    unordered = []
    for i, (level, text, _, end) in enumerate(heads):
        if not ORDERED.search(text) or NOT_MAIN.search(text):
            continue
        stop = next((h[2] for h in heads[i + 1:] if h[0] <= level), len(body))   # H2は次のH2まで、H3は次の見出しまで
        if not re.search(r"<ol\b", body[end:stop], flags=re.I):
            unordered.append(text)
    if unordered:
        errors.append(f"手順の見出しに、番号つきリストがありません（{'、'.join(t[:18] for t in unordered[:3])}）。手順は、文章で続けず、番号つきリスト（ol）で1つずつ書いてください")
    return errors, flags


CREDIT_LEAD = re.compile(r"(アイキャッチ|出典|画像の出典|写真の出典|図解の根拠|編集図解)")
CREDIT_NOTE = re.compile(r"出典(?:は|：|:|元)|引用元(?:は|：|:)")   # 文の途中から書いた出典（「バス区間の出典は…です」「…（出典：…）」）


def is_credit(text):
    """出典・画像の説明の段落か。"""
    return bool(CREDIT_LEAD.match(text) or CREDIT_NOTE.search(text))


def squash(value):
    """表記のゆれ（全角・半角、空白、中黒、ハイフン、大文字・小文字）をならす。"""
    return re.sub(r"[\s　・･\-‐‑–—―]", "", unicodedata.normalize("NFKC", text_of(value))).lower()


def main_terms(job, d):
    """この記事のメインの商標ワード（検索する人の呼び名）と、同じものとして扱う正式名称・通称。商標のないキーワードは空。"""
    res = json_file(Path(d) / "research.json", {})
    names = [text_of(n) for n in res.get("official_names", []) if text_of(n)] if isinstance(res.get("official_names"), list) else []
    lead = text_of(res.get("main_term"))
    if not lead:
        if len(text_of(res.get("main_term_none"))) >= 10:
            return []
        inside = sorted((n for n in names if len(squash(n)) >= 2 and squash(n) in squash(job["keyword"])), key=lambda n: -len(squash(n)))
        lead = inside[0] if inside else (job["keyword"].split() or [""])[0]   # 記録がない古い作業票は、キーワードから読む
    return [t for t in dict.fromkeys([lead] + names) if len(squash(t)) >= 2]


def brand_h2_check(job, d, html):
    """すべてのH2（まとめ・よくある質問も）に、メインの商標ワードが入っているか。"""
    terms = main_terms(job, d)
    missing = [h for h in h2_list(html) if not any(squash(t) in squash(h) for t in terms)] if terms else []
    if not missing:
        return []
    also = f"（「{'」「'.join(terms[1:3])}」でもよい）" if len(terms) > 1 else ""
    return [f"メインの商標ワード「{terms[0]}」が入っていないH2が{len(missing)}本あります（{'／'.join(h[:18] for h in missing[:4])}）。"
            f"H2には、まとめ・よくある質問も含めて、必ず「{terms[0]}」を入れてください{also}。頭に付けるだけにせず、結論の文の中に自然に入れます"
            f"（例：「解約は発送予定日の前日まで」→「{terms[0]}の解約は発送予定日の前日まで」、「よくある質問」→「{terms[0]}のよくある質問」）"]


def layout_check(html):
    """本文の並びを確かめる。出典は記事の一番最後。よくある質問は、まとめの前に自分のH2で置く。"""
    errors = []
    body = TALK_BLOCK.sub("", html)
    blocks = [(m.start(), m.group(1).lower(), strip_tags(m.group(2)).strip()) for m in re.finditer(r"<(p|figcaption)\b[^>]*>(.*?)</\1>", body, flags=re.S | re.I)]
    prose = [pos for pos, tag, text in blocks if tag == "p" and len(text) >= 20 and not is_credit(text)]
    early = [text for pos, tag, text in blocks if is_credit(text) and prose and pos < prose[-1]]
    if early:
        errors.append(f"出典や画像の説明が、本文の途中に{len(early)}か所あります（{early[0][:24]}…）。出典は、記事の一番最後にまとめて書いてください。"
                      "アイキャッチのすぐ下、画像のすぐ下、見出しの下には置きません。読者が知りたいのは答えで、出典ではありません")
    faq = FAQ_BLOCK.search(body)
    heads = [(strip_tags(m.group(1)).strip(), m.start()) for m in re.finditer(r"<h2\b[^>]*>(.*?)</h2>", body, flags=re.S | re.I)]
    if faq and heads:
        above = [t for t, pos in heads if pos < faq.start()]
        owner = above[-1] if above else ""
        closing = [pos for t, pos in heads if "まとめ" in t]
        if not (FAQ_HEAD.search(owner) and len(owner) <= 40) or (closing and closing[0] < faq.start()):
            errors.append(f"よくある質問のブロックが、{'H2「' + owner[:20] + '」の下' if owner else '最初のH2より前'}にあります。"
                          "まとめの前に、よくある質問だけのH2（例：「〇〇のよくある質問」。〇〇はメインの商標ワード）を置き、その下にFAQブロックを入れてください。まとめは、記事の最後のH2にします")
    return errors


def voice_samples(base):
    """本人が「この文章が読みやすい」と選んだ文体見本（保存したファイルと、記事のURL）。"""
    folder = Path(base) / "voice"
    files = sorted(str(p) for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []
    return files + [u for u in load_plan(base).get("voice_urls", []) if is_url(u)]


def research_rows(d, key):
    try:
        data = json.loads((d / "research.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return rows(data.get(key)) if isinstance(data, dict) else []


def coverage_asks(job, d):
    """本文が答えるべき問いの一覧。値は「理由を書けば扱わなくてよいか」。必須の条件だけは省けない。"""
    out = {text_of(q["q"]): True for q in research_rows(d, "reader_questions") if text_of(q.get("q"))}
    out.update({q: True for q in research_list(d, "paa")})
    out.update({t: True for t in required_topics(job["keyword"])})
    for c in research_rows(d, "conditions"):
        if text_of(c.get("text")):
            out[("【条件・必須】" if c.get("must") is True else "【条件・希望】") + text_of(c["text"])] = c.get("must") is not True
    for x in research_rows(d, "situations"):
        if text_of(x.get("who")):
            out["【状況】" + text_of(x["who"]) + "：" + text_of(x.get("wants"))] = False
    return out


def required_topics(keyword):
    return next((["【必須】" + t for t in topics] for pattern, topics in TOPICS if re.search(pattern, keyword)), [])


def main_sections(html):
    """まとめ・よくある質問を除いたH2と、その下の中身。"""
    h2s = [(strip_tags(m.group(1)), m.start(), m.end()) for m in re.finditer(r"<h2\b[^>]*>(.*?)</h2>", html, flags=re.S | re.I)]
    out = []
    for i, (text, _, end) in enumerate(h2s):
        if not NOT_MAIN.search(text):
            out.append((text, html[end:h2s[i + 1][1] if i + 1 < len(h2s) else len(html)]))
    return out


def talk_spots(html):
    """会話を置く見出しと、その持ち場の中身。まとめ・よくある質問を除くH2と、その下のH3が対象。

    H2の持ち場は、H2から最初のH3（なければ次のH2）まで。H3の持ち場は、次の見出しまで。
    """
    heads = [(int(m.group(1)), strip_tags(m.group(2)), m.start(), m.end()) for m in re.finditer(r"<h([23])\b[^>]*>(.*?)</h\1>", html, flags=re.S | re.I)]
    out, main = [], False
    for i, (level, text, _, end) in enumerate(heads):
        if level == 2:
            main = not NOT_MAIN.search(text)
        if main:
            out.append((level, text, html[end:heads[i + 1][2] if i + 1 < len(heads) else len(html)]))
    return out


SPEAKER_LEAD = re.compile(r"^\s*(?:【[^】]{1,14}】|［[^］]{1,14}］|[^\s：:「」。、！？!?（(]{1,14}\s*[：:])")


def talk_check(job, d, html, meta):
    """会話形式のサイト：見出し（H2・H3）ごとに、内容の最後に読者役→案内役の1往復があるか。読者役の言葉が、リサーチで分かった疑問に基づいているか。"""
    talk = job.get("talk")
    if not isinstance(talk, dict):
        return []
    errors, tidy = [], lambda x: re.sub(r"[\W_]+", "", strip_tags(text_of(x)))
    reader_name, guide_name = text_of(talk.get("reader")), text_of(talk.get("guide"))
    recorded = {strip_tags(text_of(r.get("heading") or r.get("h2") or r.get("h3"))): r for r in rows(meta.get("talk"))}
    known = [tidy(k) for k in coverage_asks(job, d)] + [tidy(x) for x in research_list(d, "lsi")]
    used = 0
    for level, text, inner in talk_spots(html):
        label = f"H{level}「{text[:18]}」"
        blocks = [m for m in TALK_BLOCK.finditer(inner)]
        used += len(blocks)
        if len(blocks) != 2:
            errors.append(f"{label}：会話の吹き出しが{len(blocks)}個です。この見出しの内容の最後に、読者役「{reader_name}」→案内役「{guide_name}」の順で、1往復（2個）だけ置いてください")
            continue
        if len(strip_tags(inner[:blocks[0].start()])) < 20:
            errors.append(f"{label}：見出しのすぐ下に会話があります。先に画像と結論の本文を置き、会話はその見出しの内容の最後に置いてください（見出し→画像→本文→会話→次の見出し）")
        after = re.sub(r"<a\b.*?</a>", "", inner[blocks[1].end():], flags=re.S | re.I)   # 会話のあとに置いてよいのは、リンク・ボタンだけ
        if len(strip_tags(after)) >= 10 or re.search(r"<img\b|<table\b", after, flags=re.I):
            errors.append(f"{label}：会話のあとに本文や画像が続いています。会話は、その見出しの内容の最後に置いてください（見出し→画像→本文→会話→次の見出し）")
        row = recorded.get(text)
        if row is None:
            errors.append(f"{label}：meta.json の talk に、この見出しの会話（heading・reader・guide・basis）の記録がありません")
            continue
        reader, guide, basis = text_of(row.get("reader")), text_of(row.get("guide")), tidy(row.get("basis"))
        if not 8 <= len(reader) <= TALK_MAX["reader"] or not 20 <= len(guide) <= TALK_MAX["guide"]:
            errors.append(f"{label}：読者役は8〜{TALK_MAX['reader']}字、案内役は20〜{TALK_MAX['guide']}字にしてください（いま読者役{len(reader)}字・案内役{len(guide)}字）。長い説明は本文に書きます")
        said = [x.strip() for x in re.split(r"(?<=[。！？!?♪])", guide) if x.strip()]
        if len(said) < 2 or not any(TALK_WARM.search(x.rstrip("。")) for x in said):
            errors.append(f"{label}：案内役「{guide_name}」の返事が、説明文と同じ調子です（{guide[:28]}…）。人格が出るように、ひとことで答える→読者の気持ちに一言寄り添う→具体的な答え→背中を押す一言、の流れで、"
                          "話しかける語尾（〜ですよ！／〜ですよね／〜してみてくださいね）で書いてください。会話の見本があれば、その温度にそろえます")
        named = [x for x in (strip_tags(blocks[0].group(0)), strip_tags(blocks[1].group(0)), reader, guide) if SPEAKER_LEAD.match(x)]
        if named:
            errors.append(f"{label}：吹き出しの中に、話す人の名前やコロンが入っています（{named[0][:14]}…）。吹き出しには、話す言葉だけを書いてください。"
                          f"「{reader_name}：」「{guide_name}：」のような名前・コロン・【名前】は入れません（だれの言葉かは、吹き出しの向きで分かります）")
        if tidy(reader) not in tidy(blocks[0].group(0)) or tidy(guide) not in tidy(blocks[1].group(0)):
            errors.append(f"{label}：本文の吹き出しが、meta.json の talk の記録（1つ目＝読者役、2つ目＝案内役）と合いません")
        if len(basis) < 5 or not any(basis in k or k in basis for k in known if len(k) >= 5):
            errors.append(f"{label}：読者役の言葉の根拠（basis）に、research.json にある疑問や語（reader_questions・paa・lsi・situations・conditions）を、そのまま書いてください。読者役は、調べて分かった疑問を話します（作った疑問を話させない）")
    extra = len(TALK_BLOCK.findall(html)) - used
    if extra:
        errors.append(f"導入文・まとめ・よくある質問に、会話の吹き出しが{extra}個あります。会話は、まとめ・よくある質問を除くH2とH3に1往復ずつだけ置きます")
    return errors


SWELL_BALLOON = re.compile(r"<!--\s*wp:loos/balloon\b(.*?)-->", re.S | re.I)
BALLOON_FIX = ('案内役のふきだしブロックに "balloonAlign":"right" を付け、読者役には付けません（例：<!-- wp:loos/balloon {"balloonAlign":"right"} -->）。'
               "本文のブロックを直して保存し直せば直ります（WordPressへのログインは要りません）")


def talk_sides(job, html):
    """SWELLのふきだしブロック：読者役は左、案内役は右。公開してから直す手戻りをなくすため、本文の段階で向きの設定を確かめる。"""
    if not isinstance(job.get("talk"), dict):
        return []
    reader_right = guide_left = 0
    for i, m in enumerate(TALK_BLOCK.finditer(html)):
        head = SWELL_BALLOON.match(m.group(0))
        if not head:
            continue   # SWELL以外のテーマは、向きの書き方がテーマごとに違う。公開ページで確かめる
        right = re.search(r'"balloonAlign"\s*:\s*"right"', head.group(1)) is not None
        reader_right += i % 2 == 0 and right
        guide_left += i % 2 == 1 and not right
    if reader_right or guide_left:
        return [f"会話の吹き出しの向きの設定が、決まり（読者役は左、案内役は右）と違います（右になっていない案内役{guide_left}個、右になっている読者役{reader_right}個）。{BALLOON_FIX}"]
    return []


def talk_decor(job, html):
    """案内役の返事に、装飾（赤太字・太字・マーカー）が入っているか。答えの語を、流し読みでも目に入るようにする。"""
    if not isinstance(job.get("talk"), dict):
        return []
    guides = [m.group(0) for i, m in enumerate(TALK_BLOCK.finditer(html)) if i % 2 == 1]
    plain = sum(1 for g in guides if not DECORATION.search(g))
    if guides and plain * 2 > len(guides):
        return [f"案内役の返事{len(guides)}個のうち{plain}個に、装飾がありません。返事の中の答えの語（できる・できない、金額、期限、押す場所）に、赤太字・太字・黄色マーカーのどれかを入れてください"]
    return []


SCAN_BLOCK = re.compile(r"<ul\b|<ol\b|<table\b|has-background|is-style-|swell-block-capbox|cap_box|has-border", re.I)


def intro_check(html, meta=None, decorated=False):
    """導入文（最初のH2より前）で、結論と、どんな人にどんな答えかが、読み込まなくても目に入るか。公式サイトへのリンクが最後にあるか。"""
    meta = meta if isinstance(meta, dict) else {}
    body = TALK_BLOCK.sub("", html)
    cut = re.search(r"<h2\b", body, flags=re.I)
    if not cut:
        return []
    errors, intro = [], body[:cut.start()]
    loose_part = re.sub(r"<(ul|ol|table|figure|dl)\b.*?</\1>", "", intro, flags=re.S | re.I)
    paras = [strip_tags(x).strip() for x in re.findall(r"<p\b[^>]*>(.*?)</p>", loose_part, flags=re.S | re.I)]
    long = [p for p in paras if len(p) > 120]
    if long:
        errors.append(f"導入文に、120字を超える段落が{len(long)}個あります（{long[0][:20]}…：{len(long[0])}字）。文章のかたまりは、忙しい読者に読まれません。"
                      "1〜2文の短い段落に分け、条件や選択肢は箇条書きか表にしてください")
    if sum(len(p) for p in paras) > 600:
        errors.append(f"導入文の文章が{sum(len(p) for p in paras)}字あります。300〜500字を目安に、600字までにしてください。細かい説明は、見出しの下に書きます")
    skip = len(text_of(meta.get("intro_link_skip"))) >= 10
    links = list(re.finditer(r"<a\b[^>]*href=[\"'](?:https?://|AFF_LINK)[^>]*>.*?</a>", intro, flags=re.S | re.I))
    if not links and not skip:
        errors.append("導入文に、公式サイトへのリンクがありません。読者は、迷いが消えたら公式サイトで申し込み・購入・手続きをしたい人です。"
                      "公式サイト（申し込み・購入・手続き・アプリのダウンロードのページ。広告リンクがあればそのリンク）へのテキストリンクを、導入文の一番最後に置いてください。"
                      "開くページが本当にないキーワードだけ、meta.json の intro_link_skip に理由を書けば進めます")
    elif links and not skip and len(strip_tags(intro[links[-1].end():]).strip()) >= 30:
        errors.append("公式サイトへのリンクが、導入文の途中にあります。読者は、答えに納得してから公式サイトへ進みます。リンクは、導入文の一番最後に置いてください")
    if not SCAN_BLOCK.search(intro):
        errors.append("導入文が文章だけです。どんな人にどんな答えかを、囲み・箇条書き・表のどれかにして、自分はどれに当てはまるかが、流し読みでも目に入る形にしてください")
    if decorated and not DECORATION.search(intro):
        errors.append("導入文の結論に、装飾がありません。一番知りたい答えの一文を、赤太字か黄色マーカーで目立たせてください")
    return errors


BOX_LINE = re.compile(r"has-border|-border0\d|cap_box|swell-block-capbox|is-style-(border|kakko|big_kakko|dent_box|emboss_box|stitch)", re.I)
BORDER_STYLE = re.compile(r"border(?!-radius)(-[a-z]+)*\s*:", re.I)
NOT_BODY = re.compile(r"swell-block-faq|swell-block-balloon|c-balloon|p-toc|swell-block-step|faq_", re.I)
VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "col", "area", "base", "embed", "param", "track"}


def text_color(tag, cls, style):
    """文字の色。赤なら red、赤以外の色なら other、色なし・判定できないときは空。"""
    if tag not in ("span", "mark", "font"):
        return ""
    m = re.search(r"(?<![-\w])color\s*:\s*([^;\"']+)", style or "", flags=re.I)
    if m:
        value = m.group(1).strip().lower()
        hexa = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", value)
        if hexa:
            h = hexa.group(1)
            h = "".join(c * 2 for c in h) if len(h) == 3 else h
            r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
            if max(r, g, b) - min(r, g, b) < 50:
                return ""                    # 黒・灰色は、色の強調に数えない
            return "red" if r >= 170 and g <= 110 and b <= 130 else "other"
        return "red" if "deep01" in value or value == "red" else ""
    if re.search(r"has-(swl-deep-01|vivid-red|red)-color", cls or ""):
        return "red"
    if re.search(r"has-swl-deep-0[2-4]-color|has-(vivid-cyan-blue|vivid-green-cyan|luminous-vivid-orange|vivid-purple)-color", cls or ""):
        return "other"
    return ""


class DecorCount(HTMLParser):
    """装飾の使い方を数える（リストの囲み、強調の組み合わせ、囲みの数、外部リンクの開き方、段落の途中の改行）。"""

    def __init__(self, host=""):
        super().__init__(convert_charrefs=True)
        self.host, self.stack, self.thin = host, [], []
        self.lists = self.unboxed = self.breaks = self.boxes = self.emph = self.other_marker = self.other_color = self.same_tab = 0

    def outside(self):
        return any(NOT_BODY.search(x["cls"]) or x["tag"] in ("table", "dl") for x in self.stack)

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        cls, style = a.get("class", ""), a.get("style", "")
        if tag == "br":
            self.breaks += any(x["tag"] == "p" for x in self.stack) and not self.outside()
            return
        if tag in VOID_TAGS:
            return
        lined = bool(BOX_LINE.search(cls) or BORDER_STYLE.search(style))
        if tag in ("ul", "ol") and not self.outside() and not any(x["tag"] in ("ul", "ol") for x in self.stack):
            self.lists += 1
            self.unboxed += not (lined or any(x["lined"] for x in self.stack))
        if lined or (tag in ("div", "p") and re.search(r"has-background|is-style-", cls)):
            self.boxes += 1
        if tag in ("strong", "b"):
            self.emph += 1
            for x in self.stack:
                x["bold"] = True
        mark = tag == "mark" or bool(re.search(r"swl-marker|\bmark_\w+", cls))
        color = text_color(tag, cls, style)
        self.emph += bool(mark or color)
        self.other_marker += bool(re.search(r"\bmark_(orange|green|blue|pink|red)", cls))
        self.other_color += color == "other"
        if tag == "a":
            href, target = a.get("href", ""), a.get("target", "")
            there = re.sub(r"^www\.", "", host_of(href)) if re.match(r"https?://", href) else ""
            self.same_tab += bool(there and self.host and there != self.host and target != "_blank")
        self.stack.append({"tag": tag, "cls": cls, "lined": lined, "bold": False, "need": bool(mark or color), "text": ""})

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                node = self.stack[i]
                del self.stack[i:]
                if node["need"] and not node["bold"] and not any(x["tag"] in ("strong", "b") for x in self.stack):
                    self.thin.append(node["text"].strip()[:12])
                return

    def handle_data(self, data):
        for x in self.stack:
            if x["need"] and len(x["text"]) < 12:
                x["text"] += data


def decor_count(html, host=""):
    c = DecorCount(host)
    c.feed(html)
    c.close()
    return c


def decor_check(job, html):
    """装飾の決まり。文字の強調は、太字・赤文字＋太字・黄色マーカー＋太字の3つ。リストは線で囲う。1つのH2に強調と囲みを1つ以上。外部リンクは新しいタブ。段落の途中で改行しない。"""
    errors = []
    host = re.sub(r"^www\.", "", re.sub(r":\d+$", "", host_of(job.get("site_url"))))
    whole = decor_count(html, host)
    plain = re.sub(r"<!-- wp:loos/faq.*?<!-- /wp:loos/faq -->", "", TALK_BLOCK.sub("", html), flags=re.S)
    body = decor_count(plain, host)
    if whole.thin:
        errors.append(f"赤い文字・黄色マーカーが太字になっていない所が{len(whole.thin)}か所あります（{'／'.join('「' + t + '…」' for t in whole.thin[:3])}）。"
                      "文字の強調は、太字、赤文字＋太字、黄色マーカー＋太字の3つだけを使います")
    if whole.other_marker or whole.other_color:
        errors.append(f"決めた色以外の装飾があります（黄色以外のマーカー{whole.other_marker}か所、赤以外の色文字{whole.other_color}か所）。文字の強調は、太字、赤文字＋太字、黄色マーカー＋太字の3つだけを使います")
    if body.unboxed:
        errors.append(f"線で囲っていないリストが{body.unboxed}個あります（リストは全部で{body.lists}個）。箇条書き・番号つきリストは、枠線のある囲み（テーマのボックスや、枠線を付けたグループ）で囲ってください")
    if body.breaks:
        errors.append(f"段落の途中の改行（br）が{body.breaks}か所あります。文は途中で改行せず、話の区切りで段落を分けてください")
    if whole.same_tab:
        errors.append(f"外部サイトへのリンク{whole.same_tab}本が、同じタブで開く設定です。公式サイトや引用元など外部へのリンクは、新しいタブで開く設定（target=\"_blank\"）にしてください")
    for text, inner in main_sections(plain):
        sec = decor_count(inner, host)
        lack = [name for name, n in (("文字の強調", sec.emph), ("囲み", sec.boxes)) if not n]
        if lack:
            errors.append(f"H2「{text[:18]}」：{'と'.join(lack)}がありません。1つのH2の中に、文字の強調（太字・赤文字＋太字・黄色マーカー＋太字）と、"
                          "囲み（リストを線で囲う、注意事項を薄い黄色の囲みに入れる、など）を、1つ以上ずつ入れてください")
    return errors


def jump_check(html):
    """ページ内リンク：読みたい所へすぐ飛べるか。導入文からと、本文の途中・最後からの両方に置く。"""
    cut = re.search(r"<h2\b", html, flags=re.I)
    if not cut or len(re.findall(r"<h2\b", html, flags=re.I)) < 2:
        return []
    errors, ids = [], set(re.findall(r"\bid=[\"']([^\"']+)[\"']", html))
    links = [(m.start(), m.group(1)) for m in re.finditer(r"<a\b[^>]*href=[\"']#([^\"']+)[\"']", html, flags=re.I)]
    broken = sorted({t for _, t in links if t not in ids})
    if broken:
        errors.append(f"ページ内リンクの行き先がありません（#{'、#'.join(broken[:4])}）。行き先の見出しに、同じ名前の id（アンカー。英数字）を付けてください")
    top = [t for pos, t in links if t in ids and pos < cut.start()]
    rest = [t for pos, t in links if t in ids and pos >= cut.start()]
    if len(top) < 2 or len(rest) < 2:
        errors.append(f"ページ内リンクが足りません（導入文に{len(top)}本、本文の途中〜最後に{len(rest)}本）。見出しに英数字の id（アンカー）を付け、導入文の「この記事でわかること」から各見出しへ2本以上、"
                      "本文の途中やまとめから関係する見出しへ2本以上、読者が読みたい所へすぐ飛べるリンクを入れてください")
    return errors


def research_list(d, key):
    """research.json の lsi・paa（文字の一覧）を読む。"""
    try:
        data = json.loads((d / "research.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [text_of(x) for x in data.get(key, []) if text_of(x)] if isinstance(data, dict) and isinstance(data.get(key), list) else []
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")


def style_dir(base, floor):
    """サイトごとのデザイン見本（本人が選んだ画像）の置き場所。"""
    return Path(base) / "style" / re.sub(r"[^\w-]", "_", floor)


def style_folder(base, floor):
    """いま使われるデザイン見本の置き場所。サイトごとの見本がなければ、どのサイトにも使う共通の見本（style/_common）。"""
    for folder in (style_dir(base, floor), Path(base) / "style" / "_common"):
        if folder.is_dir() and any(p.suffix.lower() in IMAGE_EXT for p in folder.iterdir()):
            return folder
    return style_dir(base, floor)


def style_samples(base, floor):
    folder = style_folder(base, floor)
    return sorted(p.name for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXT) if folder.is_dir() else []


def body_size(job):
    size = job.get("body_size")
    return tuple(size) if isinstance(size, list) and len(size) == 2 and all(isinstance(x, int) and x > 0 for x in size) else BODY_SIZE


def headings(html):
    return [strip_tags(x) for x in re.findall(r"<h[23]\b[^>]*>(.*?)</h[23]>", html, flags=re.I | re.S)]
YOUTUBE = re.compile(r"^https?://((www|m)\.)?(youtube\.com/(watch\?(.*&)?v=|shorts/)|youtu\.be/)([\w-]{6,})")
CHIEBUKURO = re.compile(r"^https?://([\w-]+\.)*chiebukuro\.yahoo\.co\.jp/\S+")
URL = re.compile(r"^https?://[^\s/]+\.[^\s/]+")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{8,18}[a-z0-9]$")
DATE_IN_SLUG = re.compile(r"(19|20)\d{2}")
INSPECTION_CHECKS = {"facts": "価格・期限・条件・固有名詞・リンクを、事実表と公式ページで照合した",
                     "duplicate": "同じ検索意図の公開・下書き・予約・制作中の記事がない",
                     "images": "アイキャッチと全H2の画像を実際に開き、本文との一致・寸法・設置を確認した。文字とアイコンだけの画像がなく、公式の絵（写真・ロゴ・画面）が本文に載っている",
                     "display": "下書きのスマホ表示とPC表示（表・ボタン・画像）が崩れていない",
                     "links": "リンク切れ・仮リンク・作業メモ・画像依頼の目印が残っていない",
                     "category": "カテゴリーが記事の主題に合っている（合わないカテゴリーに入っていたら、合うものへ直した。サイトになければ足した）",
                     "permission": "公開の委任（フロアのpermissions）が対象・操作・条件を満たす",
                     "next_check": "次回の鮮度確認、期間限定情報の期限対応、公開3〜4週間後の検索語の確認（記事が答えていない条件の追記）が台帳にある"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def swap_in(path, text):
    """一時ファイルに書いてから入れ替える。複数の担当が同時に同じファイルを書いても、途中まで書けたファイルを残さない。"""
    tmp = Path(f"{path}.{os.getpid()}-{os.urandom(3).hex()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def write_json(path, data):
    swap_in(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


_locks = threading.local()


@contextlib.contextmanager
def locked(base):
    """同じ保存先のコマンドを直列化する。復元で保存先が入れ替わっても鍵は動かさない。
    生成中・人の確認中は保持しない。別マシンの複製には効かないので、書き手は正本1か所に限る。"""
    root = Path(base).expanduser().resolve()
    key = (os.getpid(), root)
    held = _locks.held = getattr(_locks, "held", set())
    if key in held:
        yield
        return
    try:
        import fcntl
        root.parent.mkdir(parents=True, exist_ok=True)
        fh = (root.parent / f".{root.name}.office.lock").open("a")
    except (ImportError, OSError) as exc:
        sys.exit(f"保存先をロックできないため変更しません：{exc}")
    with fh:
        deadline = time.monotonic() + 90
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    sys.exit("保存先は別の処理が使用中です。書き込まず、次回の起動で再確認します")
                time.sleep(0.05)
            except OSError as exc:
                sys.exit(f"保存先をロックできないため変更しません：{exc}")
        held.add(key)
        try:
            yield
        finally:
            held.remove(key)


def read_json(path, errors, label):
    path = Path(path)
    if not path.is_file():
        errors.append(f"{label}（{path.name}）がありません")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        errors.append(f"{path.name} をJSONとして読めません：{exc}")
        return None
    if isinstance(data, dict) and data.get("is_template") is not False:
        errors.append(f"{path.name} がひな形のままです。記入して is_template を false にしてください")
        return None
    return data


def text_of(value):
    return value.strip() if isinstance(value, str) else ""


def is_url(value):
    return bool(URL.match(text_of(value)))


def rows(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def host_of(url):
    return re.sub(r"^https?://", "", text_of(url)).split("/")[0].split("?")[0].lower()


def permit_seal(p):
    """許可証の合い印。サイトの関所（templates/wordpress/ai-office-gate.php）と同じ並びで計算する。写し間違いを見分けるためのもので、暗号の鍵ではない。"""
    parts = ["ai-office-gate-v1", p["job_id"], str(p["post_id"]), p["host"], p["article_sha256"], p["issued_at"], ",".join(p["passes"]), p["build"]]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def permit_encode(p):
    # ASCIIだけのJSONにする。こうすると許可証に「--」が現れず、本文のコメント（<!-- … -->）に入れても、WordPressの掃除（kses）で形が変わらない。
    data = json.dumps(dict(p, seal=permit_seal(p)), ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return "aio1." + base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def permit_comment(token):
    """本文の末尾に入れる形の許可証。どの接続（WordPress.com連携・REST API・中継）でも使え、公開のときに関所が取り除く。"""
    return f"<!-- aio-permit:{token} -->"


def permit_token(job, d):
    """検品に合格した版の「公開の許可証」を作る。戻り値は（許可証, 出せない理由, 投稿ID）。"""
    if job.get("publish_mode") == "draft_only" or job.get("state") == "held" or job.get("stage") == "done" or job.get("pending_publish"):
        return "", "下書き限定・保留・完了・予約済みの記事には許可証を出せません", None
    live = {p["stage"]: p for p in job["passes"] if not p.get("superseded")}
    missing = [LABELS[x] for x in STAGES[:-1] if x not in live]
    if missing:
        return "", "まだ合格していない工程があります（" + "、".join(missing) + "）。許可証は、検品に合格してから出せます", None
    final = Path(d) / "article_final.html"
    if not final.is_file() or live["inspect"].get("article_sha256") != sha(final):
        return "", "検品に合格した後で article_final.html が変わっています。変更した版でもう一度検品してください", None
    post_id = live["draft"].get("summary", {}).get("post_id")
    host = re.sub(r"^www\.", "", re.sub(r":\d+$", "", host_of(job.get("site_url"))))
    if not isinstance(post_id, int) or isinstance(post_id, bool) or not host:
        return "", "作業票に、サイトのURL（start の --site）か、下書き保存した投稿のIDがありません", None
    p = {"v": 1, "job_id": job["job_id"], "post_id": post_id, "host": host, "article_sha256": live["inspect"]["article_sha256"],
         "issued_at": now(), "passes": STAGES[:-1], "build": BUILD}
    return permit_encode(p), "", post_id


def shortfall_ok(s, zero):
    """件数が目標に届かないときの記録。理由と試した方法があれば進める（止めない）。"""
    if not isinstance(s, dict) or len(text_of(s.get("reason"))) < 8:
        return False
    tried = [t for t in s.get("tried", []) if text_of(t)] if isinstance(s.get("tried"), list) else []
    return len(tried) >= (2 if zero else 1)


def video_blocked(item):
    """動画のページそのものを開けなかった記録（出たエラーと、試した方法2つ以上）。読んだことにはしない。"""
    tried = {norm(text_of(t)) for t in item.get("tried", []) if text_of(t)} if isinstance(item.get("tried"), list) else set()
    return item.get("opened") is False and len(text_of(item.get("note"))) >= 8 and len(tried) >= 2


def other_voices(r):
    """YouTube・知恵袋以外の場所で見つけた、出どころと内容のある声。"""
    return {text_of(x.get("url")).split("#")[0].rstrip("/") for x in rows(r.get("other_voices")) if is_url(x.get("url")) and text_of(x.get("source"))
            and len(text_of(x.get("finding"))) >= 8 and not re.search(r"youtube\.com|youtu\.be|chiebukuro\.yahoo", text_of(x.get("url")))}


def voices_replace(r):
    """動画を開けない分を、ほかの場所の声で補えているか。"""
    return len(other_voices(r)) >= 3


def search_gap(s, names, listed, label):
    """一覧が目標に届かないときの、検索した語の記録。キーワードそのままの検索だけで「なかった」にしない。"""
    queries, found = [], []
    for row in rows(s.get("searches") if isinstance(s, dict) else None):
        q, n = norm(text_of(row.get("query"))), row.get("found")
        counted = isinstance(n, int) and not isinstance(n, bool) and n >= 0
        if q and q not in queries and (counted or (n is None and len(text_of(row.get("blocked"))) >= 8)):
            queries.append(q)
            found.append((n if counted else 0, text_of(row["query"])))
    if len(queries) < 3 or not any(q in [norm(n) for n in names] for q in queries):
        return (f"{label}：キーワードそのままの検索だけで終わりにしないでください。shortfall.searches に、検索した語を3つ以上（うち1つは正式名称だけ。"
                "ほかは正式名称＋口コミ・評判・定期・返金など）と、語ごとの関係のある結果の件数（found。開けなかった語は found を null にして blocked に理由）を書いてください。上司が同じ語で検索して確かめます")
    top = max(found)
    if top[0] > listed:
        return f"{label}：「{top[1]}」で関係のある結果が{top[0]}件あったと記録しているのに、一覧は{listed}件です。見えたものは一覧（listed）に入れてください"
    return None


def strip_tags(html):
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    return re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", html))


def h2_list(html):
    return [strip_tags(m) for m in re.findall(r"<h2\b[^>]*>(.*?)</h2>", html, flags=re.S | re.I)]


FAQ_HEAD = re.compile(r"よくある質問|FAQ|Q\s*[&＆]\s*A", re.I)


def pictured_h2(html):
    """画像を置くH2。よくある質問の入れ物のH2には、画像を作らない。"""
    return [h for h in h2_list(html) if not FAQ_HEAD.search(h)]


def image_size(path):
    """PNG・JPEG・WebPの実寸を読む。読めなければNone。"""
    try:
        b = Path(path).read_bytes()
    except OSError:
        return None
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return struct.unpack(">II", b[16:24])
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF:
                i += 1
                continue
            marker = b[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", b[i + 5:i + 9])
                return (w, h)
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
        return None
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and len(b) >= 30:
        kind = b[12:16]
        if kind == b"VP8X":
            return (1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little"))
        if kind == b"VP8 ":
            w, h = struct.unpack("<HH", b[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
        if kind == b"VP8L":
            n = int.from_bytes(b[21:25], "little")
            return ((n & 0x3FFF) + 1, ((n >> 14) & 0x3FFF) + 1)
    return None


def run_check(script, args, out_path, errors, label):
    """記事原本の検品スクリプトを実行する。errorsが残る間は合格にしない。"""
    if not script.is_file():
        errors.append(f"{label}の検品スクリプトが見つかりません：{script}")
        return None
    proc = subprocess.run([sys.executable, str(script)] + args, capture_output=True, text=True)
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        errors.append(f"{label}の検品スクリプトを実行できませんでした：{(proc.stderr or proc.stdout).strip()[:200]}")
        return None
    out_path.parent.mkdir(exist_ok=True)
    write_json(out_path, result)
    for e in result.get("errors", []):
        errors.append(f"{label}：{e}")
    return result


# ---------- できごとの記録と進行ボード ----------

def log(job, kind, stage=None, **fields):
    """作業票が自分で残す記録。担当や上司の自己申告ではなく、コマンドを実行した結果だけを書く。"""
    event = {"at": now(), "kind": kind, "stage": stage or job.get("stage")}
    event.update({k: v for k, v in fields.items() if v not in (None, "", [], {})})
    job.setdefault("events", []).append(event)


def review_views(d):
    """上司が記入した確認の記録（reviews/）を、進行ボードに出せる形にする。本人が同じURLを開いて確かめられるようにする。"""
    out = []
    if d is None:
        return out
    for st in SUPERVISED:
        for path in sorted((Path(d) / "reviews").glob(f"{st}*.json")):
            try:
                rev = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(rev, dict) or rev.get("is_template") is not False:
                continue
            checks = []
            for i in rows(rev.get("items")):
                target = text_of(i.get("url")) or text_of(i.get("file")) or (f"質問「{text_of(i.get('question'))}」" if i.get("question") else "") or (f"事実 {text_of(i.get('fact_id'))}：{text_of(i.get('fact'))}" if i.get("fact_id") else f"H2「{text_of(i.get('h2'))}」")
                saw = text_of(i.get("seen")) or text_of(i.get("quote")) or text_of(i.get("note"))
                if isinstance(i.get("found"), int) and not isinstance(i.get("found"), bool):
                    saw += f"（上司が見た件数 {i['found']}件）"
                checks.append({"kind": text_of(i.get("kind")), "target": target[:300], "claim": text_of(i.get("claim"))[:200], "saw": saw[:300],
                               "opened": i.get("opened") if isinstance(i.get("opened"), bool) else None, "match": i.get("match") if isinstance(i.get("match"), bool) else None})
            for q in rows(rev.get("questions")):
                checks.append({"kind": "前回の指摘の確認" if q.get("recheck") else "質問・引き継ぎ（×でも差し戻さない）" if q.get("soft") else "質問",
                               "target": text_of(q.get("q"))[:200], "claim": "", "saw": (text_of(q.get("quote")) or text_of(q.get("note")))[:300],
                               "opened": None, "match": q.get("answer") if isinstance(q.get("answer"), bool) else None})
            out.append({"stage": st, "label": LABELS[st], "returned": "-returned-" in path.name, "verdict": text_of(rev.get("verdict")),
                        "supervisor": text_of(rev.get("supervisor_run_id")), "checks": checks})
    return out


OPENERS = ("start", "pass", "fail", "review_return", "inspect_return", "self_return", "resume", "scheduled")
BACK_KINDS = ("inspect_return", "self_return")
HOLD_KINDS = {"retry": "次の起動で見直す", "owner": "本人待ち"}
# 決まりで答えが出ていること。本人に聞かずに進める
SETTLED = re.compile(r"公式素材|素材の(?:指定|許可|判断|可否)|(?:図解|イラスト).{0,10}(?:許可|判断|可否|指定)|オリジナル(?:の)?図解|ロゴ.{0,10}(?:許可|指定|判断)|(?:縦|横)(?:長|画像).{0,14}(?:作り直|判断|許可)")
SETTLED_IMAGE = re.compile(r"公式素材|公式(?:の)?(?:画像|撮影|写真)|真正素材|素材|ロゴ|パッケージ|商品写真|見本|候補|再生成|各\s*\d+\s*回|一致")
IMAGE_NOTE = ("画像の工程は、素材が合わないことを理由に保留にしません。ロゴ・画面は、公式と並べて見た目で確かめます（つづり・色・形が同じに見えれば合格。ピクセル単位の一致は求めません）。"
              "崩れた画像は、作り直し（1回まで）か、すぐの切り替えで進めます。文字だけの画像にはせず、"
              "その見出しを公式の画像そのまま（made を official）にするか、本物のロゴ・画面を貼り付けて（made を pasted と paste_reason）進めます。")
SETTLED_NOTE = ("公式素材の使用は、本人が許可済みです（キャラクター・人物が写った公式の画像を、そのまま載せることも含む）。公式と同じに出せないロゴは、本人に聞かずに、"
                "公式の画像をそのまま載せるか、本物のロゴを貼り付けて進めます。画像の寸法は、フロアの設定（標準はアイキャッチも本文も1200×630）どおりに作り直します。")
DROP_KINDS = {"duplicate": "同じ検索意図の記事がある", "evidence": "根拠が足りない", "other": "そのほか"}


def hold_label(job):
    kind = job.get("hold_kind") or "retry"
    if kind == "dropped":
        return "dropped", f"見送り（{DROP_KINDS.get(job.get('drop_kind'), DROP_KINDS['other'])}）"
    return "held", f"保留（{HOLD_KINDS.get(kind, HOLD_KINDS['retry'])}）"


PHASES = {"working": {"waiting": "受け取り待ち", "taken": "受け取った（未着手）", "doing": "作業中"},
          "redo": {"waiting": "やり直し：受け取り待ち", "taken": "やり直し：受け取った（未着手）", "doing": "やり直し中"}}


def current_take(job, role=""):
    """秒が同じでも、受け取りの後に保留・再開・合格したら旧担当は無効。"""
    if job.get("state") == "held" or job.get("stage") == "done":
        return None
    for event in reversed(job.get("events", [])):
        kind = event.get("kind")
        if kind in ("hold", "drop", "resume", "done"):
            return None
        if role == "shots":
            if kind == "side_pass" or event.get("back") == "research":
                return None
            if kind == "side_take":
                return event
        elif kind in OPENERS or (role == "supervisor" and kind == "review_wait"):
            return None
        elif kind == "take" and event.get("stage") == job["stage"] and text_of(event.get("role")) == role:
            return event
    return None


def last_save_minutes(d):
    """成果物の最後の保存から何分たったか（job.json は数えない）。確かめられないときは 0（＝いま保存されたものとして扱う）。"""
    try:
        newest = max((x.stat().st_mtime for x in Path(d).rglob("*") if x.is_file() and x.name != "job.json"), default=0)
    except OSError:
        return 0
    return max(0, int((time.time() - newest) // 60)) if newest else 0


def saved_since(d, at):
    """受け取りのあとに、成果物が保存されたか（job.json は数えない）。確かめられないときは、保存されたものとして扱う。"""
    try:
        took = datetime.fromisoformat(at).timestamp()
        # 受け取りと同時に作業票が置くひな形は数えない（受け取りから90秒より後の保存だけを見る）
        return any(x.stat().st_mtime > took + 90 for x in Path(d).rglob("*") if x.is_file() and x.name != "job.json")
    except (TypeError, ValueError, OSError):
        return True


def check_take(job, run, role, previous, early=False):
    """旧担当の終了確認後に限り、そのIDを明示して引き継ぐ。時間経過だけでは奪わない。

    early：前の実行が、保存できない環境などで何も保存せずに終了したと確かめたとき。時間の目安を待たずに引き継ぐ。"""
    active = current_take(job, role)
    if active and run == active["run_id"]:
        return False
    if any(e.get("replaces") == run for e in job.get("events", [])):
        sys.exit("この実行IDは引き継ぎ済みです。成果物を変更せず終了します")
    if previous and (not active or active["run_id"] != previous):
        sys.exit("引き継ぎの対象が変わりました。正本で現在の担当を確認してください")
    if active:
        limit = TIME_LIMIT[{"shots": "shots", "supervisor": "review"}.get(role, job["stage"])]
        if not previous or (minutes_since(active["at"]) < limit and not early):
            sys.exit(f"受け取り済みです（実行 {active['run_id']}）。重ねて作業しません。{limit}分を超えて today に［引き継ぎ］が出たら、--takeover-from <前の実行ID> を付けて引き継ぎます"
                     f"（受け取りから{AUTO_TAKEOVER}分を超え、保存も止まっていれば、付けなくても引き継がれます。前の実行が動いているかを確かめられなくても、待ち続けません）。"
                     f"前の実行が終了したと確かめたとき（提出の前に担当が返ってきた・保存できない環境だった）は、--prev-ended <終了した理由> を足すと、時間を待たずに引き継げます（保存が{EARLY_QUIET}分以上止まっていること。下書き・公開の工程は除く）")
    return True


def check_submitter(job, run, worker):
    producing = current_take(job)
    checking = current_take(job, "supervisor")
    if producing and (worker if worker and supervised(job) and job["stage"] in SUPERVISED else run) != producing["run_id"]:
        sys.exit("現在の担当の実行IDと一致しません。古い担当は提出せず終了します")
    if checking and checking["run_id"] != run:
        sys.exit("別の確認担当が受け取り済みです。重ねて提出しません")
    # 古いスクリプトで、next を一度も使わなかった票だけは従来の submit も受ける。
    if not producing and any(e.get("kind") == "take" and not e.get("role") for e in job.get("events", [])):
        sys.exit("担当が変わったか、工程が開き直されました。next --run-id で受け取ってから提出してください")
    if any(e.get("replaces") == run for e in job.get("events", [])):
        sys.exit("前の実行から担当が交代しました。古い実行は提出しません")


def handoff(job, d=None):
    """いまの工程が、担当に受け取られたか・着手されたかを読み取る。自己申告は使わない。
    受け取り＝担当が実行IDを付けて next を実行した記録。着手＝その工程が開いたあとに、作業票のフォルダの保存ファイルが動いた跡。"""
    events = job.get("events") or []
    start = next((e for e in reversed(events) if e.get("kind") in OPENERS), {})
    opened = start.get("at") or job.get("created_at") or ""
    take = current_take(job)
    out = {"opened_at": opened, "take_at": (take or {}).get("at", ""), "take_run": text_of((take or {}).get("run_id")), "take_model": text_of((take or {}).get("model")), "begun_at": "", "moved_at": ""}
    if not d or not opened:
        return out
    try:
        floor_ts, times = datetime.fromisoformat(opened).timestamp() + 5, []  # 工程が開いた瞬間に作業票が置くひな形は数えない
        for path in Path(d).rglob("*"):
            rel = path.relative_to(d).parts
            if job.get("stage") in ("write", "finish") and (path.name == "shots.json" or (rel[0] == "images" and path.name.startswith("shot-"))):
                continue  # 撮る係が同時に撮っているスクリーンショットは、書く係の着手に数えない
            if path.is_file() and rel[0] != "reviews" and path.name not in ("job.json", "permit.txt", "permit_comment.txt") and not path.name.endswith(".tmp"):
                m = path.stat().st_mtime
                if m > floor_ts:
                    times.append(m)
    except (OSError, ValueError):
        return out
    if times:
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")
        out["begun_at"], out["moved_at"] = iso(min(times)), iso(max(times))
    return out


def came_back(events, stage):
    """前の工程へ戻されたあと、その工程がまだ合格し直していないか。"""
    at = next((i for i in range(len(events) - 1, -1, -1) if events[i].get("kind") in BACK_KINDS), None)
    if at is None or events[at].get("back") != stage:
        return False
    return not any(e.get("kind") == "pass" and e.get("stage") == stage for e in events[at + 1:])


def article_view(job, d=None):
    events = job.get("events") or [{"at": p["at"], "kind": "pass", "stage": p["stage"], "run_id": p.get("run_id")} for p in job["passes"]]
    passed = {p["stage"] for p in job["passes"] if not p.get("superseded")}
    done = job["stage"] == "done"

    def count(stage, kind, key="stage"):
        return sum(1 for e in events if e.get(key) == stage and e.get("kind") == kind)
    steps = []
    for st in STAGES:
        skipped = st == "publish" and (job.get("publish_mode") == "draft_only")
        state = "skip" if skipped else "pass" if st in passed or (done and not skipped) else "now" if job["stage"] == st else "todo"
        steps.append({"stage": st, "label": SHORT[st], "state": state, "fails": count(st, "fail"),
                      "returns": count(st, "review_return") + count(st, "inspect_return", "back") + count(st, "self_return", "back")})
    last = next((e for e in reversed(events) if e.get("stage") == job["stage"] and e.get("kind") not in ("take", "begin", "permit", "site")), None)
    if job["state"] == "held":
        status = hold_label(job)
    elif done:
        status = ("done", "完了（下書きまで）" if job["state"] == "done_draft" else "公開済み（公開だけ確認・工程の記録は復元なし）" if job.get("recovered") else "公開済み")
    elif last and last["kind"] == "review_wait":
        status = ("review", "上司の確認待ち")
    elif (last and last["kind"] in ("fail", "review_return", "inspect_return")) or came_back(events, job["stage"]):
        status = ("redo", "やり直し中")
    else:
        status = ("working", "提出待ち")
    if status[0] in ("review", "redo"):
        next(x for x in steps if x["stage"] == job["stage"])["state"] = status[0]
    hand, phase = {}, ""
    if status[0] in ("working", "redo"):
        hand = handoff(job, d)
        phase = "doing" if hand["begun_at"] else "taken" if hand["take_at"] else "waiting"
        status = (status[0], PHASES[status[0]][phase])
    if job.get("pending_publish") and job.get("state") != "held":
        status = ("working", "予約済み・公開確認待ち")
    pub = next((p for p in reversed(job["passes"]) if p["stage"] == "publish" and not p.get("superseded")), None)
    url = text_of((pub or {}).get("summary", {}).get("url")) or text_of((job.get("recovered") or {}).get("url"))
    return {"job_id": job["job_id"], "keyword": job["keyword"], "status": status[0], "status_label": status[1],
            "stage_no": STAGES.index(job["stage"]) + 1 if job["stage"] in STAGES else len(STAGES),
            "stage_label": LABELS.get(job["stage"], ""), "steps": steps, "research": research_line(job), "supervisor": supervisor_note(job),
            "hold_reason": job.get("hold_reason", "") if job["state"] == "held" else "", "hold_kind": (job.get("hold_kind") or "retry") if job["state"] == "held" else "",
            "url": url if URL.match(url) else "",
            "fails": sum(x["fails"] for x in steps), "returns": sum(x["returns"] for x in steps),
            "created_at": job["created_at"], "updated_at": job["updated_at"], "events": events, "reviews": review_views(d), "dir": str(d) if d else "",
            "phase": phase, "opened_at": hand.get("opened_at", ""), "take_at": hand.get("take_at", ""), "take_run": hand.get("take_run", ""), "take_model": hand.get("take_model", ""),
            "begun_at": hand.get("begun_at", ""), "moved_at": max(job["updated_at"], hand.get("moved_at", ""))}


def load_plan(base):
    try:
        plan = json.loads((Path(base) / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        plan = {}
    if not isinstance(plan, dict):
        plan = {}
    plan.setdefault("parallel", 5)
    if not isinstance(plan.get("sites"), dict):
        plan["sites"] = {}
    if not isinstance(plan.get("agents"), dict):
        plan["agents"] = {}
    return plan


AGENT_DEFAULT = ("GPT-6.3 Astra", "Extra High")
# サブエージェントの枠を使う工程。画像も、画像の係（新しいサブエージェント）に配る。運営Dot本体が抱えると、受け取られないまま何日も待つ票が出た。
# 下書き保存・公開は、WordPressの接続を使える実行で行うので、枠に数えない
SLOT_STAGES = ("research", "write", "finish", "images", "inspect")
# 仕事1つの時間の目安（分。受け取ってから）。超えたら、実行が動いているかを確かめ、止まっていれば新しい担当で立て直す
TIME_LIMIT = {"research": 60, "write": 40, "finish": 25, "images": 40, "draft": 20, "inspect": 25, "publish": 15, "review": 20, "shots": 25}
# 前の担当が終了したと分かったとき（--prev-ended）、保存がこの分数止まっていれば、時間の目安を待たずに引き継ぐ
EARLY_QUIET = 5


def agent_spec(plan):
    """サブエージェントを立てるときのモデルと推論レベル。plan --agent-model / --agent-effort で、オフィスごとに変えられる。"""
    agents = plan.get("agents") if isinstance(plan.get("agents"), dict) else {}
    return text_of(agents.get("model")) or AGENT_DEFAULT[0], text_of(agents.get("effort")) or AGENT_DEFAULT[1]


def agent_note(plan, limit=None):
    model, effort = agent_spec(plan)
    n = max(1, limit or plan.get("parallel") or 5)
    return (f"\n担当の立て方（標準）：サブエージェントの枠は{n}つ。役割は工程で分けるが、サブエージェントを役割に固定しない。"
            "仕事1つごとに新しいサブエージェントを立て、終わったら枠を空ける。受け渡しは、作業票のフォルダのファイルで行う。"
            "\n  調べる係＝リサーチと分析（工程1）｜書く係＝執筆と装飾（工程2・3）｜撮る係＝公式画面のスクリーンショット（執筆と同時に進める）｜画像の係＝画像の制作（工程4）｜確かめる係＝工程ごとの上司の確認と、検品（工程6）"
            "\n  画像（工程4）も、枠を使って、画像の係（新しいサブエージェント）に配る。同じサイトの記事でも、枠が空いていれば同時に進める。運営Dot本体は、画像を抱えない。"
            "サブエージェントが画像を生成できない環境だけ、運営Dot本体が新規チャットで生成して、ファイルを作業票に保存する（止めない）。"
            "\n  下書き保存と公開（工程5・7）は、WordPressの接続を使える新規チャットで行う（サブエージェントの枠を使わない。同じサイトでは1件ずつ）。"
            "新規チャットを使えない環境では、空いた枠のサブエージェントに任せる（止めない）。"
            f"\nサブエージェントは「{model}・推論レベル {effort}」で起動する。その指定ができないときは、指定にいちばん近い、使える組み合わせで進め、next の --model に実際の組み合わせを書く（待たない・止まらない）。指定より上の推論レベルへ、勝手に上げない。"
            "\n運営Dot本体は、配るだけにする（today・start・受け渡し・本人への報告）。資料や本文を読まない・成果物を作らない・確認もしない。"
            "\n枠が1つ空いたら、ほかの担当の完了を待たずに today を実行して、次の仕事を配る。順番に1本ずつ進めない。新しい記事は、進行中の記事がないサイトから始める。"
            "\n仕事ごとに時間の目安がある（today に出る）。超えたら、実行がまだ動いているかを確かめ、停止と保存物・投稿の状態を確認できた場合だけ、前担当を指定して引き継ぐ（保存したファイルは残っている）。"
            "\n同じ投稿の編集と公開は、1人ずつ。")

def jst_day(value):
    return datetime.fromisoformat(value).astimezone(JST).strftime("%Y-%m-%d")


def day_of(value):
    """記録の時刻（UTCで保存している）を、日本時間の日付にする。読めない値は、先頭10文字。"""
    try:
        return jst_day(text_of(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return text_of(value)[:10]


def keyword_key(value):
    """表記揺れを共通化。同義語や別の語順など、検索意図の重複は引き続き別途確認。"""
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def wip_limit(site):
    """進行中と再試行保留を合わせた新規着手上限。日別の本数制限は別に守る。"""
    return 3 if int(site.get("daily", 0) or 0) >= 3 else 2


def normalize_scheduled(job):
    """旧台帳の「予約で完了」を読み出し時に確認待ちとして扱う。予約や公開の再送はしない。"""
    if job.get("stage") == "done":
        pub = next((p for p in reversed(job.get("passes", [])) if p.get("stage") == "publish" and not p.get("superseded")), None)
        if pub and pub.get("summary", {}).get("status") == "future":
            pub["superseded"] = True
            job.update(stage="publish", state="working", pending_publish=dict(pub["summary"]))
    return job


def day_counts(base, plan=None):
    """サイトごとの、今日（日本時間）のノルマと進み具合。"""
    plan = plan or load_plan(base)
    today, jobs = datetime.now(JST).strftime("%Y-%m-%d"), []
    for p in sorted(Path(base).glob("*/job.json")):
        try:
            jobs.append((normalize_scheduled(json.loads(p.read_text(encoding="utf-8"))), p.parent))
        except (OSError, ValueError):
            continue
    out = {}
    for floor in dict.fromkeys(list(plan["sites"]) + [j["floor_id"] for j, _ in jobs]):
        site = plan["sites"].get(floor) if isinstance(plan["sites"].get(floor), dict) else {}
        mine = [j for j, _ in jobs if j["floor_id"] == floor]
        used = {keyword_key(j["keyword"]): j["keyword"] for j in mine}
        done_today = sum(1 for j in mine if j["stage"] == "done" and jst_day(j["updated_at"]) == today
                         and not (j.get("redo_of") or j.get("recovered"))
                         and (j.get("state") != "done_draft" or site.get("publish_mode") == "draft_only"))
        active = sum(1 for j in mine if j["stage"] != "done" and j["state"] != "held")
        daily = int(site.get("daily", 0) or 0)
        pace = "daily" if site.get("pace") == "daily" else "continuous"
        waiting = []
        for kw in site.get("keywords", []):
            key = keyword_key(kw)
            if key and key not in used:
                waiting.append(kw)
                used[key] = kw
        left_today = max(0, daily - done_today - active)
        out[floor] = {"floor": floor, "site": text_of(site.get("site")), "daily": daily, "done_today": done_today, "open": active,
                      "held": sum(1 for j in mine if j["state"] == "held"), "done_total": sum(1 for j in mine if j["stage"] == "done"),
                      "waiting": waiting, "pace": pace, "left_today": left_today,
                      # continuous＝着手予定がある限り続ける（1日の本数は最低ライン）。daily＝1日の本数で止める
                      "room": len(waiting) if pace == "continuous" else left_today,
                      "publish_mode": site.get("publish_mode", "auto"), "assets": site.get("assets", "official_ok"), "body_size": text_of(site.get("body_size")),
                      "planned": floor in plan["sites"]}
    return today, out, jobs


def board_data(base):
    floors = {}
    for p in sorted(Path(base).glob("*/job.json")):
        try:
            job = json.loads(p.read_text(encoding="utf-8"))
            view = article_view(normalize_scheduled(job), p.parent)
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            continue
        floor = floors.setdefault(job["floor_id"], {"floor_id": job["floor_id"], "site_url": "", "articles": []})
        floor["site_url"] = floor["site_url"] or (job.get("site_url") if URL.match(text_of(job.get("site_url"))) else "")
        floor["articles"].append(view)
    keys = ("working", "review", "redo", "held", "done")
    today, quota, _ = day_counts(base)
    for name, q in quota.items():  # ノルマ表にあって、まだ記事を始めていないサイトも並べる
        floor = floors.setdefault(name, {"floor_id": name, "site_url": q["site"] if URL.match(q["site"]) else "", "articles": []})
        floor["today"] = {"daily": q["daily"], "done": q["done_today"], "open": q["open"], "waiting": len(q["waiting"]), "done_total": q["done_total"], "planned": q["planned"]}
    sites = load_plan(base)["sites"]
    for name, floor in floors.items():
        conf = sites.get(name) if isinstance(sites.get(name), dict) else {}
        if conf.get("assets") == "no_official":
            floor["assets_note"] = ("このサイトは「公式素材を使わない」設定です。画像は図解だけになり、公式ページのスクリーンショット・商品写真・ロゴは入りません。"
                                    + (f"設定した理由：{text_of(conf.get('assets_reason'))}" if text_of(conf.get("assets_reason")) else "設定した理由の記録がありません。本人の指示でなければ、plan --assets official_ok で戻します"))
    for floor in floors.values():
        # 終わった記事は増え続けるので、今日より前に完了したものは1行にまとめる（サイトが20〜30あっても開ける軽さを保つ）
        old = [a for a in floor["articles"] if a["status"] == "done" and jst_day(a["updated_at"]) != today]
        old.sort(key=lambda a: a["updated_at"], reverse=True)
        floor["archive_total"] = len(old)
        floor["archive"] = [{"keyword": a["keyword"], "label": a["status_label"], "url": a["url"], "updated_at": a["updated_at"]} for a in old[:30]]
        # 見送りにした記事も増え続けるので、1行ずつの一覧にまとめる
        dropped = sorted((a for a in floor["articles"] if a["status"] == "dropped"), key=lambda a: a["updated_at"], reverse=True)
        floor["dropped_total"] = len(dropped)
        floor["dropped"] = [{"keyword": a["keyword"], "label": a["status_label"], "reason": a["hold_reason"][:160], "updated_at": a["updated_at"]} for a in dropped[:40]]
        gone = {id(a) for a in old} | {id(a) for a in dropped}
        floor["articles"] = [a for a in floor["articles"] if id(a) not in gone]
        # 手を入れる必要があるものを上に並べる（やり直し中 → 確認待ち → 作業中 → 保留 → 完了）。同じ状態は新しい順
        floor["articles"].sort(key=lambda a: a["updated_at"], reverse=True)
        floor["articles"].sort(key=lambda a: ("waiting", "taken", "doing", "").index(a.get("phase", "")))  # 止まりやすい順（受け取り待ち → 未着手 → 作業中）
        floor["articles"].sort(key=lambda a: ("redo", "review", "working", "held", "done").index(a["status"]))
        floor["counts"] = {k: sum(1 for a in floor["articles"] if a["status"] == k) for k in keys}
        floor["counts"].update({k: sum(1 for a in floor["articles"] if a["status"] == "working" and a.get("phase") == k) for k in ("waiting", "taken", "doing")})
        floor["counts"]["done"] += floor["archive_total"]
        floor["counts"]["dropped"] = floor["dropped_total"]
        floor["counts"]["held_owner"] = sum(1 for a in floor["articles"] if a["status"] == "held" and a.get("hold_kind") == "owner")
        floor["updated_at"] = max([a["updated_at"] for a in floor["articles"]] + [a["updated_at"] for a in floor["archive"]] + [a["updated_at"] for a in floor["dropped"]] + [""])
    ordered = sorted(floors.values(), key=lambda f: f["updated_at"], reverse=True)
    ordered.sort(key=lambda f: f["counts"]["working"] + f["counts"]["review"] + f["counts"]["redo"] == 0)
    planned = [f["today"] for f in ordered if f.get("today", {}).get("planned")]
    r = retro_data(base)
    retro = {"days": r["days"], "articles": r["articles"], "counts": r["counts"], "redo_per_article": r["redo_per_article"], "repeated": len(r["repeated"]),
             "top": [{"stage": g["stage_label"] or "工程の外", "label": g["label"], "count": g["count"], "jobs": g["jobs"], "example": g["example"][:140]} for g in r["top"][:5]],
             "troubles": [{"id": e.get("id", ""), "kind": TROUBLE_KINDS.get(e.get("kind"), TROUBLE_KINDS["other"]), "floor": text_of(e.get("floor")), "note": text_of(e.get("note"))[:140], "at": text_of(e.get("at"))}
                          for e in r["troubles_open"][:10]],
             "upkeep": r["upkeep"][:6]}
    return {"generated_at": now(), "build": BUILD, "day": today, "floors": ordered, "retro": retro,
            "quota": {"sites": len(planned), "daily": sum(t["daily"] for t in planned), "done": sum(t["done"] for t in planned)},
            "totals": dict({k: sum(f["counts"][k] for f in ordered) for k in keys + ("waiting", "taken", "doing", "dropped", "held_owner")}, sites=len(ordered),
                           articles=sum(len(f["articles"]) + f["archive_total"] + f["dropped_total"] for f in ordered))}


BOARD_CSS = """
:root{--ink:#202124;--muted:#5f6368;--line:#dadce0;--bg:#f5f6f8;--card:#fff;--ok:#188038;--ok-bg:#e6f4ea;--now:#1a56a6;--now-bg:#eef4fc;--warn:#b06000;--warn-bg:#fff4dc;--hold:#5f6368;--hold-bg:#eceff1;--rev:#7b3fb5;--rev-bg:#f3e8fd}
@media (prefers-color-scheme:dark){:root{--ink:#e8eaed;--muted:#9aa0a6;--line:#3c4043;--bg:#17181a;--card:#202124;--ok:#81c995;--ok-bg:#1e3a29;--now:#8ab4f8;--now-bg:#1c2b45;--warn:#fdd663;--warn-bg:#3d3212;--hold:#9aa0a6;--hold-bg:#2d2f31;--rev:#d7aefb;--rev-bg:#35264a}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 -apple-system,BlinkMacSystemFont,"Hiragino Sans","Noto Sans JP","Yu Gothic",sans-serif;-webkit-text-size-adjust:100%}
main{max-width:760px;margin:0 auto;padding:16px 14px 48px}
h1{font-size:20px;margin:4px 0 2px}
h2{font-size:17px;margin:0}
p{margin:0}
a{color:var(--now)}
.sub{color:var(--muted);font-size:12.5px}
.totals{display:grid;grid-template-columns:repeat(auto-fit,minmax(74px,1fr));gap:6px;margin:14px 0 10px}
.tot{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 4px;text-align:center}
.tot b{display:block;font-size:20px;line-height:1.2}
.tot span{font-size:11px;color:var(--muted)}
.nav{display:flex;gap:8px;overflow-x:auto;padding:4px 0 10px;position:sticky;top:0;background:var(--bg);z-index:2}
.nav a{flex:none;text-decoration:none;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:999px;padding:6px 12px;font-size:13px}
.floor{margin-top:18px;scroll-margin-top:52px}
.floorhead{border-bottom:2px solid var(--line);padding-bottom:6px}
.floorhead .sub{display:block}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;margin-top:10px}
.kw{display:block;font-weight:700;font-size:16px;overflow-wrap:anywhere}
.chip{display:inline-block;margin-top:4px;border-radius:999px;padding:2px 10px;font-size:12px;font-weight:700}
.chip.working{color:var(--now);background:var(--now-bg)}.chip.review{color:var(--rev);background:var(--rev-bg)}.chip.redo{color:var(--warn);background:var(--warn-bg)}.chip.held{color:var(--hold);background:var(--hold-bg)}.chip.done{color:var(--ok);background:var(--ok-bg)}
.steps{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;margin:10px 0 6px}
.step{border:1px solid var(--line);border-radius:8px;padding:5px 0 4px;text-align:center;font-size:10px;letter-spacing:-.3px;color:var(--muted);line-height:1.3;white-space:nowrap;overflow:hidden}
.step b{display:block;font-size:14px}
.step.pass{color:var(--ok);background:var(--ok-bg);border-color:transparent}
.step.now{color:var(--now);background:var(--now-bg);border-color:var(--now)}
.step.review{color:var(--rev);background:var(--rev-bg);border-color:var(--rev)}
.step.redo{color:var(--warn);background:var(--warn-bg);border-color:var(--warn)}
.step.skip{opacity:.45;border-style:dashed}
.note{font-size:12.5px;color:var(--muted);overflow-wrap:anywhere}
.note.redo{color:var(--warn);font-weight:700}
details{margin-top:8px;border-top:1px solid var(--line);padding-top:6px}
summary{cursor:pointer;font-size:13px;color:var(--now);padding:4px 0}
ol{list-style:none;margin:6px 0 0;padding:0}
li{display:grid;grid-template-columns:86px 1fr;gap:8px;padding:6px 0;border-top:1px dashed var(--line);font-size:13px}
li time{color:var(--muted);font-size:12px}
li .t{font-weight:700}
li .t.fail,li .t.review_return,li .t.inspect_return,li .t.self_return{color:var(--warn)}
li .t.pass,li .t.done{color:var(--ok)}
li .t.review_wait{color:var(--rev)}
li ul{margin:2px 0 0;padding-left:16px;color:var(--muted);font-size:12.5px}
li ul li{display:list-item;list-style:disc;border:0;padding:0;font-size:12.5px;overflow-wrap:anywhere}
.empty{color:var(--muted);text-align:center;padding:40px 0}
.stale{color:var(--warn);font-weight:700}
.stalled{background:var(--warn-bg);color:var(--warn);border-radius:10px;padding:10px 12px;margin:10px 0 0;font-size:13.5px;font-weight:700}
.ov{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;font-size:13px;margin:4px 0 12px;overflow:hidden}
.ov th,.ov td{padding:7px 6px;border-bottom:1px solid var(--line);text-align:center;white-space:nowrap}
.ov th{font-size:11px;color:var(--muted);font-weight:400}
.ov td:first-child,.ov th:first-child{text-align:left;white-space:normal;overflow-wrap:anywhere}
.ov a{text-decoration:none;font-weight:700}
.ov .met{color:var(--ok);font-weight:700}.ov .att{color:var(--warn);font-weight:700}
.arc{font-size:12.5px;color:var(--muted);padding:5px 0;border-top:1px dashed var(--line);overflow-wrap:anywhere}
.rv{font-size:13px;font-weight:700;margin:10px 0 2px}
.rv.return{color:var(--warn)}
.ck{border-top:1px dashed var(--line);padding:6px 0;font-size:12.5px;color:var(--muted);overflow-wrap:anywhere}
.ck b{color:var(--ink)}
.ck .ok{color:var(--ok);font-weight:700}.ck .ng{color:var(--warn);font-weight:700}
"""


# 画面を開いた時点での「何分前」を足すだけの表示用スクリプト。動かない閲覧環境でも、日時の表示は残る。
BOARD_JS = """<script>(function(){try{var n=Date.now(),s=false;document.querySelectorAll('[data-at]').forEach(function(e){var m=Math.round((n-Date.parse(e.getAttribute('data-at')))/60000);if(isNaN(m)||m<0)return;var t=m<60?m+'分前':m<1440?Math.floor(m/60)+'時間'+(m%60)+'分前':Math.floor(m/1440)+'日前';e.textContent=e.textContent+'（'+t+'）';if(m>=30&&e.hasAttribute('data-open')){e.className='stale';s=true;}});if(s){document.getElementById('stalled').hidden=false;}}catch(_){}})();</script>"""


def board_html(data):
    esc = html_lib.escape

    def when(value, fmt="%m/%d %H:%M"):
        try:
            return datetime.fromisoformat(value).astimezone(JST).strftime(fmt)
        except (TypeError, ValueError):
            return ""

    def event_view(e):
        label = LABELS.get(e.get("stage"), "")
        run, worker = text_of(e.get("run_id")), text_of(e.get("worker_run_id"))
        who = f"検品担当 {run}" if run and e.get("stage") == "inspect" else f"上司 {run}／担当 {worker}" if run and worker and worker != run else f"実行 {run}" if run else ""
        title = {"start": "作業票を作成", "fail": f"{label}：不合格（{len(e.get('reasons', []))}件）", "review_wait": f"{label}：機械の検査に合格。上司の確認待ち",
                 "review_return": f"{label}：上司が差し戻し", "pass": f"{label}：合格", "inspect_return": f"検品で差し戻し（{LABELS.get(e.get('back'), '')}からやり直し）",
                 "self_return": f"{label}の途中で、前の工程の誤りを見つけて戻した（{LABELS.get(e.get('back'), '')}からやり直し）",
                 "side_take": "スクリーンショット：撮る係が受け取った", "side_pass": "スクリーンショット：そろった", "side_fail": f"スクリーンショット：不合格（{len(e.get('reasons', []))}件）",
                 "hold": "保留にした", "resume": "再開した", "site": "サイトのURLを補った", "done": "完了", "permit": "公開の許可証を出した",
                 "take": f"{label}：{'上司' if e.get('role') == 'supervisor' else '担当'}が受け取った", "begin": f"{label}：着手（保存ファイルが動いた）"}.get(e.get("kind"), e.get("kind", ""))
        lines = [x for x in [e.get("line"), e.get("supervisor")] + list(e.get("reasons", [])) + [f"注意：{f}" for f in e.get("flags", [])] + [who] if x]
        body = "<ul>" + "".join(f"<li>{esc(str(x))}</li>" for x in lines) + "</ul>" if lines else ""
        return f'<li><time>{esc(when(e.get("at")))}</time><div><span class="t {esc(str(e.get("kind")))}">{esc(title)}</span>{body}</div></li>'

    def card(a):
        marks = {"pass": "✓", "skip": "―"}
        steps = "".join(f'<div class="step {esc(x["state"])}"><b>{marks.get(x["state"], i)}</b>{esc(x["label"])}</div>' for i, x in enumerate(a["steps"], 1))
        redo = "、".join(f'{x["label"]} ' + "・".join(t for t in (f'不合格{x["fails"]}回' if x["fails"] else "", f'差し戻し{x["returns"]}回' if x["returns"] else "") if t)
                        for x in a["steps"] if x["fails"] or x["returns"])
        where = a["status_label"] if a["status"] in ("done", "held") else f'{a["status_label"]}｜工程{a["stage_no"]}/7 {a["stage_label"]}'
        moving = "" if a["status"] in ("done", "held") else " data-open"
        notes = [f'<p class="note redo">やり直し：{esc(redo)}</p>' if redo else '<p class="note">やり直し：なし</p>',
                 f'<p class="note">{esc(a["research"])}</p>',
                 f'<p class="note">{esc(a["supervisor"])}　｜　<span data-at="{esc(a.get("moved_at") or a["updated_at"], quote=True)}"{moving}>最後の動き {esc(when(a.get("moved_at") or a["updated_at"]))}</span></p>']
        if a.get("phase"):
            took = f'{when(a["take_at"])}（実行 {a["take_run"]}{"｜" + a["take_model"] if a.get("take_model") else ""}）' if a["take_at"] else "まだ"
            notes.insert(0, f'<p class="note{"" if a["phase"] == "doing" else " redo"}">渡した：{esc(when(a["opened_at"]))}　→　受け取り：{esc(took)}　→　着手：{esc(when(a["begun_at"]) if a["begun_at"] else "まだ")}　→　提出：まだ</p>')
        if a["hold_reason"]:
            notes.insert(0, f'<p class="note redo">保留の理由：{esc(a["hold_reason"])}</p>')
        if a["url"]:
            notes.append(f'<p class="note"><a href="{esc(a["url"], quote=True)}" rel="noopener">{esc(a["url"])}</a></p>')
        return (f'<article class="card"><span class="kw">{esc(a["keyword"])}</span><span class="chip {esc(a["status"])}">{esc(where)}</span>'
                f'<div class="steps">{steps}</div>{"".join(notes)}<details><summary>これまでの動き（{len(a["events"])}件）</summary><ol>'
                + "".join(event_view(e) for e in reversed(a["events"])) + "</ol></details>" + reviews_view(a) + "</article>")

    def reviews_view(a):
        if not a.get("reviews"):
            return ""
        blocks = ""
        for r in a["reviews"]:
            verdict = "差し戻し" if r["returned"] or r["verdict"] == "return" else "合格"
            blocks += f'<p class="rv{" return" if verdict == "差し戻し" else ""}">{esc(r["label"])}：上司の判定は{verdict}（{len(r["checks"])}項目）</p>'
            for c in r["checks"]:
                target = f'<a href="{esc(c["target"], quote=True)}" rel="noopener">{esc(c["target"])}</a>' if URL.match(c["target"]) else esc(c["target"])
                judged = ('<span class="ng">開けなかった</span>' if c["opened"] is False else '<span class="ok">合う</span>' if c["match"] is True
                          else '<span class="ng">合わない</span>' if c["match"] is False else "未記入")
                blocks += (f'<div class="ck"><b>［{esc(c["kind"])}］</b> {target}' + (f'<br>担当の記録：{esc(c["claim"])}' if c["claim"] else "")
                           + f'<br>上司が見た内容：{esc(c["saw"]) or "（記入なし）"}<br>判定：{judged}</div>')
        total = sum(len(r["checks"]) for r in a["reviews"])
        return f'<details><summary>上司が確かめた内容（{total}項目）</summary>{blocks}</details>'

    t = data["totals"]
    totals = "".join(f'<div class="tot"><b>{t[k]}</b><span>{label}</span></div>' for k, label in
                     (("waiting", "受け取り待ち"), ("taken", "未着手"), ("doing", "作業中"), ("review", "確認待ち"), ("redo", "やり直し中"), ("held", "保留"), ("dropped", "見送り"), ("done", "完了")))
    nav = "".join(f'<a href="#f{i}">{esc(f["floor_id"])}（{len(f["articles"]) + f["archive_total"] + f.get("dropped_total", 0)}）</a>' for i, f in enumerate(data["floors"]))
    floors, overview = "", ""
    for i, f in enumerate(data["floors"]):
        c, q = f["counts"], f.get("today") or {}
        active = c["working"] + c["review"] + c["redo"]
        quota = f'今日 {q["done"]}/{q["daily"]}・' if q.get("planned") else ""
        left = f'・キーワード残り{q["waiting"]}' if q.get("planned") else ""
        site = f'<a class="sub" href="{esc(f["site_url"], quote=True)}" rel="noopener">{esc(f["site_url"])}</a>' if f["site_url"] else ""
        archive = ""
        if f["archive_total"]:
            archive = (f'<details><summary>これまでに完了した記事（{f["archive_total"]}件。新しい順に{len(f["archive"])}件を表示）</summary>'
                       + "".join(f'<p class="arc">{esc(when(a["updated_at"]))}　{esc(a["keyword"])}　{esc(a["label"])}'
                                 + (f'　<a href="{esc(a["url"], quote=True)}" rel="noopener">開く</a>' if a["url"] else "") + "</p>" for a in f["archive"]) + "</details>")
        if f.get("dropped_total"):
            archive = (f'<details><summary>見送りにした記事（{f["dropped_total"]}件。作らないと決めたもの）</summary>'
                       + "".join(f'<p class="arc">{esc(when(a["updated_at"]))}　{esc(a["keyword"])}　{esc(a["label"])}　{esc(a["reason"])}</p>' for a in f["dropped"]) + "</details>") + archive
        empty = "" if f["articles"] or f["archive_total"] or f.get("dropped_total") else '<p class="note">まだ記事を始めていません</p>'
        floors += (f'<section class="floor" id="f{i}"><div class="floorhead"><h2>{esc(f["floor_id"])}</h2>'
                   f'<span class="sub">{quota}進行中{active}・保留{c["held"]}{"・見送り" + str(c["dropped"]) if c.get("dropped") else ""}・完了{c["done"]}{left}</span></div>{site}'
                   + (f'<p class="note">{esc(f["assets_note"])}</p>' if f.get("assets_note") else "") + f'{empty}'
                   + "".join(card(a) for a in f["articles"]) + archive + "</section>")
        met = q.get("planned") and q["daily"] and q["done"] >= q["daily"]
        overview += (f'<tr><td><a href="#f{i}">{esc(f["floor_id"])}</a></td>'
                     + (f'<td class="{"met" if met else ""}">{q["done"]}/{q["daily"]}</td>' if q.get("planned") else "<td>―</td>")
                     + f'<td>{active}</td><td class="{"att" if c["redo"] else ""}">{c["redo"]}</td><td class="{"att" if c["held"] else ""}">{c["held"]}</td><td>{c["done"]}</td></tr>')
    if len(data["floors"]) > 1 or data["quota"]["sites"]:
        overview = '<table class="ov"><tr><th>サイト</th><th>今日</th><th>進行中</th><th>やり直し</th><th>保留</th><th>完了</th></tr>' + overview + "</table>"
    else:
        overview = ""
    qt = data["quota"]
    quota_line = f'　｜　今日のノルマ {qt["done"]}/{qt["daily"]}記事' if qt["sites"] else ""
    owner = t.get("held_owner", 0)
    held_note = f'<p class="stalled">本人の操作・判断を待っている保留が{owner}件あります。理由を読んで、Dotに指示してください。</p>' if owner else ""
    if t["held"] - owner:
        held_note += f'<p class="note">保留{t["held"] - owner}件は、運営Dotが次の起動で見直します（理由が解消できれば再開、作らないと決めたら見送り）。本人の指示は要りません。</p>'
    r = data.get("retro") or {}
    if r.get("troubles"):
        held_note += (f'<p class="stalled">作業票の外で詰まっていることが{len(r["troubles"])}件あります。'
                      + "　".join(f'{esc(e["id"])}（{esc(e["kind"])}{"・" + esc(e["floor"]) if e["floor"] else ""}）{esc(e["note"])}' for e in r["troubles"]) + "</p>")
    retro = ""
    if r:
        c = r["counts"]
        rows = "".join(f'<p class="arc">{i}. ［{esc(g["stage"])}・{esc(g["label"])}］×{g["count"]}（{g["jobs"]}記事）　{esc(g["example"])}</p>' for i, g in enumerate(r["top"], 1))
        upkeep = "".join(f'<p class="arc">{esc(u["label"])}：{esc(when(u["at"]))}{"（" + esc(u["floor"]) + "）" if u["floor"] else ""}</p>' for u in r["upkeep"])
        again = f'<p class="note redo">同じつまずきが3回以上：{r["repeated"]}種類。資料・道具・完成条件・役割・記録・権限のどれが足りないかを見直します。</p>' if r["repeated"] else ""
        retro = (f'<details><summary>振り返り（直近{r["days"]}日）：やり直しは1記事あたり平均{r["redo_per_article"]}回</summary>'
                 f'<p class="note">機械の検査で不合格 {c["fail"]}・上司の差し戻し {c["review_return"]}・検品の差し戻し {c["inspect_return"]}・保留にした回数 {c["hold"]}（動いた記事 {r["articles"]}）</p>'
                 + again + (rows or '<p class="note">つまずきの記録はありません。</p>')
                 + '<p class="note" style="margin-top:8px">保守の最後の実施</p>' + (upkeep or '<p class="note">保守の実施の記録はありません。</p>') + "</details>")
    body = floors or '<p class="empty">作業票はまだありません</p>'
    return ('<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="robots" content="noindex"><title>記事の進行ボード</title><style>{BOARD_CSS}</style></head><body><main>'
            f'<h1>記事の進行ボード</h1><p class="sub"><span data-at="{esc(data["generated_at"], quote=True)}">最終更新 {esc(when(data["generated_at"], "%Y/%m/%d %H:%M"))}</span>　｜　{t["sites"]}サイト・{t["articles"]}記事{quota_line}</p>'
            '<p class="sub">この画面は、作業票がコマンドの結果から自動で作っています。担当や上司の自己申告ではありません。'
            '「受け取り待ち」は、担当がまだその工程の指示を受け取っていない状態。「未着手」は、受け取ったあと保存ファイルがまだ動いていない状態。'
            '「作業中」は、保存ファイルが動いた跡がある状態です。受け取りは担当が next を実行した記録、着手はファイルの更新時刻から読み取ります。</p>'
            '<p class="stalled" id="stalled" hidden>30分以上動きのない記事があります。Dotに「続けて」と送ると、途中の記事から再開します。</p>'
            f'{held_note}<div class="totals">{totals}</div>{retro}<nav class="nav">{nav}</nav>{overview}{body}</main>{BOARD_JS}</body></html>\n')


def write_board(base, out_dir=None):
    """進行ボードを作り直す。失敗しても記事の作業は止めない。"""
    base = Path(base)
    try:
        conf_path, conf = base / "board.json", {}
        if conf_path.is_file():
            conf = json.loads(conf_path.read_text(encoding="utf-8"))
        if out_dir:
            conf["out_dir"] = str(Path(out_dir).expanduser().resolve())
            write_json(conf_path, conf)
        targets = [base] + ([Path(conf["out_dir"])] if conf.get("out_dir") else [])
        with locked(base):  # 並列の担当が同時に作り直しても、最後に書いた人の内容が最新になる
            data = board_data(base)
            page = board_html(data)
            for target in targets:
                target.mkdir(parents=True, exist_ok=True)
                write_json(target / "progress.json", data)
                swap_in(target / "progress.html", page)
        return f"進行ボード：{targets[-1] / 'progress.html'}（更新済み。{data['totals']['sites']}サイト・{data['totals']['articles']}記事）"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return f"進行ボードを更新できませんでした（記事の作業は続けられます）：{exc}"


# ---------- 接続の一覧・作業票の外の記録・振り返り ----------

OPS = {"draft": "下書き保存", "media": "画像のアップロード", "update": "公開済みの更新", "publish": "公開・予約", "server": "サーバー内の作業"}
CONNECTION_KINDS = {"wpcom": "WordPress.comの連携（Jetpack）", "app_password": "アプリケーションパスワード（REST API）", "relay": "中継（自分で用意したもの）",
                    "ssh": "SSH・WP-CLI", "other": "そのほか"}
TROUBLE_KINDS = {"connection": "接続・道具", "policy": "決まり・方針", "evidence": "資料・根拠", "access": "権限・本人の操作", "other": "そのほか"}
UPKEEP_KINDS = {"weekly_recheck": "週1本の抜き取り再確認", "query_check": "公開3〜4週後の検索語チェック", "freshness": "鮮度の棚卸し",
                "structure": "構造・内部リンクの点検", "deadline": "期限・キャンペーンの再確認"}
RETRO_KINDS = {"fail": "機械の検査で不合格", "review_return": "上司の差し戻し", "inspect_return": "検品の差し戻し", "self_return": "担当が前の工程へ戻した", "hold": "保留"}
RETRO_DAYS = 14


def json_file(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def load_connections(base):
    """フロアごとの接続の一覧（connections.json）。鍵やパスワードの値は入れない。名前・種類・使い道・確かめた日だけを持つ。"""
    floors = json_file(Path(base) / "connections.json", {}).get("floors")
    floors = floors if isinstance(floors, dict) else {}
    return {k: [c for c in v if isinstance(c, dict) and text_of(c.get("name"))] for k, v in floors.items() if isinstance(v, list)}


def connection_lines(conns):
    return "\n".join(f"  ・{c['name']}（{CONNECTION_KINDS.get(c.get('kind'), CONNECTION_KINDS['other'])}）：" + ("・".join(OPS[o] for o in c.get("operations", []) if o in OPS) or "使い道が未登録")
                     + (f"｜関所の拒否テスト {c['gate_checked_at'][:10]}" if text_of(c.get("gate_checked_at")) else "") for c in conns)


def via_check(job, d, data, op, label, errors, flags):
    """使った接続が、フロアの接続の一覧にあるかを確かめる。一覧が未登録のフロアでは、注意にとどめる。"""
    conns = load_connections(d.parent).get(job["floor_id"], [])
    if not conns:
        flags.append("接続の一覧が未登録（connect で、このサイトの接続と使い道を登録する）")
        return None
    able = [c for c in conns if op in c.get("operations", [])]
    via = text_of((data or {}).get("via"))
    hit = next((c for c in able if c["name"] == via), None)
    if hit is None:
        errors.append(f"{label} の via に、{OPS[op]}に使った接続の名前を書いてください（登録済み：{'、'.join(c['name'] for c in able) or 'なし。connect で登録してください'}）"
                      + (f"。「{via[:40]}」は、{OPS[op]}に使う接続として登録されていません" if via else ""))
    return hit


def load_office_log(base):
    return [e for e in json_file(Path(base) / "office_log.json", []) if isinstance(e, dict)]


def add_office_log(base, kind_of, **fields):
    entries = load_office_log(base)
    prefix = {"trouble": "T", "upkeep": "U"}[kind_of]
    entry = {"id": f"{prefix}{sum(1 for e in entries if e.get('type') == kind_of) + 1:03d}", "type": kind_of, "at": now()}
    entry.update({k: v for k, v in fields.items() if v not in (None, "")})
    write_json(Path(base) / "office_log.json", entries + [entry])
    return entry


def reason_key(text):
    """同じ内容の指摘を1つにまとめるための形。数字・かぎかっこの中身・URLをならす。"""
    text = re.sub(r"https?://\S+", "URL", text_of(text))
    text = re.sub(r"「[^」]{0,80}」", "「…」", text)
    return re.sub(r"[0-9０-９]+(?:[.,][0-9]+)?", "N", text)


REVIEW_POINTS = {"lead": "導入文で結論が目に入る", "concrete": "金額・日数・理由まで具体的", "original": "上位記事の言い換えだけでない", "prose": "人が書いた文章として自然",
                 "decide": "読者任せにせず言い切る", "relevance": "疑問に答えない段落がない", "official": "公式と違う内容にしていない", "covered": "必須の問いに本当に答えている",
                 "conditions": "条件・例外・対象外が分かる", "next_search": "読後に別の検索が要らない", "title": "タイトルに答えの手がかり", "structure": "H2とH3の組み立て",
                 "toc": "目次だけで答えが分かる", "headings": "H2に商標ワードと結論", "dead_end": "「公式で確認」で終わらない", "intent": "検索意図に答えている", "talk": "会話の人格・口調",
                 "unchanged": "結論・数値・CTAを変えていない", "decoration": "装飾の決まり", "taste": "画像のテイスト", "message": "画像で伝えたいことが大きい",
                 "one_shot": "画像の作り方（生成・公式そのまま・貼り付けの例外）", "big": "一番知りたい情報が大きい", "shots": "スクリーンショットの見やすさ", "logo": "公式の絵と正式名称（文字とアイコンだけにしない）", "carried": "引き継いだ指摘が直っている", "mistake": "ほかに見つけた間違い"}


def review_misses(rev):
    """差し戻した確認の記録（reviews/<工程>-returned-N.json）で、×が付いた確認の名前。質問は内容の短い名前、抜き取りの照合は種類の名前。"""
    out = []
    for i in rows(rev.get("items")):
        miss = (i.get("opened") is True if i.get("novideo") else i.get("found") is True if i.get("absent") else i.get("captured") is True if i.get("noshot")
                else i.get("match") is False or (i.get("opened") is False and "query" not in i))
        if miss:
            out.append("照合：" + text_of(i.get("kind")))
    for q in rows(rev.get("questions")):
        if q.get("answer") is False and not q.get("soft"):   # 引き継ぎの質問（soft）の×は、差し戻しの理由ではない
            out.append("質問：" + REVIEW_POINTS.get(text_of(q.get("id")), text_of(q.get("id"))))
    return out or ["×を付けた確認なし（自由記述の指摘だけ）"]


def retro_data(base, days=RETRO_DAYS, floor=None):
    """作業票の記録から、つまずき（不合格・差し戻し・保留）を集計する。担当や上司の感想ではなく、コマンドの結果だけを数える。"""
    base, since = Path(base), datetime.now(timezone.utc) - timedelta(days=days)

    def recent(value):
        try:
            return datetime.fromisoformat(value) >= since
        except (TypeError, ValueError):
            return False

    jobs, misses, handed = [], {}, {}
    for p in sorted(base.glob("*/job.json")):
        job = json_file(p, {})
        if job.get("job_id") and (not floor or job.get("floor_id") == floor):
            jobs.append(job)
            # 差し戻さずに、次の工程と検品へ引き継いだ上司の指摘
            for c in rows(job.get("carry")):
                if recent(c.get("at")) and c.get("from") in STAGES:
                    h = handed.setdefault((c["from"], text_of(c.get("point"))), {"stage": c["from"], "label": SHORT.get(c["from"], c["from"]), "point": text_of(c.get("point")), "count": 0})
                    h["count"] += 1
            # 上司の差し戻し：どの確認で×が付いたか。差し戻したときの記録が、作業票のフォルダーに残っている
            for n, ret in enumerate(rows(job.get("returns")), 1):
                stage = text_of(ret.get("stage"))
                if recent(ret.get("at")) and stage in STAGES:
                    rev = json_file(p.parent / "reviews" / f"{stage}-returned-{n}.json", {})
                    for name in dict.fromkeys(review_misses(rev) if rev else ["確認の記録が残っていない"]):
                        m = misses.setdefault((stage, name), {"stage": stage, "label": SHORT.get(stage, stage), "point": name, "count": 0, "jobs": set()})
                        m["count"] += 1
                        m["jobs"].add(job["job_id"])
    counts, stages, groups, touched, passes, drops = {k: 0 for k in RETRO_KINDS}, {}, {}, set(), 0, {k: 0 for k in DROP_KINDS}
    for job in jobs:
        for e in job.get("events", []):
            if not isinstance(e, dict) or not recent(e.get("at")):
                continue
            touched.add(job["job_id"])
            kind, stage = e.get("kind"), text_of(e.get("stage"))
            passes += kind == "pass"
            if kind == "drop":
                drops[e.get("drop_kind") if e.get("drop_kind") in DROP_KINDS else "other"] += 1
            if kind not in RETRO_KINDS:
                continue
            counts[kind] += 1
            stages.setdefault(stage, {k: 0 for k in RETRO_KINDS})[kind] += 1
            for r in e.get("reasons") or ["（理由の記入なし）"]:
                text = r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
                # 機械の検査は同じ文面で出るので、文面ごとにまとめる。上司・検品・保留の理由は1件ずつ違うので、工程ごとにまとめる
                key = (kind, stage, reason_key(text)[:36] if kind == "fail" else "")
                g = groups.setdefault(key, {"kind": kind, "stage": stage, "count": 0, "jobs": set(), "example": text[:200], "at": e["at"]})
                g["count"] += 1
                g["jobs"].add(job["job_id"])
                if e["at"] >= g["at"]:
                    g["at"], g["example"] = e["at"], text[:200]
    top = sorted(sorted(groups.values(), key=lambda g: g["at"], reverse=True), key=lambda g: -g["count"])
    top = [dict(g, jobs=len(g["jobs"]), label=RETRO_KINDS[g["kind"]], stage_label=SHORT.get(g["stage"], "")) for g in top]
    log_entries = [e for e in load_office_log(base) if not floor or e.get("floor") in (None, "", floor)]
    troubles = [e for e in log_entries if e.get("type") == "trouble"]
    upkeep = {}
    for e in log_entries:
        if e.get("type") == "upkeep":
            key = (text_of(e.get("floor")), text_of(e.get("kind")))
            if key not in upkeep or text_of(e.get("at")) > upkeep[key]["at"]:
                upkeep[key] = {"floor": key[0], "kind": key[1], "label": UPKEEP_KINDS.get(key[1], key[1]), "at": text_of(e.get("at")), "note": text_of(e.get("note"))[:120]}
    redo = counts["fail"] + counts["review_return"] + counts["inspect_return"] + counts["self_return"]
    return {"days": days, "floor": floor or "", "generated_at": now(), "articles": len(touched),
            "done": sum(1 for j in jobs if j.get("stage") == "done" and recent(j.get("updated_at"))),
            "held_now": [{"keyword": j.get("keyword", ""), "floor": j.get("floor_id", ""), "reason": text_of(j.get("hold_reason"))[:120]} for j in jobs if j.get("state") == "held" and j.get("hold_kind") != "dropped"],
            "drops": drops,
            "counts": counts, "passes": passes, "redo": redo, "redo_per_article": round(redo / len(touched), 1) if touched else 0.0,
            "stages": [dict(stages[s], stage=s, label=SHORT.get(s, s or "工程の外")) for s in STAGES + [""] if s in stages],
            "top": top, "repeated": [g for g in top if g["count"] >= 3],
            "review_misses": [dict(m, jobs=len(m["jobs"])) for m in sorted(misses.values(), key=lambda m: (-m["count"], STAGES.index(m["stage"]), m["point"]))],
            "handed_on": sorted(handed.values(), key=lambda h: (-h["count"], STAGES.index(h["stage"]), h["point"])),
            "troubles_open": [e for e in troubles if not e.get("resolved_at")],
            "troubles_resolved": sum(1 for e in troubles if e.get("resolved_at") and recent(e.get("resolved_at"))),
            "upkeep": sorted(upkeep.values(), key=lambda u: u["at"], reverse=True)}


def retro_text(r, share=False):
    """振り返りを文章にする。share=True は講師へ渡す用で、キーワード・URL・サイト名・自由記述の理由を載せない。"""
    def when(value):
        try:
            return datetime.fromisoformat(value).astimezone(JST).strftime("%m/%d")
        except (TypeError, ValueError):
            return ""

    c = r["counts"]
    lines = [f"振り返り（直近{r['days']}日" + (f"・{r['floor']}" if r["floor"] and not share else "") + f"）：動いた記事 {r['articles']}・完了 {r['done']}・いま保留 {len(r['held_now'])}",
             f"やり直し：1記事あたり平均 {r['redo_per_article']} 回（機械の検査で不合格 {c['fail']}・上司の差し戻し {c['review_return']}・検品の差し戻し {c['inspect_return']}）｜保留にした回数 {c['hold']}｜合格 {r['passes']}"]
    dropped = sum(r["drops"].values())
    if dropped:
        lines.append(f"見送り：{dropped}（" + "・".join(f"{DROP_KINDS[k]} {v}" for k, v in r["drops"].items() if v) + "）"
                     + ("｜見送りが多い。キーワードを足す前に、同じ検索意図の記事がないか・公式ページで確かめられるかを確かめる（rules/genre-keyword.md）" if dropped >= 3 and dropped * 3 >= r["articles"] else ""))
    if r["stages"]:
        lines.append("工程ごと：" + "｜".join(f"{s['label']} 不合格{s['fail']}・差し戻し{s['review_return'] + s['inspect_return'] + s['self_return']}" + (f"・保留{s['hold']}" if s["hold"] else "") for s in r["stages"]))
    if r["top"]:
        lines.append("\nつまずきの多い順（同じ内容をまとめた回数）")
        for i, g in enumerate(r["top"][:8], 1):
            free = g["kind"] != "fail"
            example = "（内容は記事ごとに違うため、件数だけを載せる）" if share and free else reason_key(g["example"])[:110] if share else g["example"][:110]
            lines.append(f"  {i}. [{g['stage_label'] or '工程の外'}・{g['label']}] ×{g['count']}（{g['jobs']}記事）{'最新の例：' if free and not share else ''}{example}")
    else:
        lines.append("\nつまずきの記録はありません。")
    if r.get("review_misses"):
        lines.append(f"\n上司の差し戻しの内訳（どの確認で×が付いたか。差し戻し {c['review_return']}回のうち、その確認に×が付いた回数）")
        for i, m in enumerate(r["review_misses"][:12], 1):
            lines.append(f"  {i}. [{m['label']}] {m['point']} ×{m['count']}（{m['jobs']}記事）")
    if r.get("handed_on"):
        lines.append("\n差し戻さずに引き継いだ上司の指摘（次の工程で直し、検品で確かめる。いま作業票に残っている分）")
        for i, h in enumerate(r["handed_on"][:10], 1):
            lines.append(f"  {i}. [{h['label']}] {h['point']} ×{h['count']}")
    if r["repeated"]:
        lines.append(f"\n同じつまずきが3回以上：{len(r['repeated'])}種類。「もっと注意する」では直らない。資料・道具・完成条件・役割・記録・権限のどれが足りないかを見直す（rules/learning-log.md）。")
    if r["troubles_open"]:
        lines.append(f"\n作業票の外の詰まり（未解決 {len(r['troubles_open'])}件）")
        for e in r["troubles_open"][:8]:
            lines.append(f"  {e['id']}（{when(e.get('at'))}・{TROUBLE_KINDS.get(e.get('kind'), TROUBLE_KINDS['other'])}）" + ("" if share else f"{'［' + e['floor'] + '］' if e.get('floor') else ''}{text_of(e.get('note'))[:110]}"))
    if r["troubles_resolved"]:
        lines.append(f"作業票の外の詰まりのうち、この期間に解決したもの：{r['troubles_resolved']}件")
    if r["upkeep"]:
        lines.append("\n保守の最後の実施")
        for u in r["upkeep"][:8]:
            lines.append(f"  {u['label']}：{when(u['at'])}" + ("" if share or not u["floor"] else f"（{u['floor']}）"))
    else:
        lines.append("\n保守の実施の記録はありません（rules/maintenance.md。行ったら upkeep で残す）。")
    if share:
        lines.append(f"\n（作業票の版 {BUILD}。キーワード・URL・サイト名・自由記述の理由は載せていません）")
    return "\n".join(lines)


def upkeep_due(base, jobs):
    """保守のうち、期日が来ているものを知らせる。記事の作業は止めない。"""
    entries = [e for e in load_office_log(base) if e.get("type") == "upkeep"]
    today, out = datetime.now(timezone.utc), []

    def age(value):
        try:
            return (today - datetime.fromisoformat(value)).days
        except (TypeError, ValueError):
            return None

    published = [j for j, _ in jobs if j.get("stage") == "done" and j.get("state") != "done_draft"]
    for floor in dict.fromkeys(j["floor_id"] for j in published):
        mine = [j for j in published if j["floor_id"] == floor]
        if any(j.get("review_level", "standard") == "standard" for j in mine) and max((age(j["updated_at"]) or 0) for j in mine) >= 7:
            last = max((text_of(e.get("at")) for e in entries if e.get("kind") == "weekly_recheck" and e.get("floor") == floor), default="")
            if not last or (age(last) or 0) >= 8:
                out.append(f"{floor}：週1本の抜き取り再確認が" + (f"{age(last)}日前から行われていません" if last else "まだ1回も行われていません") + "。直近に公開した記事を1本選び、別の実行で事実を照合し直す")
        checked = {text_of(e.get("keyword")) for e in entries if e.get("kind") == "query_check" and e.get("floor") == floor}
        waiting = [j["keyword"] for j in mine if 21 <= (age(j["updated_at"]) or 0) <= 60 and j["keyword"] not in checked]
        if waiting:
            out.append(f"{floor}：公開から3〜4週たった記事の検索語チェックが{len(waiting)}本あります（例：{'、'.join(waiting[:3])}）。Search Consoleで来ている検索語を見て、記事が答えていない条件を拾う")
    return out


def fetch_public(url):
    """ログインしていない状態で、公開URLを開く。(HTTPの状態, 本文) を返す。この実行環境から外へつなげないときは (None, 理由)。"""
    if OFFLINE[0] or os.environ.get("AIO_OFFLINE") == "1":
        return None, "offline"
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; AIOfficeArticleJob/1.0)", "Accept": "text/html,application/xhtml+xml", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            return res.status, res.read(4_000_000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception as exc:  # 外へつなげない実行環境・名前解決の失敗・時間切れなど
        return None, type(exc).__name__


def loose(text):
    """照らし合わせ用に、タグ・記号・空白を取り除く（WordPressが引用符やダッシュを書き換えても合うようにする）。"""
    return re.sub(r"[\W_]+", "", html_lib.unescape(re.sub(r"<[^>]+>", "", text)))


def public_match(article, page):
    """公開ページに、検品した本文が載っているかを確かめる。全部のH2と、本文から等間隔に抜き取った段落の書き出しを探す。"""
    body = loose(re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", "", page))
    heads = [h for h in (loose(h) for h in h2_list(article)) if len(h) >= 4]
    paras = [p[:40] for p in (loose(p) for p in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", article)) if len(p) >= 30]
    sample = paras[::max(1, len(paras) // 5)][:5]
    return {"h2": len(heads), "h2_found": sum(1 for h in heads if h in body), "sample": len(sample), "sample_found": sum(1 for p in sample if p in body),
            "permit_left": "aio-permit:" in page}


def balloon_sides(job, page):
    """会話の吹き出しの向き。質問する読者役は左、教える案内役は右。テーマが出力した向きを、公開ページで確かめる。"""
    sides = re.findall(r"c-balloon\s+-bln-(left|right)", page)
    if isinstance(job.get("talk"), dict) and sides and any(side != ("left", "right")[i % 2] for i, side in enumerate(sides)):
        return ["会話の吹き出しの向きが決まりと違います。質問する読者役のアイコンは左、教える案内役のアイコンは右にしてください。"
                + BALLOON_FIX + "。公開したまま、接続の記事更新で本文を直します"]
    return []


class ArticleImages(HTMLParser):
    """同じ画像のサムネイル・遅延読み込み・CDNのパスを照合する。altや単純な枚数だけでは合格にしない。"""
    def __init__(self, html):
        super().__init__()
        self.paths = Counter()
        self.feed(re.sub(r"(?is)<(script|style|noscript|template)\b.*?</\1>", "", html))
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag != "img":
            return
        attrs = dict(attrs)
        for field in ("data-src", "data-lazy-src", "data-original", "src", "data-srcset", "srcset"):
            url = text_of(attrs.get(field))
            if not url or url.lower().startswith("data:"):
                continue
            if field.endswith("srcset"):
                url = url.split()[0]
            try:
                path = unquote(urlsplit(url).path)
            except ValueError:
                continue
            path = re.sub(r"^.*?/wp-content/uploads/", "/wp-content/uploads/", path)
            path = re.sub(r"\.(png|jpe?g|gif|webp)\.(webp|avif)$", r".\1", path, flags=re.I)
            path = re.sub(r"-\d{2,5}x\d{2,5}(?=\.[^./]+$)", "", path)
            if path:
                self.paths[path] += 1
                return


def verify_public(job, d, pub, errors, flags):
    """公開できたかを、担当の申告ではなく、公開ページそのもので確かめる。作業票が開けないときは、担当が保存した公開ページ（published.html）を照合する。"""
    url, article = pub["url"], read_text(d / "article_final.html")
    status, page = fetch_public(url + ("&" if "?" in url else "?") + f"aiocheck={int(datetime.now(timezone.utc).timestamp())}")
    how = "作業票が公開URLを開いて照合"
    if status in (404, 410):
        errors.append(f"公開URLを開くと {status}（ページがありません）でした。公開できていないか、url が違います。接続先で投稿の状態とURLを確かめてください")
        return {}
    if status != 200:
        saved, why = d / "published.html", f"HTTP {status}" if status else f"この実行環境からは外へつなげません：{page}"
        if not saved.is_file():
            errors.append(f"作業票から公開URLを開けませんでした（{why}）。ログインしていない状態で公開URLを開き、ページのHTMLをそのまま published.html に保存してください。作業票が、検品した本文と照らし合わせます")
            return {}
        page, how = read_text(saved), "保存した公開ページ（published.html）と照合"
        if re.sub(r"^https?://", "", url).rstrip("/") not in page:
            errors.append("published.html の中に、この記事のURLが見当たりません。別のページを保存していないか確かめ、公開URLのページを保存し直してください")
            return {}
    errors.extend(balloon_sides(job, page))
    images = ArticleImages(article).paths
    missing = images - ArticleImages(page).paths
    if missing or not images:
        errors.append(f"検品した本文の画像を公開ページで確認できません（不足{sum(missing.values())}枚／本文{sum(images.values())}枚）。再投稿せず、同じ投稿の画像と公開ページを照合してください")
    m = public_match(article, page)
    if m["permit_left"]:
        errors.append("公開ページの本文に、許可証の1行（aio-permit）が残っています。関所の入っていないサイトでは、許可証を本文に足しません。本文から取り除いてください")
    # 見出しは8割以上、本文の抜き取りは6割以上が公開ページにあること。照らし合わせる材料が1つもない本文は、合格にしない
    if m["h2"] + m["sample"] == 0 or m["h2_found"] * 5 < m["h2"] * 4 or m["sample_found"] * 5 < m["sample"] * 3:
        errors.append(f"公開ページの中身が、検品した本文（article_final.html）と合いません（見出し {m['h2_found']}/{m['h2']}、本文の抜き取り {m['sample_found']}/{m['sample']}）。"
                      "別の記事のURLを書いていないか、保存した内容が違っていないか、古いキャッシュが残っていないかを確かめてください")
    want = loose(text_of(json_file(d / "meta.json", {}).get("description")))[:24]
    got = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']*)', page or "", flags=re.I)
    if want and got and want not in loose(html_lib.unescape(got.group(1))):
        flags.append("検索結果に出る説明文が、書いた説明文（meta.json の description）になっていません。本文の冒頭が自動で使われています。テーマやプラグインの説明文の欄へ入れる方法を確かめます")
    return {"public_check": how, "public_h2": f"{m['h2_found']}/{m['h2']}", "public_images": sum(images.values()) - sum(missing.values())}


def cmd_connect(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    path = base / "connections.json"
    data = json_file(path, {})
    if not isinstance(data.get("floors"), dict):
        data["floors"] = {}
    floors = data["floors"]
    if a.name:
        if not a.floor:
            sys.exit("--floor に、サイト名（フロア）を指定してください")
        conns = [c for c in floors.get(a.floor, []) if isinstance(c, dict)]
        cur = next((c for c in conns if c.get("name") == a.name), None)
        if a.remove:
            floors[a.floor] = [c for c in conns if c is not cur]
            write_json(path, data)
            print(f"接続「{a.name}」を、{a.floor} の一覧から外しました。")
        else:
            ops = [o.strip() for o in (a.ops or "").split(",") if o.strip()]
            bad = [o for o in ops if o not in OPS]
            if bad:
                sys.exit(f"--ops に使えるのは {'、'.join(OPS)} です（指定：{'、'.join(bad)}）")
            if cur is None and (not a.kind or not ops):
                sys.exit("新しい接続は、--kind（種類）と --ops（使い道）を付けて登録してください")
            if cur is None:
                cur = {"name": a.name}
                conns.append(cur)
            if a.kind:
                cur["kind"] = a.kind
            if ops:
                cur["operations"] = ops
            if a.note:
                cur["note"] = a.note.strip()[:200]
            if a.verified:
                cur["verified_at"] = now()
            if a.gate_blocked:
                if "publish" not in cur.get("operations", []):
                    sys.exit("関所の拒否テストは、公開に使う接続で行います。この接続の使い道に publish がありません")
                cur["gate_checked_at"] = now()
                cur.pop("no_gate_at", None)
            if a.no_gate:
                if "publish" not in cur.get("operations", []):
                    sys.exit("--no-gate は、公開に使う接続に付けます。この接続の使い道に publish がありません")
                cur["no_gate_at"] = now()
            floors[a.floor] = conns
            # 同じ使い道を2つの接続に持たせると、どちらで行ったかが分からなくなる
            for op in cur.get("operations", []):
                twins = [c["name"] for c in conns if c is not cur and op in c.get("operations", [])]
                if twins:
                    print(f"注意：{OPS[op]}に使う接続が2つ以上あります（{a.name}、{'、'.join(twins)}）。使う接続を1つに決め、もう一方の使い道から外してください。")
            write_json(path, data)
            print(f"接続を登録しました（{a.floor}）。鍵・パスワード・トークンの値は、ここにも台帳にも書きません。")
    shown = {k: v for k, v in load_connections(base).items() if not a.floor or k == a.floor}
    if not any(shown.values()):
        print("接続の一覧は、まだ登録されていません。\n例：connect --jobs-dir <作業票の保存先> --floor \"<サイト名>\" --name \"WordPress.com連携\" --kind wpcom --ops draft,media,update,publish --verified")
        return 0
    for floor, conns in shown.items():
        if conns:
            print(f"\n{floor} の接続\n" + connection_lines(conns))
            missing = [OPS[o] for o in ("draft", "media", "publish") if not any(o in c.get("operations", []) for c in conns)]
            if missing:
                print(f"  注意：{'・'.join(missing)}に使う接続が登録されていません。")
    return 0


def cmd_trouble(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    if (a.bind or a.block) and a.resolve:
        sys.exit("詰まりの解決と対象操作の指定は別々に行ってください")
    if a.bind or a.block:
        if not a.block or not (a.bind or a.note):
            sys.exit("対象操作 --block と、既存の番号 --bind または新規の記録 --note が必要です")
        if a.floor:
            if a.floor.startswith("*.") and not re.fullmatch(r"\*\.[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", a.floor):
                sys.exit("ドメインの指定は '*.example.org' の形で指定してください")
            if not any(block_applies(a.floor, f, c.get("site")) for f, c in load_plan(base)["sites"].items()):
                sys.exit("この範囲に一致するサイトがノルマ表にありません")
    if a.bind:
        entries = load_office_log(base)
        hit = next((e for e in entries if e.get("id") == a.bind and e.get("type") == "trouble" and not e.get("resolved_at")), None)
        if hit is None:
            sys.exit("未解決の詰まりが見つかりません")
        hit.update(block=a.block, block_scope=a.floor or hit.get("floor", ""))
        write_json(base / "office_log.json", entries)
        print(f"{a.bind} が解決するまで、{hit['block_scope'] or 'オフィス全体'} の {a.block} を配布しません。")
    elif a.resolve:
        entries = load_office_log(base)
        hit = next((e for e in entries if e.get("id") == a.resolve and e.get("type") == "trouble"), None)
        if hit is None:
            sys.exit(f"{a.resolve} という詰まりの記録はありません")
        hit.update(resolved_at=now(), resolved_note=(a.note or "").strip()[:300])
        write_json(base / "office_log.json", entries)
        print(f"{a.resolve} を解決済みにしました。")
    elif a.note:
        if len(a.note.strip()) < 12:
            sys.exit("--note に、何をしようとして、何が起きて、何が足りないかを書いてください")
        e = add_office_log(base, "trouble", kind=a.kind, floor=a.floor, note=a.note.strip()[:400], block=a.block)
        print(f"詰まりを記録しました（{e['id']}・{TROUBLE_KINDS[a.kind]}）。この操作だけを止めて、依存しない仕事を進めます。解決したら trouble --resolve {e['id']} で閉じます。")
    open_now = [e for e in load_office_log(base) if e.get("type") == "trouble" and not e.get("resolved_at")]
    print(f"\n未解決の詰まり：{len(open_now)}件" + "".join(f"\n  {e['id']}｜{TROUBLE_KINDS.get(e.get('kind'), TROUBLE_KINDS['other'])}｜{text_of(e.get('floor')) or 'オフィス全体'}｜{text_of(e.get('note'))[:90]}" for e in open_now))
    print("\n" + write_board(base))
    return 0


def cmd_upkeep(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    if len(a.note.strip()) < 12:
        sys.exit("--note に、何を確かめて、どうだったか（直した内容か、直さなかった理由）を書いてください")
    e = add_office_log(base, "upkeep", kind=a.kind, floor=a.floor, keyword=a.keyword, url=a.url if is_url(a.url) else "", note=a.note.strip()[:400])
    print(f"保守を記録しました（{e['id']}・{UPKEEP_KINDS[a.kind]}・{a.floor}）。")
    print("\n" + write_board(base))
    return 0


def cmd_retro(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    r = retro_data(base, max(1, a.days), a.floor or None)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(retro_text(r, share=a.share))
    return 0


# ---------- 導入チェック・巻き戻りと二重投稿の見張り ----------

SETUP_ITEMS = {"image": "画像を1枚生成して、ファイルに保存できた", "subagent": "サブエージェントを、指定のモデルと推論レベルで起動できた",
               "research": "YouTubeの字幕・コメントと、Yahoo!知恵袋を開いて読めた"}
# 確かめておくと速くなる項目。確かめていなくても、記事は始められる
SETUP_OPTIONAL = {"pool": "サブエージェントを、枠の数だけ同時に起動できた（少なければ plan --parallel を、その数にする）",
                  "newchat_image": "新規チャットで画像を1枚生成し、ファイルとして受け取れた（サブエージェントの枠を使わずに）",
                  "newchat_wp": "新規チャットから、WordPressの接続で下書きを保存できた"}


def stamp(value):
    try:
        return datetime.fromisoformat(text_of(value).replace("Z", "+00:00")).astimezone(JST).strftime("%m/%d %H:%M")
    except ValueError:
        return "不明"


def all_jobs(base):
    return day_counts(base)[2]


UNREACHED = [0]   # 続けて届かなかった回数。外へつなげない実行環境で、サイトの数だけ待たないようにする
OFFLINE = [False]  # today --offline（または環境変数 AIO_OFFLINE=1）：サイトへ接続しない。外への接続を実行環境が拒否して、コマンドごと中断されるときに使う


def fetch_json(url):
    """認証なしで読める情報を取る。(届いたか, 中身)。届かない・JSONでないときは中身が None。"""
    if UNREACHED[0] >= 2:
        return False, None
    status, body = fetch_public(url + ("&" if "?" in url else "?") + f"aiocheck={int(datetime.now(timezone.utc).timestamp())}")
    UNREACHED[0] = UNREACHED[0] + 1 if status is None else 0
    if status != 200:
        return status is not None and status != 0, None
    try:
        return True, json.loads(body)
    except ValueError:
        return True, None


def gate_status(site):
    """サイトの関所の状態（動いているか・通した件数・最後に通した時刻）。関所がない・届かないときは None。"""
    reach, data = fetch_json(site.rstrip("/") + "/wp-json/aio-gate/v1/status")
    return reach, data if isinstance(data, dict) and "passed" in data else None


def published_with_slug(site, slug):
    """そのスラッグの公開済みの投稿（WordPressが認証なしで返す範囲）。(確かめられたか, 投稿か None)。"""
    from urllib.parse import quote
    reach, data = fetch_json(site.rstrip("/") + f"/wp-json/wp/v2/posts?slug={quote(slug)}&_fields=id,slug,link,date_gmt,title")
    if not isinstance(data, list):
        return False, None
    hit = next((p for p in data if isinstance(p, dict) and p.get("slug") == slug), None)
    return True, hit


def job_slug(d):
    meta = json_file(Path(d) / "meta.json", {})
    return text_of(meta.get("slug")) if not meta.get("is_template") else ""


def floor_site(base, floor, jobs):
    site = text_of((load_plan(base)["sites"].get(floor) or {}).get("site"))
    if not URL.match(site):
        site = next((j.get("site_url", "") for j, _ in jobs if j.get("floor_id") == floor and URL.match(j.get("site_url", ""))), "")
    return site.rstrip("/")


def fill_site(job, d):
    """サイトのURLを書かずに作った作業票へ、同じサイトの登録（ノルマ表・ほかの作業票）からURLを補う。
    URLがないまま進むと、検品まで合格したあとの公開の許可証で初めて止まる。"""
    if URL.match(text_of(job.get("site_url"))):
        return False
    site = floor_site(Path(d).parent, job["floor_id"], all_jobs(Path(d).parent))
    if not URL.match(site):
        return False
    job["site_url"] = site
    log(job, "site", line=f"サイトのURLを補った：{site}")
    write_json(Path(d) / "job.json", job)
    return True


def local_publishes(jobs, floor):
    """この保存先の作業票に残っている「公開した」記録（公開の工程の合格と、復元した記録）。"""
    times = []
    for job, _ in jobs:
        if job.get("floor_id") != floor or job.get("pending_publish"):
            continue
        for e in job.get("events", []):
            if isinstance(e, dict) and ((e.get("kind") == "pass" and e.get("stage") == "publish" and job.get("state") != "done_draft") or e.get("kind") == "adopt"):
                times.append(text_of(e.get("at")))
    return sorted(t for t in times if t)


def rollback_signs(base, floor, jobs, deep=False):
    """作業票の保存先が古い状態へ戻っていないかを、サイトの側の記録と突き合わせる。

    サイトは、作業票の保存先とは別の場所にあり、巻き戻らない。関所が通した件数と、公開済みの投稿のスラッグを手がかりにする。
    返すのは (サイトに届いたか, 食い違いの一覧, 関所の状態)。
    """
    site, signs = floor_site(base, floor, jobs), []
    if not site:
        return False, signs, None
    reach, gate = gate_status(site)
    mine = [(j, d) for j, d in jobs if j.get("floor_id") == floor]
    local = local_publishes(jobs, floor)
    memo_path = Path(base) / "reconcile.json"
    memo = json_file(memo_path, {})
    seen = memo.get(floor) if isinstance(memo.get(floor), dict) else {}
    if gate:
        # 公開の工程を進めている最中の記事は、関所を通ったあと、作業票の合格がまだ付いていないことがある
        in_flight = sum(1 for j, _ in mine if j["stage"] == "publish" and j["state"] == "working")
        missing = 0
        if "gate_passed" in seen and "local" in seen:
            missing = (int(gate["passed"]) - int(seen["gate_passed"])) - (len(local) - int(seen["local"])) - in_flight
        elif gate.get("last_passed_at") and not in_flight:
            try:
                newest = datetime.fromisoformat(local[-1]) if local else None
                if newest is None or datetime.fromisoformat(gate["last_passed_at"]) - newest > timedelta(minutes=10):
                    missing = 1
            except ValueError:
                missing = 0
        if missing > 0:
            signs.append(f"サイトの関所は、この保存先の作業票に記録のない公開を{missing if 'gate_passed' in seen else '1件以上'}通しています"
                         f"（関所が最後に通した時刻 {stamp(gate.get('last_passed_at'))}、作業票に残る最後の公開 {stamp(local[-1]) if local else 'なし'}）。作業票の保存先が、古い状態へ戻った疑いがあります")
    if deep:
        for job, d in mine:
            slug = job_slug(d)
            if not slug or job.get("hold_kind") == "dropped":
                continue
            ok, post = published_with_slug(site, slug)
            reach = reach or ok
            if post and job["stage"] != "done" and not job.get("redo_of"):
                signs.append(f"「{job['keyword']}」は、サイトでは公開済み（投稿ID {post.get('id')}・{post.get('link', '')}）なのに、作業票は工程{STAGES.index(job['stage']) + 1}/7の途中です。"
                             f"新しい投稿を作らず、adopt --job {d} --url {post.get('link', '<公開URL>')} で公開済みとして記録します")
            elif ok and not post and job["stage"] == "done" and job.get("state") == "done" and not job.get("recovered"):
                signs.append(f"「{job['keyword']}」は、作業票では公開済みですが、サイトにそのスラッグ（{slug}）の公開記事が見つかりません（予約投稿・スラッグの変更・非公開のどれかを確かめる）")
    if gate and not signs:
        memo[floor] = {"gate_passed": int(gate["passed"]), "local": len(local), "checked_at": now(), "reach": True, "gate": True}
        write_json(memo_path, memo)
    else:
        memo[floor] = dict(seen, checked_at=now(), signs=len(signs), reach=bool(reach))   # 届かなかったときも控えて、20分は開き直さない
        if reach:
            memo[floor]["gate"] = bool(gate)    # サイトに届いたときだけ、関所の有無を控える（届かないときは、前に確かめた結果のまま）
        write_json(memo_path, memo)
    return reach, signs, gate


def gate_absent(base, floor):
    """このサイトに公開の関所が入っていないことを、サイトを開いて確かめた記録があるか（today が20分おきに確かめ直す）。"""
    seen = json_file(Path(base) / "reconcile.json", {}).get(floor)
    return isinstance(seen, dict) and seen.get("reach") is True and seen.get("gate") is False


def cmd_reconcile(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    jobs = all_jobs(base)
    floors = [a.floor] if a.floor else sorted({j["floor_id"] for j, _ in jobs} | set(load_plan(base)["sites"]))
    bad = 0
    for floor in floors:
        site = floor_site(base, floor, jobs)
        if not site:
            print(f"{floor}：サイトのURLが分かりません（plan --floor \"{floor}\" --site <URL> で登録する）")
            continue
        reach, signs, gate = rollback_signs(base, floor, jobs, deep=True)
        if reach and signs and a.accept:
            if any("途中です" in x or "見つかりません" in x for x in signs):
                sys.exit("--accept は使えません。公開済みなのに途中の作業票、または公開記事が見つからない作業票が残っています。先に adopt で記録するか、原因を確かめてください")
            if len(a.accept.strip()) < 15:
                sys.exit("--accept には、記録のない公開が何だったのか（どの記事を、誰が、どの手段で公開したか）を書いてください")
            entry = add_office_log(base, "trouble", kind="other", floor=floor, note=("突き合わせ：作業票に記録のない公開を、理由つきで受け入れた：" + a.accept.strip())[:400])
            entry_log = load_office_log(base)
            for e in entry_log:
                if e.get("id") == entry["id"] and e.get("type") == "trouble":
                    e["resolved_at"] = now()
            write_json(base / "office_log.json", entry_log)
            memo = json_file(base / "reconcile.json", {})
            memo[floor] = {"gate_passed": int(gate["passed"]), "local": len(local_publishes(jobs, floor)), "checked_at": now(), "accepted": a.accept.strip()[:400]}
            write_json(base / "reconcile.json", memo)
            print(f"\n{floor}（{site}）：記録のない公開を、理由つきで受け入れました（{entry['id']} として記録に残ります）。ここからの件数で、見張りを続けます")
            continue
        if not reach:
            print(f"{floor}：作業票からサイトに届かないため、突き合わせできません。公開済みの投稿の一覧を接続から読み、作業票（status --jobs-dir）と1件ずつ見比べてください")
            continue
        print(f"\n{floor}（{site}）：" + ("食い違いはありません" if not signs else f"食い違いが{len(signs)}件あります") + (f"｜関所が通した公開 {gate['passed']}件・作業票に残る公開 {len(local_publishes(jobs, floor))}件" if gate else "｜関所は入っていません（スラッグだけで突き合わせ）"))
        for s in signs:
            print("  ・" + s)
        if signs:
            bad += len(signs)
            ok, latest = fetch_json(site + "/wp-json/wp/v2/posts?per_page=10&orderby=date&_fields=id,link,date,slug,title")
            if isinstance(latest, list) and latest:
                known_urls, known_slugs = set(), set()
                for job, d in jobs:
                    if job.get("floor_id") == floor and job["stage"] == "done":
                        known_urls.add(re.sub(r"^https?://", "", text_of(article_view(job, d).get("url"))).rstrip("/"))
                        known_slugs.add(job_slug(d))
                print("  サイトで最近公開された記事（作業票に公開の記録があるか）")
                for p in latest:
                    if isinstance(p, dict):
                        link = text_of(p.get("link"))
                        have = re.sub(r"^https?://", "", link).rstrip("/") in known_urls or (text_of(p.get("slug")) and text_of(p.get("slug")) in known_slugs)
                        print(f"    {text_of(p.get('date'))[:16]}　ID {p.get('id')}　{'記録あり' if have else '記録なし'}　{html_lib.unescape(text_of((p.get('title') or {}).get('rendered')))[:40]}　{link}")
                print(f"  「記録なし」が作業票で作った記事なら、adopt で記録します。作業票のフォルダが残っていないときは、\n"
                      f"    adopt --jobs-dir {base} --floor \"{floor}\" --keyword \"<その記事のキーワード>\" --url <公開URL> --reason \"<理由>\"")
    if bad:
        print("\n食い違いが解けるまで、そのサイトで新しい記事を始めません。公開済みなのに途中の作業票は adopt で記録し、すべて解けたら、もう一度 reconcile を実行します。"
              "作業票で作っていない公開（本人が別の手段で公開した記事など）だと確かめられたときだけ、reconcile --floor <サイト名> --accept \"<どの記事を、誰が、どの手段で公開したか>\" で受け入れます。"
              "作業票の保存先が巻き戻った原因（保存先が一時的な場所になっていないか）も調べ、trouble --kind other に書きます。")
    print("\n" + write_board(base))
    return 1 if bad else 0


def cmd_adopt(a):
    created = False
    if a.job:
        d = Path(a.job).expanduser().resolve()
        job = load_job(d)
    else:
        if not (a.jobs_dir and a.floor and text_of(a.keyword)):
            sys.exit("--job <作業票のフォルダ> か、--jobs-dir・--floor・--keyword の3つを指定してください")
        base = Path(a.jobs_dir).expanduser().resolve()
        jobs = all_jobs(base)
        same = [(j, p) for j, p in jobs if j.get("floor_id") == a.floor and keyword_key(j["keyword"]) == keyword_key(a.keyword) and not j.get("redo_of")]
        if same:
            job, d = same[0]
        else:
            site = floor_site(base, a.floor, jobs)
            if not site:
                sys.exit(f"{a.floor} のサイトのURLが分かりません。先に plan --floor \"{a.floor}\" --site <URL> で登録してください")
            key = hashlib.sha1((a.floor + "\n" + a.keyword.strip()).encode()).hexdigest()[:8]
            d = base / f"{datetime.now(timezone.utc):%Y%m%d}-{re.sub(r'[^A-Za-z0-9_-]', '-', a.floor)[:24]}-{key}"
            job = {"schema_version": 1, "job_id": d.name, "floor_id": a.floor, "site_url": site, "keyword": a.keyword.strip(), "review_level": "standard", "supervision": "off",
                   "publish_mode": "publish", "assets": "official_ok", "stage": "research", "state": "working", "created_at": now(), "updated_at": now(), "attempts": {s: 0 for s in STAGES}, "passes": []}
            created = True
    if job["stage"] == "done":
        sys.exit("この作業票は、すでに完了しています")
    if job.get("state") == "held" or job.get("pending_publish"):
        sys.exit("保留・見送り・予約中は adopt で完了にできません。予約済みなら元の投稿を照合してください")
    site = text_of(job.get("site_url"))
    if not is_url(a.url) or (URL.match(site) and host_of(a.url) != host_of(site)):
        sys.exit("--url に、この作業票のサイトの公開URLを書いてください")
    if len(a.reason.strip()) < 10:
        sys.exit("--reason に、なぜ作業票が途中のままなのか（保存先が巻き戻った、など）を書いてください")
    status, page = fetch_public(a.url)
    if status != 200:
        saved = d / "published.html"
        if status in (404, 410) or not saved.is_file() or re.sub(r"^https?://", "", a.url).rstrip("/") not in read_text(saved):
            sys.exit(f"公開URLを開いて確かめられませんでした（{'HTTP ' + str(status) if status else 'この実行環境からは外へつなげません'}）。"
                     "公開されていないなら adopt は使えません。外へつなげない環境では、ログインしていない状態で開いた公開ページのHTMLを published.html に保存してから、もう一度実行します")
        page = read_text(saved)
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
    first = job["keyword"].split()[0]
    if not title or loose(first).lower() not in loose(title.group(1)).lower():
        sys.exit(f"公開ページの題名に、キーワードの「{first}」が見当たりません。別の記事のURLでないか確かめてください")
    if created:
        d.mkdir(parents=True)
    job.update(stage="done", state="done", recovered={"url": a.url, "at": now(), "reason": a.reason.strip()[:300]}, updated_at=now())
    for key in ("hold_kind", "drop_kind", "hold_reason"):
        job.pop(key, None)
    log(job, "adopt", reasons=[a.reason.strip()[:300]], url=a.url)
    write_json(d / "job.json", job)
    print("公開済みとして記録しました（公開ページを開いて確かめました）。この記事の工程ごとの記録は復元していません。新しい投稿は作りません。\n" + status_line(job))
    print("\n" + write_board(d.parent))
    return 0


def site_categories(site):
    """記事を入れられるカテゴリー（「未分類」以外）の名前。認証なしで読める一覧から取る。確かめられないときは None。"""
    ok, cats = fetch_json(site.rstrip("/") + "/wp-json/wp/v2/categories?per_page=100&_fields=id,name,slug")
    if not isinstance(cats, list):
        return None
    names = []
    for c in cats:
        if isinstance(c, dict):
            name = html_lib.unescape(text_of(c.get("name"))).strip()
            if name.lower() not in NO_CATEGORY and text_of(c.get("slug")).lower() not in NO_CATEGORY:
                names.append(name)
    return names


CATEGORY_FIT = ("meta.json の category_fit に、そのカテゴリーにした理由（記事の主題とカテゴリーの関係）を15字以上で書いてください。"
                "サイトのカテゴリーに合うものがないときは、合わないカテゴリーへ入れません。既存の付け方（名前の粒度）に合わせた新しい名前を category に書き、"
                "category_new を true にします（下書きの工程で足します。本人の返事は待ちません）")


def same_category(a, b):
    tidy = lambda v: re.sub(r"\s+", " ", html_lib.unescape(text_of(v))).strip().lower()
    return tidy(a) == tidy(b)


CATEGORY_STOP = ("記事を入れるカテゴリーが、サイトに「未分類」しかありません。このままでは執筆の工程で止まるので、リサーチを始める前に用意します。"
                 "カテゴリーを足すとサイトの見え方が変わるため、サイトのテーマに合う名前とスラッグの案を1〜3個にまとめ、本人の許可を1回で取ってから作ります（rules/onboarding.md）")


def category_count(base, floor, site):
    """カテゴリーの数（未分類以外）。あると分かったサイトは1日おぼえておく。確かめられないときは None。"""
    path = Path(base) / "setup.json"
    setup = json_file(path, {})
    cache = setup.get("categories") if isinstance(setup.get("categories"), dict) else {}
    seen = cache.get(floor) if isinstance(cache.get(floor), dict) else {}
    try:
        fresh = seen.get("count") != 0 and datetime.now(timezone.utc) - datetime.fromisoformat(seen["at"]) < timedelta(hours=24)
    except (KeyError, TypeError, ValueError):
        fresh = False
    if fresh:
        return seen.get("count")
    if UNREACHED[0] >= 2:
        return None
    names = site_categories(site)
    if names is None and UNREACHED[0]:
        return None                      # この実行環境から届かなかった。控えずに、次の機会に確かめる
    cache[floor] = {"at": now(), "count": None if names is None else len(names)}
    setup["categories"] = cache
    write_json(path, setup)
    return cache[floor]["count"]


# ---------- 保存先の写し（バックアップ） ----------

def latest_event(base):
    """作業票の中で、いちばん新しい記録の時刻。"""
    return max((text_of(job.get("updated_at")) for job, _ in all_jobs(base)), default="")


def job_files(d, done=False):
    """作業票のフォルダのうち、写しに入れるファイル（公開まで終わった記事の画像は、写しに入れないので数えない）。"""
    for path in sorted(Path(d).rglob("*")):
        rel = path.relative_to(d)
        if (path.is_file() and not path.is_symlink() and "__pycache__" not in rel.parts and rel.suffix not in (".tmp", ".lock")
                and not (done and path.suffix.lower() in IMAGE_EXT)):
            yield rel, path


def tree_mark(d, done=False):
    """作業票のフォルダの中身の印。提出の前（job.json が動く前）に保存された本文や画像も、写しの対象にするために使う。"""
    h = hashlib.sha256()
    for rel, path in job_files(d, done):
        try:
            h.update(f"{rel.as_posix()}|{sha_file(path)}\n".encode("utf-8"))
        except OSError:
            h.update(f"{rel.as_posix()}|?\n".encode("utf-8"))
    return h.hexdigest()


def saved_after(d, done, made_at):
    """印のない古い写しと比べるとき：その写しより後に保存されたファイルがあるか。"""
    try:
        t = datetime.fromisoformat(text_of(made_at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return True
    return any(path.stat().st_mtime > t for _, path in job_files(d, done))


def is_done(job):
    return job["stage"] == "done" and job["state"] == "done"


def backup_gap(base):
    """最後の写しより後に動いた作業票の数と、最後の写しの記録。提出の前に保存しただけの作業票も数える。"""
    bk = json_file(Path(base) / "backup.json", {})
    since = text_of(bk.get("latest_event"))
    hashes = bk.get("job_hashes", {})
    marks = bk.get("job_marks") if isinstance(bk.get("job_marks"), dict) else None
    moved = [job for job, d in all_jobs(base) if text_of(job.get("updated_at")) > since
             or (hashes and hashes.get(d.name) != sha(d / "job.json"))
             or (marks is not None and marks.get(d.name) != tree_mark(d, is_done(job)))]
    return len(moved), bk


APPROVAL_NOTE = ("本人がいない実行で、WordPressの操作にツールの承認（Allow … to use WordPress のような確認）が出たら、接続を使えないのと同じに扱う。承認を待たない。"
                 "承認が出ない経路（このサイトに中継の接続が登録されていればそれ。なければ、定期実行を動かしている運営Dot本体）で行う。"
                 "どの経路でも承認が要るなら、この作業票だけ hold --kind owner で保留にし（理由に、どの操作に承認が要るかを書く）、ほかの作業票を先へ進める。"
                 "承認が期限切れになった操作は、結果を確かめる前にやり直さない（投稿・メディアの一覧で、できているかを先に見る。二重登録を防ぐ）。")
BACKUP_PART = 75 * 1024 * 1024    # 写しの1ファイルの上限。保管先（クラウドストレージの接続）は、1ファイル100MiBを超えると受け取らない
BACKUP_NAME = re.compile(r"^(aio-jobs-(?:changed-)?\d{8}-\d{6}(?:-[0-9a-f]{8})?)\.(?:zip(?:\.\d{3})?|manifest\.json)$")


def sha_file(path):
    """大きいファイルの検証値（読み込みは少しずつ）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def split_backup(target, info):
    """写しを、保管先が受け取れる大きさに分け、目録（全体と各ファイルの検証値）を書く。目録のパスと、置くファイルの名前を返す。"""
    whole, size = sha_file(target), target.stat().st_size
    parts = []
    if size > BACKUP_PART:
        with open(target, "rb") as src:
            for n in range(1, 1000):
                block = src.read(BACKUP_PART)
                if not block:
                    break
                part = target.with_name(f"{target.name}.{n:03d}")
                part.write_bytes(block)
                parts.append({"name": part.name, "size": len(block), "sha256": hashlib.sha256(block).hexdigest()})
        if sum(x["size"] for x in parts) != size:
            sys.exit("写しを分けられませんでした（大きすぎます）。直前の写しを残します")
        target.unlink()                       # 分けた写しと全体の両方を置くと、作業ディスクを2倍使う
    else:
        parts.append({"name": target.name, "size": size, "sha256": whole})
    manifest = target.with_name(target.stem + ".manifest.json")
    write_json(manifest, {"kind": "aio-backup-manifest", "file": target.name, "size": size, "sha256": whole, "parts": parts,
                          **{k: info[k] for k in ("made_at", "latest_event", "jobs", "build")},
                          **({"changed_since": info["base"]} if info.get("base") else {})})
    return manifest, [x["name"] for x in parts]


def tidy_backups(out, keep):
    """作業ディスクの古い写しを片づける。残すのは keep の世代（いま作った写し・保管先に置いた最後の写し・差分の元になる完全な写し）。"""
    gone, freed = set(), 0
    for path in sorted(Path(out).iterdir()):
        m = BACKUP_NAME.match(path.name)
        if not m or m.group(1) in keep or not path.is_file() or path.is_symlink():
            continue
        try:
            size = path.stat().st_size
            path.unlink()
        except OSError:
            continue                          # 消せない実行環境では、そのまま残す（写しの作成は止めない）
        gone.add(m.group(1))
        freed += size
    return len(gone), freed


def tidy_recorded(bk, keep, here):
    """毎回ちがうフォルダに書き出した写しも片づける。対象は、このプログラムが書き出して記録した世代だけ。空になったフォルダも消す。戻り値は、残っている世代の記録・片づけた数・空いた大きさ。"""
    left, gone, freed = [], 0, 0
    for row in rows(bk.get("copies")):
        folder, stem = Path(text_of(row.get("dir"))), text_of(row.get("stem"))
        if not stem or not folder.is_dir():
            continue
        if stem not in keep and folder != here:
            for path in sorted(folder.iterdir()):
                m = BACKUP_NAME.match(path.name)
                if m and m.group(1) == stem and path.is_file() and not path.is_symlink():
                    try:
                        size = path.stat().st_size
                        path.unlink()
                    except OSError:
                        continue
                    freed += size
            gone += 1
            if row.get("made") and not any(folder.iterdir()):
                with contextlib.suppress(OSError):
                    folder.rmdir()
        if folder.is_dir() and any((m := BACKUP_NAME.match(x.name)) and m.group(1) == stem for x in folder.iterdir()):
            left.append(row)
    return left, gone, freed


def drop_checked(bk, given):
    """保管先から取り直した照合用の写しを、目録の検証値と比べる。全部そろって一致したら、照合用のファイルだけを消す。合わなければ止める。"""
    manifest = json_file(text_of(bk.get("manifest")), {})
    want = {text_of(x.get("name")): x for x in rows(manifest.get("parts"))}
    whole = text_of(manifest.get("file"))
    if not want:
        sys.exit("最後の写しの目録が見つかりません。--checked なしで記録してください")
    home = Path(bk["file"]).parent.resolve()
    files = []
    for x in given:
        p = Path(x).expanduser().resolve()
        files += [f for f in sorted(p.iterdir()) if f.is_file()] if p.is_dir() else [p]
    seen, drop = set(), []
    for f in files:
        if f.parent == home:
            sys.exit("--checked には、保管先から取り直したファイルを渡してください（渡されたのは、作業ディスクの写しそのものです）")
        if f.name.endswith(".manifest.json") and f.name == Path(bk["manifest"]).name:
            drop.append(f)
            continue
        if f.name not in want and f.name != whole:
            continue                              # 写し以外のファイルには触れない
        if not f.is_file():
            sys.exit(f"照合用のファイルがありません：{f}")
        digest, size = sha_file(f), f.stat().st_size
        row = want.get(f.name) or {}
        if (digest, size) not in ((text_of(row.get("sha256")), row.get("size")), (text_of(manifest.get("sha256")), manifest.get("size"))):
            sys.exit(f"保管先から取り直した写しが、目録と合いません：{f.name}。記録していません。もう一度置き直してください")
        seen |= set(want) if digest == manifest.get("sha256") else {f.name}
        drop.append(f)
    if seen != set(want):
        sys.exit(f"照合用のファイルが足りません（{len(seen)}/{len(want)}個）。記録していません。全部を取り直してから渡してください")
    freed = sum(f.stat().st_size for f in drop)
    for f in drop:
        f.unlink(missing_ok=True)
    return freed


def free_stored_copies(base, bk):
    """空きが少ないとき、保管先に置いたと記録のある写しの本体を、次の backup を待たずに作業ディスクから消す（目録は残す）。戻り値は空いた大きさ。"""
    free = disk_free(base)
    if free is None or free >= DISK_LOW:
        return 0
    freed = 0
    for row in (bk, bk.get("full"), bk.get("last_stored")):
        if not isinstance(row, dict) or not text_of(row.get("stored")) or not backup_stem(row.get("file")):
            continue
        folder = Path(row["file"]).parent
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            m = BACKUP_NAME.match(path.name)
            if not m or m.group(1) != backup_stem(row["file"]) or path.name.endswith(".manifest.json") or not path.is_file() or path.is_symlink():
                continue
            try:
                size = path.stat().st_size
                path.unlink()
            except OSError:
                continue
            freed += size
    return freed


TRIM_DAYS = 2        # 公開した直後の手直し・作り直しで使うため、公開から2日は残す


def done_images(base, days=TRIM_DAYS):
    """公開まで終わった記事の、作業用の画像。同じ画像がWordPressにあり、写し（backup）にも入れていないもの。作り直しの途中で見比べる記事は除く。"""
    jobs = all_jobs(base)
    limit = datetime.now(timezone.utc) - timedelta(days=days)
    in_use = {Path(text_of(j.get("redo_of"))).name for j, _ in jobs if j.get("redo_of") and not is_done(j)}
    out = []
    for job, d in jobs:
        try:
            ended = datetime.fromisoformat(text_of(job.get("updated_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if is_done(job) and ended <= limit and d.name not in in_use:
            out += [p for p in d.rglob("*") if p.suffix.lower() in IMAGE_EXT and p.is_file() and not p.is_symlink()]
    return out


def trim_done_images(base, days):
    count = freed = 0
    for path in done_images(base, days):
        try:
            size = path.stat().st_size
            path.unlink()
        except OSError:
            continue
        count, freed = count + 1, freed + size
    return count, freed


def cmd_trim(a):
    """公開済みの記事の作業用の画像を片づける。本人の許可が記録されるまでは、数えるだけで消さない。"""
    base = Path(a.jobs_dir).expanduser().resolve()
    record = base / "trim.json"
    rule = json_file(record, {})
    if a.stop:
        write_json(record, dict(rule, auto=False, stopped_at=now()))
        print("自動の片づけを止めました。")
        return 0
    decision = a.owner_decision.strip()
    if decision and len(decision) < 8:
        sys.exit("--owner-decision には、本人の返事をそのまま書いてください")
    if a.days < 1:
        sys.exit("--days は1以上にしてください（公開した直後の手直しで使います）")
    if decision:
        rule = {"auto": True, "days": a.days, "owner_decision": decision[:300], "at": now()}
        write_json(record, rule)
    if not rule.get("auto"):
        files = done_images(base, a.days)
        size = sum(p.stat().st_size for p in files) // (1024 * 1024)
        print(f"公開から{a.days}日を過ぎた記事の、作業用の画像：{len(files)}枚・{size}MiB（まだ消していません）。")
        print("同じ画像はWordPressに登録済みで、写し（backup）にも入れていません。本文・調査の記録・作業票は対象外です。")
        print(f"本人に1回だけ聞きます：「公開済みの記事の作業用の画像を、公開から{a.days}日で自動で片づけてよいですか？（元に戻せません。サイトの画像はそのままです）」")
        print(f"許可が出たら：{Path(sys.argv[0])} trim --jobs-dir {base} --owner-decision \"<本人の返事>\"　次からは backup のたびに自動で片づけます。")
        return 0
    count, freed = trim_done_images(base, rule.get("days") or TRIM_DAYS)
    print(f"公開済みの記事の作業用の画像{count}枚（{freed // (1024 * 1024)}MiB）を片づけました。次からは backup のたびに自動で片づけます（止めるとき：trim --stop）。")
    return 0


@contextlib.contextmanager
def room_for_copy(out, stem):
    """空きが足りずに写しを作れなかったとき、書きかけを消し、記事の作業を止めない案内で終える。"""
    try:
        yield
    except OSError as exc:
        if exc.errno not in (errno.ENOSPC, errno.EDQUOT):
            raise
        for path in Path(out).glob(stem + ".*"):
            path.unlink(missing_ok=True)
        sys.exit("作業ディスクの空きが足りず、写しを作れませんでした（書きかけは消しました。前の写しは保管先に残っています）。"
                 "記事の作業は止めず、進行中の記事の公開を先に終える。空きは trim と、大きいフォルダの調べで作る。")


def backup_stem(value):
    """写しの記録（ZIPか目録のパス）から、世代の名前。"""
    m = BACKUP_NAME.match(Path(str(value or "")).name)
    return m.group(1) if m else ""


def assemble_backup(manifest, temp):
    """目録から、分けた写しを1つのZIPに戻す。大きさと検証値が合わなければ使わない。"""
    try:
        doc = json.loads(Path(manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sys.exit(f"目録を読めません：{manifest}")
    if not isinstance(doc, dict) or doc.get("kind") != "aio-backup-manifest" or not isinstance(doc.get("parts"), list) or not doc["parts"]:
        sys.exit("このファイルは、backup が書いた目録（manifest.json）ではありません")
    joined = Path(temp) / "assembled.zip"
    h = hashlib.sha256()
    with open(joined, "wb") as out:
        for part in doc["parts"]:
            name = text_of(part.get("name")) if isinstance(part, dict) else ""
            src = Path(manifest).parent / name
            if not BACKUP_NAME.match(name) or not src.is_file() or src.is_symlink():
                sys.exit(f"分けた写しが足りません：{name or '（名前なし）'}。目録と同じフォルダーに、分けたファイルを全部置いてください")
            if src.stat().st_size != part.get("size") or sha_file(src) != part.get("sha256"):
                sys.exit(f"分けた写しの大きさか検証値が、目録と合いません：{name}。保管先から取り直してください")
            with open(src, "rb") as f:
                for block in iter(lambda: f.read(1024 * 1024), b""):
                    out.write(block)
                    h.update(block)
    if joined.stat().st_size != doc.get("size") or h.hexdigest() != doc.get("sha256"):
        sys.exit("つなぎ直した写しの検証値が、目録と合いません。この写しは使いません")
    return joined


def cmd_backup(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    record = base / "backup.json"
    bk = json_file(record, {})
    if text_of(a.stored).strip():
        if not text_of(bk.get("file")):
            sys.exit("まだ写しがありません。先に backup --jobs-dir <保存先> で写しを作ってください")
        if a.checked:
            print(f"保管先から取り直した写しは、目録と一致しました。照合用のファイル（{drop_checked(bk, a.checked) // (1024 * 1024)}MiB）は片づけました。")
            bk["checked_at"] = now()
        bk.update(stored=text_of(a.stored).strip()[:300], stored_at=now())
        if isinstance(bk.get("full"), dict) and backup_stem(bk["full"].get("file")) == backup_stem(bk["file"]):
            bk["full"]["stored"] = bk["stored"]
        write_json(record, bk)
        print(f"写しを置いた場所を記録しました：{bk['stored']}（{Path(bk['file']).name}）")
        freed = 0 if getattr(a, "keep_old", False) else free_stored_copies(base, bk)
        if freed:
            print(f"空きが少ないので、保管先に置いた写しの本体（{freed // (1024 * 1024)}MiB）を、作業ディスクから片づけました。目録は残しています。戻すときは、保管先から取り直します。")
        print("作業ディスクの古い写しは、次に backup を実行したときに片づけます（残すのは、新しい写しと、保管先に置いた最後の写し）。")
        return 0
    jobs = all_jobs(base)
    out = Path(a.out).expanduser().resolve() if a.out else base.parent / "aio-backup"
    if out == base or base in out.parents:
        sys.exit("写しの出力先は、作業票の保存先の外にしてください")
    made = not out.exists()
    out.mkdir(parents=True, exist_ok=True)
    if not getattr(a, "keep_old", False):
        freed = free_stored_copies(base, bk)
        rule = json_file(base / "trim.json", {})
        if rule.get("auto"):
            freed += trim_done_images(base, rule.get("days") or TRIM_DAYS)[1]
        if freed:
            print(f"作業ディスクを{freed // (1024 * 1024)}MiB空けました（保管先に置いた写しの本体・本人が許可した公開済みの記事の画像）。")
    done = {d.name for job, d in jobs if is_done(job)}
    full = bk.get("full") if isinstance(bk.get("full"), dict) else ({"file": bk["file"], "made_at": bk.get("made_at"), "latest_event": bk.get("latest_event"),
                                                                     "job_hashes": bk["job_hashes"], "stored": text_of(bk.get("stored")),
                                                                     **({"job_marks": bk["job_marks"]} if isinstance(bk.get("job_marks"), dict) else {})}
                                                                    if text_of(bk.get("file")) and isinstance(bk.get("job_hashes"), dict) and bk.get("kind") != "changed" else None)
    changed = bool(getattr(a, "changed", False))
    if changed and not full:
        print("完全な写しがまだないので、今回は完全な写しを作ります（変わった分だけの写しは、完全な写しが元になります）。")
        changed = False
    hashes = {d.name: sha(d / "job.json") for _, d in jobs}
    marks = {d.name: tree_mark(d, d.name in done) for _, d in jobs}
    only = None
    if changed:
        # 提出の前に保存しただけの作業票（job.json は動いていない）も入れる。作業領域が古い状態に戻ったとき、途中の本文や画像を失わないため
        was = full.get("job_marks") if isinstance(full.get("job_marks"), dict) else None
        only = {d.name for _, d in jobs if full["job_hashes"].get(d.name) != hashes[d.name]
                or (was.get(d.name) != marks[d.name] if was is not None else saved_after(d, d.name in done, full.get("made_at")))}
    target, count, skipped = out / f"aio-jobs-{'changed-' if changed else ''}{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.zip", 0, 0
    if target.exists() or target.with_name(target.stem + ".manifest.json").exists():
        target = target.with_name(f"{target.stem}-{os.urandom(4).hex()}.zip")
    info = {"made_at": now(), "latest_event": latest_event(base), "jobs": len(jobs), "build": BUILD, "job_hashes": hashes, "job_marks": marks}
    if changed:
        info.update(kind="changed", base={"file": Path(full["file"]).name, "made_at": full.get("made_at"), "latest_event": full.get("latest_event")})
    mtimes = {}
    with room_for_copy(out, target.stem):
        with tempfile.TemporaryDirectory(dir=out) as temp:
            incoming = Path(temp) / target.name
            with zipfile.ZipFile(incoming, "w", zipfile.ZIP_DEFLATED) as z:
                for path in sorted(base.rglob("*")):
                    rel = path.relative_to(base)
                    if (not path.is_file() or path.is_symlink() or "__pycache__" in rel.parts
                            or rel.name in ("backup.json", "aio-backup.json") or rel.suffix in (".tmp", ".lock")):
                        continue
                    if rel.parts[0] in done and path.suffix.lower() in IMAGE_EXT:
                        skipped += 1
                        continue
                    if only is not None and len(rel.parts) > 1 and rel.parts[0] in hashes and rel.parts[0] not in only:
                        continue                  # 完全な写しのあと動いていない作業票は、入れない
                    before = path.stat()
                    z.write(path, rel.as_posix())
                    after = path.stat()
                    if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
                        sys.exit("バックアップ中にファイルが動きました。直前の写しを残します。保存が終わってから再試行してください")
                    mtimes[rel.as_posix()] = before.st_mtime_ns
                    count += 1
                z.writestr("aio-backup.json", json.dumps(dict(info, mtimes_ns=mtimes), ensure_ascii=False))
            with zipfile.ZipFile(incoming) as z:
                if z.testzip():
                    sys.exit("バックアップの検証に失敗しました。直前の写しを残します")
            os.replace(incoming, target)
        size = target.stat().st_size
        manifest, names = split_backup(target, info)
    if not changed:
        full = {"file": str(target), "made_at": info["made_at"], "latest_event": info["latest_event"], "job_hashes": hashes, "job_marks": marks, "stored": ""}
    last = ({"file": bk["file"], "stored": bk["stored"]} if text_of(bk.get("stored")) and text_of(bk.get("file"))
            else bk.get("last_stored") if isinstance(bk.get("last_stored"), dict) else None)     # 保管先に置いた、最後の写し
    copies = [x for x in rows(bk.get("copies")) if x.get("stem") != backup_stem(target)] + [{"stem": backup_stem(target), "dir": str(out), "made": made, "at": info["made_at"]}]
    bk = dict(info, file=str(target), manifest=str(manifest), parts=names, full=full, copies=copies, **({"last_stored": last} if last else {}))
    write_json(record, bk)
    what = f"変わった分だけの写し（作業票{len(only)}件。元の完全な写し：{Path(full['file']).name}）" if changed else "写し"
    print(f"{what}を作りました：{target}（{size // 1024}KB・作業票{len(jobs)}件・ファイル{count}個" + (f"・公開済みの記事の画像{skipped}枚は除外" if skipped else "") + "）")
    if len(names) > 1:
        print(f"保管先は1ファイル100MiBを超えると受け取らないため、{len(names)}個に分けました（1個{BACKUP_PART // (1024 * 1024)}MiBまで）：{names[0]} 〜 {names[-1]}")
    print(f"目録（全体と各ファイルの大きさ・検証値）：{manifest}")
    print("この写し" + (f"（分けた{len(names)}個）" if len(names) > 1 else "") + "と目録を、再接続や再起動のあとも消えない場所（接続しているクラウドストレージの保管庫）へ置きます。")
    print(f"置いたら、場所を記録します：{Path(sys.argv[0])} backup --jobs-dir {base} --stored \"<置いた場所とファイル名>\"")
    print("保管先から取り直して確かめたときは、同じコマンドに --checked <取り直したファイルかフォルダ> を足す（目録と照合し、合えば照合用のファイルを片づける）。写しの置き場所（--out）は、毎回同じフォルダにする。")
    print("保管先への保存に承認が要る・失敗したときは、写しを作業ディスクに置いたまま、記事の作業を先へ進めます（保存待ちで止めない）。次に保存できるときに置きます。")
    if changed:
        print(f"戻すとき：{Path(sys.argv[0])} restore --jobs-dir <保存先> --from <完全な写しのZIPか目録> --then <この写しのZIPか目録>")
    else:
        print(f"次からは、変わった分だけの写しで足ります（小さい）：{Path(sys.argv[0])} backup --jobs-dir {base} --changed　完全な写しは1日1回。")
    print(f"起動のたびに、保管庫のいちばん新しい目録の latest_event を today に渡すと、作業領域が古い状態に戻っていないかを確かめます：today --jobs-dir {base} --vault-latest \"{info['latest_event']}\"")
    if not getattr(a, "keep_old", False):
        keep = {backup_stem(target), backup_stem((last or {}).get("file")), "" if text_of(full.get("stored")) else backup_stem(full.get("file"))}
        gone, freed = tidy_backups(out, keep - {""})
        bk["copies"], more, size = tidy_recorded(bk, keep, out)
        write_json(record, bk)
        gone, freed = gone + more, freed + size
        if gone:
            print(f"作業ディスクの古い写し{gone}世代（{freed // (1024 * 1024)}MiB）を片づけました。残したのは、いま作った写し・保管先に置いた最後の写し・まだ保管先に置いていない完全な写しです（残したいときは --keep-old）。")
    return 0


def stage_restore(src, staged, then=None):
    """壊れた写しで稼働中の票を途中まで書き換えない。別の場所で全件照合する。then は、変わった分だけの写し（完全な写しの上に重ねる）。"""
    info = unpack_backup(src, staged)
    if info.get("kind") == "changed":
        sys.exit("この写しは、変わった分だけの写しです。--from に完全な写しを、--then にこの写しを指定してください")
    if then:
        with zipfile.ZipFile(then) as z:
            try:
                over = json.loads(z.read("aio-backup.json").decode("utf-8"))
            except (KeyError, ValueError):
                sys.exit("--then のZIPは、backup で作った写しではありません（aio-backup.json がありません）")
            tops = {n.split("/")[0] for n in z.namelist() if "/" in n}
        base_of = over.get("base") if isinstance(over.get("base"), dict) else {}
        if over.get("kind") != "changed" or base_of.get("latest_event") != info.get("latest_event") or base_of.get("made_at") != info.get("made_at"):
            sys.exit("--then の写しは、この完全な写しを元にしたものではありません（元の写しの時刻が合いません）。組み合わせを確かめてください")
        keep = set(over.get("job_hashes", {}))
        for d in [p.parent for p in staged.glob("*/job.json")]:
            if d.name in tops or d.name not in keep:
                shutil.rmtree(d)                  # 変わった作業票は丸ごと入れ替える。完全な写しのあとに取り消した作業票は残さない
        info = unpack_backup(then, staged)
    verify_restore(staged, info)
    return info


def unpack_backup(src, staged):
    """写しのZIPを、検査しながら staged へ展開する。"""
    with zipfile.ZipFile(src) as z:
        try:
            info = json.loads(z.read("aio-backup.json").decode("utf-8"))
        except (KeyError, ValueError):
            sys.exit("このZIPは、backup で作った写しではありません（aio-backup.json がありません）")
        if len(z.namelist()) != len(set(z.namelist())):
            sys.exit("写しの中に同名ファイルがあります")
        mtimes = info.pop("mtimes_ns", {})
        # 旧版のZIP日時は作成元の現地時刻。UTCの作成記録から時差を15分単位で復元する。
        wall = datetime(*z.getinfo("aio-backup.json").date_time, tzinfo=timezone.utc)
        made = datetime.fromisoformat(info.get("made_at", wall.isoformat()))
        offset = round((wall - made).total_seconds() / 900) * 900
        source_zone = timezone(timedelta(seconds=offset))
        for member in z.infolist():
            n = member.filename
            if n == "aio-backup.json" or member.is_dir():
                continue
            if (not n or Path(n).is_absolute() or "\\" in n or any(x in ("", ".", "..") for x in n.split("/"))
                    or (member.external_attr >> 16) & 0o170000 == 0o120000):
                sys.exit(f"写しの中に、保存先の外へ書き出す名前があります（{n[:60]}）。この写しは使いません")
            data = z.read(member)   # すべてのエントリーをCRC照合。ロックと別端末の配信設定は復元しない。
            if n in ("board.json", "backup.json", "reconcile.json") or n.endswith((".lock", ".tmp")):
                continue
            path = staged / n
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            # 旧版のZIPは秒単位。展開時刻で「作業中」と誤判定しない。
            t = mtimes.get(n, int(datetime(*member.date_time, tzinfo=source_zone).timestamp()) * 1_000_000_000)
            os.utime(path, ns=(t, t))
    return info


def verify_restore(staged, info):
    """展開した作業票が、写しの記録（件数・検証値・合格済みのファイル・最新の日時）と合うか。"""
    dirs = [p.parent for p in staged.glob("*/job.json")]
    if len(dirs) != info["jobs"]:
        sys.exit("写しの作業票数が一致しません")
    for d in dirs:
        job = load_job(d)
        if job["job_id"] != d.name or job["stage"] not in STAGES + ["done"] or job["state"] not in ("working", "held", "done", "done_draft"):
            sys.exit(f"作業票の識別子・状態が不正です：{d.name}")
        if "job_hashes" in info and info["job_hashes"].get(d.name) != sha(d / "job.json"):
            sys.exit(f"作業票の検証値が一致しません：{d.name}")
        if job["stage"] != "done":
            for passed in job["passes"]:
                if passed.get("superseded"):
                    continue
                for name, digest in passed.get("files", {}).items():
                    f = d / name
                    if not f.resolve().is_relative_to(d) or not f.is_file() or sha(f) != digest:
                        sys.exit(f"進行中の合格済みファイルが不足または変更されています：{d.name}/{name}")
    if latest_event(staged) != info["latest_event"]:
        sys.exit("作業票の最新日時と写しの記録が一致しません")
    board_data(staged)


def cmd_restore(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    src = Path(a.source).expanduser().resolve()
    then = Path(a.then).expanduser().resolve() if getattr(a, "then", "") else None
    for given in filter(None, (src, then)):
        if not given.is_file() or not (given.name.endswith(".manifest.json") or zipfile.is_zipfile(given)):
            sys.exit(f"写しのZIP（または目録 manifest.json）を読めません：{given}")
        if given.is_relative_to(base) or base == base.parent:
            sys.exit("写しは保存先の外へ置き、専用の作業票フォルダを指定してください")
    named = src
    with tempfile.TemporaryDirectory(dir=base.parent, prefix=".aio-restore-") as name, \
            tempfile.TemporaryDirectory(dir=base.parent, prefix=".aio-join-") as join_a, tempfile.TemporaryDirectory(dir=base.parent, prefix=".aio-join-") as join_b:
        staged = Path(name)
        if src.name.endswith(".manifest.json"):
            src = assemble_backup(src, join_a)
        if then and then.name.endswith(".manifest.json"):
            then = assemble_backup(then, join_b)
        try:
            info = stage_restore(src, staged, then)
        except (OSError, ValueError, RuntimeError, OverflowError, KeyError, AttributeError, TypeError, zipfile.BadZipFile) as exc:
            sys.exit(f"写しの検証に失敗しました。元の保存先は変更しません：{exc}")
        have = latest_event(base) if base.is_dir() else ""
        if have and have >= text_of(info.get("latest_event")) and not a.force:
            sys.exit(f"戻しません：いまの保存先のほうが新しいか、同じです（いま {stamp(have)}・写し {stamp(info.get('latest_event'))}）。"
                     "それでも写しの内容で上書きするときだけ --force を付けます（写しより後の作業は失われます）")
        if not a.force:
            for path in base.glob("*/job.json"):
                old = load_job(path.parent)
                new = load_job(staged / path.parent.name)
                events = old.get("events", [])
                if old["updated_at"] > new["updated_at"] or events != new.get("events", [])[:len(events)]:
                    sys.exit(f"作業履歴に分岐があるため戻しません：{path.parent.name}")
        write_json(staged / "backup.json", dict(info, file=str(named), restored_at=now()))
        # 同じファイルシステム内で切り替える。切替失敗時は旧台帳を戻す。旧台帳は混ぜずに残す。
        previous = base.with_name(f".{base.name}.before-restore-{os.urandom(8).hex()}")
        if base.exists():
            os.replace(base, previous)
        try:
            os.replace(staged, base)
        except BaseException:
            if previous.exists():
                os.replace(previous, base)
            raise
        if previous.exists():
            print(f"復元前の保存先を退避しました：{previous}")
    print(f"写しから戻しました：作業票{len(all_jobs(base))}件（写しの時点 {stamp(info.get('latest_event'))}）。")
    print(f"写しより後に公開した記事がないかを、突き合わせます：{Path(sys.argv[0])} reconcile --jobs-dir {base}")
    print("別環境への誤配信を防ぐため、進行ボードの配信先は復元しません。必要時は board --out-dir で再設定してください")
    print(write_board(base))
    return 0


DISK_LOW, DISK_OUT = 500, 50   # 作業票の保存先の空き（MiB）。LOW：止まる前に知らせる　OUT：新しい記事を始めない


def disk_free(base):
    """作業票の保存先の空き（MiB）。分からなければ None。"""
    try:
        return shutil.disk_usage(base).free // (1024 * 1024)
    except (OSError, ValueError):
        return None


def trim_hint(base):
    if json_file(Path(base) / "trim.json", {}).get("auto"):
        return ""
    size = sum(p.stat().st_size for p in done_images(base)) // (1024 * 1024)
    return f"公開から{TRIM_DAYS}日を過ぎた記事の、作業用の画像が{size}MiBある（trim で数え、本人に1回だけ許可を聞く）。" if size else ""


def disk_note(base):
    """空きが少ないときの知らせ。空きがなくなってから気づくと、作業票も提出も書けず、全部の記事が止まる。"""
    free = disk_free(base)
    if free is None or free >= DISK_LOW:
        return ""
    if free < DISK_OUT:
        return (f"［容量］作業票の保存先の空きが、あと{free}MiBです。このままでは、成果物・作業票・提出の記録を保存できません。"
                "新しい記事は始めず、進行中の記事の提出を先に終える。"
                "すぐに、大きいフォルダの上位（名前・大きさ・中身の種類）と、消すと空く量を調べ、本人へのお願いを1回だけ出す（どれを消すと何MiB空くか・消さずに残すものを添える）。"
                "取り直せる一時ファイル（依存パッケージ・キャッシュ）でも、本人の返事なしには消さない。" + trim_hint(base))
    return (f"［容量］作業票の保存先の空きが、{free}MiBに減っています（{DISK_LOW}MiBを切ると知らせます）。作業は続ける。"
            "空きがなくなる前に、大きいフォルダの上位（名前・大きさ・中身の種類）を調べ、1日のまとめで本人へ知らせる（消してよい候補と、空く量を添える）。"
            + trim_hint(base))


def doctor_checks(base, floor):
    """導入チェック。運営Dotの申告ではなく、保存先・ノルマ表・接続の一覧・サイトの応答を、作業票が自分で確かめる。"""
    jobs = all_jobs(base)
    plan = load_plan(base)
    site_conf = plan["sites"].get(floor)
    site = floor_site(base, floor, jobs)
    rows = []   # (ok / ng / note, 見出し, 説明)

    def add(state, label, detail):
        rows.append((state, label, detail))

    try:
        probe = Path(base) / ".doctor_probe"
        probe.write_text(now(), encoding="utf-8")
        probe.unlink()
        add("ok", "作業票の保存先に書ける", str(base))
        free = disk_free(base)
        if free is not None and free < DISK_LOW:
            add("ng" if free < DISK_OUT else "note", "保存先の空き", f"あと{free}MiB。" + ("成果物や作業票を保存できなくなる。空きを作ってから始める" if free < DISK_OUT else "空きがなくなる前に、大きいフォルダを調べて本人へ知らせる"))
    except OSError as exc:
        add("ng", "作業票の保存先に書けない", f"{base}（{type(exc).__name__}）。書き込める場所を --jobs-dir に指定する")
    moved, bk = backup_gap(base)
    if text_of(bk.get("stored")):
        add("ok" if not moved else "note", "保存先の写し（バックアップ）", f"最後の写し {stamp(bk.get('made_at'))}・置き場所：{text_of(bk.get('stored'))[:60]}" + (f"。そのあとに動いた作業票が{moved}件ある（backup で作り直す）" if moved else ""))
    else:
        add("note", "保存先の写し（バックアップ）", "消えない場所に置いた記録がない。再接続や再起動で保存先が消えると、リサーチや工程の記録を失う。backup で写しを作り、消えない場所へ置いて --stored で記録する")
    if not isinstance(site_conf, dict):
        add("ng", "ノルマ表にこのサイトがない", f"plan --jobs-dir {base} --floor \"{floor}\" --site <サイトのURL> --daily <1日の本数> で登録する")
    else:
        add("ok" if site else "ng", "サイトのURL", site or f"未登録。plan --floor \"{floor}\" --site <URL> で登録する")
        waiting = [k for k in site_conf.get("keywords", []) if isinstance(k, str)]
        add("ok" if waiting else "note", "着手予定のキーワード", f"{len(waiting)}本" if waiting else "0本。rules/genre-keyword.md の手順で選び、plan --add で足す")
    conns = load_connections(base).get(floor, [])
    for op in ("draft", "media", "publish"):
        able = [c for c in conns if op in c.get("operations", [])]
        if len(able) == 1 and text_of(able[0].get("verified_at")):
            add("ok", f"接続：{OPS[op]}", f"{able[0]['name']}（{able[0]['verified_at'][:10]} に確かめた）")
        elif len(able) == 1:
            add("ng", f"接続：{OPS[op]}", f"{able[0]['name']} は、実際に使って確かめた記録がない。1回使って確かめてから connect --name \"{able[0]['name']}\" --verified")
        else:
            add("ng", f"接続：{OPS[op]}", "登録がない。connect で登録する（rules/access-keys.md の6節）" if not able else f"接続が{len(able)}つある（{'、'.join(c['name'] for c in able)}）。1つに決める")
    reach = False
    if site:
        status, page = fetch_public(site + "/")
        reach = status == 200
        add("ok" if reach else "note", "作業票からサイトを開ける", "開けた。公開の確認は、作業票が公開URLを開いて行う" if reach
            else "開けない（" + (f"HTTP {status}" if status else "この実行環境からは外へつなげない") + "）。公開の確認は、ログインなしで開いた公開ページを published.html に保存して行う")
    if reach:
        _, gate = gate_status(site)
        pub = next((c for c in conns if "publish" in c.get("operations", [])), None)
        if gate is None:
            add("note", "公開の関所", "入っていない。このサイトでは、検品に合格した記事を、許可証なしでそのまま公開する（公開は止めない）。作業票を通さない公開を止めたいサイトには入れる（rules/publish-gate.md）")
        elif not gate.get("enabled", True):
            add("ng", "公開の関所", "入っているが、止まっている。本人が管理画面の「ツール → AIオフィスの関所」で動かす")
        elif pub is not None and not text_of(pub.get("gate_checked_at")):
            add("ng", "公開の関所", f"動いている（{gate.get('version', '')}）が、公開に使う接続「{pub['name']}」で拒否テストをした記録がない。rules/publish-gate.md の手順で確かめ、connect --gate-blocked で残す")
        else:
            add("ok", "公開の関所", f"動いている（{gate.get('version', '')}・止めた {gate.get('blocked', 0)}件・通した {gate.get('passed', 0)}件）")
        names = site_categories(site)
        if names is None:
            add("note", "記事を入れるカテゴリー", "作業票からは確かめられない。接続先でカテゴリーの一覧を見て、「未分類」しかなければ、名前とスラッグの案を出して本人の許可を取ってから作る")
        elif names:
            add("ok", "記事を入れるカテゴリー", f"{len(names)}個（{'、'.join(names[:5])}{' ほか' if len(names) > 5 else ''}）")
        else:
            add("ng", "記事を入れるカテゴリー", CATEGORY_STOP)
        _, sample = published_with_slug(site, "hello-world")
        if sample:
            add("note", "初期のサンプル投稿", f"「Hello world!」が公開のまま（{sample.get('link', '')}）。内部リンクの相手に使わない。ゴミ箱へ移すのは、本人の許可を取ってから")
        ok, posts = fetch_json(site + "/wp-json/wp/v2/posts?per_page=3&_fields=id")
        if isinstance(posts, list):
            add("ok" if posts else "note", "サイトの公開記事", "ある。文体とデザインは、同じサイトの記事にそろえる" if posts else "まだ1本もない。文体の見本とデザインの見本がない前提で始める（不足は理由を書いて進める）")
    voices, styles = voice_samples(base), style_samples(base, floor)
    add("ok" if voices else "note", "文体の見本", f"{len(voices)}件" if voices else "登録がない。本人が読みやすいと思う記事があれば plan --voice-add で登録する（なくても進められる）")
    talk = site_conf.get("talk") if isinstance(site_conf, dict) and isinstance(site_conf.get("talk"), dict) else None
    add("ok" if talk else "note", "会話形式", f"読者役「{text_of(talk.get('reader'))}」→案内役「{text_of(talk.get('guide'))}」。テーマのふきだしに、2人の名前とアイコンを用意しておく" if talk
        else "使わない設定。plan --talk \"読者役の名前,案内役の名前\" で、H2ごとに1往復の会話（吹き出し）を入れる記事にできる")
    add("ok" if styles else "note", "デザインの見本", f"{len(styles)}件" if styles else "登録がない。本人が選んだ画像があれば plan --style-add（このサイト用）か plan --style-add-common（全サイト共通）で登録する（なくても進められる）")
    done = json_file(Path(base) / "setup.json", {}).get("confirmed")
    done = done if isinstance(done, dict) else {}
    for key, label in SETUP_ITEMS.items():
        rec = done.get(key)
        add("ok" if isinstance(rec, dict) else "ng", label, f"{text_of(rec.get('at'))[:10]}：{text_of(rec.get('note'))[:80]}" if isinstance(rec, dict)
            else f"まだ確かめていない。実際に1回行ってから doctor --jobs-dir {base} --floor \"{floor}\" --confirm {key} --note \"<何をして、どうなったか>\"")
    for key, label in SETUP_OPTIONAL.items():
        rec = done.get(key)
        add("ok" if isinstance(rec, dict) else "note", label, f"{text_of(rec.get('at'))[:10]}：{text_of(rec.get('note'))[:80]}" if isinstance(rec, dict)
            else f"まだ確かめていない（始められる）。1回試して、できたら --confirm {key} --note \"<どうなったか>\"。できなければ、その作業は空いた枠のサブエージェントに任せる")
    return rows


def cmd_doctor(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    setup_path = base / "setup.json"
    setup = json_file(setup_path, {})
    if a.confirm:
        if len(a.note.strip()) < 10:
            sys.exit("--note に、実際に何をして、どうなったかを書いてください（「できるはず」は書かない）")
        setup.setdefault("confirmed", {})[a.confirm] = {"at": now(), "note": a.note.strip()[:300]}
        write_json(setup_path, setup)
    rows = doctor_checks(base, a.floor)
    marks = {"ok": "○", "ng": "×", "note": "△"}
    bad = [r for r in rows if r[0] == "ng"]
    print(f"導入チェック（{a.floor}）：" + ("合格。記事を始められます" if not bad else f"まだ始められません（×が{len(bad)}件）") + "　○＝確かめた　×＝直してから始める　△＝始められるが、知っておく")
    for state, label, detail in rows:
        print(f"  {marks[state]} {label}：{detail}")
    passed = setup.setdefault("passed", {})
    if not bad:
        passed[a.floor] = {"at": now(), "build": BUILD}
    else:
        passed.pop(a.floor, None)
    write_json(setup_path, setup)
    if bad:
        print("\n×を上から順に直し、もう一度 doctor を実行します。本人にしかできないもの（ログイン、連携の承認、プラグインのアップロード）は、まとめて1回で頼みます。")
    return 1 if bad else 0


# ---------- 各工程の検査 ----------

def check_research(job, d, run_id=None):
    errors, flags, files = [], [], ["research.json", "research_db.md", "conclusion.md"]
    r = read_json(d / "research.json", errors, "リサーチの記録")
    if r is None:
        return errors, flags, {}, files
    if len(text_of(r.get("intent"))) < 10:
        errors.append("intent に、検索意図を1文で書いてください（誰が、何を知り、何を判断できれば解決か）")
    ans = r.get("answer") if isinstance(r.get("answer"), dict) else {}
    answer = text_of(ans.get("text")).strip()
    if not 12 <= len(answer) <= 120:
        errors.append("答えの記録：answer.text に、検索した人への答えを1文（12〜120字）で書いてください。人によって答えが変わるキーワードは、一番多い読者の答えを先に、例外を後ろに書きます（例：「原則できない。例外は◯◯のとき」）")
    elif not is_url(ans.get("source_url")):
        errors.append("答えの記録：answer.source_url に、その答えの根拠になるページのURLを書いてください")
    kind = r.get("type")
    if kind not in ("pinpoint", "roundup"):
        errors.append("type は pinpoint（ピンポイント型）か roundup（まとめ型）にしてください")
        kind = "pinpoint"
    names = [n for n in r.get("official_names", []) if text_of(n)] if isinstance(r.get("official_names"), list) else []
    if not names:
        errors.append("official_names に、本文と画像で使う正式名称（と公式の通称）を入れてください")
    lead = text_of(r.get("main_term"))
    if lead and squash(lead) not in squash(job["keyword"]):
        errors.append(f"main_term「{lead}」が、キーワード「{job['keyword']}」に入っていません。main_term には、検索する人が打つ商標の呼び名（キーワードの中の語）を書いてください")
    elif not lead and len(text_of(r.get("main_term_none"))) < 10:
        errors.append("main_term に、この記事のメインの商標ワード（検索する人が打つ商品名・サービス名・店名。例：キーワードが「H2 ONEST 解約」なら H2 ONEST）を書いてください。"
                      "すべてのH2に入れる語になります。キーワードに商標がないときだけ、main_term を空にして、main_term_none に理由を書きます")
    dup = r.get("duplicate_check") if isinstance(r.get("duplicate_check"), dict) else {}
    if dup.get("checked") is not True:
        errors.append("duplicate_check.checked が true ではありません。公開・下書き・予約・制作中の記事と重複を確認してください")
    elif text_of(dup.get("existing_url")):
        errors.append("同じ検索意図の記事が既にあります（duplicate_check.existing_url）。新しく書かず、その記事の更新候補にして、この作業票は hold で保留にしてください")

    collected = set()

    def urls_of(items, label, pattern=None, what="URL"):
        seen, bad = [], 0
        for item in rows(items):
            u = text_of(item.get("url"))
            m = pattern.match(u) if pattern else URL.match(u)
            if not m:
                bad += 1
                continue
            key = m.group(6) if pattern is YOUTUBE else u.split("#")[0].rstrip("/")
            if key not in seen:
                seen.append(key)
                collected.add(u.split("#")[0].rstrip("/"))
        if bad:
            errors.append(f"{label}に、{what}として読めない行が{bad}件あります")
        return seen

    serp = r.get("serp") if isinstance(r.get("serp"), dict) else {}
    serp_urls = urls_of(serp.get("results"), "serp.results")
    if not text_of(serp.get("checked_at")) or not text_of(serp.get("method")):
        errors.append("serp.checked_at（検索した日時）と serp.method（取得方法）を書いてください")
    if len(serp_urls) < MIN["serp"]:
        if shortfall_ok(serp.get("shortfall"), not serp_urls):
            flags.append(f"検索結果 {len(serp_urls)}件（目標{MIN['serp']}件）")
        else:
            errors.append(f"検索結果が{len(serp_urls)}件です。1〜2ページ目から{MIN['serp']}件以上を記録するか、serp.shortfall に理由と試した方法を書いてください")

    comp = rows(r.get("competitors_read"))
    comp_ok = [c for c in comp if is_url(c.get("url")) and isinstance(c.get("chars"), int) and c["chars"] > 0
               and isinstance(c.get("points"), list) and any(text_of(p) for p in c["points"])]
    for c in comp_ok:
        collected.add(text_of(c["url"]).split("#")[0].rstrip("/"))
    if len(comp_ok) != len(comp):
        errors.append("competitors_read は、本文を読んだ記事だけを書いてください（url、chars＝読めた本文の文字数、points＝扱っている論点）")
    need = MIN["competitors"][kind]
    if not comp_ok and len(serp_urls) >= 5:
        errors.append(f"検索結果を{len(serp_urls)}件記録しているのに、本文まで読んだ競合記事が0本です。目標に届かないときでも、検索結果の記事を少なくとも3本は開いて、本文を読んでください"
                      "（上位記事にない情報を見つけるには、上位記事を読むことが要ります）")
    elif len(comp_ok) < need:
        if shortfall_ok(r.get("competitors_shortfall"), not comp_ok):
            flags.append(f"競合本文 {len(comp_ok)}本（目標{need}本）")
        else:
            errors.append(f"本文まで読んだ競合記事が{len(comp_ok)}本です。{'まとめ型' if kind == 'roundup' else 'ピンポイント型'}は{need}本以上が必要です。届かない場合は competitors_shortfall に理由と試した方法を書いてください")

    official = [o for o in rows(r.get("official")) if is_url(o.get("url")) and text_of(o.get("checked_at"))
                and isinstance(o.get("facts"), list) and any(text_of(f) for f in o["facts"])]
    for o in official:
        collected.add(text_of(o["url"]).split("#")[0].rstrip("/"))
    if len(official) < MIN["official"]:
        if len(text_of(r.get("official_note"))) >= 10:
            flags.append("公式・販売店のページなし（理由あり）")
        else:
            errors.append("official に、実際に開いた公式・販売店のページがありません（url、checked_at、facts）。公式に当たるページがないキーワードは official_note に理由を書いてください")

    counts = {}
    for key, label, pattern in (("youtube", "YouTube", YOUTUBE), ("chiebukuro", "Yahoo!知恵袋", CHIEBUKURO)):
        sec = r.get(key) if isinstance(r.get(key), dict) else {}
        listed = urls_of(sec.get("listed"), f"{key}.listed", pattern, f"{label}のURL")
        deep_rows = rows(sec.get("deep"))
        deep, empty = [], []   # empty：開いたが、読める中身（概要欄・字幕・コメント）が1つもなかった動画
        blocked = []           # blocked：実行環境のエラーで、動画のページそのものを開けなかった（試した方法2つ以上と、出たエラーの記録つき）
        for item in deep_rows:
            u = text_of(item.get("url"))
            m = pattern.match(u)
            if not m:
                continue
            if key == "youtube":
                read = item.get("transcript") is True or (isinstance(item.get("comments"), int) and item["comments"] > 0) or item.get("description") is True
            else:
                read = item.get("question") is True and isinstance(item.get("answers"), int) and item["answers"] >= 0
            ident = m.group(6) if key == "youtube" else u.split("#")[0].rstrip("/")
            if read and isinstance(item.get("findings"), list):
                if ident not in deep:
                    deep.append(ident)
            elif key == "youtube" and item.get("opened") is True and len(text_of(item.get("note"))) >= 8 and ident not in deep + empty:
                empty.append(ident)
            elif key == "youtube" and video_blocked(item) and ident not in deep + empty + blocked:
                blocked.append(ident)
        if len(deep) + len(empty) + len(blocked) != len(deep_rows):
            hint = "transcript（文字起こしを読んだ）か comments（読んだコメント数）" if key == "youtube" else "question（質問を読んだ）と answers（読んだ回答数）"
            errors.append(f"{key}.deep は、実際に深く読んだものだけを書いてください（url、{hint}、findings＝分かったこと。なければ空の一覧）")
        counts[key] = (len(listed), len(deep))
        floor_deep = min(3, len(listed))
        # 開いたが読める中身がなかった動画も、「開いた」に数える（ないものは読めない。ログインを求められて見られない実行環境もある）
        if len(deep) < floor_deep <= len(deep) + len(empty):
            flags.append(f"{label}：開いた{len(deep) + len(empty)}件のうち、読める中身があったのは{len(deep)}件（{len(empty)}件は、概要欄・字幕・コメントのどれも読めなかった）")
        elif blocked and len(deep) < floor_deep and len(deep) + len(empty) + len(blocked) >= min(5, len(listed)) and voices_replace(r):
            flags.append(f"{label}：この実行環境では動画のページを開けなかった（{len(blocked)}件を2つ以上の方法で試した。読めたのは{len(deep)}件）。体験の声は、ほかの場所で補った")
        elif len(deep) < floor_deep:
            errors.append(f"{label}：一覧が{len(listed)}件あるのに、深く読んだものが{len(deep)}件です。目標に届かないときでも、一覧にあるものは少なくとも{floor_deep}件、中身を開いて読んでください"
                          "（読んでも記事に使える内容がなければ、findings を空にして記録します）"
                          + (f"。概要欄・字幕・コメントのどれも読めない動画（ログインを求められて見られない場合も）は、deep に url・opened を true・note（何が読めなかったか）を書きます。開いた動画が{floor_deep}件あれば、それで進めます。"
                             f"動画のページそのものがエラーで開けないときは、deep に url・opened を false・note（出たエラー）・tried（試した方法を2つ以上。例：watch のURL、m.youtube.com、youtu.be、検索結果から開く）を書きます。"
                             f"一覧のうち{min(5, len(listed))}件（少なければ全部）で試し、other_voices（ほかの場所の体験の声）が3件以上あれば、保留にせず進めます。同じ失敗で3回提出しないでください" if key == "youtube" else ""))
        if len(listed) < MIN["listed"] or len(deep) < MIN["deep"]:
            gap = search_gap(sec.get("shortfall"), names, len(listed), label) if len(listed) < MIN["listed"] else None
            if shortfall_ok(sec.get("shortfall"), not listed) and not gap:
                flags.append(f"{label} 一覧{len(listed)}件・深読み{len(deep)}件（目標 一覧{MIN['listed']}件・深読み{MIN['deep']}件）")
            else:
                if not shortfall_ok(sec.get("shortfall"), not listed):
                    more = "方法を2つ以上" if not listed else "方法"
                    errors.append(f"{label}が一覧{len(listed)}件・深読み{len(deep)}件です。一覧{MIN['listed']}件以上・深読み{MIN['deep']}件以上にしてください。届かない場合は飛ばさず、{key}.shortfall に理由（reason）と試した{more}（tried）を書いてください")
                if gap:
                    errors.append(gap)

    voice = r.get("voice_policy") if isinstance(r.get("voice_policy"), dict) else {}
    if voice.get("decision") not in ("required", "optional", "none") or len(text_of(voice.get("reason"))) < 5:
        errors.append("voice_policy に、声を本文に載せるかの判定（required／optional／none）と理由を書いてください")

    facts, ids, untraced = rows(r.get("facts")), [], 0
    # 前の版でリサーチに合格した作業票には、あとから足した基準（公式の原文）を、さかのぼって求めない
    first_time = not any(p.get("stage") == "research" for p in job.get("passes", []))
    for f in facts:
        fid = text_of(f.get("id"))
        if not fid or fid in ids:
            errors.append("facts の id が空か、重複しています")
            continue
        ids.append(fid)
        if not text_of(f.get("text")) or not is_url(f.get("source_url")) or not text_of(f.get("checked_at")):
            errors.append(f"事実 {fid}：text、source_url（出典URL）、checked_at（確認日）が必要です")
            continue
        if f.get("class") not in ("official", "shop", "experience", "competitor", "other"):
            errors.append(f"事実 {fid}：class は official／shop／experience／competitor／other のどれかです")
        if f.get("class") == "experience" and f.get("grade") not in ("A", "B"):
            errors.append(f"事実 {fid}：実体験の情報は信頼度 grade（A か B）が必要です。Cは事実表に入れず、research_db.md の第2部に残します")
        gap = source_check(f) if first_time else ""
        if gap:
            errors.append(f"事実 {fid}：{gap}")
        if f.get("class") == "competitor":
            flags.append(f"事実 {fid} の出典が競合記事です。公式で裏取りできたら差し替えます")
        if text_of(f["source_url"]).split("#")[0].rstrip("/") not in collected and not any(text_of(f["source_url"]).startswith(c) for c in collected):
            untraced += 1
    if len(ids) < MIN["facts"]:
        errors.append(f"事実表が{len(ids)}件です。本文で使う数字・条件を、出典つきで{MIN['facts']}件以上入れてください")
    if untraced:
        flags.append(f"出典が今回の収集一覧にない事実が{untraced}件")

    db = d / "research_db.md"
    if not db.is_file():
        errors.append("research_db.md（リサーチDB）がありません")
    else:
        body = db.read_text(encoding="utf-8", errors="replace")
        missing = [k for k in ("読者", "競合", "事実表", "比較", "実体験", "内部リンク", "未確認") if k not in body]
        if len(body) < 1500 or missing:
            errors.append("research_db.md は第1部の7項目（読者／競合の状況／事実表／選択肢の比較メモ／実体験から分かったこと／内部リンク候補・重複記事／未確認）を埋めてください" + (f"。不足：{'、'.join(missing)}" if missing else "。分量が足りません"))
    con = d / "conclusion.md"
    if not con.is_file():
        errors.append("conclusion.md（結論シート）がありません")
    else:
        body = con.read_text(encoding="utf-8", errors="replace")
        missing = [k for k in ("記事の主張", "おすすめ", "CTA") if k not in body]
        if len(body) < 400 or missing:
            errors.append("conclusion.md は結論シートのひな形どおり、記事の主張（1文）・読者タイプ別のおすすめ・CTAを置く流れを書いてください" + (f"。不足：{'、'.join(missing)}" if missing else "。分量が足りません"))

    summary = {"serp": len(serp_urls), "competitors": len(comp_ok), "official": len(official),
               "youtube": list(counts.get("youtube", (0, 0))), "chiebukuro": list(counts.get("chiebukuro", (0, 0))),
               "facts": len(ids), "names": names}
    lsi, paa = [[text_of(x) for x in r.get(k, []) if text_of(x)] if isinstance(r.get(k), list) else [] for k in ("lsi", "paa")]
    if len(lsi) < 8 or len(paa) < 3 or not text_of(r.get("hint_source")):
        if shortfall_ok(r.get("hints_shortfall"), True):
            flags.append(f"LSI {len(lsi)}件・PAA {len(paa)}件（目標 LSI 8件・PAA 3件）")
        else:
            errors.append(f"LSIが{len(lsi)}件・PAAが{len(paa)}件です。lsi に、検索する人が次に調べる語を8つ以上、paa に「他の人はこちらも質問」の質問を3つ以上書き、hint_source に取った場所を書いてください。"
                          "ラッコキーワードの「LSI・PAA」が使えればそれを使い、使えなければGoogleの検索結果の「他の人はこちらも質問」「関連性の高い検索」とサジェストから取ります。"
                          "どうしても取れない場合は、hints_shortfall に理由（reason）と試した方法を2つ以上（tried）書けば進めます")
    originals = [x for x in rows(r.get("originals")) if len(text_of(x.get("text"))) >= 8 and is_url(x.get("source_url"))]
    if len(originals) < 3:
        if shortfall_ok(r.get("originals_shortfall"), False):
            flags.append(f"上位記事にない情報 {len(originals)}件（目標3件）")
        else:
            errors.append(f"originals が{len(originals)}件です。公式サイトにも、読んだ検索上位の記事にも載っていない情報（実体験から分かった手順のつまずき、所要時間、聞かれること、期限を過ぎたときの扱いなど）を3つ以上、"
                          "出どころのURLつきで書いてください。上位記事の言い換えだけの記事にしないためです。見つからない場合は、originals_shortfall に理由と試した方法を書けば進めます")
    conds = [x for x in rows(r.get("conditions")) if len(text_of(x.get("text"))) >= 4 and isinstance(x.get("must"), bool)]
    if len(conds) < 3 or not any(x["must"] for x in conds):
        errors.append("conditions に、このキーワードで検索する人がつける条件を3つ以上書いてください（例：電話せずに済ませたい、次の発送に間に合わせたい、費用をかけたくない、できれば引き止められたくない）。"
                      "絶対に外せない条件は must を true、できればの条件は false にします。必須の条件が1つ以上必要です")
    asked = [x for x in rows(r.get("reader_questions")) if len(text_of(x.get("q"))) >= 5]
    if len(asked) < 5 or sum(1 for x in asked if x.get("worst") is True) < 2:
        errors.append("reader_questions に、このキーワードで検索する人の疑問を5つ以上書いてください。うち2つ以上は、失敗したくない最悪のケース（期限を過ぎた、連絡がつかない、対象外だった等）にして worst を true にします。"
                      "注文先ごとの場合分けではなく、一番多い読者が知りたい順に並べます")
    sits = [x for x in rows(r.get("situations")) if len(text_of(x.get("who"))) >= 6 and len(text_of(x.get("wants"))) >= 6]
    summary["situations"] = len(sits)
    if len(sits) < 3:
        errors.append("situations に、検索する人の状況を3つ以上書いてください（who：どんな場面・立場の人か。wants：その人が一番知りたいこと）。"
                      "同じキーワードでも、人によって答えが変わります（例：締切まで3日しかない人、初回だけでやめたい人、モールで買った人）。記事は、状況ごとに答えを言い切ります")
    told = [x for x in sits if len(text_of(x.get("answer"))) >= 8 and not DEAD_END.search(text_of(x.get("answer")))]
    if len(sits) >= 3 and len(told) < 3:
        errors.append("答えの記録：situations の各行に、その人への答え（answer）を書いてください（3つ以上）。「自分の場合はどうなのか」を知りたくて検索する人に、「この場合はこう」と具体的に言い切れることが、記事にする意味です。"
                      "調べても、状況ごとの答えを具体的に書けない（「分かりません」「公式で確認」としか書けない）キーワードだけ、記事にしません。drop --kind evidence で見送りにします")
    elif told and all(LABEL.search(text_of(x["answer"])) for x in told):
        errors.append("答えの記録：situations の answer が、どれも「表示を確かめる」「記載に従う」です。読者が知りたいのは、その表示に何と書いてあるかです。"
                      "商品・条件ごとの答えを、公式の商品ページ・発売の案内・パッケージの裏が写った写真や動画・買って試した人の声から調べて書いてください。"
                      "調べても答えが出ないキーワードは、drop --kind evidence で見送りにします")
    diff = r.get("serp_diff") if isinstance(r.get("serp_diff"), dict) else {}
    top = [x for x in diff.get("top_have", []) if len(text_of(x)) >= 4] if isinstance(diff.get("top_have"), list) else []
    low = [x for x in diff.get("lower_lack", []) if len(text_of(x)) >= 4] if isinstance(diff.get("lower_lack"), list) else []
    if len(top) < 2 or not low or len(text_of(diff.get("takeaway"))) < 10:
        errors.append("serp_diff に、検索結果の1〜2ページ目を見比べた結果を書いてください。top_have（上位の記事に共通してあるもの）を2つ以上、"
                      "lower_lack（下位の記事に欠けているもの）を1つ以上、takeaway（この検索で評価されている記事の傾向）を1文で")

    def count_listed(key):
        sec = r.get(key) if isinstance(r.get(key), dict) else {}
        return len({text_of(x.get("url")).split("#")[0].rstrip("/") for x in rows(sec.get("listed")) if is_url(x.get("url"))})
    thin = [label for key, label in (("youtube", "YouTube"), ("chiebukuro", "Yahoo!知恵袋")) if count_listed(key) < MIN["listed"]]
    if thin or len(originals) < 3:
        voices = other_voices(r)
        why = r.get("other_voices_shortfall") if isinstance(r.get("other_voices_shortfall"), dict) else {}
        tried = [x for x in rows(why.get("searches")) if text_of(x.get("query")) and isinstance(x.get("found"), int) and not isinstance(x.get("found"), bool)]
        need = "・".join(thin + (["上位記事にない情報"] if len(originals) < 3 else []))
        if len(voices) >= 5:
            flags.append(f"{need}の不足を、ほかの場所の声{len(voices)}件で補った")
        elif shortfall_ok(why, True) and len({norm(text_of(x['query'])) for x in tried}) >= 3:
            flags.append(f"ほかの場所の声 {len(voices)}件（目標5件。検索した語{len(tried)}個）")
        else:
            errors.append(f"{need}が目標に届いていません。理由を書いて終わりにせず、ほかの場所（X、個人ブログの体験談、口コミサイト、競合記事が載せている利用者の声）を探し、"
                          f"other_voices に5件以上（url・source・finding）書いてください（今は{len(voices)}件）。それでも見つからないときは、other_voices_shortfall に理由（reason）、"
                          "試した方法を2つ以上（tried）、検索した語と見つかった件数を3つ以上（searches）書けば進めます")
    return errors, flags, summary, files


def load_facts(d):
    try:
        data = json.loads((d / "research.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, []
    names = [text_of(n) for n in data.get("official_names", []) if text_of(n)] if isinstance(data.get("official_names"), list) else []
    return {text_of(f.get("id")): f for f in rows(data.get("facts")) if text_of(f.get("id"))}, names


def reader_questions(d):
    try:
        data = json.loads((d / "research.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [x for x in rows(data.get("reader_questions") if isinstance(data, dict) else None) if text_of(x.get("q"))]


def check_write(job, d, run_id=None):
    errors, flags, files = [], [], ["article.html", "meta.json", "facts_check.json"]
    # すでに執筆の工程に合格している作業票には、あとから足した基準（記事の厚み）を、さかのぼって求めない
    fresh = not any(p.get("stage") == "write" and not p.get("superseded") for p in job.get("passes", []))
    facts, names = load_facts(d)
    meta = read_json(d / "meta.json", errors, "タイトルとスラッグ")
    if meta is not None:
        cands = [c for c in meta.get("title_candidates", []) if text_of(c)] if isinstance(meta.get("title_candidates"), list) else []
        if not text_of(meta.get("title")) or len(cands) < 3 or len(text_of(meta.get("title_reason"))) < 5:
            errors.append("meta.json に、タイトル3案（title_candidates）、採用したタイトル（title）、採用理由（title_reason）を書いてください")
        slug = text_of(meta.get("slug"))
        if not job.get("redo_of") and (not SLUG.match(slug) or DATE_IN_SLUG.search(slug)):
            errors.append("meta.json の slug は、日付なしの半角英小文字・数字・ハイフンで10〜20字にしてください")
        if text_of(meta.get("category")).lower() in NO_CATEGORY:
            errors.append("meta.json の category に、記事の主題に合うカテゴリー名を書いてください（未分類のままにしない）")
        elif len(text_of(meta.get("category_fit"))) < 15 and not any(p.get("stage") == "write" and not p.get("superseded") for p in job.get("passes", [])):
            errors.append(CATEGORY_FIT)
        elif meta.get("category_new") is True:
            flags.append(f"カテゴリーを新しく足す予定：{text_of(meta.get('category'))}（{text_of(meta.get('category_fit'))[:40]}）")
    article = d / "article.html"
    html = ""
    if not article.is_file():
        errors.append("article.html（本文）がありません")
    else:
        html = article.read_text(encoding="utf-8", errors="replace")
        if meta is not None:
            lead = strip_tags(re.split(r"<h2\b", html, maxsplit=1, flags=re.I)[0])
            answers = [text_of(x) for x in meta.get("lead_answers", []) if len(text_of(x)) >= 2] if isinstance(meta.get("lead_answers"), list) else []
            lost = [x for x in answers if norm(x) not in lead]
            if len(answers) < 2 or lost:
                errors.append("導入文に答えがありません。meta.json の lead_answers に、検索した人が一番知りたい答えの語（連絡先・受付時間・締め切り・費用・縛りの有無など）を2つ以上書き、"
                              "その語を導入文（最初のH2より前）にそのまま入れてください。場合分けの説明だけで始めず、一番多い読者の答えを先に書きます" + (f"（導入文にない語：{'、'.join(lost)}）" if lost else ""))
            heads = headings(html)
            cover = {text_of(x.get("q")): x for x in rows(meta.get("coverage"))}
            full = strip_tags(html)

            def answered(q):
                c = cover.get(q, {})
                quote = norm(text_of(c.get("quote")))
                return strip_tags(text_of(c.get("heading"))) in heads and len(quote) >= 8 and quote in full
            gaps = [q for q, skippable in coverage_asks(job, d).items() if not answered(q) and not (skippable and len(text_of(cover.get(q, {}).get("skip_reason"))) >= 8)]
            if gaps:
                errors.append(f"読者の疑問に答える見出しがありません（{len(gaps)}件）。meta.json の coverage に、疑問（q）ごとに、答えている見出しの文（heading。H2かH3をそのまま）と、"
                              "答えになっている本文の一文（quote。そのまま写す）を書いてください。見出しを当てはめるだけでは通りません。"
                              "扱わない疑問は skip_reason に理由を書きます：" + "／".join(g[:30] for g in gaps[:5]))
        if REVIEW_LINK.search(html):
            errors.append("楽天・Amazon・Yahoo!ショッピングのレビューへのリンクが本文にあります。レビューはリサーチにだけ使い、本文には引用もリンクもしません")
        if meta is not None:
            text = strip_tags(html)
            skip = meta.get("lsi_skip") if isinstance(meta.get("lsi_skip"), dict) else {}
            lost = [t for t in research_list(d, "lsi") if not all(norm(w) in text for w in t.split()) and len(text_of(skip.get(t))) < 5]
            if lost:
                errors.append(f"LSI（検索する人が次に調べる語）のうち、本文で触れていない語が{len(lost)}個あります。本文で答えるか、扱わない理由を meta.json の lsi_skip に「語: 理由」で書いてください：" + "、".join(lost[:8]))
            paa = research_list(d, "paa")
            if len(paa) >= 3 and not FAQ_BLOCK.search(html):
                errors.append("PAA（他の人はこちらも質問）に答える「よくある質問」を、テーマのFAQブロック（SWELLならFAQブロック）で入れ、構造化データを出す設定にしてください")
            elif len(paa) >= 3 and max(html.count("swell-block-faq__item"), len(re.findall(r"<dt\b", html, flags=re.I))) < 3:
                errors.append("よくある質問が3問未満です。検索の目的に合うPAAの質問と、読者の疑問（reader_questions）から3問以上を入れてください。目的と違う質問で数を埋めず、導入文と同じ内容の1問だけにもしません")
            try:
                kind = text_of(json.loads((d / "research.json").read_text(encoding="utf-8")).get("type"))
            except (OSError, ValueError):
                kind = ""
            errors += prose_check(html, names + job["keyword"].split()[:1], kind)[0]
            found, noted, _ = structure_check(html, meta)
            errors += found + heading_answers(html) + layout_check(html) + intro_check(html, meta) + jump_check(html) + brand_h2_check(job, d, html)
            official_urls = {text_of(o.get("url")).split("#")[0].rstrip("/") for o in research_rows(d, "official") if is_url(o.get("url"))}
            errors += name_and_official_check(html, names, job["keyword"], meta, official_urls)
            flags += noted
            if fresh:
                deep, noted = depth_check(html, meta)
                errors += deep + repeat_check(html)
                flags += noted
            starts = [m.start() for m in re.finditer(r"<h2\b", html, flags=re.I)]
            if len(research_rows(d, "situations")) >= 3 and not re.search(r"<table\b|<ul\b|<ol\b", html[:starts[1]] if len(starts) >= 2 else html, flags=re.I):
                errors.append("状況別の早見がありません。導入文か最初のH2の中に、読者の状況ごとに「やること・期限・費用」がひと目で分かる箇条書きか表を置いてください"
                              "（自分はどれに当てはまるかを、読者がすぐ見つけられるようにするため）")
            if REVIEW_WORDS.search(text):
                errors.append("通販サイトのレビューを、出どころが分かる形で本文に書いています（「購入確認済み」「〇〇のレビュー」など）。レビューはリサーチにだけ使い、分かったことは出どころを書かずに事実として書きます")
            used = [x for x in rows(meta.get("originals_used")) if len(norm(text_of(x.get("quote")))) >= 8 and norm(text_of(x.get("quote"))) in text]
            try:
                found = len(rows(json.loads((d / "research.json").read_text(encoding="utf-8")).get("originals")))
            except (OSError, ValueError):
                found = 0
            if len(used) < min(2, found):
                errors.append("上位記事にない情報（research.json の originals）が、本文で使われていません。meta.json の originals_used に、使った情報（text）と、それを書いた本文の一文（quote。そのまま写す）を2つ以上書いてください")
            claims = {text_of(x.get("phrase")): x for x in rows(meta.get("strong_claims"))}
            loose = [w for w in dict.fromkeys(STRONG.findall(text)) if text_of(claims.get(w, {}).get("fact_id")) not in facts and len(text_of(claims.get(w, {}).get("reason"))) < 8]
            if loose:
                errors.append("根拠の記録がない強い言い方があります：" + "、".join(loose) + "。条件つきの具体的な言い方（例：「調べた15社の中で最安」「指定の条件を満たすと付与」）に直すか、"
                              "meta.json の strong_claims に、語（phrase）と、根拠になる事実のID（fact_id）か、断定ではない理由（reason）を書いてください")
            try:
                kind = text_of(json.loads((d / "research.json").read_text(encoding="utf-8")).get("type"))
            except (OSError, ValueError):
                kind = ""
            if kind == "roundup" and not re.search(r"<table\b", html, flags=re.I):
                errors.append("複数の商品・サービスを比べる記事に、比較表がありません。検索する人の条件ごとに、どれが当てはまるかを見比べられる表を入れてください")
            title, tokens = text_of(meta.get("title")), job["keyword"].split()
            if not 20 <= len(title) <= 45 or any(w not in title for w in tokens):
                errors.append(f"タイトルは20〜45字で、キーワードの語（{'・'.join(tokens)}）をすべて入れてください（いま{len(title)}字）")
            desc = text_of(meta.get("description"))
            if not 60 <= len(desc) <= 130 or tokens[0] not in desc:
                errors.append(f"meta.json の description（検索結果に出る説明文）を、60〜130字で、キーワードと答えを入れて書いてください（いま{len(desc)}字）")
        if meta is not None:
            errors.extend(talk_check(job, d, html, meta))
        errors.extend(talk_sides(job, html))
        run_check(SKILLS / "yamaken-seo-writing/scripts/check_article.py", ["--file", str(article), "--names", ",".join(names + job["keyword"].split()[:1])],
                  d / "checks" / "check_article.json", errors, "本文チェック")
    fc = read_json(d / "facts_check.json", errors, "事実の照合表")
    used = 0
    if fc is not None:
        for row in rows(fc.get("rows")):
            fid = text_of(row.get("fact_id"))
            if not text_of(row.get("claim")) or fid not in facts:
                errors.append(f"facts_check.json：本文の記述（claim）と、事実表にあるID（fact_id）を組にしてください（不明なID：{fid or '空'}）")
                continue
            if row.get("match") is not True:
                errors.append(f"facts_check.json：事実 {fid} と本文が一致していません。本文を直してから match を true にしてください")
            if facts[fid].get("grade") == "B":
                errors.append(f"信頼度Bの事実（{fid}）を本文の根拠に使っています。追加確認でAにするか、本文から外してください")
            used += 1
        need = min(MIN["facts"], len(facts)) or 1
        if used < need:
            errors.append(f"facts_check.json の照合が{used}件です。本文の数字・条件・固有名詞・URLを、事実表と{need}件以上照合してください")
        # 実際につまずく点・失敗例（実体験の事実）を、本文で使う。公式情報の整理だけの記事にしない
        lived = {fid for fid, f in facts.items() if text_of(f.get("class")) == "experience" and text_of(f.get("grade")).upper().startswith("A")}
        told = {text_of(r.get("fact_id")) for r in rows(fc.get("rows")) if r.get("match") is True} & lived
        if fresh and len(told) < min(2, len(lived)):
            errors.append(f"実体験の事実（事実表の class が experience、信頼度A）を、本文で{len(told)}件しか使っていません。実際につまずく点・失敗例・かかった時間などを、本編（まとめ・よくある質問より前）で2件以上使い、"
                          "facts_check.json に照合を書いてください。出どころ（動画のコメント、質問サイト等）は書かず、調べて分かった事実として書きます")
        elif fresh and len(lived) < 2:
            flags.append(f"実体験の事実が{len(lived)}件（リサーチで見つかった数）")
    summary = {"chars": len(strip_tags(html)), "h2": len(h2_list(html)), "facts_checked": used}
    prose = prose_check(html, names + job["keyword"].split()[:1])[1]
    if prose:
        summary["prose"] = prose
    summary["h3"] = structure_check(html)[2]["h3"]
    return errors, flags, summary, files


def check_finish(job, d, run_id=None):
    errors, flags, files = [], [], ["article_finished.html", "image_requests.md"]
    _, names = load_facts(d)
    fin, req = d / "article_finished.html", d / "image_requests.md"
    html = ""
    if not req.is_file() or len(req.read_text(encoding="utf-8", errors="replace")) < 100:
        errors.append("image_requests.md（画像依頼リスト）がありません。No.1をアイキャッチにし、全H2の画像を計画してください")
    if not fin.is_file():
        errors.append("article_finished.html（装飾済みの本文）がありません")
    else:
        html = fin.read_text(encoding="utf-8", errors="replace")
        errors += layout_check(html) + intro_check(html, json_file(d / "meta.json", {}), decorated=True) + jump_check(html) + talk_decor(job, html) + talk_sides(job, html) + decor_check(job, html) + brand_h2_check(job, d, html)
        args = ["--file", str(fin), "--names", ",".join(names + job["keyword"].split()[:1])] + (["--requests", str(req)] if req.is_file() else [])
        run_check(SKILLS / "yamaken-seo-finish/scripts/check_decoration.py", args, d / "checks" / "check_decoration.json", errors, "装飾チェック")
        if len(DECORATION.findall(html)) < 3:
            errors.append("文字の装飾がほとんどありません。読み飛ばしても大事な所が分かるように、結論・数字・期限・注意点へ、太字・赤太字・黄色マーカーを使ってください（使うのはこの3種類だけ。付けすぎない）")
        before = d / "article.html"
        if before.is_file():
            a, b = len(strip_tags(before.read_text(encoding="utf-8", errors="replace"))), len(strip_tags(html))
            if a and abs(a - b) / a > 0.15:
                errors.append(f"装飾の前後で本文の分量が大きく変わっています（{a}字→{b}字）。仕上げでは結論・数値・言い回しを変えません。内容を直す必要があれば執筆の成果物（article.html）を直してください")
    return errors, flags, {"h2": len(h2_list(html))}, files


def official_file(d, row, files):
    """公式の画像の実物。作業票のフォルダにあるファイルか、サイトの接続（中継）が公式のURLから直接取り込んだメディア（relay）。

    (横, 縦, 呼び名, フォルダにあるか) を返す。なければ None。
    """
    rel = text_of(row.get("file"))
    if rel:
        target = (d / rel).resolve()
        if d.resolve() in target.parents and target.is_file() and image_size(target):
            if rel not in files:
                files.append(rel)
            w, h = image_size(target)
            return w, h, rel, True
        return None
    relay = row.get("relay") if isinstance(row.get("relay"), dict) else {}
    w, h = relay.get("width"), relay.get("height")
    whole = lambda x: isinstance(x, int) and not isinstance(x, bool) and x > 0
    if whole(relay.get("media_id")) and whole(w) and whole(h):
        return w, h, f"メディアID {relay['media_id']}", False
    return None


def tried_header(s):
    """公式サイトのヘッダーの撮影（最優先ルールの7番）を試した記録があるか。"""
    return isinstance(s, dict) and isinstance(s.get("tried"), list) and any("ヘッダー" in text_of(t) for t in s["tried"])


def header_cmd(d):
    """公式サイトのヘッダーを、ブラウザなしで保存するコマンド（スクリーンショットを撮る道具がない実行環境でも使える）。"""
    return f"python3 {Path(__file__).resolve().parent / 'header_shot.py'} --url '<公式ページのURL>' --out {d}/images/shot-header"


def header_tries(d):
    """header_shot.py が残した記録。担当の「撮れなかった」という申告ではなく、保存を試した結果そのものを見る。

    (試した公式ページの数, 保存できて、いまもフォルダにある画像) を返す。
    """
    folder, pages, saved = Path(d) / "images", [], []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        rec = json_file(path, {})
        if rec.get("kind") != "aio-header-shot" or not is_url(rec.get("url")):
            continue
        page = text_of(rec["url"]).split("#")[0].rstrip("/")
        if page not in pages:
            pages.append(page)
        for s in rows(rec.get("shots")):
            target = folder / Path(text_of(s.get("file")) or "-").name
            if target.is_file() and sha(target) == text_of(s.get("sha256")) and f"images/{target.name}" not in saved:
                saved.append(f"images/{target.name}")
    return len(pages), saved


RIGHTS_WORD = re.compile(r"権利|許諾|転載|規約|著作|無断|商標|ポリシー|利用条件|使用許可")
HEADER_PAGES = 2     # 公式の絵が0枚のまま進めるときに、ヘッダーの保存を試す公式ページの数（トップページと、記事の内容に合うページ）
UNUSED_WHY = 15      # 保存できたヘッダーを載せない理由の、最小の字数


def unused_headers(skip, unused):
    """保存できたのに載せないヘッダーの扱い。(理由が足りないファイル, 権利・規約を理由にしたファイル)。

    保存できたことと、記事に載せるのに合うことは別（無関係な広告や別の商品が大きく写ることがある）。
    載せないものは、as_is_skip.unused に file と why（何が写っていて、なぜこの記事に合わないか）を書けば進める。
    """
    why = {}
    for item in rows(skip.get("unused") if isinstance(skip, dict) else None):
        why["images/" + Path(text_of(item.get("file")) or "-").name] = text_of(item.get("why"))
    missing = [f for f in unused if len(why.get(f, "")) < UNUSED_WHY]
    rights = [f for f in unused if f not in missing and RIGHTS_WORD.search(why[f])]
    return missing, rights


def tried_enough(s, reason=15, tried=3):
    """文字とアイコンだけの画像に逃げないための記録。理由と、試した方法が3つ以上あれば進める。"""
    if not isinstance(s, dict) or len(text_of(s.get("reason"))) < reason:
        return False
    return len([t for t in s.get("tried", []) if text_of(t)] if isinstance(s.get("tried"), list) else []) >= tried


def check_images(job, d, run_id=None):
    errors, flags, files = [], [], ["images.json"]
    data = read_json(d / "images.json", errors, "画像の一覧")
    fin = d / "article_finished.html"
    heads = pictured_h2(fin.read_text(encoding="utf-8", errors="replace")) if fin.is_file() else []
    if data is None:
        return errors, flags, {}, files
    exception = len(text_of(data.get("size_exception"))) >= 10
    no_official = job.get("assets") == "no_official"   # 本人が「公式素材を使わない」と指示したサイト。公式の絵を求める検査はしない
    # すでに画像の工程に合格している作業票には、あとから足した基準を、さかのぼって求めない
    passed_before = any(p.get("stage") == "images" and not p.get("superseded") for p in job.get("passes", []))
    seen, long_prompts, shown, crops = {}, [], [], []   # shown：本文にそのまま載せる公式の絵。crops：文章の切り抜き
    one_x = []                                          # スマホ表示を等倍で撮った画像（2倍で撮れない実行環境）

    def official_one(item, label):
        """公式の画像を、そのまま見出しの画像にする（写真・キービジュアル・商品写真・画面）。寸法はそろえない。"""
        got = official_file(d, item, files)
        kind = text_of(item.get("kind"))
        if not is_url(item.get("source_url")):
            errors.append(f"{label}：公式の画像をそのまま載せるときは、source_url に、取得元のページか画像のURL（公式サイト・プレスリリース・公式アプリのストアページ）を書いてください")
        elif shop_site(job, item.get("source_url")):
            errors.append(f"{label}：" + shop_error(job, text_of(item.get("file")) or "この画像", item.get("source_url")))
        elif got is None:
            errors.append(f"{label}：画像がありません。作業票のフォルダに保存して file に書くか、サイトの接続（中継）に公式のURLから直接取り込ませて、file を空にし、relay に media_id・width・height を書いてください")
        elif kind not in SHOW_KINDS or kind == "text":
            errors.append(f"{label}：kind に、何の絵かを書いてください（photo＝写真／visual＝キービジュアル・バナー／screen＝アプリや手続きの画面／table＝料金表・日程表）。"
                          "文章の切り抜きは、見出しの画像にしません（文章は本文に書く）")
        elif (got[0] < OFFICIAL_MIN_W and not one_x_mobile(item, got[0])) or got[0] * got[1] < SHOT_AREA:
            errors.append(f"{label}：画像が小さすぎます（{got[0]}×{got[1]}）。横{OFFICIAL_MIN_W}px以上の、絵がはっきり見える大きさで取得してください。{ONE_X_HOW}")
        elif len(text_of(item.get("alt"))) < 10:
            errors.append(f"{label}：alt に「どの公式の、何の画像か」と、その見出しの答えを書いてください")
        elif got[3] and (d / got[2]).stat().st_size > IMAGE_MAX_BYTES:
            errors.append(f"{label}：ファイルが{(d / got[2]).stat().st_size // 1024}KBあります。記事に置く画像は1枚{IMAGE_MAX_BYTES // 1024}KBまでにします。寸法はそのままで、WebPかJPEGで保存し直してください")
        else:
            shown.append(got[2])
            one_x.extend([got[2]] if got[0] < OFFICIAL_MIN_W else [])

    def one(item, label, expected, hero=False):
        if not isinstance(item, dict):
            errors.append(f"{label}の記録がありません")
            return
        made = text_of(item.get("made"))
        if made == "official" and not hero:
            official_one(item, label)
            return
        rel = text_of(item.get("file"))
        path = (d / rel).resolve()
        if not rel or d.resolve() not in path.parents or not path.is_file() or path.stat().st_size < 1000:
            errors.append(f"{label}：画像ファイルがありません（{rel or '未記入'}）。作業票のフォルダの中に保存してください")
            return
        files.append(rel)
        digest = sha(path)
        if digest in seen:
            errors.append(f"{label}：{seen[digest]}と同じ画像です。見出しごとに別の画像を作ってください")
        seen[digest] = label
        size = image_size(path)
        if size is None:
            errors.append(f"{label}：画像として読めません（PNG・JPEG・WebPで保存してください）")
        elif tuple(size) != expected and not exception:
            errors.append(f"{label}：寸法が{size[0]}×{size[1]}です。{expected[0]}×{expected[1]}で作ってください（本人が別の寸法を指定している場合は size_exception に出典を書く）")
        if len(text_of(item.get("alt"))) < 5:
            errors.append(f"{label}：alt（画像の説明）を書いてください")
        if text_of(item.get("plain")) and not no_official and not passed_before:
            errors.append(f"{label}：plain（公式の写真・ロゴ・画面を外した形）は、使えなくなりました。文字とアイコンだけの画像にせず、公式の画像をそのまま載せる（made を official）か、"
                          "公式の素材を inputs に入れて作り直してください。ロゴ・画面が生成で崩れるときだけ、本物を貼り付けてよい（made を pasted と paste_reason）。plain の行は消します")
        if made == "pasted":
            if len(text_of(item.get("paste_reason"))) < 15:
                errors.append(f"{label}：本物のロゴ・画面を貼り付けた画像（made が pasted）は、paste_reason に、生成で何がどう崩れたかを15字以上で書いてください。"
                              "貼り付けは、生成でロゴ・画面が崩れたときだけの例外です（最初から貼り合わせで作らない）")
        elif made != "ai_one_shot":
            errors.append(f"{label}：made に、作り方を書いてください。ai_one_shot＝素材を渡して、画像生成AIに1回の指示で1枚まるごと作らせた／official＝公式の画像をそのまま載せる（見出しの画像だけ）／"
                          "pasted＝生成でロゴ・画面が崩れたので、本物を貼り付けた（例外）。スクリーンショット・商品写真・ロゴ・デザイン見本は、素材として画像生成に渡し、渡したファイルを inputs に書きます")
        elif len(text_of(item.get("prompt")).strip()) < 10:
            errors.append(f"{label}：prompt に、画像生成に渡した指示を書いてください（短い指示のほうが、きれいに出ます）")
        elif len(text_of(item.get("prompt"))) > 400:
            long_prompts.append(label)
        if path.stat().st_size > IMAGE_MAX_BYTES:
            errors.append(f"{label}：ファイルが{path.stat().st_size // 1024}KBあります。記事に置く画像は1枚{IMAGE_MAX_BYTES // 1024}KBまでにします（スマホで読み込みが遅くなるため）。"
                          "寸法はそのままで、WebPかJPEGで保存し直してください")

    hero = data.get("hero") if isinstance(data.get("hero"), dict) else {}
    one(data.get("hero"), "アイキャッチ", HERO_SIZE, hero=True)
    body = rows(data.get("body"))
    covered = [strip_tags(text_of(b.get("h2"))) for b in body]
    for i, b in enumerate(body, 1):
        one(b, f"本文の画像{i}（{text_of(b.get('h2'))[:20]}）", body_size(job))
    generated = [(label, item) for label, item in [("アイキャッチ", hero)] + [(f"本文の画像{i}", b) for i, b in enumerate(body, 1)]
                 if text_of(item.get("made")) in ("ai_one_shot", "pasted")]
    if generated and not text_of(data.get("engine")):
        errors.append("images.json の engine に、画像を作った道具の名前を書いてください")
    if long_prompts:
        flags.append(f"画像生成の指示が400字を超える画像が{len(long_prompts)}枚（指示は短いほうが、きれいに出る）")
    passed_in = lambda item: [text_of(x) for x in item.get("inputs", [])] if isinstance(item, dict) and isinstance(item.get("inputs"), list) else []
    shots = in_body = 0
    shot_files, as_is, people = [], [], set()
    for shot in rows(data.get("screenshots")):
        got = official_file(d, shot, files) if is_url(shot.get("source_url")) else None
        if got is None:
            continue
        w, h, rel, local = got
        if shop_site(job, shot.get("source_url")):
            errors.append("スクリーンショット " + shop_error(job, rel, shot.get("source_url")))
            continue
        if w * h < SHOT_AREA:
            errors.append(f"スクリーンショット {rel} は小さすぎます（{w}×{h}）。ボタンや1行だけを切り抜かず、どのページのどこにあるかが分かる範囲（目安：横600×縦340以上）で撮ってください")
            continue
        if local and (d / rel).stat().st_size < w * h * 0.035:
            errors.append(f"スクリーンショット {rel} は、ほとんどが余白です。白い台紙に小さく貼らず、見せたい所が大きく写るように切り出してください（見てほしい所は、画像生成の指示で赤枠にしてもらいます）")
            continue
        shots += 1
        in_body += strip_tags(text_of(shot.get("h2"))) in heads
        if local:
            shot_files.append(rel)
            if shot.get("people") is True:
                people.add(rel)
        kind = text_of(shot.get("kind"))
        if text_of(shot.get("show")) == "as_is":
            # 本文に、そのまま載せる公式の絵（画像生成の素材に渡すのとは別）
            if strip_tags(text_of(shot.get("h2"))) not in heads:
                errors.append(f"スクリーンショット {rel}：本文にそのまま載せる（show が as_is）ときは、h2 に、載せる見出し（H2）の文をそのまま書いてください")
            elif len(text_of(shot.get("alt"))) < 10:
                errors.append(f"スクリーンショット {rel}：本文にそのまま載せるときは、alt に「どの公式ページの、何の画面か」を書いてください（例：〇〇公式サイトの料金表。月額は3,278円）")
            elif passed_before:
                as_is.append(rel)
            elif kind not in SHOW_KINDS:
                errors.append(f"スクリーンショット {rel}：本文にそのまま載せる画像は、kind に、何の絵かを書いてください（photo＝写真／visual＝キービジュアル・バナー／screen＝アプリや手続きの画面／"
                              "table＝料金表・日程表／text＝文章の切り抜き）。文章の切り抜きは、公式の絵の枚数に数えません")
            elif kind in ("photo", "visual"):
                if w < OFFICIAL_MIN_W and not one_x_mobile(shot, w):
                    errors.append(f"スクリーンショット {rel}：本文にそのまま載せる写真・キービジュアルは、横{OFFICIAL_MIN_W}px以上で取得してください（いま{w}×{h}）。{ONE_X_HOW}")
                else:
                    as_is.append(rel)
                    shown.append(rel)
                    one_x += [rel] if w < OFFICIAL_MIN_W else []
            else:
                css = shot.get("css_width")
                if one_x_mobile(shot, w) or (isinstance(css, (int, float)) and not isinstance(css, bool) and AS_IS_CSS[0] <= css <= AS_IS_CSS[1] and AS_IS_MIN_W <= w <= css * 3.2 + 1):
                    as_is.append(rel)
                    (crops if kind == "text" else shown).append(rel)
                    one_x += [rel] if one_x_mobile(shot, w) else []
                else:
                    errors.append(AS_IS_SIZE.format(rel=rel, w=w, h=h, css=css if css not in (None, "") else "未記入"))
        owner = next((b for b in body if strip_tags(text_of(b.get("h2"))) == strip_tags(text_of(shot.get("h2")))), None) if text_of(shot.get("h2")) else None
        # 本文にそのまま載せる画像（show が as_is）は、その見出しで本物の画面を見せているので、見出しの画像の素材に渡していなくてよい
        if local and owner is not None and text_of(owner.get("made")) == "ai_one_shot" and rel not in passed_in(owner) and text_of(shot.get("show")) != "as_is":
            errors.append(f"スクリーンショット {rel} を置く見出し「{text_of(shot.get('h2'))[:18]}」の画像の inputs に、このファイルがありません。"
                          "スクリーンショットは、素材として画像生成に渡して、1枚の画像の中に作らせてください（本文にそのまま載せるなら、show を as_is にします）")
    if one_x:
        flags.append(f"スマホ表示を等倍で撮った画像が{len(set(one_x))}枚（2倍で撮れない実行環境。PCでは小さく見える）")
    mat_errors, mat_files = check_materials(job, d, data)
    errors += mat_errors
    files += [x for x in mat_files if x not in files]
    people |= {text_of(m.get("file")) for m in rows(data.get("materials")) if m.get("people") is True and text_of(m.get("file"))}
    if mat_files or any(text_of(m.get("via")) == "api" for m in rows(data.get("materials"))):
        flags.append(f"商品写真・ロゴの素材{len([m for m in rows(data.get('materials')) if is_url(m.get('source_url'))])}点（公式サイトのスクリーンショット／APIの画像）")
    if not no_official and not passed_before:
        # 文字とアイコンだけの画像を通さない：生成した画像は、どれも、公式の素材を渡して作る
        given = set(shot_files) | set(mat_files)
        bare = [label for label, item in generated if not given.intersection(passed_in(item))]
        if bare and tried_enough(data.get("material_shortfall")):
            flags.append(f"公式の素材を渡していない画像が{len(bare)}枚（理由：{text_of(data['material_shortfall'].get('reason'))[:40]}）。写真風の場面で作る")
        elif bare:
            errors.append(f"公式の素材（screenshots か materials に書いたファイル）を inputs に入れていない画像が{len(bare)}枚あります（{'、'.join(bare[:5])}）。"
                          "文字とアイコンだけの画像は作りません。公式のロゴ・商品写真・画面を素材に渡して作り直すか、その見出しを、公式の画像そのまま（made を official）にしてください。"
                          "公式のページを開けないときは、プレスリリース（PR TIMESなど）、公式アプリのストアページ、サイトの接続（中継）での直接の取り込みを試します。"
                          "それでも公式の素材が1つも手に入らないときだけ、material_shortfall に理由（reason。15字以上）と試した方法（tried。3つ以上）を書けば進めます（その記事の画像は、写真風の場面で作る）")
        drawn = [label for label, item in generated if text_of(item.get("made")) == "ai_one_shot" and people.intersection(passed_in(item))]
        if drawn:
            errors.append(f"キャラクター・実在の人物が写った素材（people が true）を、画像生成に渡した画像が{len(drawn)}枚あります（{'、'.join(drawn[:5])}）。"
                          "AIに描き直させず、その公式の画像を、そのまま載せてください（見出しの画像なら made を official、本文なら screenshots の show を as_is）")
    short = data.get("screenshot_shortfall")
    fin_html = fin.read_text(encoding="utf-8", errors="replace") if fin.is_file() else ""
    if shots and not in_body and (re.search(r"<ol\b", fin_html, flags=re.I) or any(STEPS.search(h) for h in heads)):
        if shortfall_ok(short, True):
            flags.append("手順の見出しに公式の画面のスクリーンショットなし")
        else:
            errors.append("手順を説明する見出しに、公式の画面のスクリーンショットがありません。文章だけで案内せず、実際の画面を撮って、その見出しに置いてください。"
                          "screenshots の h2 に、置いた見出しの文をそのまま書きます。撮れない場合は、screenshot_shortfall に理由と試した方法を2つ以上書けば進めます")
    if not shots and not shown:
        if shortfall_ok(short, True):
            flags.append(f"公式ページのスクリーンショットなし（理由：{text_of(short.get('reason'))[:40]}）")
        elif mat_files and not mat_errors:
            flags.append("公式ページのスクリーンショットなし（公式サイトから取得した商品写真・ロゴで作成）")
        else:
            errors.append("公式ページのスクリーンショットがありません。公式の画面（商品ページ、手続きの画面、料金表など）を自分で撮って保存し、screenshots に file と source_url（撮ったページ）を書いてください。"
                          "撮れない場合は、screenshot_shortfall に理由（reason）と試した方法を2つ以上（tried）書けば進めます")
    # 公式の絵は、AIが描き直した画像の中だけでなく、本物を本文でも見せる。文章の切り抜きは、絵の枚数に数えない
    if not no_official and not passed_before:
        if len(crops) > 1:
            errors.append(f"文章を切り抜いたスクリーンショット（kind が text）を、本文に{len(crops)}枚載せる指定になっています。文章の切り抜きは1枚までにし、文章で伝わる内容は本文に書いてください。"
                          "本文に載せるのは、写真・キービジュアル・商品写真・アプリや手続きの画面・表です")
        if len(shown) >= OFFICIAL_SHOWN:
            flags.append(f"公式の絵{len(shown)}枚を、本文にそのまま掲載")
        elif tried_enough(data.get("as_is_skip")) and tried_header(data["as_is_skip"]):
            # 「撮れなかった」は、担当の申告だけで通さない。ブラウザなしでヘッダーを保存する道具（header_shot.py）の記録で確かめる
            tries, saved = header_tries(d)
            unused = [f for f in saved if f not in shown]
            missing, rights = unused_headers(data["as_is_skip"], unused)
            if not tries:
                errors.append(f"本文にそのまま載せる公式の絵が{len(shown)}枚です。as_is_skip で進める前に、公式サイトのヘッダーを保存してください。スクリーンショットを撮る道具（ブラウザ）がない実行環境でも、次のコマンドで保存できます。"
                              f"\n      {header_cmd(d)}"
                              "\n    PC表示とスマホ表示の2枚ができます。保存できた画像を screenshots に書いて、本文にそのまま載せます（書き方は、実行すると表示されます）。"
                              "どの公式ページでも保存できなかったときだけ、as_is_skip で進めます（コマンドの記録が、試した証拠になります）")
            elif missing:
                errors.append(f"公式サイトのヘッダーを保存できています（{'、'.join(missing[:4])}）。開いて見て、記事の内容に合うものは本文にそのまま載せてください：screenshots に file・source_url（撮ったページ）・"
                              "show を as_is・kind を visual・h2（載せる見出しの文）・alt を書きます。スマホ表示の画像は、css_width に画像の横幅と同じ数を書きます。"
                              f"\n    記事に合わない画像（無関係な広告・別の商品・人物が大きく写り、記事の説明にならない）は、as_is_skip の unused に file と why（何が写っていて、なぜ合わないか。{UNUSED_WHY}字以上）を書けば、載せずに進めます。"
                              "そのときは、記事の内容に合う公式ページ（商品ページ・解約や手続きのページ・料金表・よくある質問）を、--out の名前を変えて撮り直します"
                              f"\n      {header_cmd(d)}-2")
            elif rights:
                errors.append(f"保存できたヘッダー（{'、'.join(rights[:4])}）を載せない理由に、権利・規約は使えません。公式ページの画面を載せることは、本人が判断を済ませています（rules/image-production.md）。"
                              "担当が、サイトの規約を調べて載せるかどうかを決め直しません。何が写っていて、なぜこの記事に合わないかを why に書くか、本文に載せてください")
            elif not shown and tries < HEADER_PAGES:
                errors.append(f"公式の絵が0枚のまま進める前に、別の公式ページのヘッダーも保存してください（試したのは{tries}ページ）。トップページが記事に合わないときは、"
                              "記事の内容に合う公式ページ（商品ページ・解約や手続きのページ・料金表・よくある質問）を撮ります。--out の名前を変えます"
                              f"\n      {header_cmd(d)}-2")
            else:
                flags.append(f"本文にそのまま載せる公式の絵が{len(shown)}枚（理由：{text_of(data['as_is_skip'].get('reason'))[:40]}。ヘッダーは{tries}ページで保存を試した"
                             + (f"。保存できた{len(unused)}枚は、記事に合わず載せていない" if unused else "") + "）")
        else:
            errors.append(f"本文にそのまま載せる公式の絵が{len(shown)}枚です。{OFFICIAL_SHOWN}枚以上にしてください（写真・キービジュアル・商品写真・アプリや手続きの画面・表。文章の切り抜きは数えません）。"
                          "見出しの画像を公式の画像そのまま（made を official）にするか、screenshots の画像に show を as_is・kind・h2・alt を書きます。"
                          "取得元は、公式サイト・プレスリリース（PR TIMESなど）・公式アプリのストアページ。キャラクター・人物が写った公式の画像も、そのまま載せてよい（people を true）。"
                          "見つからないときは、公式サイトのヘッダーを載せます。ブラウザがなくても、次のコマンドでPC表示とスマホ表示の2枚を保存できます。"
                          f"\n      {header_cmd(d)}"
                          "\n    それも保存できなかったときだけ、as_is_skip に理由（reason。15字以上）と試した方法（tried。ヘッダーの撮影を含めて3つ以上）を書けば進めます")
    elif as_is or shown:
        flags.append(f"公式の絵・スクリーンショット{len(set(as_is) | set(shown))}枚を、本文にそのまま掲載")
    samples = style_samples(d.parent, job["floor_id"])
    refs = [text_of(x) for x in data.get("style_refs", []) if text_of(x) in samples] if isinstance(data.get("style_refs"), list) else []
    if samples and not refs and generated:
        errors.append(f"このサイトにはデザイン見本があります（{style_folder(d.parent, job['floor_id'])}）。見本を参照画像として渡して同じテイストで作り、style_refs に使った見本のファイル名を書いてください")
    elif not samples and generated:
        flags.append("デザイン見本が未登録（本人が見本を登録すると、以後は見本のテイストで作ります）")
        host = host_of(job.get("site_url"))
        same = [x for x in data.get("style_refs", []) if is_url(x) and host_of(x) == host] if isinstance(data.get("style_refs"), list) else []
        if host and not same:
            if shortfall_ok(data.get("style_shortfall"), False):
                flags.append(f"同じサイトに、そろえる画像なし（理由：{text_of(data['style_shortfall'].get('reason'))[:40]}）")
            else:
                errors.append("デザイン見本が未登録です。同じサイトの公開済みの記事（直近の3本）の画像を開き、テイストと人物をそろえて作ってください。参考にした記事か画像のURLを style_refs に書きます。"
                              "サイトの本文画像の寸法が作業票と違うときは、サイトに合わせ、size_exception に参考にした記事のURLを書きます。"
                              "画像つきの記事がまだないサイトは、style_shortfall に理由（reason）と確かめた方法（tried）を書けば進めます")
    missing = [h for h in heads if h not in covered]
    if not heads:
        errors.append("article_finished.html からH2を読めません")
    if missing:
        errors.append(f"画像のないH2が{len(missing)}個あります：" + "、".join(m[:20] for m in missing[:5]) + "。h2 には見出しの文をそのまま書いてください")
    if data.get("viewed") is not True:
        errors.append("画像を実際に開いて、文字の崩れ・正式名称・本文との一致を確かめてから viewed を true にしてください")
    return errors, flags, {"hero": 1 if isinstance(data.get("hero"), dict) else 0, "body": len(body), "h2": len(heads), "screenshots": shots, "official_shown": len(shown),
                           "engine": text_of(data.get("engine"))}, files


def check_draft(job, d, run_id=None):
    errors, flags, files = [], [], ["article_final.html", "wordpress.json"]
    final = d / "article_final.html"
    html = final.read_text(encoding="utf-8", errors="replace") if final.is_file() else ""
    if not html:
        errors.append("article_final.html（WordPressに保存した最終の本文）がありません")
    else:
        for needle, label in (("AFF_LINK", "仮の広告リンク（AFF_LINK）"), ("GPT依頼", "画像依頼の目印"), ("画像候補", "画像候補の目印"), ("装飾候補", "装飾候補の目印")):
            if needle in html:
                errors.append(f"{label}が本文に残っています。確認済みのものへ置き換えるか、削除してください")
        errors += layout_check(html) + intro_check(html, json_file(d / "meta.json", {})) + jump_check(html) + talk_sides(job, html) + decor_check(job, html) + brand_h2_check(job, d, html)
        heads, imgs = len(pictured_h2(html)), len(re.findall(r"<img\b", html, flags=re.I))
        if imgs < heads:
            errors.append(f"本文の画像が{imgs}枚で、H2（{heads}個）より少ないです。全H2に画像を設置してください")
        shown = [x for x in rows(json_file(d / "images.json", {}).get("screenshots")) if text_of(x.get("show")) == "as_is"]
        if shown and imgs < heads + len(shown):
            errors.append(f"本文の画像が{imgs}枚で、見出しの画像（{heads}枚）と、そのまま載せる公式スクリーンショット（{len(shown)}枚）の合計より少ないです。"
                          "images.json の screenshots で show が as_is の画像を、アップロードして、その h2 の本文（その画面の話をしている段落の近く）に、そのまま載せてください")
        if isinstance(job.get("talk"), dict):
            need, have = 2 * len(talk_spots(html)), len(TALK_BLOCK.findall(html))
            if have < need:
                errors.append(f"会話の吹き出しが、保存した本文に{have}個しかありません（{need}個のはず）。テーマのふきだしブロックのまま保存してください（アイコンや名前は、サイトに登録済みのふきだしセットがあるときだけ付ける。なくてもよく、その表示の確認で止めない）")
        no_alt = [t for t in re.findall(r"<img\b[^>]*>", html, flags=re.I) if not re.search(r"\balt\s*=\s*[\"'][^\"']{5,}", t)]
        if no_alt:
            errors.append(f"alt（画像の説明）のない画像が{len(no_alt)}枚あります。images.json に書いた alt を、WordPressの画像にも設定してください")
        if REVIEW_LINK.search(html):
            errors.append("楽天・Amazon・Yahoo!ショッピングのレビューへのリンクが本文にあります。削除してください")
    wp = read_json(d / "wordpress.json", errors, "WordPressの保存結果")
    if wp is not None:
        redo = bool(job.get("redo_of"))
        if not redo:
            via_check(job, d, wp, "draft", "wordpress.json", errors, flags)
        if not isinstance(wp.get("post_id"), int) or wp["post_id"] <= 0:
            errors.append("wordpress.json の post_id に、" + ("公開中の同じ投稿のID（前回と同じ）を入れてください" if redo else "保存した投稿のIDを入れてください"))
        if redo:
            files.append("live_before.html")
            if wp.get("status") != "publish":
                errors.append("作り直しは、公開したまま進めます。投稿を下書きに戻しません。wordpress.json の status には、いまの状態（publish）を書いてください")
            before = d / "live_before.html"
            if not before.is_file() or before.stat().st_size < 200:
                errors.append("公開中の同じ投稿から、いまの本文を読み出して live_before.html に保存してください。表示が崩れたときに、すぐ戻すための控えです（この工程では、公開中の本文をまだ書き換えません）")
            if not text_of((wp.get("read_back") if isinstance(wp.get("read_back"), dict) else {}).get("at")):
                errors.append("read_back の at に、公開中の本文を読み出した日時を書いてください")
        elif wp.get("status") != "draft":
            errors.append("この工程では下書き（draft）で保存します。公開・予約は検品に合格してから行います")
        if not isinstance(wp.get("featured_media"), int) or wp["featured_media"] <= 0:
            errors.append("wordpress.json の featured_media に、アイキャッチのメディアIDを入れてください")
        site = text_of(job.get("site_url")).rstrip("/")
        if site and text_of(wp.get("site")).rstrip("/") != site:
            errors.append(f"保存先のサイト（{wp.get('site')}）が、作業票のサイト（{site}）と違います")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text_of(wp.get("verified_on"))):
            errors.append("wordpress.json の verified_on に、本文の事実を最後に確かめた日（例：2026-12-12）を書いてください。内容を確かめた日と、記事を更新した日を分けて記録します")
        if job.get("redo_of"):
            prev = d.parent / Path(job["redo_of"]).name
            original = json_file(prev / "wordpress.json", {})
            if original.get("post_id") != wp.get("post_id") or original.get("slug") != wp.get("slug"):
                errors.append("前回の作業票と投稿ID・スラッグが一致しません。投稿を増やさず、前回の投稿を照合してください")
        if job.get("redo_of") and len(text_of(wp.get("change_note"))) < 8:
            errors.append("作り直しでは、内容のどこを変えたかを wordpress.json の change_note に書いてください。内容を変えずに、日付や更新日だけを新しくしません")
        cats = [text_of(c) for c in wp.get("categories", []) if text_of(c)] if isinstance(wp.get("categories"), list) else []
        if not cats or any(c.lower() in NO_CATEGORY for c in cats):
            errors.append("wordpress.json の categories に、設定したカテゴリー名を書いてください。未分類のまま保存しません")
        try:
            planned_meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            planned_meta = planned_meta if isinstance(planned_meta, dict) else {}
        except (OSError, ValueError):
            planned_meta = {}
        want = text_of(planned_meta.get("slug"))
        planned_cat = text_of(planned_meta.get("category"))
        if cats and planned_cat and len(text_of(planned_meta.get("category_fit"))) >= 15 and not any(same_category(planned_cat, c) for c in cats):
            errors.append(f"wordpress.json の categories（{'、'.join(cats)}）に、執筆の工程で決めたカテゴリー「{planned_cat}」がありません。決めたカテゴリーを設定してください"
                          "（サイトにまだなければ、既存の付け方に合わせて足します。自前の中継なら set_post_fields の create_missing_categories を yes）。合わない既存のカテゴリーで代用しません")
        if want and site and not job.get("redo_of"):
            ok, post = published_with_slug(site, want)
            if post and post.get("id") != wp.get("post_id"):
                errors.append(f"同じスラッグ（{want}）の公開記事が、すでにサイトにあります（投稿ID {post.get('id')}・{post.get('link', '')}）。二重投稿になるので、いま作った下書きは使いません。"
                              f"作業票の保存先が古い状態へ戻っていないかを reconcile で確かめ、公開済みなら adopt で記録します。既存の記事を作り直したいときは、start --redo で始めます")
        if want and not job.get("redo_of") and text_of(wp.get("slug")) != want:
            errors.append(f"wordpress.json の slug（{text_of(wp.get('slug')) or '未記入'}）が、決めたスラッグ（{want}）と違います。投稿IDや番号を足さず、決めたスラッグで保存してください")
        host = re.sub(r"^https?://", "", site).split("/")[0]
        inner = {u.split("#")[0].rstrip("/") for u in re.findall(r"<a\b[^>]*href=[\"'](https?://[^\"']+)", html, flags=re.I)
                 if host and re.sub(r"^https?://", "", u).split("/")[0] == host} - {site}
        if host and len(inner) < 2:
            looked = {text_of(u).split("#")[0].rstrip("/") for u in wp.get("internal_links_checked", []) if is_url(u) and host_of(u) == host} if isinstance(wp.get("internal_links_checked"), list) else set()
            if len(text_of(wp.get("internal_links_shortfall"))) >= 8 and len(looked) >= 3:
                flags.append(f"関連記事への内部リンクが{len(inner)}本（理由：{text_of(wp['internal_links_shortfall'])[:40]}）")
            else:
                errors.append(f"同じサイトの関連記事への内部リンクが{len(inner)}本です。関係する記事を2本以上、本文の流れに合う場所へリンクしてください。関係する記事がまだないときは、internal_links_shortfall に理由を書き、internal_links_checked に、確かめた同じサイトのページ（カテゴリーの一覧、サイト内検索の結果など）のURLを3つ以上書けば進めます")
        back = wp.get("read_back") if isinstance(wp.get("read_back"), dict) else {}
        if not redo and (not text_of(back.get("at")) or back.get("h2") != len(h2_list(html))):
            errors.append("保存した下書きを読み直し、read_back に日時（at）とH2の数（h2）を記録してください。H2の数が手元の本文と違う場合は保存内容を確かめます")
    return errors, flags, {"post_id": (wp or {}).get("post_id")}, files


def check_inspect(job, d, run_id):
    errors, flags, files = [], [], ["inspection.json"]
    ins = read_json(d / "inspection.json", errors, "検品の記録")
    if ins is None:
        return errors, flags, {}, files
    makers = set()
    for p in job["passes"]:
        if p["stage"] in PRODUCTION and not p.get("superseded"):
            makers.update(x for x in (p["run_id"], (p.get("supervisor") or {}).get("worker_run_id")) if x)
    if text_of(ins.get("run_id")) != run_id:
        errors.append("inspection.json の run_id が、--run-id と一致しません")
    if run_id in makers:
        errors.append("制作（担当・上司）と同じ実行では検品できません。制作時の会話を引き継がない別の実行（次回の起動を含む）で、保存された成果物だけを読んで行ってください")
    final = d / "article_final.html"
    if not final.is_file() or ins.get("article_sha256") != sha(final):
        errors.append("article_sha256 が、いまの article_final.html と一致しません。検品した版のSHA-256を記録してください")
    checks = ins.get("checks") if isinstance(ins.get("checks"), dict) else {}
    verdict = ins.get("verdict")
    if verdict == "return":
        back, reasons = ins.get("return_to"), [x for x in ins.get("return_reasons", []) if text_of(x)] if isinstance(ins.get("return_reasons"), list) else []
        if back not in PRODUCTION or not reasons:
            errors.append("差し戻すときは、return_to（research／write／finish／images／draft）と return_reasons（具体的な指摘）を書いてください")
        return errors, flags, {"verdict": "return", "return_to": back, "reasons": reasons}, files
    for key, label in INSPECTION_CHECKS.items():
        c = checks.get(key) if isinstance(checks.get(key), dict) else {}
        if c.get("result") not in ("pass", "fixed") or len(text_of(c.get("note"))) < 8:
            errors.append(f"検品項目「{label}」（{key}）：result を pass か fixed にし、note に確かめた内容を書いてください。満たさない場合は verdict を return にします")
    shown = checks.get("display") if isinstance(checks.get("display"), dict) else {}
    if "静的確認" in text_of(shown.get("note")) and shown.get("result") in ("pass", "fixed"):
        # ブラウザのない実行環境。preview_offline.py の静的確認の結果と照らし合わせる（見ていないものを見たことにしない）
        try:
            static = json.loads((d / "preview" / "display_static.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            static = None
        if not isinstance(static, dict) or static.get("method") != "static" or not isinstance(static.get("errors"), list):
            errors.append("display を静的確認で合格にするには、preview_offline.py を実行して preview/display_static.json を作ってください")
        elif static["errors"]:
            errors.append(f"静的確認にエラーが{len(static['errors'])}件あります（{text_of(static['errors'][0])[:60]}）。直してから、preview_offline.py をもう一度実行してください")
        elif not final.is_file() or static.get("final_sha256") != sha(final):
            errors.append("静的確認のあとで article_final.html が変わっています。preview_offline.py をもう一度実行してください（--out は作業票の preview フォルダー）")
        elif job.get("redo_of") and static.get("source") != "body":
            errors.append("作り直しの静的確認は、公開中のページに、上書きする前の本文を入れて行います（公開中の記事は、まだ前のまま）。"
                          "preview_offline.py に --body（この作業票の article_final.html）を付けて、もう一度実行してください")
        elif not job.get("redo_of") and static.get("source") == "body":
            errors.append("新しい記事の静的確認は、WordPressに保存した下書きの表示（表示確認のURL）で行います。--body を付けずに、preview_offline.py をもう一度実行してください")
        else:
            files.append("preview/display_static.json")
            flags.append("表示は静的確認（ブラウザのない実行環境）で合格。公開後に、スマホで見え方を1回見てください")
    seen = {text_of(c.get("id")): c for c in rows(ins.get("carried"))}
    for c in open_carry(job):
        got = seen.get(c["id"], {})
        if got.get("result") not in ("pass", "fixed") or len(text_of(got.get("note"))) < 8:
            errors.append(f"上司から引き継がれた指摘 {c['id']}（{c['point']}：{c['note'][:50]}）：inspection.json の carried に、result（直っていれば pass、検品で直したら fixed）と note（確かめた内容）を書いてください。"
                          "直っておらず、検品でも直せないときは verdict を return にします")
    text = strip_tags(final.read_text(encoding="utf-8", errors="replace")) if final.is_file() else ""
    walked = {text_of(w.get("who")): w for w in rows(ins.get("walkthrough"))}
    for x in research_rows(d, "situations"):
        who = text_of(x.get("who"))
        w, quote = walked.get(who, {}), norm(text_of(walked.get(who, {}).get("quote")))
        if not who:
            continue
        if len(quote) < 8 or quote not in text:
            errors.append(f"読者の状況「{who[:24]}」：その人になったつもりで記事を読み、次の行動が分かる一文を、walkthrough の quote に article_final.html からそのまま写してください")
        elif text_of(w.get("unclear")):
            errors.append(f"読者の状況「{who[:24]}」：まだ分からないこと（{text_of(w['unclear'])[:40]}）が残っています。verdict を return にして、執筆へ差し戻してください")
    if verdict != "pass":
        errors.append("verdict は pass（合格）か return（差し戻し）にしてください")
    return errors, flags, {"verdict": "pass", "fixed": [k for k, c in checks.items() if isinstance(c, dict) and c.get("result") == "fixed"]}, files


def check_publish(job, d, run_id=None):
    errors, flags, files = [], [], ["publish.json"]
    if job.get("publish_mode") == "draft_only":
        errors.append("下書き限定の作業票です。公開しません")
    pub = read_json(d / "publish.json", errors, "公開の結果")
    inspected = next((p for p in reversed(job["passes"]) if p["stage"] == "inspect" and not p.get("superseded")), None)
    final = d / "article_final.html"
    if inspected is None or not final.is_file() or inspected.get("article_sha256") != sha(final):
        errors.append("検品に合格した後で article_final.html が変わっています。変更した版でもう一度検品してください")
    if pub is None:
        return errors, flags, {}, files
    draft = next((p for p in reversed(job["passes"]) if p["stage"] == "draft" and not p.get("superseded")), {})
    if pub.get("post_id") != draft.get("summary", {}).get("post_id"):
        errors.append("publish.json の post_id が、下書き保存した投稿と違います。新しく投稿し直さず、同じ投稿を公開してください")
    redo = bool(job.get("redo_of"))
    if redo and pub.get("status") != "publish":
        errors.append("作り直しは、公開中の同じ投稿の本文を上書きします。status は publish（公開のまま）にしてください。下書きや予約に変えません")
    elif pub.get("status") not in ("publish", "future"):
        errors.append("status は publish（公開）か future（予約）にしてください")
    if pub.get("status") == "future":
        try:
            when = datetime.fromisoformat(text_of(pub.get("scheduled_for")).replace("Z", "+00:00"))
            if not when.tzinfo:
                raise ValueError
        except ValueError:
            errors.append("予約投稿のときは scheduled_for に時差を含む公開予定の日時を書いてください")
    site = text_of(job.get("site_url"))
    if not is_url(pub.get("url")):
        errors.append("url に、記事のURLを書いてください")
    elif URL.match(site) and host_of(pub["url"]) != host_of(site):
        errors.append(f"url（{host_of(pub['url'])}）が、作業票のサイト（{host_of(site)}）と違います")
    if not text_of(pub.get("verified_at")) or pub.get("verified") is not True:
        errors.append("公開（予約）後に投稿の状態・本文・画像を読み直し、verified を true、verified_at に日時を書いてください")
    conn = via_check(job, d, pub, "update" if redo else "publish", "publish.json", errors, flags)
    if conn is not None and not redo and not text_of(conn.get("gate_checked_at")):
        flags.append("この接続で関所の拒否テストをした記録がない（関所を入れたサイトでは rules/publish-gate.md の手順で確かめ、connect --gate-blocked で残す）")
    summary = {"status": pub.get("status"), "url": pub.get("url")}
    if not errors and pub["status"] == "publish":
        # 担当の「読み直した」という申告だけで合格にしない。公開ページそのものを、検品した本文と照らし合わせる
        summary.update(verify_public(job, d, pub, errors, flags))
        files = files + (["published.html"] if (d / "published.html").is_file() else [])
    elif not errors:
        summary["scheduled_for"] = pub["scheduled_for"]
        flags.append("予約投稿のため、公開ページの照合は未実施（公開時刻のあとに公開URLを開いて確かめる）")
    return errors, flags, summary, files


CHECKS = {"research": check_research, "write": check_write, "finish": check_finish, "images": check_images,
          "draft": check_draft, "inspect": check_inspect, "publish": check_publish}


# ---------- 上司の確認 ----------

def supervised(job):
    return job.get("supervision") == "on" or job.get("review_level") == "full"


def norm(text):
    return re.sub(r"\s+", "", text)


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def pick(job, salt, basis, pool, n):
    """確かめる対象を選ぶ。成果物が変わると選び直すので、担当は事前に当てられない。"""
    pool = list(pool)
    random.Random(job["job_id"] + salt + "".join(sorted(basis.values()))).shuffle(pool)
    return pool[:n]


# 上司の確認の名前（質問のid・照合の種類）ごとの、担当が提出の前に自分で確かめること
WORKER_HINTS = {
    "official": "公式の日付・締め切り・金額・条件は、公式ページ（事実表）の文面どおりに書く。自分で計算し直した日付や、言い換えた条件を書かない",
    "dead_end": "「公式で確認」「確認できませんでした」で終わらせない。分からない点は、読者が次に取る行動（どのページのどこを見るか、だれに何を聞くか）まで書く。食い違う説明を残さない",
    "covered": "coverage の【必須】【条件】の問いごとに、その答えになる一文（できる・できない、金額、期限、手順）が本文にあるかを見る。見出しを当てはめただけにしない",
    "conditions": "当てはまる条件・例外・対象外になる場合・向いていない人を書く。読んだ人が、自分は当てはまるかを判断できるようにする",
    "next_search": "読み終えた人が、同じ目的でもう一度検索しなくて済むかを見る。残る疑問は本文で答えるか、理由を書いて spinoffs に回す",
    "toc": "目次（H2・H3）だけを読んで答えが分かるように、見出しに結論を書く。各見出しの直下200字以内に結論を書く",
    "decide": "公式に書いてあることは、記事が言い切る（「電話で聞きましょう」「相談しましょう」と読者に任せない）。状況ごとに、何をすればよいか・いくらかかるかを書く",
    "intent": "検索意図への答えを、導入文と最初のH2に書く",
    "lead": "導入文だけで、結論・どんな人にどんな答えか・公式サイトへのリンクが目に入るようにする",
    "concrete": "「高い」「安い」「お得」「簡単」で済ませず、金額・日数・回数・比べる相手と、理由を書く",
    "original": "上位記事にない情報（originals）を、導入文か見出しの近くの目立つ位置で使う",
    "prose": "声に出して読み、1文ごとのぶつ切り・同じ言い回しの繰り返し・毎回商品名で始まる段落を直す",
    "relevance": "検索した人の疑問に答えない段落（細かい事例の寄せ集め、調査の限界の説明）と、目的の違う「よくある質問」を外す",
    "title": "タイトルに、キーワードと、知りたい答えの手がかり（連絡先・締め切り・費用など）を入れる",
    "structure": "H2を大きな質問（柱）にし、場合分け・手順・小さな疑問はその下のH3に入れる。H4以降を作らない",
    "headings": "すべてのH2にメインの商標ワードを入れ、検索する人の言葉で結論を書く（不自然な日本語にしない）",
    "talk": "会話は、読者役が実際に口にしそうな言葉で聞き、案内役が結論から、同じ人格・同じ口調で答える",
    "unchanged": "装飾の前後で、結論・数値・CTAの位置を変えない",
    "decoration": "強調は、太字・赤太字・黄色マーカーの3種類だけを、大事な所にだけ使う。リストは線で囲み、注意事項は薄い黄色の囲みに入れる",
    "画像の計画": "image_requests.md の各H2の計画は、その見出しの結論・数字・押す場所が、画像を見て一目で伝わる構図にする（見出しの言い換えだけの計画にしない）",
    "本文と事実表": "本文の数字・条件を、事実表の同じ行と1つずつ見比べる（facts_check.json の claim は、本文の文をそのまま写す）",
    "PAAへの答え": "PAA（他の人はこちらも質問）の1問ごとに、その質問に答える一文が本文にあるかを見る",
    "外した質問の確認": "coverage で外した質問（skip_reason）は、検索の目的と本当に違うものだけにする。この記事で答えるべき質問を外さない",
    "公式にないことの確認": "「公式に書かれていません」と書く前に、その公式ページを開いて探す（書かれていたら、その内容を本文に書く）",
    "公式・販売店": "official の facts は、そのページを開いて見えた文面を書く（検索結果の抜粋や記憶で書かない）",
    "競合記事": "competitors_read の points は、その記事の本文を開いて読んだ論点を書く",
    "動画を開けないことの確認": "動画のページは、watch のURL・m.youtube.com・youtu.be・検索結果から、の順に試し、それでも開けないときだけ「開けない」と記録する",
    "YouTube": "深読みした動画・コメントは、キーワードの商品そのものの話かを、開いて確かめてから findings に書く",
    "Yahoo!知恵袋": "深読みした質問は、キーワードの商品そのものの話かを、開いて確かめてから findings に書く",
    "事実表": "facts の1行ごとに、source_url のページを開き、その文面に書いてあるとおりかを見る",
    "不足の確認（YouTube）": "YouTubeの件数が届かないと書く前に、正式名称だけ・正式名称＋口コミ・評判など広い語で検索し、関係のある結果をすべて一覧に入れる",
    "不足の確認（Yahoo!知恵袋）": "知恵袋の件数が届かないと書く前に、正式名称だけ・正式名称＋口コミ・評判など広い語で検索し、関係のある結果をすべて一覧に入れる",
    "不足の確認（ほかの場所の声）": "ほかの場所の声が足りないと書く前に、X・個人ブログ・口コミサイトを、書いた検索語で実際に検索し、見えた件数を書く",
    "one_shot": "生成する画像は、公式の素材を渡して1枚まるごと作る。キャラクター・人物はAIに描かせず、公式の画像をそのまま載せる。貼り付け（pasted）は、生成でロゴ・画面が崩れたときだけ",
    "logo": "すべての画像に、公式の絵（商品の写真・ロゴ・画面）と正式名称を入れる。文字とアイコンだけの画像にしない。ロゴが崩れたら、公式の画像そのままにするか、本物を貼り付ける",
    "big": "読者が一番知りたい情報（答え・押す場所）を、スマホでも読める大きさで一番大きく入れる。スクリーンショットは画像の半分以上の大きさで見せる",
    "taste": "デザイン見本・同じサイトの記事の画像と見比べ、色づかい・人物・余白・文字の量をそろえる",
    "message": "商品名だけを大きくせず、その見出しで伝えたいことを大きくする",
    "shots": "スクリーンショットは、文字が読める大きさで、見てほしい所を赤枠で示す。手順では、実際に操作する画面を撮る",
    "アイキャッチ": "アイキャッチを開いて見て、文字・数字・ロゴが崩れていないか、alt と合っているかを確かめる",
    "本文の画像": "本文の画像を1枚ずつ開いて見て、その見出しの内容と合っているか、文字が崩れていないかを確かめる",
}


def return_hints(base, stage, top=5):
    """このオフィスで、上司の差し戻しが多かった確認（直近14日・2回以上）。担当が、提出の前に自分で確かめる。記録がなければ何も出さない。"""
    try:
        misses = [m for m in retro_data(base).get("review_misses", []) if m.get("stage") == stage and m.get("count", 0) >= 2]
    except Exception:
        return []
    ids = {label: key for key, label in REVIEW_POINTS.items()}
    out = []
    for m in misses:
        name = m["point"].split("：", 1)[-1]
        hint = WORKER_HINTS.get(ids.get(name, name))
        if hint and len(out) < top:
            out.append(f"  {len(out) + 1}. {hint}（差し戻し{m['count']}回）")
    return out


def round_return(job, stage):
    """この工程で、いまの回に上司が差し戻した記録（番号, 記録）。検品や担当が工程を戻したあとは数え直す。上司の差し戻しは、工程ごとに1回まで。"""
    opened = max([text_of(e.get("at")) for e in job.get("events", []) if isinstance(e, dict) and e.get("kind") in ("inspect_return", "self_return")
                  and e.get("back") in STAGES and STAGES.index(e["back"]) <= STAGES.index(stage)] or [""])
    hits = [(n, r) for n, r in enumerate(rows(job.get("returns")), 1) if r.get("stage") == stage and text_of(r.get("at")) > opened]   # 時刻は秒まで。同じ秒なら、差し戻しが先
    return hits[-1] if hits else None


def open_carry(job, to=None):
    """上司から引き継いだ指摘のうち、まだ確かめ終わっていないもの。to を渡すと、その工程で直すものだけ。"""
    return [c for c in rows(job.get("carry")) if not c.get("done_at") and (to is None or CARRY_TO.get(c.get("from")) == to)]


def set_carry(job, stage, notes):
    """この工程の上司の指摘を、引き継ぎの一覧に入れる（同じ工程の古い分は入れ替える）。"""
    keep = [c for c in rows(job.get("carry")) if c.get("from") != stage]
    job["carry"] = keep + [{"id": f"{stage}-{i}", "from": stage, "point": text_of(n.get("point"))[:60], "note": text_of(n.get("note"))[:400], "hard": bool(n.get("hard")), "at": now()}
                           for i, n in enumerate(rows(notes), 1)]


def drop_carry(job, back):
    """工程を戻したときは、その工程から先の指摘を消す（やり直した成果物を、上司がもう一度確かめる）。"""
    job["carry"] = [c for c in rows(job.get("carry")) if c.get("from") in STAGES and STAGES.index(c["from"]) < STAGES.index(back)]


def carry_lines(notes):
    return [f"  ・{c['id']}［{SHORT.get(c['from'], c['from'])}｜{c['point']}］{c['note']}" for c in notes]


def review_plan(job, d, stage, basis):
    """上司が確かめる対象（items）と質問（questions）を、成果物から作る。"""
    items, questions = [], []
    prev = round_return(job, stage)
    if prev:
        # 2回目の確認：前回の指摘が直ったかだけを見る。確かめる対象を選び直さない（直すたびに別の点で落ちる、をなくす）
        reasons = [text_of(x) for x in prev[1].get("reasons", []) if text_of(x)] if isinstance(prev[1].get("reasons"), list) else []
        return [], [{"id": f"fix{i}", "recheck": True, "q": f"前回の指摘が直っているか：{r[:300]}", "answer": None, "note": ""}
                    for i, r in enumerate(reasons or ["（前回の指摘の記録がない。成果物を読み、公開すると読者が困る間違いが残っていないかを見る）"], 1)]

    def add(kind, **fields):
        items.append({"id": f"S{len(items) + 1}", "kind": kind, **fields})

    def load(name):
        try:
            data = json.loads((d / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def first(values, fallback="（記録なし）"):
        return next((text_of(v) for v in values if text_of(v)), fallback) if isinstance(values, list) else fallback

    if stage == "research":
        r = load("research.json")

        def deep(key):
            sec = r.get(key) if isinstance(r.get(key), dict) else {}
            return [(text_of(x.get("url")), first(x.get("findings"), "（分かったことの記録なし）")) for x in rows(sec.get("deep"))
                    if is_url(x.get("url")) and not (key == "youtube" and x.get("opened") is False)]   # 開けなかった動画は、読んだ動画として照合しない
        pools = (
            ("公式・販売店", [(text_of(o.get("url")), first(o.get("facts"))) for o in rows(r.get("official")) if is_url(o.get("url"))], 1),
            ("競合記事", [(text_of(c.get("url")), "扱っている論点：" + first(c.get("points"))) for c in rows(r.get("competitors_read")) if is_url(c.get("url"))], 1),
            ("YouTube", deep("youtube"), 1),
            ("Yahoo!知恵袋", deep("chiebukuro"), 1),
            ("事実表", [(text_of(f.get("source_url")), f"{text_of(f.get('id'))}：{text_of(f.get('text'))}"
                         + (f"（原文「{text_of(f.get('source_quote'))[:80]}」。対象：{text_of(f.get('applies_to'))[:40]}。ページの見出しと前後の文を読み、対象が違えば match を false にする）" if text_of(f.get("source_quote")) else ""))
                        for f in rows(r.get("facts")) if is_url(f.get("source_url"))], 2),
        )
        for kind, pool, n in pools:
            for url, claim in pick(job, stage + kind, basis, pool, n):
                add(kind, url=url, claim=claim, opened=None, seen="", match=None)
        # 動画を開けないと申告したときは、上司も1件だけ開いてみる。上司が開けたら差し戻す
        yt = r.get("youtube") if isinstance(r.get("youtube"), dict) else {}
        stuck = [x for x in rows(yt.get("deep")) if is_url(x.get("url")) and video_blocked(x)]
        for x in pick(job, stage + "blocked", basis, stuck, 1):
            add("動画を開けないことの確認", url=text_of(x["url"]), novideo=True,
                claim=f"担当の記録：開けなかった（{text_of(x.get('note'))[:60]}）。上司がこの動画を自分で開いてみる。同じく開けなければ、それが確認になる（opened を false、seen に出たエラー）。開けたら opened を true にして差し戻す",
                opened=None, seen="")
        # 件数が届かないと申告した媒体は、上司が同じ語で検索して確かめる
        names = [norm(text_of(n)) for n in r.get("official_names", []) if text_of(n)] if isinstance(r.get("official_names"), list) else []
        for key, label in (("youtube", "YouTube"), ("chiebukuro", "Yahoo!知恵袋")):
            sec = r.get(key) if isinstance(r.get(key), dict) else {}
            listed = len({text_of(x.get("url")).split("#")[0].rstrip("/") for x in rows(sec.get("listed")) if is_url(x.get("url"))})
            short = sec.get("shortfall") if isinstance(sec.get("shortfall"), dict) else {}
            hit = next((x for x in rows(short.get("searches")) if norm(text_of(x.get("query"))) in names), None)
            if listed < MIN["listed"] and hit:
                q, n = text_of(hit["query"]), hit.get("found")
                said = f"関係のある結果 {n}件" if isinstance(n, int) else f"開けなかった（{text_of(hit.get('blocked'))}）"
                add(f"不足の確認（{label}）", url=SEARCH_URL[key] + quote(q), query=q, listed=listed, claim=f"「{q}」で検索：{said}／一覧 {listed}件",
                    opened=None, seen="", found=None, match=None)
        why = r.get("other_voices_shortfall") if isinstance(r.get("other_voices_shortfall"), dict) else {}
        tried = [x for x in rows(why.get("searches")) if text_of(x.get("query")) and isinstance(x.get("found"), int) and not isinstance(x.get("found"), bool)]
        voices = {text_of(x.get("url")).split("#")[0].rstrip("/") for x in rows(r.get("other_voices")) if is_url(x.get("url")) and len(text_of(x.get("finding"))) >= 8}
        if tried and len(voices) < 5:
            q = text_of(tried[0]["query"])
            add("不足の確認（ほかの場所の声）", url="https://www.google.com/search?q=" + quote(q), query=q, listed=len(voices),
                claim=f"「{q}」で検索：関係のある声 {tried[0]['found']}件／ほかの場所の声 {len(voices)}件", opened=None, seen="", found=None, match=None)
    elif stage == "write":
        facts, _ = load_facts(d)
        pool = [row for row in rows(load("facts_check.json").get("rows")) if text_of(row.get("fact_id")) in facts]
        for row in pick(job, stage, basis, pool, 3):
            fid = text_of(row["fact_id"])
            add("本文と事実表", fact_id=fid, fact=text_of(facts[fid].get("text")), claim=text_of(row.get("claim")), quote="", match=None)
        skipped = {text_of(c.get("q")): text_of(c.get("skip_reason")) for c in rows(load("meta.json").get("coverage")) if len(text_of(c.get("skip_reason"))) >= 8}
        asked = research_list(d, "paa")
        for q in pick(job, stage + "paa", basis, [q for q in asked if q not in skipped], 2):
            add("PAAへの答え", question=q, quote="", match=None)
        for q in pick(job, stage + "skip", basis, [q for q in asked if q in skipped], 2):
            add("外した質問の確認", question=q, skipped=True, claim=f"外した理由：{skipped[q][:80]}", note="", match=None)
        notes = [n for n in rows(load("meta.json").get("not_in_official")) if len(norm(text_of(n.get("quote")))) >= 8 and isinstance(n.get("checked"), list) and any(is_url(u) for u in n["checked"])]
        for n in pick(job, stage + "absent", basis, notes, 2):
            add("公式にないことの確認", url=next(text_of(u) for u in n["checked"] if is_url(u)), absent=True,
                claim=f"本文：{text_of(n['quote'])[:60]}。上司がこの公式ページを開いて探す。書かれていたら found を true にして差し戻す", opened=None, found=None, seen="")
        questions = [
            {"id": "lead", "q": "導入文（最初のH2より前）をながめて、(1) 結論 (2) どんな人にどんな答えか (3) 最後に公式サイトへのリンク、が読み込まなくても目に入るか。読者の悩みに寄り添う一言があるか。文章を読み込まないと答えが分からない導入文は差し戻す", "answer": None, "quote": ""},
            {"id": "concrete", "q": "「高い」「安い」「お得」「簡単」「ややこしい」のような言葉だけで済ませず、金額・日数・回数・比べる相手を書いているか。おすすめや注意に理由（なぜ）が書かれているか。"
                                             "読み終えて「なぜ？」「結局どうすればいい？」が残る段落はないか（残るなら差し戻す）", "answer": None, "note": ""},
            {"id": "original", "q": "検索上位の記事の言い換えだけになっていないか（上位記事にない情報が、導入文か見出しの近くの目立つ位置で使われているか）", "answer": None, "note": ""},
            {"id": "prose", "q": "声に出して読むつもりで最後まで通読し、人が書いた文章として自然か（1文ごとのぶつ切り、同じ言い回しの繰り返し、毎回商品名で始まる段落がなく、段落の中で話がつながっている。"
                                 + ("文体見本と読み比べる：" + "、".join(voice_samples(d.parent)[:3]) if voice_samples(d.parent) else "説明書の箇条書きを読み上げたような文章は差し戻す") + "）", "answer": None, "note": ""},
            {"id": "decide", "q": "公式に書いてあることを「電話で聞きましょう」「相談しましょう」「包装の表示を確かめましょう」と読者に任せていないか。タイトルの問いに、商品・条件ごとの答えが出ているか。読者の状況ごとに、何をすればよいか・いくらかかるかを、記事が言い切っているか", "answer": None, "note": ""},
            {"id": "relevance", "q": "検索した人の疑問に答えない段落（調べた細かい事例の寄せ集め、調査の限界や根拠の説明）や、検索の目的と違う「よくある質問」が残っていないか。長い正式名称を毎回はさんだ、くどい文になっていないか", "answer": None, "note": ""},
            {"id": "official", "q": "公式の案内（日付の例・締め切り・金額）を、記事の側で計算し直したり言い換えたりして、公式と違う内容にしていないか", "answer": None, "note": ""},
            {"id": "covered", "q": "coverage の【必須】【条件】に書かれた一文が、本当にその問いの答えになっているか（見出しを当てはめただけになっていないか）", "answer": None, "note": ""},
            {"id": "conditions", "q": "適用される条件・例外・対象外になる場合・向いていない人が書かれていて、読んだ人が自分に当てはまるかを判断できるか", "answer": None, "note": ""},
            {"id": "next_search", "q": "この記事を読んだ人が、このキーワードの目的について、まだ別に検索しないと分からないことが残っていないか（残っていれば差し戻す。目的が違うために外して別の記事に回した質問は数えない）", "answer": None, "note": ""},
            {"id": "title", "q": "タイトルに、キーワードと、知りたい答えの手がかり（連絡先・締め切り・費用・縛りの有無など）が入っているか", "answer": None, "note": ""},
            {"id": "structure", "q": "H2が検索した人の大きな質問（柱）になっていて、場合分け・手順のまとまり・小さな疑問がその下のH3に入っているか。"
                                     "条件の違いや小さな疑問をH2で横に並べていないか。H3を作るためだけのH3や、H4以降の見出しがないか", "answer": None, "note": ""},
            {"id": "toc", "q": "目次（H2とH3の一覧）だけを読んで、検索した人の疑問の答えが分かるか。質問のまま・話題だけの見出しが残っていないか。"
                               "各見出しの直下200字以内に、その見出しの結論が、結論→理由→具体例→結論の順で書かれているか", "answer": None, "note": ""},
            {"id": "headings", "q": "すべてのH2（まとめ・よくある質問も）にメインの商標ワードが入り、検索する人の言葉で結論を表しているか（商標ワードを入れたせいで不自然な日本語になっていないか、命令のような文になっていないか）", "answer": None, "note": ""},
            {"id": "dead_end", "q": "「確認できない」「公式で確認」で終わる箇所や、互いに食い違う説明がなく、分からない点は読者が次に取る行動まで書いてあるか", "answer": None, "note": ""},
            {"id": "intent", "q": f"検索意図「{text_of(load('research.json').get('intent'))}」に、本文が答えているか", "answer": None, "note": ""}]
        if isinstance(job.get("talk"), dict):
            questions.append({"id": "talk", "q": "会話を声に出して読む。読者役が、検索する人が実際に口にしそうな言葉で、その見出しの疑問を言っているか（説明口調・記事の都合の質問になっていないか）。"
                                                 "案内役が、その見出しの結論を先に答えているか。記事全体が、案内役の同じ人格・同じ口調で書かれているか。案内役の返事が、ひとことの答え→気持ちへの一言→具体的な答え→背中を押す一言、になっているか。" + ("会話の見本と読み比べ、同じ温度か。" if job["talk"].get("examples") else "")
                                                 + "説明文と同じ調子の返事や、本文の言い換えだけで読み進めたくなる引っかかりがない会話が1つでもあれば差し戻す",
                              "answer": None, "note": ""})
    elif stage == "finish":
        for h in pick(job, stage, basis, h2_list(read_text(d / "article_finished.html")), 2):
            add("画像の計画", h2=h, quote="", match=None)
        questions = [
            {"id": "unchanged", "q": "結論・数値・CTAの位置が、執筆の成果物（article.html）から変わっていないか", "answer": None, "note": ""},
            {"id": "decoration", "q": "文字の強調が、太字・赤文字＋太字・黄色マーカー＋太字までで、大事な所だけに付いているか。リストが線で囲まれ、注意事項が薄い黄色の囲みに入っているか。表が、表のほうが見やすい所だけに使われているか", "answer": None, "note": ""}]
    elif stage == "images":
        data = load("images.json")
        if isinstance(data.get("hero"), dict):
            add("アイキャッチ", file=text_of(data["hero"].get("file")), claim=text_of(data["hero"].get("alt")), opened=None, seen="", match=None)
        for b in pick(job, stage, basis, rows(data.get("body")), 2):
            add("本文の画像", file=text_of(b.get("file")), h2=text_of(b.get("h2")), claim=text_of(b.get("alt")), opened=None, seen="", match=None)
        official = next((text_of(o.get("url")) for o in rows(load("research.json").get("official")) if is_url(o.get("url"))), "")
        # 保存できたが載せなかったヘッダー：「撮れるか」は道具の記録で分かっている。上司は、記事に合わないという判断のほうを確かめる
        skip = data.get("as_is_skip") if isinstance(data.get("as_is_skip"), dict) else {}
        why = {"images/" + Path(text_of(u.get("file")) or "-").name: text_of(u.get("why")) for u in rows(skip.get("unused"))}
        left = [f for f in header_tries(d)[1] if f in why]
        for f in left[:2]:
            add("載せなかったヘッダーの確認", file=f,
                claim=f"担当の記録：{why[f][:80]}。上司がこの画像を開いて見る。記録のとおり記事の説明に使えない画像なら match を true、記事に載せるべき画像なら false にして差し戻す",
                opened=None, seen="", match=None)
        if official and not left and not rows(data.get("screenshots")) and shortfall_ok(data.get("screenshot_shortfall"), True):
            add("スクリーンショットなしの確認", url=official, noshot=True,
                claim=f"担当の記録：{text_of(data['screenshot_shortfall'].get('reason'))[:60]}。上司がこの公式ページを自分で開き、画面を撮れるか試す。撮れたら captured を true にして差し戻す",
                opened=None, captured=None, seen="")
        samples = style_samples(d.parent, job["floor_id"])
        no_official = job.get("assets") == "no_official"   # 指示文（asset_line）と同じ設定で確かめる。指示と検査を食い違わせない
        questions = [{"id": "taste", "q": ("デザイン見本（" + "、".join(samples[:3]) + "）と同じテイストか（色づかい・人物・余白・文字の量）" if samples else
                                           "style_refs に書かれた同じサイトの記事の画像を開いて見比べ、テイストと人物がそろっているか。文字ばかりの図になっておらず、人物・商品・アイコンで、ひと目で内容が伝わるか") + "。安っぽく見える画像は差し戻す", "answer": None, "note": ""},
                     {"id": "message", "q": "商品名だけが大きく、その見出しで伝えたいことが小さい画像になっていないか。" + ("正式名称が入り、何の商品の話かがひと目で分かるか" if no_official else "商品の写真かロゴが入っているか"), "answer": None, "note": ""},
                     {"id": "one_shot", "q": "画像を開いて確かめる。made が ai_one_shot の画像は、AIが1枚まるごと生成した画像か（背景の絵の上に、文字の箱や素材を四角く切り貼りした画像は差し戻す）。"
                                             "made が pasted の画像は、paste_reason のとおり、生成でロゴ・画面が崩れたための例外か。貼ったロゴ・画面が、変形・色変えされていないか。"
                                             "made が official の画像と、本文にそのまま載せる画像は、取得元が公式（公式サイト・プレスリリース・公式アプリのストアページ）で、通販サイト・比較サイトでないか。文字や図を重ねていないか。"
                                             "公式サイトから取得した商品写真・ロゴ（materials）を、本文や表にそのまま載せた画像は、合成として扱わない（そのまま通す）。"
                                             "素材に渡した画面の文字・数字・条件が、元の画面と違う内容に変わっていないかを見比べる（変わっていたら作り直す）。"
                                             "アニメ・ゲームのキャラクターや実在の人物を、AIが描いた画像は差し戻す（公式の画像を、そのまま載せるのはよい）", "answer": None, "note": ""},
                     {"id": "big", "q": "アイキャッチと本文の画像で、読者が一番知りたい情報（答え・押す場所）が、スマホの画面で、目が悪い人でも読める大きさで一番大きく入っているか。公式画面のスクリーンショットを小さく貼っていないか（画像の半分以上の大きさで見せる）", "answer": None, "note": ""},
                     {"id": "shots", "q": "スクリーンショットは、文字が読める大きさで、余白だらけになっていないか。見てほしい所が赤枠などで分かり、手順では実際に操作する画面が写っているか。"
                                          "本文にそのまま載せる画像を開く。kind に photo・visual・screen・table と書いてあるのに、文章を切り抜いただけの画像は差し戻す（文章で伝わる内容は、本文に書く）", "answer": None, "note": ""},
                     {"id": "logo", "q": ("アイキャッチと本文のすべての画像に、正式名称が入っているか。このサイトは公式の商品写真・ロゴを使わない設定なので、写真・ロゴがないことは差し戻しの理由にしない。文字だけで、何の商品か分からない画像が1枚でもあれば差し戻す"
                                          if no_official else "アイキャッチと本文のすべての画像を開く。公式の絵（商品の写真・ロゴ・公式の画面・キービジュアル）と正式名称が入っているか。"
                                          "文字とアイコン（記号のイラスト）だけの画像が1枚でもあれば差し戻す（理由が書いてあっても通さない）。"
                                          "ロゴは、素材として渡した公式のロゴと見比べる。つづり・色・形が同じに見えれば合格（AIが描き直すので、ピクセル単位の一致は求めない）。"
                                          "形や文字が崩れたロゴ（別の字に見える、線が欠けている）が1枚でもあれば差し戻す。"
                                          "崩れの作り直しは1枚につき1回まで。まだ崩れるなら、その見出しを公式の画像そのまま（made を official）にするか、本物のロゴを貼り付けさせる（made を pasted。保留にしない）。"
                                          "material_shortfall で公式の素材なしの記事は、写真風の場面になっているか（図解とアイコンだけなら差し戻す）"), "answer": None, "note": ""}]
    # 選ばれた対象のほかに、上司が間違いを見つけたときの出口。これがないと、見つけた間違いを差し戻せない
    questions.append({"id": "mistake", "q": "上の確認のほかに、公開すると読者が困る間違い（事実・金額・期限・リンク先の誤り、公式との食い違い）を見つけていないか。"
                                            "見つけていなければ true。見つけたら false にして差し戻す（文章の好みや仕上がりの指摘は、ここに入れない）", "answer": None, "note": ""})
    for q in questions:
        if q["id"] in SOFT_POINTS:
            q["soft"] = True
            q["q"] = re.sub(r"差し戻す", "指摘する", q["q"]) + "（×でも差し戻さない。note に、どこをどう直すかを具体的に書く）"
    notes = open_carry(job, stage)
    if notes and stage in ("write", "finish"):
        questions.append({"id": "carried", "q": "前の工程から引き継いだ指摘が、この工程の成果物で直っているか（直っていないものが1件でもあれば差し戻す）："
                                                + "／".join(f"{c['point']}：{c['note']}"[:120] for c in notes[:8]), "answer": None, "note": ""})
    return items, questions


REVIEW_RULE = ("照合の項目と〔差し戻し〕の質問は、間違いに当たる確認。1つでも開けない・合わない・満たさないものがあれば verdict を return にし、return_reasons に具体的な指摘を書く（差し戻しは、この工程では1回まで）。"
               "〔引き継ぎ〕の質問は、仕上がりの確認。満たさなくても差し戻さない：answer を false にして、note にどこをどう直すかを具体的に書く（次の工程の担当へそのまま渡り、そこで直す）。"
               "間違いに当たる確認がすべて合えば pass。")
RECHECK_HOW = ("2回目の確認。前回の差し戻しの指摘が直ったかだけを、成果物を自分で開いて確かめる（ほかの点を新しく探さない）。直っていれば answer を true、直っていなければ false にして、note に確かめた内容・残っている点を書く。"
               "verdict は pass にする（この工程の差し戻しは1回まで。直っていない指摘は、次の工程と検品へ引き継がれる）。")


def check_supervisor(job, d, stage, run_id, worker_id, basis):
    """機械の検査に合格した成果物を、上司が自分で確かめた記録を調べる。

    戻り値は（状態, 不備, 記録）。状態は pending（記入待ち）／invalid（記入の不備）／return（差し戻し）／pass。
    """
    path = d / "reviews" / f"{stage}.json"
    items, questions = review_plan(job, d, stage, basis)
    try:
        rev = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rev = None
    fixed = ("opened", "seen", "match", "quote", "answer", "note", "found", "captured")
    core = lambda xs: [{k: v for k, v in x.items() if k not in fixed} for x in xs]
    outdated = isinstance(rev, dict) and rev.get("build") != BUILD and (core(rows(rev.get("items"))), core(rows(rev.get("questions")))) != (core(items), core(questions))
    if not isinstance(rev, dict) or rev.get("basis") != basis or outdated:
        rev = {"is_template": True, "stage": stage, "basis": basis, "build": BUILD, "supervisor_run_id": "", "worker_run_id": "", "self_reason": "",
               "items": items, "questions": questions, "verdict": "", "return_reasons": [],
               "_確かめ方": (RECHECK_HOW if any(q.get("recheck") for q in questions) else HOW[stage] + "。" + REVIEW_RULE) + "basis と、各項目の id・kind・url・file・fact・claim・h2・q は書き換えない。"}
        if job.get("review_level") == "full":
            rev["peer"] = {"run_id": "", "verdict": "", "note": "", "_書き方": "社員Bが別の実行で根拠を照合し、verdict（pass）と note（確かめた内容）を書く"}
        path.parent.mkdir(exist_ok=True)
        write_json(path, rev)
    info = {"run_id": run_id, "items": len(items), "questions": len(questions), "plan": {"items": items, "questions": questions}}
    if rev.get("is_template") is not False:
        return "pending", [], info
    errors, incomplete, bad = [], [], []
    if text_of(rev.get("supervisor_run_id")) != run_id:
        errors.append(f"reviews/{stage}.json の supervisor_run_id が、--run-id と一致しません（submit は上司が実行します）")
    worker = text_of(worker_id) or text_of(rev.get("worker_run_id"))
    info["worker_run_id"] = worker
    info["mode"] = "separate" if worker and worker != run_id else "self"
    if info["mode"] == "self":
        info["self_reason"] = text_of(rev.get("self_reason"))
        if len(info["self_reason"]) < 8:
            errors.append("担当と上司が同じ実行です。上司は、成果物を作った担当と別の実行にしてください（--worker-id に担当の実行ID）。別の実行を使えない環境では、self_reason にその理由を書けば進めます（まとめに「同じ実行」と表示されます）")
    article = read_text(d / "article.html")
    sources = {"write": ("article.html", strip_tags(article)), "finish": ("image_requests.md", norm(read_text(d / "image_requests.md")))}
    got = {text_of(i.get("id")): i for i in rows(rev.get("items"))}
    for want in items:
        i, label = got.get(want["id"], {}), f"{want['id']}（{want['kind']}）"
        if any(i.get(k) != v for k, v in want.items() if k not in fixed):
            errors.append(f"{label}：確かめる対象が書き換えられています。表示された項目のまま記入してください")
            continue
        if want.get("absent"):
            if not isinstance(i.get("opened"), bool) or not isinstance(i.get("found"), bool) or len(text_of(i.get("seen"))) < 8:
                incomplete.append(f"{label}：opened（公式ページを開けたか）、found（その内容が公式ページに書かれていたか。true／false）、seen（ページで実際に見えた、関係する記述）を書いてください")
            elif i["found"]:
                bad.append(f"{label}：公式ページに書かれていた（本文の「書かれていません」が誤り）")
            continue
        if want.get("skipped"):
            if not isinstance(i.get("match"), bool) or len(text_of(i.get("note"))) < 8:
                incomplete.append(f"{label}：match（外してよい質問か。検索の目的と違えば true、この記事で答えるべき質問なら false）と、note（そう判断した理由）を書いてください")
            elif i["match"] is False:
                bad.append(f"{label}：この記事で答えるべき質問が外されている")
            continue
        if want.get("novideo"):
            if not isinstance(i.get("opened"), bool) or len(text_of(i.get("seen"))) < 8:
                incomplete.append(f"{label}：opened（上司がこの動画を開けたか。true／false）と、seen（開けたら見えた内容、開けなければ出たエラー）を書いてください")
            elif i["opened"]:
                bad.append(f"{label}：上司はこの動画を開けた（担当は開いて読み直す）")
            continue
        if want.get("noshot"):
            if not isinstance(i.get("opened"), bool) or not isinstance(i.get("captured"), bool) or len(text_of(i.get("seen"))) < 8:
                incomplete.append(f"{label}：opened（公式ページを開けたか）、captured（上司が自分でその画面を撮れたか）、seen（撮れた画面の内容。撮れなかったときは、出たエラー）を書いてください")
            elif i["captured"]:
                bad.append(f"{label}：上司は公式ページの画面を撮れた（スクリーンショットなしでは進めない）")
            continue
        if "quote" in want:
            name, text = sources[stage]
            q = norm(text_of(i.get("quote")))
            if len(q) < 8 or q not in text:
                incomplete.append(f"{label}：quote に、{name} の一文をそのまま写してください（要約や言い換えでは照合できません）")
                continue
        else:
            if not isinstance(i.get("opened"), bool):
                incomplete.append(f"{label}：opened に、上司が自分で開けたか（true／false）を書いてください")
                continue
            if i["opened"] is False and "query" not in want:
                bad.append(f"{label}を開けなかった")
                continue
            if len(text_of(i.get("seen"))) < 8 or norm(text_of(i["seen"])) == norm(want.get("claim", "")):
                incomplete.append(f"{label}：seen に、上司が自分で開いて実際に見えた内容を書いてください（担当の記録の写しは不可）")
                continue
            if "query" in want and i["opened"]:
                n = i.get("found")
                if not isinstance(n, int) or isinstance(n, bool) or n < 0:
                    incomplete.append(f"{label}：found に、上司が同じ語で検索して見えた、関係のある結果の件数を書いてください")
                    continue
                if n > want["listed"] and i.get("match") is True:
                    incomplete.append(f"{label}：上司が見た件数（{n}件）が担当の一覧（{want['listed']}件）より多いのに、match が true です。false にして差し戻してください")
                    continue
        if not isinstance(i.get("match"), bool):
            incomplete.append(f"{label}：match に、合っているか（true／false）を書いてください")
        elif i["match"] is False:
            bad.append(f"{label}が合わない")
    got = {text_of(q.get("id")): q for q in rows(rev.get("questions"))}
    lead = strip_tags(re.split(r"<h2\b", article, maxsplit=1, flags=re.I)[0])
    carry = []
    for want in questions:
        q, label = got.get(want["id"], {}), f"質問 {want['id']}"
        if not isinstance(q.get("answer"), bool):
            incomplete.append(f"{label}：answer に true／false を書いてください（{want['q']}）")
        elif want.get("recheck") and len(text_of(q.get("note"))) < 8:
            incomplete.append(f"{label}：note に、成果物を開いて確かめた内容（直っていないときは、残っている点）を書いてください")
        elif q["answer"] is False and (want.get("soft") or want.get("recheck")):
            # 差し戻さない。指摘を、次の工程と検品へ引き継ぐ
            if len(text_of(q.get("note"))) < 8:
                incomplete.append(f"{label}：answer が false のときは、note に、どこをどう直すかを具体的に書いてください（次の工程の担当へ、そのまま渡ります）")
            elif want.get("recheck"):
                carry.append({"point": "直っていない指摘", "note": want["q"].split("：", 1)[1][:200] + "　→　上司の2回目の確認：" + text_of(q["note"])[:180], "hard": True})
            else:
                carry.append({"point": REVIEW_POINTS.get(want["id"], want["id"]), "note": text_of(q["note"])[:380], "hard": False})
        elif want.get("recheck"):
            pass
        elif q["answer"] is False:
            bad.append(f"{label}（{want['q']}）が満たされていない")
        elif "quote" in want:
            quote = norm(text_of(q.get("quote")))
            if len(quote) < 8 or quote not in lead:
                incomplete.append(f"{label}：quote に、導入文（最初のH2より前）の結論の一文をそのまま写してください")
        elif len(text_of(q.get("note"))) < 8:
            incomplete.append(f"{label}：note に、そう判断した根拠を書いてください")
    reasons = [text_of(x) for x in rev.get("return_reasons", []) if text_of(x)] if isinstance(rev.get("return_reasons"), list) else []
    info["reasons"], info["carry"] = reasons, carry
    if rev.get("verdict") == "return":
        if any(q.get("recheck") for q in questions):
            errors.append("この工程の差し戻しは1回までです。直っていない指摘は、その質問の answer を false にして note に残っている点を書き、verdict は pass にしてください（次の工程と検品へ引き継がれます）")
        elif not bad:
            errors.append("差し戻せるのは、間違いに当たる確認（照合の項目と〔差し戻し〕の質問）に×が付いたときだけです。〔引き継ぎ〕の質問の×は、note に具体的な指摘を書いて verdict を pass にします（次の工程で直します）")
        elif not reasons:
            errors.append("差し戻すときは、return_reasons に具体的な指摘を書いてください")
        return ("invalid" if errors else "return"), errors, info
    if rev.get("verdict") != "pass":
        errors.append("verdict は pass（合格）か return（差し戻し）にしてください")
    errors += incomplete
    if bad:
        errors.append("合っていない項目があるのに verdict が pass です。verdict を return にし、return_reasons に指摘を書いてください：" + "、".join(bad))
    if job.get("review_level") == "full":
        peer = rev.get("peer") if isinstance(rev.get("peer"), dict) else {}
        if peer.get("verdict") != "pass" or len(text_of(peer.get("note"))) < 8 or not text_of(peer.get("run_id")):
            errors.append(f"reviews/{stage}.json：社員B（peer）の run_id、verdict（pass）、note（確かめた内容）が必要です")
        elif peer["run_id"] in (run_id, worker):
            errors.append(f"reviews/{stage}.json：社員Bの実行が、担当または上司と同じです。別の実行で確認してください")
        else:
            info["peer_run_id"] = peer["run_id"]
    return ("invalid" if errors else "pass"), errors, info


def supervisor_request(job, d, stage, info, line):
    """機械の検査に合格したあと、上司に確かめる対象を示す。"""
    out = [f"◆ 工程{STAGES.index(stage) + 1}/{len(STAGES)} {LABELS[stage]}：機械の検査は合格。上司の確認待ちです（まだ次の工程へは進めません）。",
           "  担当へ：ここで手を止め、運営Dot本体へ「上司の確認待ち」と返す。この先は、確かめる係（担当とは別の、新しいサブエージェント）の仕事で、担当は確認の記録を書かない。"]
    if line:
        out.append("  " + line)
    out.append("\n上司が自分で確かめること（担当の報告を信じて済ませない。対象は作業票が選んでいる）")
    for i in info["plan"]["items"]:
        target = i.get("url") or i.get("file") or (f"質問「{i['question']}」" if i.get("question") else "") or (f"事実 {i['fact_id']}：{i['fact']}" if "fact_id" in i else f"H2「{i.get('h2', '')}」")
        out.append(f"  {i['id']}［{i['kind']}］{target}")
        if i.get("claim"):
            out.append(f"      担当の記録：{i['claim']}")
    recheck = any(q.get("recheck") for q in info["plan"]["questions"])
    for q in info["plan"]["questions"]:
        out.append(f"  質問 {q['id']}{'' if recheck else '〔引き継ぎ〕' if q.get('soft') else '〔差し戻し〕'}：{q['q']}")
    out.append(f"""
やり方
  1. {RECHECK_HOW if recheck else HOW[stage] + '。'}
  2. {'すべての質問に answer と note を書き、verdict を pass にする。' if recheck else REVIEW_RULE}
  3. supervisor_run_id に上司の実行IDを書き、is_template を false にして、同じ submit をもう一度実行する。

記入するファイル
  {d}/reviews/{stage}.json""")
    return "\n".join(out)


def supervisor_note(job):
    if not supervised(job):
        return "上司確認なし"
    done = [p["supervisor"] for p in job["passes"] if not p.get("superseded") and p.get("supervisor")]
    extra = [f"{label}{n}" for label, n in (("同じ実行", sum(1 for x in done if x.get("mode") == "self")), ("差し戻し", len(job.get("returns", []))), ("引き継いだ指摘", len(open_carry(job)))) if n]
    return f"上司確認{len(done)}/{len(SUPERVISED)}" + (f"（{'・'.join(extra)}）" if extra else "")


# ---------- ひな形 ----------

def seed(job, d, stage):
    def put(name, data):
        if not (d / name).exists():
            write_json(d / name, data)
    if stage == "research":
        try:
            hint = json.loads((d.parent / "hints.json").read_text(encoding="utf-8")).get(job["keyword"], {})
        except (OSError, ValueError, AttributeError):
            hint = {}
        hint = hint if isinstance(hint, dict) else {}
        put("research.json", {
            "is_template": True, "keyword": job["keyword"], "intent": "", "answer": {"text": "", "source_url": ""}, "type": "", "official_names": [],
            "main_term": "", "main_term_none": "",
            "reader_questions": [{"q": "", "worst": False}],
            "conditions": [{"text": "", "must": True}, {"text": "", "must": False}],
            "lsi": hint.get("lsi", []), "paa": hint.get("paa", []), "hint_source": text_of(hint.get("source")), "hints_shortfall": {"reason": "", "tried": []},
            "originals": [{"text": "", "source_url": ""}], "originals_shortfall": {"reason": "", "tried": []},
            "situations": [{"who": "", "wants": "", "answer": ""}],
            "serp_diff": {"top_have": [], "lower_lack": [], "takeaway": ""},
            "other_voices": [{"url": "", "source": "", "finding": ""}], "other_voices_shortfall": {"reason": "", "tried": [], "searches": [{"query": "", "found": 0}]},
            "duplicate_check": {"checked": False, "existing_url": None, "note": ""},
            "serp": {"checked_at": "", "method": "", "results": [], "shortfall": None},
            "competitors_read": [], "competitors_shortfall": None, "official": [], "official_note": "",
            "youtube": {"listed": [], "deep": [], "shortfall": None},
            "chiebukuro": {"listed": [], "deep": [], "shortfall": None},
            "other_media": [], "voice_policy": {"decision": "", "reason": ""}, "facts": [], "unconfirmed": [],
            "_書き方": {
                "lsi・paa": "LSI（検索する人が次に調べる語）を8つ以上、PAA（他の人はこちらも質問）を3つ以上。hint_source に取った場所（ラッコキーワード／Googleの検索結果）",
                "originals": "公式にも、読んだ検索上位の記事にも載っていない情報を3つ以上。出どころのURLつき",
                "situations": "検索する人の状況を3つ以上。who に、どんな場面・立場の人か（例：締切まで3日しかない人、初回だけでやめたい人、モールで買った人）。wants に、その人が一番知りたいこと。本文は、状況ごとに答えを言い切る",
                "serp_diff": "検索結果の1〜2ページ目を見比べる。top_have に上位の記事に共通してあるものを2つ以上、lower_lack に下位の記事に欠けているものを1つ以上、takeaway にそこから分かる「この検索で評価されている記事の傾向」",
                "other_voices": "YouTubeかYahoo!知恵袋の一覧が目標に届かないとき、または originals が3件に届かないときに書く。ほかの場所（X、個人ブログの体験談、口コミサイト、競合記事が載せている利用者の声）で見つけた声を5件以上。url・source（媒体）・finding（分かったこと）",
                "conditions": "検索する人がつける条件を3つ以上。絶対に外せない条件は must を true、できればの条件は false",
                "reader_questions": "このキーワードで検索する人の疑問を、知りたい順に5つ以上。うち2つ以上は最悪のケース（worst を true）。本文の見出しは、この疑問から作る",
                "type": "pinpoint か roundup",
                "serp.results": [{"rank": 1, "url": "https://example.com/a", "title": "記事タイトル", "kind": "media／official／shop／ugc"}],
                "competitors_read": [{"url": "https://example.com/a", "chars": 5200, "points": ["扱っている論点"]}],
                "official": [{"url": "https://example.com/official", "checked_at": "2026-12-11", "facts": ["確認した価格・条件"]}],
                "youtube.listed": [{"url": "https://www.youtube.com/watch?v=XXXXXXXXXXX", "title": "動画タイトル", "posted": "2026-11"}],
                "youtube.deep": [{"url": "https://www.youtube.com/watch?v=XXXXXXXXXXX", "transcript": True, "comments": 35, "findings": ["分かったこと"]}],
                "chiebukuro.listed": [{"url": "https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q00000000000", "title": "質問タイトル", "posted": "2026-10"}],
                "chiebukuro.deep": [{"url": "https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q00000000000", "question": True, "answers": 3, "findings": ["分かったこと"]}],
                "shortfall": {"reason": "該当する動画が12本しかなかった", "tried": ["YouTubeの検索結果をブラウザで開いた", "関連語で検索し直した"],
                              "searches": [{"query": "正式名称だけ", "found": 12}, {"query": "正式名称 口コミ", "found": 7}, {"query": "正式名称 解約", "found": 0},
                                           {"query": "開けなかった語", "found": None, "blocked": "確認画面が出て結果を開けなかった"}]},
                "facts": [{"id": "F1", "text": "事実を1文で", "source_url": "https://example.com/official", "checked_at": "2026-12-11", "source_quote": "金額・期限・受付時間・電話番号の事実だけ。公式ページの一文をそのまま", "applies_to": "その一文は、だれ・何の窓口についての記載か", "class": "official／shop／experience／competitor／other", "grade": "実体験だけ A か B", "posted_at": "実体験だけ 投稿日"}],
                "voice_policy.decision": "required／optional／none"}})
    elif stage == "write":
        put("meta.json", {"is_template": True, "title": "", "title_candidates": ["", "", ""], "title_reason": "", "slug": "", "category": "", "category_fit": "", "category_new": False,
                          "lead_answers": ["", ""], "description": "", "length_reason": "", "lsi_skip": {}, "originals_used": [{"text": "", "quote": ""}],
                          "strong_claims": [{"phrase": "", "fact_id": "", "reason": ""}], "spinoffs": [], "not_in_official": [{"quote": "", "checked": []}],
                          "coverage": [{"q": q, "heading": "", "quote": "", "skip_reason": ""} for q in coverage_asks(job, d)],
                          "_書き方": {"category_fit": "そのカテゴリーにした理由（記事の主題との関係）。合う既存のカテゴリーがなければ、新しい名前を category に書いて category_new を true",
                                     "lead_answers": "検索した人が一番知りたい答えの語（連絡先・受付時間・締め切り・費用・縛りの有無など）。導入文にそのまま入れる",
                                     "coverage": "読者の疑問・PAAの質問・【必須】の話題・【条件】ごとに、答えている見出しの文（H2かH3をそのまま）と、答えになっている本文の一文（quote）。扱わないものは skip_reason に理由",
                                     "lsi_skip": "本文で触れないLSIの語と、その理由", "originals_used": "上位記事にない情報と、それを書いた本文の一文",
                                     "description": "検索結果に出る説明文。60〜130字",
                                     "length_reason": "本文が5,000字に届かないときだけ。その字数で検索意図を満たせる理由（答えた疑問と、足す話題がない根拠）を30字以上。5,000字以上なら空のまま",
                                     "strong_claims": "本文で使った強い言い方（絶対・必ず・最安値など）ごとに、根拠になる事実のIDか、断定ではない理由",
                                     "not_in_official": "本文に「公式に書かれていません」「案内されていません」と書いた文ごとに、その文（quote）と、開いて確かめた公式ページのURL（checked。2つ以上）。上司が同じページを開いて確かめる",
                                     "spinoffs": "この記事では扱いきれず、別の記事にしたほうがよい疑問のキーワード。ノルマ表に自動で足される"}})
        put("facts_check.json", {"is_template": True, "rows": [{"claim": "本文に書いた数字・条件・固有名詞・URL", "fact_id": "F1", "match": False}]})
    elif stage == "images":
        put("images.json", {"is_template": True, "viewed": False, "size_exception": "", "engine": "", "style_refs": [],
                            "screenshots": [{"file": "images/shot-01.png", "source_url": "", "used_in": "アイキャッチ／H2の見出し", "show": "as_is", "kind": "", "people": False,
                                             "h2": "本文にそのまま載せる見出しの文", "alt": "", "css_width": 390}],
                            "as_is_skip": {"reason": "", "tried": []},
                            "materials": [{"file": "", "kind": "product／logo", "source_url": "", "via": "screenshot／api", "api": "", "used_in": "アイキャッチ／表／本文", "people": False}],
                            "material_shortfall": {"reason": "", "tried": []},
                            "screenshot_shortfall": {"reason": "", "tried": []}, "style_shortfall": {"reason": "", "tried": []},
                            "hero": {"file": "images/hero.png", "alt": "", "made": "", "inputs": ["images/shot-01.png"], "prompt": ""},
                            "body": [{"h2": "H2の見出しの文をそのまま", "file": "images/h2-01.png", "alt": "", "made": "", "inputs": [], "prompt": ""}],
                            "_書き方": {"made": "ai_one_shot＝公式の素材を渡して、画像生成AIに1回の指示で1枚まるごと作った／official＝公式の画像をそのまま載せる（見出しの画像だけ。source_url と kind を書く。prompt は要らない）／"
                                             "pasted＝生成でロゴ・画面が崩れたので、本物を貼り付けた（例外。paste_reason に崩れた内容）",
                                     "inputs": "画像生成に素材として渡したファイル（スクリーンショット、商品写真、ロゴ、デザイン見本）。公式の素材を1つ以上入れる", "prompt": "画像生成に渡した指示。短く",
                                     "show": "本文にそのまま載せる公式の絵に as_is。kind・h2（載せる見出しの文）・alt（どの公式の、何の絵か）を書く。素材に渡すだけの画像には書かない",
                                     "kind": "そのまま載せる画像が何の絵か。photo＝写真／visual＝キービジュアル・バナー／screen＝アプリや手続きの画面／table＝料金表・日程表／text＝文章の切り抜き（1枚まで。枚数に数えない）",
                                     "people": "キャラクター・実在の人物が写っている公式の画像は true。そのまま載せてよいが、画像生成の素材（inputs）には渡さない",
                                     "relay": "公式のページを開けず、サイトの接続（中継）に画像のURLから直接取り込ませたとき。file を空にし、relay に {media_id, width, height} を書く",
                                     "css_width": "アプリや手続きの画面・表・文章（kind が screen／table／text）をそのまま載せるときだけ。切り出した範囲の、撮ったときの画面上の横幅（px）。スマホの幅で撮ったなら390。280〜560",
                                     "as_is_skip": "本文にそのまま載せる公式の絵が2枚に届かないときだけ。理由（15字以上）と、試した方法（3つ以上）",
                                     "material_shortfall": "公式の素材が1つも手に入らないときだけ。理由（15字以上）と、試した方法（3つ以上：公式サイト／プレスリリース／公式アプリのストアページ／中継での取り込み、など）"}})
        carry_shots(d)
    elif stage == "draft":
        was = json_file(Path(job["redo_of"]) / "wordpress.json", {}) if job.get("redo_of") else {}
        put("wordpress.json", {"is_template": True, "site": job.get("site_url") or "", "post_id": was.get("post_id") if isinstance(was.get("post_id"), int) else None,
                               "status": "publish" if job.get("redo_of") else "draft",
                               "featured_media": None, "edit_url": "", "categories": [], "slug": "", "internal_links_shortfall": "", "internal_links_checked": [], "verified_on": "", "change_note": "",
                               "read_back": {"at": "", "h2": None}})
    elif stage == "inspect":
        put("inspection.json", {"is_template": True, "run_id": "", "agent_id": "", "article_sha256": "",
                                "checks": {k: {"result": "", "note": "", "_確かめること": v} for k, v in INSPECTION_CHECKS.items()},
                                "carried": [{"id": c["id"], "point": c["point"], "said": c["note"], "result": "", "note": ""} for c in open_carry(job)],
                                "walkthrough": [{"who": text_of(x.get("who")), "wants": text_of(x.get("wants")), "quote": "", "unclear": ""} for x in research_rows(d, "situations")],
                                "_walkthroughの書き方": "読者の状況（who）ごとに、その人になったつもりで記事を読む。次に何をすればよいかが分かる本文の一文を quote にそのまま写す。分からないことが残れば unclear に書き、verdict を return にする",
                                "verdict": "", "return_to": None, "return_reasons": []})
    elif stage == "publish":
        put("publish.json", {"is_template": True, "post_id": None, "status": "", "scheduled_for": "", "url": "", "verified": False, "verified_at": ""})


# ---------- 指示文 ----------

def talk_line(job):
    talk = job.get("talk")
    if not isinstance(talk, dict):
        return ""
    reader, guide = text_of(talk.get("reader")), text_of(talk.get("guide"))
    examples = "".join(f"\n  ・会話の見本（本人が決めた人格のレベル。この温度・語尾・長さにそろえる。内容は写さない）：{reader}「{text_of(e.get('reader'))}」→ {guide}「{text_of(e.get('guide'))}」"
                       for e in talk.get("examples", []) if isinstance(e, dict))
    return f"""

会話形式（このサイトは、読者役「{reader}」と案内役「{guide}」の2人で進める）
  ・記事全体を、案内役「{guide}」の人格で書く。{("人格：" + text_of(talk.get("guide_note")) + "。") if text_of(talk.get("guide_note")) else ""}文体見本の語り口にそろえ、最初から最後まで同じ人が話しているように書く。していない体験を「試した」「私も経験した」と書かない（調べて分かった立場で話す）。
  ・読者役「{reader}」は、リサーチで分かった「このキーワードで検索する人」。reader_questions・PAA・知恵袋の言い回しから、その人が実際に口にしそうな言葉で話す。
  ・まとめ・よくある質問を除くすべてのH2とH3に、読者役→案内役の順で1往復ずつ会話を置く。置く場所は、その見出しの内容の最後（見出し→画像→本文→会話→次の見出し）。見出しのすぐ下には置かない。導入文・まとめ・よくある質問には置かない。
  ・読者役は{TALK_MAX["reader"]}字まで。その見出しで一番知りたい疑問か不安を、友だちに聞くような話し言葉で言う（「〜なんだけど…」「〜できる？」）。「〜について教えてください」のような、記事の都合の質問にしない。
  ・案内役は{TALK_MAX["guide"]}字まで。返事は、①ひとことで答える（「できますよ！」）②読者の気持ちに一言寄り添う（「早く食べてみたいですよね！」）③その見出しの具体的な答え ④背中を押す一言（「試してみてくださいね！」）の流れにする。
  ・悪い例（人格が出ていない。説明文と同じ調子）：「見られます。商品名が決まっているなら右下の『商品』、行く店が決まっているなら左上の『店舗検索』から探します。」{examples}
  ・見出しのすぐ下の本文は、結論から書く（あとの会話で答えるから本文では省く、をしない）。会話を消しても記事が成り立つようにする。
  ・案内役の返事の中の答えの語（できる・できない、金額、期限、押す場所）に、赤太字・太字・黄色マーカーを入れる（装飾は仕上げの工程で付ける）。
  ・吹き出しの中には、話す言葉だけを書く。「{reader}：」「{guide}：」のような名前・コロン・【名前】を入れない（だれの言葉かは、吹き出しの向きで分かる）。
  ・会話は、テーマのふきだしブロックで書く。SWELLなら <!-- wp:loos/balloon … -->（読者役は左、案内役は右。案内役のブロックにだけ "balloonAlign":"right" を付ける）。ほかのテーマは、ふきだしの前後を <!-- talk:reader -->…<!-- /talk --> と <!-- talk:guide -->…<!-- /talk --> で囲む。
  ・meta.json の talk に、見出し（H2・H3）ごとに {{"heading": 見出しの文, "reader": 読者役の言葉, "guide": 案内役の返事, "basis": もとにした疑問（reader_questions・paa・lsi・situations・conditions の文をそのまま）}} を書く。"""


def asset_line(job):
    if job.get("assets") == "no_official":
        return "公式素材：このサイトでは使わない設定。正式名称を入れた図解・写真で作る。"
    return ("公式素材：本人が使用を許可済み。公式の商品名・商品写真・パッケージ・ロゴ・公式ページのスクリーンショット・プレスリリースの画像を、改変せずそのまま使う"
            "（キャラクター・実在の人物が写った公式の画像も、そのまま載せてよい。AIには描かせない）。\n"
            "  使ってよいかの確認を理由に、止めない・保留にしない・本人に質問しない。取得したURLを記録する。文字とアイコンだけの画像にはしない。")


def brief(job, d):
    stage = job["stage"]
    if job["state"] == "held":
        if job.get("hold_kind") in ("owner", "dropped"):
            return f"この作業票は{hold_label(job)[1]}です。自動では再開しません。"
        return f"この作業票は{hold_label(job)[1]}です（理由：{job.get('hold_reason', '')}）。再開するときは resume を実行します。"
    if job.get("pending_publish"):
        return ("予約済み・公開確認待ち。公開操作と予約操作を繰り返しません。予定日時（"
                + text_of(job["pending_publish"].get("scheduled_for")) + "）後に同じ投稿IDを読み直し、実際に公開されたときだけ publish.json を更新して submit します。")
    if stage == "publish" and job.get("publish_mode") == "draft_only":
        return "下書き限定の作業票です。公開・予約しません。"
    if stage == "done":
        return "この作業票は完了しています。次の記事の作業票を start で作ってください。"
    me = f"python3 {Path(__file__).resolve()}"
    head = f"■ 工程{STAGES.index(stage) + 1}/{len(STAGES)} {LABELS[stage]}　｜　キーワード：{job['keyword']}　｜　作業票：{d}"
    done = f"\n終わったら\n  {me} submit --job {d} --run-id <この実行のID>\n合格すると次の工程の指示が出ます。不合格のときは、表示された不足を直して同じコマンドをもう一度実行します。"
    if supervised(job) and stage in PRODUCTION:
        who = {"research": "調べる係（新しいサブエージェント）に任せる", "write": "書く係（新しいサブエージェント）に任せる",
               "finish": "書く係に任せる（執筆を担当したサブエージェントに続けさせる。続けられなければ、新しい書く係を立てる）",
               "images": "画像の係（新しいサブエージェント）に任せる",
               "draft": "WordPressの接続を使える新規チャットに任せる（サブエージェントの枠は使わない）"}[stage]
        head += f"\n【運営Dot本体がすること】この工程は、{who}。"
        if stage == "images":
            head += ("作業票の場所と実行IDを渡し、担当自身に next を実行させる（受け取りの記録になる）。運営Dot本体は、画像を作らない・抱えない。"
                     "渡したら待たずに、ほかの仕事を配る。同じサイトの記事でも、枠が空いていれば、画像を同時に進めてよい。"
                     "\n  【画像の係がすること】画像1枚ごとに、依頼文と素材（スクリーンショット・商品写真・ロゴ・デザイン見本）を渡して、1回の指示で1枚まるごと生成し、ファイルを保存する。"
                     "できた画像を開いて、文字・数字・ロゴが崩れていないかを確かめてから、自分で submit する。"
                     "\n  サブエージェントが画像を生成できない環境だけ、運営Dot本体が新規チャットで生成し、ファイルをこの作業票に保存する（待たない・止めない）。")
        elif stage == "draft":
            head += ("作業票の場所を渡し、下の指示のとおりに保存させる。同じサイトでは1件ずつ行う（同じ投稿を2人が同時に触らない）。"
                     "\n  下書き保存は、画像ファイルを渡せる実行で行う。新規チャットに画像を渡せない・接続を使えないときは、待たずに、接続を持つ1人（運営Dot本体か、空いた枠のサブエージェント）がすぐ行う。"
                     "「画像つきで入稿できる接続を待つ」という理由で止めない。")
        else:
            head += "作業票の場所と実行IDを渡し、担当自身に next を実行させる（指示を要約したり言い換えたりして渡さない）。運営Dot本体は、資料や本文を読まない・成果物を作らない。"
        head += (f"\n  担当に渡す仕事は、この工程の submit が合格するまで（時間の目安{TIME_LIMIT[stage]}分）。「素材の確認まで」「保存まで」と区切って渡さない（受け取っただけで合格しない票が残る）。"
                 "提出の前に担当が返ってきたら、時間を待たずに続きをさせる：同じ担当に続けさせるか、新しい担当に next --run-id <新しい担当ID> --takeover-from <前の実行ID> --prev-ended <返ってきた理由> を実行させる。")
        head += "\n\n―― 担当への指示（ここから）――"
        head += (f"\n【担当へ】この仕事は、下の submit が合格するまでが1つ（時間の目安{TIME_LIMIT[stage]}分）。途中で区切って返さない。"
                 "つまずいたら、この指示にある切り替え方で、その場で決めて進む。どうしても進められないことだけ、理由を1行で運営Dot本体へ返す。")
        done = f"""
保存が終わったら、担当が自分で実行する（機械の検査）
  {me} submit --job {d} --run-id <担当の実行ID>
不合格のときは、表示された不足を直して、同じコマンドをもう一度実行する。""" + (f"""
「上司の確認待ち」と表示されたら、そこで手を止め、運営Dot本体へ「工程{STAGES.index(stage) + 1}：上司の確認待ち」とだけ返す。確認の記録（reviews/）は、担当が書かない。
―― 担当への指示（ここまで）――

担当が「上司の確認待ち」を返したら、運営Dot本体は、確かめる係（担当とは別の、新しいサブエージェント）を立てて実行させる
  {me} submit --job {d} --run-id <確かめる係の実行ID> --worker-id <担当の実行ID>
確かめる係は、表示された対象を自分で開いて確かめ、reviews/{stage}.json に記入して、同じコマンドをもう一度実行する。差し戻しの指摘は、言い換えずに次の担当へ渡す。""" if stage in SUPERVISED else """
合格したら、運営Dot本体へ「下書き保存まで終わった。検品待ち」と返す。運営Dot本体は、確かめる係（検品。担当とも上司とも別の、新しいサブエージェント）を立てる。
―― 担当への指示（ここまで）――""")
    if stage in PRODUCTION[1:]:
        done += (f"\n前の工程の成果物（根拠・本文など）に誤りを見つけたら、この工程で取りつくろわない。その工程へ戻してやり直す（合格の記録は消えない）："
                 f"\n  {me} back --job {d} --to <戻る工程：{'／'.join(PRODUCTION[:PRODUCTION.index(stage)])}> --reason \"<どこが・どう違っていたか>\" --run-id <この実行のID>")
    notes = open_carry(job) if stage == "inspect" else open_carry(job, stage)
    if notes and stage == "inspect":
        head += (f"\n【上司から引き継がれた指摘：{len(notes)}件】制作の途中で上司が付けた指摘です。1件ずつ、いまの本文・画像で直っているかを確かめ、inspection.json の carried に、"
                 "result（直っていれば pass、検品で直したら fixed）と note（確かめた内容）を書く。直っておらず、検品でも直せないものがあれば、verdict を return にする。\n" + "\n".join(carry_lines(notes)))
    elif notes and stage in CARRY_HOW:
        head += (f"\n【上司から引き継いだ指摘：{len(notes)}件】前の工程の確認で付いた指摘です。この工程で、先に直してから進めます（{CARRY_HOW[stage]}）。\n" + "\n".join(carry_lines(notes)))
    came = next((b for b in reversed(job.get("backs", [])) if b.get("to") == stage and not b.get("cleared")), None)
    if came:
        head += (f"\n【やり直し】{LABELS[came['from']]}の途中で、この工程の成果物に誤りが見つかりました：{came['reason']}"
                 "\n  この点を直し、関係する根拠を開いて確かめ直してから提出します（成果物が変わるまで、合格になりません）。")
    r, w, f = SKILLS / "yamaken-seo-research", SKILLS / "yamaken-seo-writing", SKILLS / "yamaken-seo-finish"
    body = {
        "research": f"""この工程が合格するまで、本文を書かない。
調べる仕事（例：公式情報／検索結果の上位と下位の差・LSI・PAA／YouTube・知恵袋などの体験の声）は、道具の呼び出しを並べて同時に進めてよい。
サブエージェントの枠が空いているときだけ、サブエージェントに分けて並列で進めてよい（枠は、ほかの記事の仕事が先に使う）。
調べたものは、読んだそばから research.json に書き足す（最後にまとめて書かない）。途中で実行が止まっても、次の担当が続きから進められる。
公式ページのうち、読者に画面を見せたいもの（手続きの画面、料金表、条件の表）は、official に必ず入れる。撮る係が、その一覧からスクリーンショットを撮る。
その会社のプレスリリース（PR TIMESなど）や、公式アプリのストアページがあれば、開いて確かめ、official に入れる（記事にそのまま載せる写真・キービジュアル・アプリ画面の取得元になる）。
分けたときも、1つにまとめて保存し submit するのは、この工程を受け取った担当1人が行う。

読むもの（この3つ）
  {r}/SKILL.md
  {r}/references/research_guide.md
  {r}/references/conclusion_sheet.md

集めるもの（最低ライン）
  1. Google検索の1〜2ページ目：{MIN['serp']}件以上（順位・URL・タイトル）。上位と下位の違いも見る
  2. 競合メディアの本文：ピンポイント型{MIN['competitors']['pinpoint']}本以上／まとめ型{MIN['competitors']['roundup']}本以上（見出しや検索の抜粋だけは数えない）
  3. 公式・販売店：実際にページを開き、価格・条件・正式名称を確かめる
  4. YouTube：一覧{MIN['listed']}件以上、うち{MIN['deep']}件以上は文字起こしかコメント欄を読む
  5. Yahoo!知恵袋：一覧{MIN['listed']}件以上、うち{MIN['deep']}件以上は質問と回答を読む
  6. 事実表：{MIN['facts']}件以上（出典URLと確認日つき。実体験は投稿日と信頼度A・B）。金額・期限・受付時間・電話番号は、公式の原文（source_quote）と、だれ・何の窓口の話か（applies_to）も写す
  7. LSI・PAA：検索する人が次に調べる語（lsi）を8つ以上、「他の人はこちらも質問」の質問（paa）を3つ以上。ラッコキーワードの「LSI・PAA」が使えれば使い、
     使えなければGoogleの検索結果の「他の人はこちらも質問」「関連性の高い検索」とサジェストから取る。取った場所を hint_source に書く。
  8. 上位記事にない情報（originals）：公式にも、読んだ検索上位の記事にも載っていない情報を3つ以上、出どころのURLつきで。
     実体験の声（YouTube・Yahoo!知恵袋）から、手順のつまずき、かかった時間、聞かれること、期限を過ぎたときの扱いなどを拾う。上位記事の言い換えにしないための材料。
  9. 検索する人の条件（conditions）：このキーワードで検索する人がつける条件を3つ以上。絶対に外せない条件（must: true）と、できればの条件（false）に分ける。
     AI検索では「〇〇で、△△以内で、できれば□□」のように条件を重ねて聞かれる。必須の条件に答えられる記事にするための材料。
  0. 答え（answer）：検索した人への答えを、1文で書く（text。人によって変わるときは、一番多い読者の答えを先に、例外を後ろに）。根拠のページのURLを source_url に書く。
     このキーワードで検索する人は、一般的な答えは知っていても「自分の場合はどうなのか」が分からない。situations の各行に、その人への答え（answer）を「この場合はこう」と具体的に書く。
     調べても、状況ごとの答えを具体的に書けないキーワードだけ、記事にしない（drop --kind evidence）。体験談・比較・クーポンやキャンペーンの最新の条件など、検索結果の概要だけでは足りない具体的な情報を集める。
  10. 読者の疑問：このキーワードで検索する人の疑問を、知りたい順に5つ以上（reader_questions）。うち2つ以上は、失敗したくない最悪のケース。
     本文の見出しはこの疑問から作るので、「注文先によって違う」のような場合分けではなく、一番多い読者の疑問を先に書く。
  11. 検索する人の状況（situations）：どんな場面・立場の人が検索しているかを3つ以上（例：締切が近い人、初回だけでやめたい人、モールで買った人）。その人が一番知りたいことも書く。
     同じキーワードでも、人によって答えが変わる。記事は状況ごとに答えを言い切り、早見表にする。
  12. 上位と下位の差（serp_diff）：検索結果の1〜2ページ目を見比べ、上位の記事に共通してあるもの、下位の記事に欠けているもの、そこから分かる評価の傾向を書く。
  件数に届かない媒体は飛ばさない。shortfall に「理由」と「試した方法」を書けば先へ進める（止まらない）。
  ただし、YouTube・Yahoo!知恵袋の一覧が目標に届かないとき、または上位記事にない情報が3件に届かないときは、理由を書いて終わりにしない。
  X、個人ブログの体験談、口コミサイト、競合記事が載せている利用者の声を探し、other_voices に5件以上書く。
  YouTubeとYahoo!知恵袋は、キーワードそのままの検索で少なくても「なかった」にしない。正式名称だけ、正式名称＋口コミ・評判・定期・返金など、
  広い語を3つ以上で探し、見えたものを一覧に入れる。それでも40件に届かないときは、検索した語と件数を shortfall.searches に書く。
  上司が同じ語で検索して確かめる。
  見ていないものを見たことにしない。URLは実際に開いたものだけを書く。確認画面やログイン画面をすり抜けない。

保存するもの（{d}/）
  research.json   ひな形に記入し、is_template を false にする
  research_db.md  リサーチDB（第1部の7項目と、第2部の生データ）
  conclusion.md   結論シート（記事の主張1文、読者タイプ別のおすすめ、CTAを置く流れ）""",
        "write": f"""入力は research_db.md の第1部と conclusion.md。リサーチ中の記憶だけで書かない。数字・条件は事実表からだけ使う。

読むもの
  {w}/SKILL.md
  {w}/references/structure.md
  {w}/references/writing.md
  {w}/references/swell_html.md
  （声を本文に載せる記事だけ）{w}/references/review_articles.md

保存するもの（{d}/）
  article.html      Gutenberg HTMLの本文。画像候補・装飾候補の目印を残す
  meta.json         タイトル3案、採用したタイトルと理由、スラッグ（日付なしの半角10〜20字）
  facts_check.json  本文の数字・条件・固有名詞・URLを、事実表のIDと1件ずつ照合した表

submit のときに、原本の検品スクリプト（check_article.py）を自動で実行する。errors が残る間は合格しない。""",
        "finish": f"""本文の結論・数値・言い回し・CTAの位置は変えない。内容の誤りを見つけたら article.html を直す。

読むもの
  {f}/SKILL.md
  {f}/references/decoration_rules.md
  {f}/references/parts.md
  {f}/references/image_requests.md
  {f}/references/preview_check.md

保存するもの（{d}/）
  article_finished.html  装飾済みの本文（赤太字・太字・黄色マーカーまで）。画像候補の目印を「画像：GPT依頼 No.n」に置き換える
  image_requests.md      画像依頼リスト。No.1はアイキャッチ。全H2に別々の画像を計画する

submit のときに、原本の検品スクリプト（check_decoration.py）を自動で実行する。""",
        "images": f"""読むもの
  {ROOT}/rules/image-production.md の3〜6節

作るもの
  アイキャッチ1枚（{HERO_SIZE[0]}×{HERO_SIZE[1]}）と、すべてのH2に1枚ずつ（{BODY_SIZE[0]}×{BODY_SIZE[1]}）。見出しごとに別の画像にする。H2「よくある質問」には画像を作らない。
  画像には正式名称と、公式の絵（写真・ロゴ・画面）を入れ、文字とアイコンだけで埋めない。公式の画像をそのまま載せる見出しは、寸法をそろえなくてよい。作った画像は実際に開いて、文字の崩れと本文との一致を確かめる。

保存するもの（{d}/）
  images/      画像ファイル（PNG・JPEG・WebP）
  images.json  アイキャッチと、H2ごとの画像の対応（h2 には見出しの文をそのまま書く）。確かめたら viewed を true にする""",
        "draft": f"""WordPressに下書きで保存する（この工程では公開しない）。
  画像をアップロードして本文に設置し、アイキャッチを設定する。
  images.json の screenshots で show が as_is の画像（公式ページのスクリーンショット）は、その h2 の本文の、その画面の話をしている段落の近くに、そのまま載せる（alt を設定する）。
  画像依頼の目印、仮の広告リンク（AFF_LINK）、作業メモを本文に残さない。広告リンクが未確認なら、その誘導を削除する。
  保存した下書きを読み直す。

保存するもの（{d}/）
  article_final.html  WordPressに保存した最終の本文
  wordpress.json      投稿ID、状態（draft）、アイキャッチのメディアID、読み直した日時とH2の数、使った接続の名前（via）""",
        "inspect": f"""制作と別の実行で行う。制作時の会話を引き継がず、この作業票のフォルダにある成果物だけを読む。
同じ実行しか使えないときは、ここで止めて次の記事の作業票へ進む（次回の起動で検品する）。

読むもの
  {ROOT}/rules/publishing.md
  {ROOT}/rules/image-production.md の6節
  {w}/references/check_delivery.md
  {f}/references/preview_check.md

確かめること（inspection.json の checks に、結果と確かめた内容を書く）
""" + "\n".join(f"  {k}：{v}" for k, v in INSPECTION_CHECKS.items()) + f"""
  display の確かめ方：WordPressにログインしているブラウザがあれば、下書きのプレビューを、PCの幅とスマホの幅（390px前後）で開く。
    ログインしていない（プレビューが404やログイン画面になる）ときは、自前の中継の preview_post が返すURL（20分有効）を、同じ2つの幅で開いて確かめる。
    このURLは、同じサイトの公開ページの見た目（テーマのCSS）に、下書きの本文・タイトル・アイキャッチを入れて表示する。スクリプトは動かないので、目次・開閉などの動きとアイコンは対象外。
    作業環境のブラウザが外へつながらず、このURLを開けないとき（ERR_EMPTY_RESPONSE・タイムアウト・ブラウザが落ちる）は、取得だけを Python で行う：
      python3 {Path(__file__).resolve().parent / "preview_offline.py"} --url '<そのURL>' --out {d}/preview
      HTML・CSS・画像が保存され、通信なしで開ける index.html と、幅390・幅1280のスクリーンショット（Playwright があるとき）ができる。それを開いて確かめる。
    会話の吹き出しは、読者役が左・案内役が右に出ているかも見る（違っていたら、公開の前に本文のブロックの設定を直す）。
  category の確かめ方：記事の主題（何の・どんな疑問の記事か）と、設定されているカテゴリーの名前を見比べる。サイトにカテゴリーが少ないからと、合わないものに入っていないか。
    合っていなければ、その場で合うカテゴリーへ直して fixed にする（サイトになければ、既存の付け方に合わせて足す。自前の中継なら set_post_fields の create_missing_categories を yes。
    足した名前とスラッグは wordpress.json の category_added に書く）。
    note に、どちらの方法で、どの幅で確かめたかを書く。URLそのものは、記事にも記録にも書かない。
    この実行環境にブラウザがなく、スクリーンショットも作れないときは、preview_offline.py が最後に出す静的確認（{d}/preview/display_static.json）で確かめる。
      エラーが0件なら pass にしてよい。note に「静的確認」と、確かめた数（画像・表・ボタン）を書く。注意は読んで、直すものがあれば直す。ブラウザがないことを理由に止めない。
    表示確認のURLそのものが取れないとき（中継につながらない・取り直しても保存できない）だけ、pass にしない。trouble --kind access --floor <サイト名> --block inspect で残して、次の記事へ進む（本人へのお願いは、1日のまとめで1回だけ）。
  誤字・リンク切れ・altなど意味を変えない不備は、その場で直して result を fixed にする。
  内容の誤り・根拠不足・画像の作り直しは、verdict を return にし、戻す工程（return_to）と具体的な指摘を書く。

保存するもの（{d}/）
  inspection.json  run_id、検品した article_final.html のSHA-256、各項目の結果、verdict（pass／return）""",
        "publish": f"""フロアの permissions に公開の委任があることを確かめてから、下書き保存した同じ投稿を公開（または予約）する。新しく投稿し直さない。

サイトに関所（公開ゲート）が入っているときは、公開の前に許可証を付ける。
入っているかは、GET <サイト>/wp-json/aio-gate/v1/status が「動いています」を返すかで分かる（認証は要らない。WP-CLIなら wp aio-gate status）。
  1. {me} permit --job {d} --run-id <公開担当の実行ID>
     aio1. で始まる1行（公開の許可証）が出る。permit.txt にも保存される。72時間有効で、この投稿にだけ使える。
  2. その1行を投稿に付ける。使っている接続でできるものを1つ選ぶ。
     どの接続でも使える：permit が出した「<!-- aio-permit:… -->」の1行を、本文の末尾にそのまま足して保存する（公開のときに関所が取り除く）。
     REST API：POST <サイト>/wp-json/aio-gate/v1/permit に {{"post_id": <投稿ID>, "token": "<その1行>"}}
     WP-CLI：wp aio-gate permit <投稿ID> <その1行> --path=<WordPressの場所>
  3. 下書き保存した同じ投稿を、公開（または予約）する。
  許可証のない公開は、関所が止める（公開の操作がエラーになり、理由が返る。投稿は下書きのまま）。止まったら、表示された理由を直す。
  関所を外す・止める・避ける操作（ファイルの削除、設定やデータベースの書き換えなど）はしない（rules/publish-gate.md）。
公開後に、投稿の状態・公開URL・本文・画像を読み直す。委任が未記録のフロアでは公開せず、完成稿として残して hold する。
公開できたかは、作業票が公開URLを自分で開き、検品した本文（全部のH2と、本文の抜き取り）と照らし合わせて確かめる。
作業票が公開URLを開けない実行環境では、submit がそう表示する。そのときは、ログインしていない状態で公開URLを開き、ページのHTMLをそのまま published.html に保存してから、もう一度 submit する。

保存するもの（{d}/）
  publish.json  投稿ID、状態（publish／future）、予約日時、URL、読み直した日時、使った接続の名前（via）"""}[stage]
    if job.get("redo_of") and stage == "draft":
        body = f"""作り直しの記事：公開したまま進める。投稿を下書きに戻さない・新しい投稿を作らない。この工程では、公開中の本文をまだ書き換えない。
  1. 公開中の同じ投稿（前回の作業票 {job['redo_of']}/wordpress.json の post_id）を読み出し、いまの本文を live_before.html に保存する（表示が崩れたときに、すぐ戻すための控え）。
  2. 新しく作った画像・差し替える画像だけを、アップロードする。前回のまま使う画像は、公開中の本文にあるURLをそのまま使う（アップロードし直さない）。
  3. 公開記事に上書きする最終の本文を、article_final.html に作る。画像依頼の目印、仮の広告リンク（AFF_LINK）、作業メモを残さない。
  検品は、WordPressに書く前に、この article_final.html と画像で行う。合格したあとの公開の工程で、公開中の本文を一度で上書きする。

保存するもの（{d}/）
  live_before.html    更新する前の、公開中の本文
  article_final.html  公開記事に上書きする最終の本文
  wordpress.json      投稿ID（前回と同じ）、状態（publish。公開のまま）、アイキャッチのメディアID、読み出した日時（read_back の at）、変えた点（change_note）"""
    elif job.get("redo_of") and stage == "publish":
        body = f"""作り直しの記事：公開中の同じ投稿の本文を、検品に合格した article_final.html で上書きする。状態は公開のまま。下書きに戻さない・新しい投稿を作らない。
  本文だけを書き換えられる接続でよい。アイキャッチやタイトルを変えたときだけ、それも更新する。URL（スラッグ）と公開日は変えない。
  公開済みの記事の更新なので、関所（公開ゲート）の許可証は要らない。
  更新したら、ログインしていない状態で公開URLを開き、見出し・画像・吹き出し・装飾の表示を確かめる。崩れていたら、live_before.html の本文へすぐ戻してから、原因を直す。
公開できたかは、作業票が公開URLを自分で開き、検品した本文（全部のH2と、本文の抜き取り）と照らし合わせて確かめる。
作業票が公開URLを開けない実行環境では、submit がそう表示する。そのときは、ログインしていない状態で公開URLを開き、ページのHTMLをそのまま published.html に保存してから、もう一度 submit する。

保存するもの（{d}/）
  publish.json  投稿ID（前回と同じ）、状態（publish）、URL、読み直した日時、使った接続の名前（via。公開済みの更新に使う接続）"""
    elif job.get("redo_of") and stage == "inspect":
        live = text_of(json_file(d.parent / Path(job["redo_of"]).name / "publish.json", {}).get("url"))
        body += ("\n\n作り直しの記事：WordPressの下書きはない。公開記事に上書きする前の article_final.html と画像を開いて確かめる（公開中の記事は、まだ前のまま）。"
                 "\n  display の確かめ方（作り直し）：表示確認のURLも、ログインも要らない。公開中の同じ記事のページに、この本文を入れて保存する（公開中の記事は読むだけで、書き換えない）。"
                 f"\n      python3 {Path(__file__).resolve().parent / 'preview_offline.py'} --url '{live if URL.match(live) else '<公開中の記事のURL>'}' --body {d}/article_final.html --out {d}/preview"
                 "\n    テーマの見た目のまま、本文だけが入れ替わった index.html ができる。ブラウザがあれば幅390と幅1280で開き、なければ静的確認がエラー0件なら pass にしてよい（note に「静的確認」と数）。"
                 "\n    ふきだしなど、WordPressが表示のときに組み立てるブロックは、組み立て前の形で入る。公開の工程で上書きした直後に、公開URLで確かめる（崩れていたら live_before.html へ戻す）。"
                 "\n    「改稿した本文を表示できる接続がない」ことを理由に、保留にしない。")
    if stage in ("draft", "publish"):
        body = ("操作の前に作業票の担当を再確認し、投稿ID・スラッグで公開・予約・下書きとメディアを照合する。"
                "再開後に保存済みと判明したら同じものを読み直す。照合をしないまま作成・更新・公開を再送しない。"
                "送信が時間切れ・応答なしで終わったら、接続先を照合する：投稿は全ステータスをスラッグとタイトルで検索、画像はメディア一覧をファイル名で検索。"
                "見つかればそのIDを使う。0件なら届いていないと決めて、送り直す（転送の途中経過までは調べない。照合が0件なのに「結果を確定できない」と止めない。"
                "画像が重複しても記事の二重投稿にはならず、余った画像は後で消せる）。"
                "作り直しでは公開中の投稿を下書きに戻さず、公開したまま同じ投稿の本文を更新する。\n" + body)
    if stage in ("draft", "publish"):
        body += "\n\n承認の確認が出たとき：" + APPROVAL_NOTE
    if stage == "draft" and not job.get("redo_of") and URL.match(text_of(job.get("site_url"))) and job_slug(d):
        ok, post = published_with_slug(job["site_url"], job_slug(d))
        if post:
            body += (f"\n\n止まってください：同じスラッグ（{job_slug(d)}）の公開記事が、すでにサイトにあります（投稿ID {post.get('id')}・{post.get('link', '')}）。新しい投稿を作りません。"
                     f"\n  作業票の保存先が古い状態へ戻った疑いがあります。{me} reconcile --jobs-dir {d.parent} で突き合わせ、公開済みなら {me} adopt --job {d} --url <公開URL> で記録します。")
    if stage in ("draft", "publish"):
        conns = load_connections(d.parent).get(job["floor_id"], [])
        op = ("media" if stage == "draft" else "update") if job.get("redo_of") else ("draft" if stage == "draft" else "publish")
        able = [c for c in conns if op in c.get("operations", [])]
        if job.get("redo_of") and stage == "draft" and not redo_new_images(job, d):
            body += "\n\n使う接続\n  差し替える画像がないので、この工程ではアップロードをしない（画像入稿の障害や、画像の接続がなくても進める）。公開中の本文の読み出しは、読める接続ならどれでもよい。"
        else:
            body += "\n\n使う接続\n" + (connection_lines(able) + f"\n  {OPS[op]}は、この一覧の接続で行い、その名前を via に書く。ほかの接続で行わない。" if able
                                    else f"  このサイトの{OPS[op]}に使う接続が、まだ登録されていません。{me} connect --jobs-dir {d.parent} で一覧を見て、使う接続を登録する（rules/access-keys.md の6節）。")
    if stage == "write":
        voices = voice_samples(d.parent)
        body += """

文章の書き方（機械が書いたような、ぶつ切りの文章にしない。合格の基準は数で決まっている）
  ・1文ごとに段落を変えない。1つの段落は「言いたいこと→理由や条件→例外や次の行動」を2〜3文でつなげる（1文だけの段落は45%以下）。
  ・「〜しましょう」「〜してください」で締めない。調べて分かったことを言い切る。読者にしてほしい行動は、番号つきの手順にまとめる（指示で終わる文は10%以下）。
  ・正式名称は、見出しの直下の1文目で使えば足りる。同じ見出しの中の2段落目からは、主語を前の文から引き継ぐ（見出しの直下を除き、商品名で始まる段落は25%以下。前の段落と同じ書き出しの段落は8%以下）。
  ・1文に条件を3つ以上詰めない。分けるか、表にする（70字を超える文は28%以下）。「〜の場合があります」でぼかさず、数字と固有名詞で言い切る。
  ・悪い例：「〇〇は購入先ごとに窓口が違います。」（改行）「〇〇の注文先に迷ったら、注文確認メールを確認しましょう。」（改行）「〇〇を公式で買った人は、10日前までに電話しましょう。」
  ・良い例：「〇〇の解約の連絡先は、どこで注文したかで変わります。公式ショップなら電話かマイページ、モールなら注文履歴からの手続きです。どこで買ったか思い出せないときは、注文確認メールの差出人を見れば分かります。」
  ・前回の記事があっても、文を1つずつ直して流用しない。リサーチの事実から、段落単位で書き直す。
  ・公式に書いてあることは、記事で言い切る。「電話で聞きましょう」「相談しましょう」と読者に任せるのは、公式に書かれていないことだけにし、何を聞けばよいかを具体的に書く（全体で2文、または文の5%まで）。
  ・答えを、読者の手元の表示に任せない。「包装の表示を確かめて」「記載に従って」で終えず、商品・条件ごとの答え（そのまま食べられる／30分解凍／トースター2分など）を調べて表にする（表示に任せる文は15%以下）。答えが出ない商品は載せない。
  ・調べきれなかったことを、本文に「確認できません」「判断できません」「本記事の根拠に含めていません」と書かない。公式に書かれていないなら「公式には書かれていません」と言い切り、読者が次に取る行動を書く。
  ・調べたことを全部は書かない。検索した人の疑問に答えない細かい事例は削る。
  ・「公式に書かれていません」「案内されていません」と書く前に、公式ページ（リサーチの official）を開いて探す。書いた文は meta.json の not_in_official に、確かめたページのURLと一緒に記録する。上司が同じページを開いて確かめる。
  ・見出しの直下の1文目には商品名を入れるが、検索する人の呼び名（キーワードの名前）でよい。〈医薬部外品〉などの付記がついた長い正式名称は、導入文で1回書けば足りる（本文で4回まで）。
  ・PAA（他の人はこちらも質問）のうち、このキーワードの目的と違う質問（解約の記事での「効果は？」「口コミは？」など）は、よくある質問に入れない。coverage の skip_reason に「検索の目的と違う」と書き、別の記事のキーワード（spinoffs）に回す。
  ・書き終えたら、声に出して読むつもりで通読し、引っかかる所を直してから提出する。""" + talk_line(job) + ("\n  ・文体見本（本人が読みやすいと選んだ文章）を先に読み、同じリズムで書く。内容や言い回しは写さない：\n    " + "\n    ".join(voices) if voices else "") + """

この記事で守ること
  ・導入文（最初のH2より前）の最初に、検索した人が一番知りたい答えを、連絡先・受付時間・締め切り・費用・縛りの有無などの具体的な語で書く（読者に寄り添う一言を先に置くときは1文までにし、そのすぐ後に答えを書く）。
    その語を meta.json の lead_answers に2つ以上書く。場合分けの説明から始めず、一番多い読者の答えを先に、例外は後ろに書く。
    導入文は、300〜500字を目安にする（結論を見せられるなら短くてよい。600字まで）。①読者の悩みに一言寄り添う ②結論を言い切る
    ③どんな人にどんな答えかを、囲み・箇条書き・表で見せる（自分はどれに当てはまるかが、すぐ分かるように）④1段落は120字まで。文章のかたまりを続けない。
    ⑤公式サイト（申し込み・購入・手続き・アプリのダウンロードのページ。広告リンクがあればそのリンク）へのテキストリンクを、導入文の一番最後に置く。読者は、迷いが消えたら公式サイトへ進みたい。
    手順・使い方の記事は、公式の説明画面のスクリーンショットを導入文にも置く（撮れたとき）。
    ページ内リンクを使う：H2・H3に英数字の id（アンカー）を付け、導入文の「この記事でわかること」から各見出しへ2本以上、本文の途中やまとめから関係する見出しへ2本以上つなぐ。
    文章の書き方（書き終えてから、次の5つを確かめる）：
      具体性…「高い」「安い」「お得」「ややこしい」「詳細」のような言葉だけで済ませず、金額・日数・回数・手順の名前で書く。数字を出せば、「高い」と書かなくても伝わる。
      断定……調べて分かったことは「〜です」と言い切る。「〜と思います」「〜だそうです」「〜かもしれません」「〜でしょう」は使わない。調べても言い切れない所だけ、言い切れない理由と一緒に書く。
      比較……比べる相手と数字を並べる（Aは200円、Bは100円）。
      強調……大事な注意は、守らないとどうなるかまで書く。
      根拠……おすすめや注意には「なぜなら」を添える。読者が「なぜ？」と思う所に、先回りして答える。
    家族や親しい友人に説明するつもりで書く。専門用語は言い換えるか、すぐ説明する。「こういう人はこれ」とはっきり示し、判断を読者に丸投げしない（「参考にしてください」「検討してみるのもよい」で終えない）。
    書き終えたら、声に出して読むつもりで読み返す。1文が長くて息が続かない所、同じ語尾が続く所、読んで「なぜ？」「結局どうすればいい？」が残る所を直す。
    していない体験は書かない。体験で強調したいときは、調べて見つけた実際の利用者の声として書く。
    出典や画像の説明は、記事の一番最後にまとめて書く。アイキャッチのすぐ下、画像のすぐ下、見出しの下、本文の途中には置かない（読者が知りたいのは答えで、出典ではない）。
  ・読者の状況に答える：リサーチの situations（検索する人の状況）ごとに、その人が何をすればよいか・いつまでか・いくらかかるかを本文で言い切り、coverage に【状況】として書く（省けない）。
    導入文か最初のH2の中に、状況別の早見（状況ごとに、やること・期限・費用が分かる箇条書きか表）を置く。「人によります」「場合によります」で終わらせない。
    表は、比べる項目が2つ以上あって、表のほうが見やすく伝わるときに使う（商品や料金の説明、条件の比較）。無理には使わない。
  ・検索上位が評価されている点（research.json の serp_diff）を満たしたうえで、上位記事にない情報を足す。
  ・すべてのH2に、メインの商標ワード（research.json の main_term）を入れる。まとめ・よくある質問のH2も同じ（「〇〇の解約まとめ」「〇〇のよくある質問」）。頭に付けるだけにせず、結論の文の中に自然に入れる。
  ・見出しに結論を入れる：H2とH3は、質問や話題のままにせず、答えを入れる（「解約はいつまで？」→「解約は次回お届け予定日の10日前まで」、「解約方法」→「解約方法は電話のみ。受付は平日10〜18時」）。
    目次だけを読んでも、検索した人が答えを得られるようにする。よくある質問は、見出しではなくFAQブロックで作る。
  ・見出しの直下200字以内に、その見出しの結論を書く。順番は、結論→理由→具体例や条件→結論・次の行動。「ここでは〜を解説します」「〜を見ていきましょう」で始めない。見出しに入れた数字は、直下でも書く。
    検索エンジンが重く見るのは、タイトル・導入文・見出し・見出しの直下・画像。ここに結論がない記事は、本文の奥に答えがあっても伝わらない。
  ・見出しの階層：H2は、検索した人の大きな質問だけにする（解約の記事なら、解約の方法／解約前に確認すること／注意点／解約できないとき、など）。
    H2の答えが、場合分け（購入先・支払い方法・状況ごと）、手順のまとまり、関連する小さな疑問に分かれるときは、その下のH3にする。条件の違いや小さな疑問を、H2で横に並べない。
    H3は2つ以上に分けて使う（1つなら本文に書く）。本編のH2（まとめ・よくある質問を除く）の半分以上を、H3で分ける。H4以降は作らない（細かい区切りは太字・番号リスト・表）。
  ・記事の厚み：本文は5,000〜8,000字を標準にする（タグを除いた字数）。足すのは、同じ人が次に調べる疑問（LSI・PAA）、状況別の答え（このパターンならこう）、具体例、期間や金額の一覧。
    同じ内容の言い換えや一般論では増やさない。5,000字に届かないときは、meta.json の length_reason に、その字数で検索意図を満たせる理由を30字以上で書く（3,000字未満は通らない）。
  ・本編のH2は、1つ300字以上。結論→理由→具体例や条件→結論・次の行動の順で、読んだ人が納得できるまで書く。よくある質問より、本編を厚くする。
  ・見出しに「手順」「やり方」「流れ」「ステップ」と書いた所は、番号つきリスト（ol）で1つずつ書く。
  ・実際につまずく点・失敗例：事実表の実体験（class が experience、信頼度A）を、本編で2件以上使い、facts_check.json に照合を書く。出どころは書かず、調べて分かった事実として書く。
  ・見出しは、リサーチの reader_questions（読者の疑問）から作る。大きな疑問はH2、その中の小さな疑問はH3にする。疑問ごとに、答えている見出しを meta.json の coverage に書く。
    最悪のケース（期限を過ぎた、連絡がつかない、引き止められた等）と、その解決策を必ず入れる。
  ・H3は検索する人の言葉で書く。商標名を無理に付けない（商標名は、H3の直下の文で使う）。H2は上のとおり、メインの商標ワードを入れる。
  ・「確認できませんでした」「公式サイトで確認してください」で終わらせない。分からない点は、読者が次に取る行動まで書く。
  ・楽天・Amazon・Yahoo!ショッピングのレビューは、本文に引用もリンクもしない。出どころ（動画のコメント、質問サイト等）を本文に書かない。
  ・LSIの語と、検索の目的に合うPAAの質問に、本文で答える。目的と違う質問は答えず、coverage の skip_reason に理由を書く（上司が、外してよい質問かを確かめる）。答えた見出しと、答えになっている本文の一文を coverage に、触れない語は理由を lsi_skip に書く。
    目的に合うPAAの質問は「よくある質問」として、テーマのFAQブロックで3問以上入れる（足りない分は読者の疑問から選ぶ。導入文と同じ内容の1問だけにしない）。
    置く場所は、まとめの前。よくある質問だけのH2（「〇〇のよくある質問」。〇〇はメインの商標ワード）を置き、その下に入れる。まとめを記事の最後のH2にする。
  ・公式の案内（日付の例、締め切り、金額）は、そのまま伝える。記事の側で計算し直して、公式と違うことを書かない。食い違って見えるときは、公式の例を紹介したうえで、安全な側の行動を1つだけ示す。
  ・解約や申し込みの記事では、電話や問い合わせで伝えること・用意するもの（会員情報など）と、聞かれること（理由を聞かれるか、引き止めがあるか）を書く。
  ・meta.json の coverage にある【必須】の話題（このキーワードの種類で、検索する人が必ず知りたがること）を、H2かH3の見出しにして答える（小さな話題は、関係するH2の下のH3にまとめる）。
  ・上位記事にない情報（originals）を、導入文か見出しの近くの目立つ位置で使い、originals_used に書く。上位記事の言い換えだけの記事にしない。
  ・手順は、番号つきの手順と、公式の画面のスクリーンショットで案内する前提で書く（文章だけにしない）。表や箇条書きで、ひと目で分かる形にする。
  ・タイトルは20〜45字でキーワードの語をすべて入れる。description（検索結果に出る説明文）を60〜130字で書く。
  ・検索する人の条件（coverage の【条件・必須】【条件・希望】）ごとに、当てはまるかどうかを読んだ人が判断できるように書く。必須の条件は省けない。
    適用される条件・例外・対象外になる場合・向いていない人を明記する。複数の商品やサービスを比べる記事には、条件ごとに見比べられる表を入れる。
  ・1つの記事に全部を詰め込まない。この記事で扱いきれない疑問は、理由を書いて省き、別の記事にするキーワードを meta.json の spinoffs に書く（ノルマ表に足される）。
  ・「絶対」「必ず」「誰でも」「最安値」「No.1」「デメリットなし」「今だけ」などの強い言い方は、条件つきの具体的な言い方に直す。使うときは根拠を strong_claims に書く。
  ・年月や「最新」は、その時点で内容を確かめたものにだけ使う。終了したキャンペーンや古い価格を、最新として書かない。
  ・meta.json の category に、この記事の主題に合うカテゴリー名を書く（未分類にしない）。サイトのカテゴリーに合うものがあればその名前を書く。
    合うものがなければ、合わないカテゴリーへ入れず、既存の付け方（名前の粒度）に合わせた新しい名前を書いて category_new を true にする（下書きの工程で足す）。
    例：通販の配送の記事を「アパレル」に入れない。福袋の記事を「セール」に入れない。category_fit に、そのカテゴリーにした理由（主題との関係）を15字以上で書く。"""
    if stage == "finish":
        body += """

装飾で守ること
  ・文字の強調は、太字、赤文字＋太字、黄色マーカー＋太字の3つだけを使う（赤文字や黄色マーカーは、必ず太字と一緒に）。結論・数字・期限・注意点に付け、1つの段落に付けすぎない。
  ・箇条書きと番号つきリストは、線で囲う（枠線のある囲みに入れる）。注意事項は、背景が薄い黄色の囲みに入れる。
    囲みは、テーマのボックスか、グループのブロックで作る（線の囲み＝枠線1〜2pxの灰色。注意事項＝背景色を薄い黄色に。例：#fff9db）。
  ・1つのH2の中に、文字の強調と囲みを1つ以上ずつ入れる。
  ・表は、表のほうが見やすく伝わるときに使う（商品や料金の説明、条件の比較）。無理には使わない。
  ・外部サイト（公式サイト、引用元）へのリンクは、新しいタブで開く設定にする。文は途中で改行せず、話の区切りで段落を分ける。
  ・吹き出しは、質問する読者役のアイコンを左、教える案内役のアイコンを右にする。
  ・手順を説明する見出しには、公式の画面のスクリーンショットを置く計画を、画像依頼リストに入れる。"""
    if stage == "images":
        samples = style_samples(d.parent, job["floor_id"])
        w, h = body_size(job)
        body = body.replace(f"{BODY_SIZE[0]}×{BODY_SIZE[1]}", f"{w}×{h}")
        body += f"""

つまずいたら、その場で決めて進む（ここで終えない・候補のまま返さない）
  ・生成した画像のロゴ・文字が公式と違う → 作り直しは1回。まだ違えば、本物のロゴを貼る（pasted）か、その見出しを型1（公式の画像そのまま）にして提出する。
  ・参照にない人物・キャラクターが入った → その見出しは生成をやめて、型1にする。
  ・公式の画像が400KBを超える → 不採用にしない。寸法はそのまま、WebPかJPEGで保存し直して使う。
  ・公式ページを表示倍率2倍で撮れない → ページの拡大（Ctrl と +）を250〜300%にして、画面をそのまま撮る（下の「拡大して撮る」）。それでも撮れなければ、公式の画像の原本を保存して進める。
    拡大もできない実行環境 → スマホ表示（横390px前後）を等倍のまま撮り、css_width に画像の横幅と同じ数を書く（横360〜639px。縦は520px以上が目安）。撮れないことを理由に保留にしない。
  ・公式の商品写真・素材が見つからない／取得が時間切れになる／保存してあった画像が別の商品だった → 公式サイトの商品ページ（なければトップページ）を開き、
    ヘッダー（最初に見える範囲。ロゴ・商品名・キービジュアルが写る所）を撮って、そのまま載せる（kind は visual。source_url はそのページ）。PCの表示で撮ってよく（横600px以上）、
    スマホ表示に切り替えて撮ってもよい。同じページのヘッダーを、画像生成の素材（ロゴ・商品の見た目）にも使える。「転載できる公式素材がない」で止めない（本人の指示）。
    スクリーンショットを撮る道具（ブラウザ）がない実行環境では、次のコマンドで、PC表示とスマホ表示のヘッダーを保存する（記事の内容に合う公式ページを選ぶ。2ページ撮るなら --out の名前を変える）。
      {header_cmd(d)}
    「撮る道具がない」「載せてよいか分からない」を理由に、公式の絵を0枚にしない。公式ページの画面を載せることは、本人が判断を済ませている（rules/image-production.md）。
    載せ方は、引用の形にする（本人の方針）：そのまま載せる公式の画像は加工せず、出どころは記事の最後にまとめて書く。商品・サービスを紹介する文脈で使い、
    その商品・サービスを悪く言う箇所（悪い口コミ・欠点の指摘・トラブルの話）の挿絵には、公式の画像を使わない（そこは図解か生成した画像にする）。手順や注意点の説明に公式の画面を使うのはよい。
    この形を守れば、各サイトの規約を調べて公式の画像を外す必要はない。

画像の作り方（型は3つ。見出しごとに、内容がいちばん伝わる型を選ぶ）
  ・見出しの内容が、公式の画像でそのまま伝わるなら、型1にする（生成しないので、早く進む）。生成するのは、アイキャッチと、公式の画像では伝わらない見出し（数字のまとめ・比較・手順の流れ）。
  ・型1 公式の画像をそのまま載せる（made を official）：公式サイト・プレスリリース（PR TIMESなど、その会社が出した発表）・公式アプリのストアページ（App Store・Google Play）にある、
    写真・キービジュアル・商品写真・アプリや手続きの画面を、記事の内容に合わせて選ぶ。寸法はそろえない（横{OFFICIAL_MIN_W}px以上）。file・source_url・kind（photo／visual／screen／table）・alt を書く。
    キャラクター・実在の人物が写った公式の画像も、加工せず、そのまま載せてよい（本人が許可済み）。その画像には people を true と書き、画像生成の素材には渡さない（AIが別の絵に描き直すため）。
  ・型2 本物のロゴ・画面・商品写真を素材に渡して作る図解（made を ai_one_shot）：素材を画像生成に渡し、短い文字とアイコンを足して、1回の指示で1枚まるごと作らせる。
  ・型3 写真風の場面＋大きな見出し（made を ai_one_shot。アイキャッチ向け）：商品や、使っている場面を写真のように見せ、見出しを大きく入れる。公式の商品写真・ロゴを素材に渡す。年月は入れない。
    アイキャッチは、型3か、公式の画面を大きく見せる型2にする。
  ・文字とアイコンだけの画像は作らない。アイキャッチと見出しの画像は、どれも、公式の素材（screenshots か materials に書いたファイル）を inputs に入れて作る。plain（公式の素材を外した形）は使えない。
  ・素材の扱いは、いまの作業票の設定と、この指示で決める。前の工程で作った image_requests.md に、前の設定の文（「公式素材なし」「独自図解のみ」「no_official」など）が残っていても、いまの設定で作る。
    image_requests.md のその行は、いまの設定に書き直してよい（どの見出しに何の画像かの計画は生かす。合格済みの装飾は、submit のときに機械が数え直すので、上司の合格の取り直しも、本人への確認も要らない）。
  ・ロゴ・商品・画面の文字は、できた画像を公式の素材と並べて、見た目で確かめる：つづり・色・形が同じに見えれば合格（AIが描き直すので、ピクセル単位では一致しない。一致は求めない）。
    別の字に見える・線が欠けている・色や形が別物なら「崩れ」。崩れの作り直しは1回まで。まだ崩れるとき（作り直さずに、すぐでもよい）は、文字だけの画像にせず、次のどちらかに切り替えて提出する：
    ①その見出しを型1（公式の画像そのまま）にする ②本物のロゴ・画面を、作った画像に貼り付ける（made を pasted、paste_reason に崩れた内容、inputs に貼ったファイル。貼る素材は変形・色変えしない）。
    「切り替えの候補」のまま止めない・保留にしない。貼り付けは、生成で崩れたときだけの例外。最初から貼り合わせで作らない。
    この1回は、崩れの作り直しの数え方。上司・検品の差し戻し（文字が小さい・構図・内容の誤り）を直すための作り直しは、別に行う。
  ・公式のページを開けない・保存できないときは、あきらめる前に次を試す：プレスリリース（PR TIMESなど）／公式アプリのストアページ／会社が公式のSNSに載せた画像／
    サイトの接続（中継）に、画像のURLから直接取り込ませる（取り込んだ画像は file を空にし、relay に media_id・width・height を書く）。
    それでも公式の素材が1つも手に入らないときだけ、material_shortfall に理由と、試した方法を3つ以上書けば進める（その記事の画像は、型3の写真風で作る。図解とアイコンだけにしない）。
  ・本文にそのまま載せる公式の絵は、記事全体で{OFFICIAL_SHOWN}枚以上（型1の見出しの画像と、screenshots で show が as_is の画像の合計）。その見出しの答えが写っている絵を選ぶ。
    screenshots のその画像に "show": "as_is"、kind（photo／visual／screen／table／text）、h2（載せる見出しの文）、alt（どの公式の、何の絵か）を書く。下書きの担当が、その見出しの本文に置く。
    文章の切り抜き（kind が text）は1枚までで、枚数に数えない。文章で伝わる内容は、切り抜かずに本文に書く。届かないときは、as_is_skip に理由と、試した方法を3つ以上書けば進める。
    そのまま載せる画像には、取得したあとで文字・図・別の画像を重ねない。見せたい所が大きく写る範囲で切り出す（赤枠が要るなら、撮る前にページの上で付ける）。
  ・アプリや手続きの画面・表・文章（kind が screen／table／text）をそのまま載せるときは、スマホで文字が読める形で撮る：公式ページをスマホの幅（横390px前後）・表示倍率2倍で開いて撮る。
    スマホ表示のないページは、切り出す範囲の横幅を、画面上で560px以内にする。css_width に、切り出した範囲の画面上の横幅（px）を書く。画像の横幅は640px以上。
    拡大して撮る：ウィンドウの幅も表示倍率も指定できないブラウザでは、ページの拡大を250〜300%にして、画面をそのまま撮る。表示の幅が「ウィンドウ幅÷拡大率」になり
    （例：1280px÷3＝約427px）、画像はウィンドウ幅のまま撮れる。css_width には、ウィンドウ幅÷拡大率を書く。撮った画像を、あとから引き伸ばさない。
  ・撮る係が撮ったスクリーンショット（shots.json と images/shot-*.png）があれば、それを使う。足りない絵だけ、追加で取る。撮れないときは screenshot_shortfall に理由と試した方法を書く。
  ・{"デザイン見本を参照画像として渡し、同じテイストで作る：" + str(style_folder(d.parent, job["floor_id"])) + "（" + "、".join(samples[:3]) + "）。使った見本を style_refs に書く。" if samples else "デザイン見本は未登録。同じサイトの公開済みの記事（直近の3本）の画像を開き、テイストと人物をそろえる。参考にした記事か画像のURLを style_refs に書く（画像つきの記事がまだなければ style_shortfall に理由と確かめた方法）。"}
  ・商品写真・パッケージ・ロゴも、公式サイト（メーカー・ブランド・提供元）のページから取得して使う。images.json の materials に、
    file・kind（product／logo）・source_url（取得したページ）・via（screenshot）を書く。使い道は2つ：素材として画像生成に渡すか、取得した画像をそのまま本文や表（比較表のセルなど）に載せる。表に商品写真やロゴを並べてよい。
    楽天・Amazon・Yahoo!ショッピングなどの通販サイト、価格.comなどの比較サイトのページからは、撮らない・保存しない（そのサイト自体がテーマの記事は別）。
    APIが返した画像（楽天のAPIなど）は使ってよい：via を api、api にAPIの名前を書く。保存や加工の可否は、そのAPIの決まりに従う（URLのまま載せるなら file は空）。
  ・生成する画像は1枚ごとに、画像生成AIに1回の指示で、1枚まるごと作らせる。スクリーンショット・商品写真・ロゴ・デザイン見本は、素材（参照画像）として渡し、画像の中に作らせる。
    ロゴも素材として渡し、できた画像のロゴを公式のロゴと見比べる。
    images.json の hero と body の各行に、made、inputs（渡した素材のファイル）、prompt（渡した指示）を書く。
  ・画像を作る指示は短くする（見出しの内容、正式名称、「見本と同じテイストで」程度）。細かく指定しすぎない。
  ・読者が一番知りたい情報（答え・押す場所）を、画像の中で一番大きくする。公式画面のスクリーンショットは小さく入れず、画像の半分以上の大きさで見せる。スマホで、目が悪い人でも読める文字の大きさにする。
  ・alt（画像の説明）には、その画像で伝える結論を文で書く（「〇〇の解約は次回お届け予定日の10日前まで」など）。見出しの語を並べただけにしない。
  ・手順の説明には、実際に操作する画面（ボタンや入力欄が写っている画面）を撮る。ボタンや1行だけを切り抜かない（目安：横600×縦340以上）。
  ・images.json の engine に、画像を作った道具の名前を書く。""" + (f"""
  ・作り直しの記事：前回の画像（{job["redo_of"]}/images/）は、見出しと伝えたい内容が変わっておらず、今の基準（公式の素材を渡して作った画像・公式の画像そのまま）を満たすものに限り、コピーして使ってよい。
    文字とアイコンだけの画像は、使い回さずに作り直す。""" if job.get("redo_of") else "")
    if stage == "draft":
        body += """

保存するときに守ること
  ・すべての画像に alt を設定する。カテゴリーは、執筆の工程で決めたもの（meta.json の category）を設定する（未分類にしない。合わない既存のカテゴリーで代用しない）。
    スラッグは決めたものをそのまま使う（投稿IDや番号を足さない）。
  ・同じサイトの関連記事へ、本文の流れに合う場所で2本以上リンクする。関係する記事を探すときは、同じカテゴリーの一覧とサイト内検索を見る。それでもなければ、wordpress.json の internal_links_shortfall に理由を、internal_links_checked に確かめたページのURLを3つ以上書く。
  ・wordpress.json に、categories（設定したカテゴリー名）と slug（保存したスラッグ）を書く。
  ・合うカテゴリーがサイトにないときは、本人の返事を待たずに、サイトの既存のカテゴリーの付け方（名前の粒度・スラッグの形）に合わせて1つ足して使う（自前の中継なら set_post_fields の create_missing_categories を yes）。
    足したカテゴリーの名前とスラッグを wordpress.json の category_added に書き、1日のまとめで報告する。
  ・画像のアップロードが、接続先ではなく実行環境の理由で通らないとき（自前の中継の日本語の説明がない返事。例：INVALID_ARGUMENT）は、同じ画像を送り直して待たない。
    自前の中継の upload_ticket で送り先URL（15分・1回だけ有効）をもらい、作業環境から画像ファイルの中身をそのURLへ直接送る。URLは記事にも記録にも書かない。
  ・verified_on に、本文の事実を最後に確かめた日を書く。内容を確かめた日と、記事を更新した日は別に記録する。
  ・内容を変えずに、タイトルの年月や更新日だけを新しくしない。作り直しのときは、変えた点を change_note に書く。"""
    if stage in ("finish", "images"):
        body += "\n\n" + asset_line(job)
    hints = return_hints(d.parent, stage) if supervised(job) and stage in SUPERVISED else []
    if hints:
        body += "\n\n提出の前に、自分で確かめること（このオフィスで、上司の差し戻しが多かった順。直近14日の記録から）\n" + "\n".join(hints)
    first = OWNER_FIRST + "\n\n" if stage in PRODUCTION + ["inspect"] else ""
    return f"{head}\n{first}{body}\n{done}"


# ---------- コマンド ----------

def load_job(d):
    path = Path(d) / "job.json"
    if not path.is_file():
        sys.exit(f"作業票が見つかりません：{path}")
    job = json.loads(path.read_text(encoding="utf-8"))
    if "events" not in job and job.get("passes"):  # 前の版で作った作業票は、合格の記録からこれまでの動きを補う
        job["events"] = [{"at": p["at"], "kind": "pass", "stage": p["stage"], "run_id": p.get("run_id")} for p in job["passes"]]
    return normalize_scheduled(job)


def research_line(job):
    p = next((p for p in reversed(job["passes"]) if p["stage"] == "research" and not p.get("superseded")), None)
    if p is None:
        return "リサーチ未合格"
    s = p["summary"]
    line = f"検索{s['serp']}／競合{s['competitors']}／公式{s['official']}／YouTube 一覧{s['youtube'][0]}・深読み{s['youtube'][1]}／知恵袋 一覧{s['chiebukuro'][0]}・深読み{s['chiebukuro'][1]}／事実{s['facts']}"
    short = [f for f in p.get("flags", []) if "目標" in f or "なし" in f]
    return line + ("｜不足：" + "、".join(short) if short else "｜不足なし")


HANDOFF_NOTE = ("\n受け渡しの決まり：担当に渡したら、担当自身が next を --run-id つきで実行する（＝受け取った）。保存ファイルが動けば「作業中」、submit で提出になる。"
                "\n渡したつもりで届いていないときも、受け取り済みは再配布しない。時間の目安を超え、保存も止まった仕事は、上の一覧に［引き継ぎ］として --takeover-from つきのコマンドが出る。"
                "それを新しい担当に実行させる（確かめ直しを待って止めない）。［引き継ぎ］が出ていない仕事を、自分の判断で奪わない。"
                "\n担当が提出（submit）の前に終了したと分かったとき（途中で返ってきた・実行環境が読み取り専用で保存できなかった）は、時間を待たない：同じ担当に続けさせるか、新しい担当に、"
                f"next --run-id <新しい担当ID> --takeover-from <前の実行ID> --prev-ended <終了した理由> を実行させる（保存が{EARLY_QUIET}分以上止まっている仕事。保存したファイルから続ける。下書き・公開の工程は除く）。"
                "\n担当を新しく立てても全員が保存できないとき（実行環境が読むだけ）は、「サブエージェントを使えない環境」として進める（rules/orchestration.md）："
                "plan --parallel 1 にして、運営Dot本体が自分の実行IDで next・submit を実行し、1本ずつ制作する。上司の確認は reviews の self_reason に理由を書いて進め、検品は制作と別の実行（次回の起動を含む）で行う。"
                "読むだけの担当には、調べる・開いて見るを任せて報告を受けてよい。保存と提出は本体が自分の実行IDで行い、担当が実行したとは記録しない。"
                "起動のたびに担当1人で保存を確かめ、保存できたら plan --parallel を元の数に戻す。")


def task_of(job, d, me):
    """途中の作業票の、次の仕事。だれが行うか・サブエージェントの枠を使うか・受け取るコマンド。配る人（運営Dot本体）が読む。"""
    stage = job["stage"]
    if job.get("pending_publish"):
        return {"kind": "publish", "slot": False, "line": f"予約済み。予定日時（{job['pending_publish'].get('scheduled_for', '要確認')}）後に同一投稿の状態のみ確認する。再投稿・再予約禁止。{me} next --job {shlex.quote(str(d))} --run-id <確認の実行ID>"}
    folder, d = d, shlex.quote(str(d))
    take = lambda who: f'{me} next --job {d} --run-id <{who}の実行ID> --model "<使ったモデル・推論レベル>"'
    if article_view(job, folder)["status"] == "review":
        return {"kind": "review", "slot": True, "line": f"確かめる係（担当とは別の、新しいサブエージェント）が確かめる：{me} submit --job {d} --run-id <確かめる係の実行ID> --worker-id <担当の実行ID>"
                                                         f"（確かめる対象が出る。reviews/{stage}.json に記入して、もう一度実行する）"}
    if stage == "images" and wants_shots(job, folder):
        return {"kind": "shots", "slot": True, "line": f"撮る係（新しいサブエージェント）が、公式画面のスクリーンショットを先に撮る：{me} shots --job {d} --run-id <撮る係の実行ID>"}
    line = {"research": f"調べる係（新しいサブエージェント）が実行する（受け取りの記録になる）：{take('担当')}",
            "write": f"書く係（新しいサブエージェント）が実行する（受け取りの記録になる）：{take('担当')}",
            "finish": f"書く係が実行する（執筆を担当したサブエージェントに続けさせる。続けられなければ、新しい書く係。受け取りの記録になる）：{take('担当')}",
            "images": f"画像の係（新しいサブエージェント）が実行する（受け取りの記録になる）：{take('担当')}",
            "draft": f"WordPressの係＝新規チャットで下書き保存する（同じサイトでは1件ずつ。新規チャットに画像を渡せないときは、待たずに運営Dot本体が行う。受け取りの記録になる）：{take('担当')}",
            "inspect": f"確かめる係（検品。担当とも上司とも別の、新しいサブエージェント）が実行する（受け取りの記録になる）：{take('検品担当')}",
            "publish": f"WordPressの係＝新規チャットで公開する（1記事ずつ）：{me} next --job {d} --run-id <実行ID>"}[stage]
    return {"kind": stage, "slot": stage in SLOT_STAGES, "line": line}


def clock_note(job, kind):
    """いまの仕事が、受け取られてから何分たったか。時間の目安を超えたら、立て直しを促す。"""
    events = job.get("events") or []
    if kind == "shots":
        run = shots_running(job)
        taken, m = run is not None, run or 0
    elif kind == "review":
        wait = next((e for e in reversed(events) if e.get("kind") == "review_wait" and e.get("stage") == job["stage"]), {"at": job.get("updated_at")})
        take = current_take(job, "supervisor")
        taken, m = bool(take), minutes_since((take or wait)["at"])
    else:
        hand = handoff(job)
        taken, m = bool(hand["take_at"]), minutes_since(hand["take_at"] or hand["opened_at"])
    limit = TIME_LIMIT.get(kind, 30)
    if not taken:
        return f"まだ受け取られていない（{m}分）" + ("。渡したつもりで届いていない。担当を立てて、上のコマンドを実行させる" if m >= 10 else "")
    if m > limit:
        return (f"受け取りから{m}分。目安の{limit}分を超えています：実行がまだ動いているかを確かめ、停止と保存物・投稿の状態を確認できた場合だけ、前担当を指定して引き継ぐ"
                "（保存したファイルは残っている。動いていれば、あと1回だけ待つ）")
    return f"受け取りから{m}分（目安{limit}分）"


def task_lines(job, d, me):
    t = task_of(job, d, me)
    out = [f"    → {'［枠］' if t['slot'] else '［枠なし］'}{t['line']}", f"      {clock_note(job, t['kind'])}"]
    if job["stage"] in ("write", "finish") and wants_shots(job, d):
        run = shots_running(job)
        out.append(f"    ＋ ［枠］同時に、撮る係（新しいサブエージェント）が公式画面のスクリーンショットを撮る：{me} shots --job {shlex.quote(str(d))} --run-id <撮る係の実行ID>"
                   + (f"\n      {clock_note(job, 'shots')}" if run is not None else ""))
    return t, out


def status_line(job, d=None):
    if job["state"] == "held":
        where = f"{hold_label(job)[1]}：{job.get('hold_reason', '')[:30]}"
    elif job["stage"] == "done":
        where = "完了（下書きまで）" if job["state"] == "done_draft" else "完了（公開だけ確認・工程の記録は復元なし）" if job.get("recovered") else "完了"
    else:
        where = f"工程{STAGES.index(job['stage']) + 1}/{len(STAGES)} {LABELS[job['stage']]}"
        if d:
            where += f"（{article_view(job, d)['status_label']}）"
    return f"{job['job_id']}｜{job['keyword']}｜{where}｜{research_line(job)}｜{supervisor_note(job)}"


def cmd_start(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    if not keyword_key(a.keyword) or not a.floor.strip():
        sys.exit("空白だけのキーワードやフロア名では開始できません")
    key = hashlib.sha1((a.floor + "\n" + a.keyword.strip()).encode()).hexdigest()[:8]
    if not a.site:      # URLを書き忘れても、登録済みのサイトなら補う
        a.site = floor_site(base, a.floor, all_jobs(base))
    redo_of = ""
    wip = outside = 0
    floor_routes = load_connections(base).get(a.floor, [])
    floor_blocks = {k: r for k in STAGES for r in [operation_blocked(base, a.floor, a.site, k)] if r}
    for other in sorted(base.glob("*/job.json")):
        j = load_job(other.parent)
        if j.get("floor_id") != a.floor:
            continue
        if waits_outside(j, other.parent, floor_blocks, floor_routes):
            outside += 1
        elif j["stage"] != "done" and (j["state"] != "held" or (j.get("hold_kind") or "retry") == "retry"):
            wip += 1
        if keyword_key(j["keyword"]) == keyword_key(a.keyword):
            if a.redo and j["stage"] == "done":
                redo_of = str(other.parent)
                continue
            print(f"同じフロア・同じキーワードの作業票が既にあります：{other.parent}\n新しく作らず、受取済み・完了・保留・見送りはそのままにしてください。\n")
            print(status_line(j, other.parent))
            return 0
    plan = load_plan(base)
    conf = plan["sites"].get(a.floor)
    blocked = operation_blocked(base, a.floor, a.site, "research")
    if blocked:
        sys.exit(f"{blocked} のため、対象の調査は新しく開始しません")
    if isinstance(conf, dict):
        if a.site and conf.get("site") and a.site.rstrip("/") != conf["site"].rstrip("/"):
            sys.exit("作業開始のサイトURLがノルマ表の登録先と一致しません")
        if not redo_of and wip >= wip_limit(conf):
            sys.exit(f"{a.floor} は進行中・再試行待ちが上限に達しています。別サイトの作業を進めます")
        if not redo_of and outside >= OUTSIDE_MAX:
            sys.exit(f"{a.floor} は、接続や障害の解決を待つ記事が{outside}本たまっています。先に解決してから、新しい記事を始めます")
        if not redo_of and conf.get("pace") == "daily" and not day_counts(base, plan)[1][a.floor]["left_today"]:
            sys.exit(f"{a.floor} は今日の着手上限に達しています")
        if conf.get("publish_mode") == "draft_only":
            a.publish_mode = "draft_only"
        if conf.get("assets") == "no_official":
            a.assets = "no_official"
        if conf.get("review_level") == "full" or (not conf.get("review_level") and conf.get("mode") in ("asp_focused", "asp_broad")):
            a.review_level = "full"
            a.supervise = "on"
    if URL.match(text_of(a.site)) and category_count(base, a.floor, a.site) == 0:
        sys.exit(f"作業票を作りません：{a.floor}\n{CATEGORY_STOP}\nカテゴリーを作ったら、もう一度 start を実行します。")
    floor = re.sub(r"[^A-Za-z0-9_-]", "-", a.floor)[:24]
    d = base / (f"{datetime.now(timezone.utc):%Y%m%d}-{floor}-{key}" + (f"-r{datetime.now(timezone.utc):%H%M%S}" if redo_of else ""))
    d.mkdir()
    job = {"schema_version": 1, "job_id": d.name, "floor_id": a.floor, "site_url": a.site or "", "keyword": a.keyword.strip(),
           "review_level": a.review_level, "supervision": "on" if a.supervise == "on" or a.review_level == "full" else "off",
           "publish_mode": a.publish_mode, "assets": a.assets, "stage": "research", "state": "working",
           "created_at": now(), "updated_at": now(), "attempts": {s: 0 for s in STAGES}, "passes": []}
    size = re.fullmatch(r"(\d{3,4})x(\d{3,4})", a.body_size or "")
    if size:
        job["body_size"] = [int(size.group(1)), int(size.group(2))]
    if isinstance(conf, dict) and isinstance(conf.get("talk"), dict) and text_of(conf["talk"].get("reader")) and text_of(conf["talk"].get("guide")):
        job["talk"] = dict(conf["talk"])
    if redo_of:
        job["redo_of"] = redo_of
        old = load_job(redo_of)
        for key, strict in (("publish_mode", "draft_only"), ("assets", "no_official"), ("review_level", "full"), ("supervision", "on")):
            if old.get(key) == strict:
                job[key] = strict
    seed(job, d, "research")
    log(job, "start", "research")
    reuse = ""
    if redo_of and a.reuse_research:
        names = ("research.json", "research_db.md", "conclusion.md")
        for name in names:
            if (Path(redo_of) / name).is_file():
                (d / name).write_bytes((Path(redo_of) / name).read_bytes())
        found, flags, summary, files = check_research(job, d)
        if found and all(e.startswith("答えの記録：") for e in found):
            reuse = "前回のリサーチを引き継ぎました。足りないのは、答えの記録（research.json の answer と、situations の各行の answer）だけです。調べ直さず、書き足して、リサーチの工程をもう一度提出してください。"
        elif found:
            for name in names:
                (d / name).unlink(missing_ok=True)
            seed(job, d, "research")
            reuse = f"前回のリサーチは今の基準を満たしていないため、引き継げません（{found[0][:90]}）。リサーチからやり直します。"
        else:
            old = json.loads((Path(redo_of) / "job.json").read_text(encoding="utf-8"))
            before = next((p for p in reversed(old.get("passes", [])) if p["stage"] == "research" and not p.get("superseded")), {})
            entry = {"stage": "research", "at": now(), "run_id": before.get("run_id") or "reuse", "agent_id": before.get("agent_id", ""), "summary": summary,
                     "flags": flags + ["前回のリサーチを引き継ぎ"], "files": {n: sha(d / n) for n in files if (d / n).is_file()}, "inputs": {}}
            if before.get("supervisor"):
                entry["supervisor"] = before["supervisor"]
            job["passes"].append(entry)
            job["stage"] = "write"
            log(job, "pass", "research", run_id=entry["run_id"], flags=entry["flags"], line=research_line(job))
            seed(job, d, "write")
            reuse = "前回のリサーチを引き継ぎ、執筆からやり直します。公式の案内が前回から変わっていないかだけ、書く前に確かめてください。"
    write_json(d / "job.json", job)
    print(f"作業票の版：{BUILD}　｜　上司の確認：{'あり' if supervised(job) else 'なし'}")
    if reuse:
        print(reuse)
    if redo_of:
        was = json_file(Path(redo_of) / "job.json", {}).get("recovered")
        if isinstance(was, dict) and text_of(was.get("url")):
            print(f"前回の記事は、公開だけを確かめて記録したものです（{was['url']}）。前回の調査や投稿IDの記録はないので、投稿IDは、この公開URLの投稿を接続先で探して確かめます。")
        print(f"作り直し：前回の作業票は {redo_of}。" + ("" if job["stage"] == "write" else "リサーチからやり直し、") + "公開したまま進めます。投稿を下書きに戻しません・新しい投稿を作りません・URL（スラッグ）を変えません。"
              "検品は、WordPressに書く前に、手元の最終の本文（article_final.html）で行い、合格したあとの公開の工程で、公開中の本文を一度で上書きします。")
    print(brief(job, d))
    print("\n" + write_board(base, a.board_dir))
    return 0


def cmd_next(a):
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    run = text_of(getattr(a, "run_id", None))
    live = job["stage"] != "done" and job["state"] != "held"
    note = ""
    if live:
        fill_site(job, d)
    if live and run:
        events = job.get("events") or []
        last = next((e for e in reversed(events) if e.get("stage") == job["stage"] and e.get("kind") not in ("take", "begin", "permit", "site")), None)
        role = "supervisor" if last and last.get("kind") == "review_wait" else ""
        blocked = operation_blocked(d.parent, job["floor_id"], job.get("site_url"), "review" if role else job["stage"])
        routes = load_connections(d.parent).get(job["floor_id"], [])
        redo = bool(job.get("redo_of")) and not role and job["stage"] in ("draft", "publish")
        if redo:
            blocked = redo_wait(job, d, job["stage"], blocked, routes)
        if blocked and not job.get("pending_publish"):
            sys.exit(f"{blocked} のため、対象の工程を受け取りません")
        if job["stage"] in ("draft", "publish"):
            if job["stage"] == "publish" and job.get("publish_mode") == "draft_only":
                sys.exit("下書き限定の作業票です。公開しません")
            if not job.get("pending_publish") and not redo:
                why = route_problem(job, routes, job["stage"], d.parent)
                if why:
                    sys.exit(why)
            if job.get("pending_publish"):
                try:
                    due = datetime.fromisoformat(job["pending_publish"].get("scheduled_for", "").replace("Z", "+00:00"))
                    if due > datetime.now(timezone.utc):
                        sys.exit("確認は予約時刻の後です。公開や予約の操作を再送しません")
                except (TypeError, ValueError, AttributeError):
                    sys.exit("予約時刻を確認してください。公開や予約の操作を再送しません")
            for other, folder in all_jobs(d.parent):
                held_by = current_take(other) if folder != d and other["floor_id"] == job["floor_id"] and other["stage"] in ("draft", "publish") else None
                if held_by and stalled_take(other, folder, other["stage"], held_by) and minutes_since(held_by.get("at")) >= LANE_IDLE:
                    continue    # 受け取ったまま長く止まっている票は、別の記事のWordPress操作を止めない（その票は today の［引き継ぎ］で立て直す）
                if held_by:
                    sys.exit(f"同じサイトのWordPress作業が進行中です。先に {folder.name} を確認してください")
        previous = getattr(a, "takeover_from", "").strip()
        if role and (previous or (current_take(job) or {}).get("run_id") == run):
            sys.exit("制作担当と別の実行で確認してください。確認担当の交代は submit --worker-id <制作担当ID> --takeover-from <旧確認担当ID> を使います")
        ended, early = text_of(getattr(a, "prev_ended", "")).strip(), False
        if previous and ended:
            # 担当の実行環境が読み取り専用などで、何も保存できずに終わったとき。時間の目安（工程ごとに15〜60分）を待つと、その間その記事が止まる
            if job["stage"] in ("draft", "publish"):
                sys.exit("下書き・公開の工程は、外への操作が残っているかもしれないので、時間の目安を待ってから引き継ぎます")
            if len(ended) < 8:
                sys.exit("--prev-ended には、前の実行が終了した理由を具体的に書いてください（例：担当の実行環境が読み取り専用で、保存できずに終了した）")
            took = current_take(job, role)
            if took and took.get("run_id") == previous and saved_since(d, took.get("at")) and last_save_minutes(d) < EARLY_QUIET:
                sys.exit(f"前の実行は、受け取ったあとに成果物を保存しています（最後の保存から{last_save_minutes(d)}分）。まだ動いているかもしれません。"
                         f"前の実行の終了を確かめ、保存が{EARLY_QUIET}分以上止まってから、同じコマンドで引き継いでください（保存したファイルは残るので、続きから進めます）")
            early = True
        gone = current_take(job) if not role and not previous else None
        if gone and gone.get("run_id") != run and minutes_since(gone.get("at")) >= AUTO_TAKEOVER and stalled_take(job, d, job["stage"], gone):
            previous = text_of(gone.get("run_id"))   # 前の担当が動いているかは確かめられない。長く止まっていれば、動いていないと決めて引き継ぐ
        if check_take(job, run, role, previous, early):
            log(job, "take", job["stage"], run_id=run, role=role, replaces=previous, model=text_of(getattr(a, "model", ""))[:60], **({"prev_ended": ended[:200]} if early else {}))
            job["updated_at"] = now()
            write_json(d / "job.json", job)
        note = f"\n受け取りを記録しました（実行 {run}）。着手は、このフォルダの保存ファイルが動いた時刻から自動で読み取ります。"
    elif live:
        note = "\n※ 受け取りは未記録です。担当自身が --run-id <自分の実行ID> を付けて next を実行すると、受け取りとして記録されます。"
    print(brief(job, d) + note)
    if live and run:
        print("\n" + write_board(d.parent))
    return 0


def handover_review(job, d, run, worker, previous):
    """確認中の工程でのみ、前確認者の停止を確認後に担当交代する。"""
    stage = job["stage"]
    maker = current_take(job)
    if (not worker or not maker or maker["run_id"] != worker or worker in (run,previous)
            or run == previous or not supervised(job) or stage not in SUPERVISED
            or operation_blocked(d.parent, job["floor_id"], job.get("site_url"), "review")):
        sys.exit("確認の引き継ぎには別の実行IDと元の制作担当の記録が必要です")
    if not check_take(job, run, "supervisor", previous):
        sys.exit("確認担当は交代済みです。再度引き継がず現在の記録を確認してください")
    # 前任の回答を通さない。調査・本文・画像・既存の確認履歴は保持する。
    f = d / "reviews" / f"{stage}.json"
    if f.exists():
        f.rename(f.with_name(f"{stage}-handover-{os.urandom(8).hex()}.json"))
    log(job, "take", stage, run_id=run, role="supervisor", replaces=previous)
    job["updated_at"] = now()
    write_json(d / "job.json", job)


def cmd_submit(a):
    code = submit(a)
    print("\n" + write_board(Path(a.job).expanduser().resolve().parent))
    return code


def note_begin(job, d):
    hand = handoff(job, d)
    if hand["begun_at"] and not any(e.get("kind") == "begin" and e.get("stage") == job["stage"] and e.get("at", "") >= hand["opened_at"] for e in job.get("events", [])):
        log(job, "begin", job["stage"])
        job["events"][-1]["at"] = hand["begun_at"]


def submit(a):
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    if job["stage"] == "done" or job["state"] == "held":
        print(brief(job, d))
        return 0 if job["stage"] == "done" else 1
    run_id = a.run_id.strip()
    if not run_id:
        sys.exit("--run-id に、この実行を区別できるIDを指定してください")
    stage = job["stage"]
    previous = getattr(a, "takeover_from", "").strip()
    if previous:
        handover_review(job, d, run_id, a.worker_id.strip(), previous)
    check_submitter(job, run_id, a.worker_id.strip())
    note_begin(job, d)
    job["attempts"][stage] += 1
    errors = []
    # 合格済みの成果物が後から変わっていないかを確かめる
    for p in job["passes"]:
        if p.get("superseded") or p["stage"] not in PRODUCTION or p["stage"] == stage:
            continue
        changed = [n for n, digest in p["files"].items() if not (d / n).is_file() or sha(d / n) != digest]
        if changed:
            again, _, _, files = CHECKS[p["stage"]](job, d)
            if again:
                errors.append(f"合格済みの工程「{LABELS[p['stage']]}」の成果物（{'、'.join(changed)}）が変わり、基準を満たさなくなっています：{again[0]}")
            else:
                p["files"] = {n: sha(d / n) for n in files if (d / n).is_file()}
                p["revalidated_at"] = now()
    found, flags, summary, files = CHECKS[stage](job, d, run_id)
    errors += found
    came = next((b for b in reversed(job.get("backs", [])) if b.get("to") == stage and not b.get("cleared")), None)
    if came and came.get("basis") and all((d / n).is_file() and sha(d / n) == digest for n, digest in came["basis"].items()):
        errors.append(f"工程を戻した理由（{came['reason'][:80]}）が、成果物（{'、'.join(came['basis'])}）に反映されていません。直してから、もう一度 submit してください")
    source, output = INPUTS.get(stage, (None, None))
    inputs = {source: sha(d / source)} if source and (d / source).is_file() else {}
    old = next((p for p in reversed(job["passes"]) if p["stage"] == stage and p.get("superseded")), None)
    if old and inputs and old.get("inputs") and old["inputs"] != inputs and (d / output).is_file() and old["files"].get(output) == sha(d / output):
        errors.append(f"前の工程の成果物（{source}）が変わっています。その変更を {output} に反映してから、もう一度 submit してください")
    job["updated_at"] = now()
    review = None
    if not errors and supervised(job) and stage in SUPERVISED:
        basis = {n: sha(d / n) for n in files if (d / n).is_file()}
        last = next((r for r in reversed(job.get("returns", [])) if r["stage"] == stage), None)
        if last and last.get("basis") == basis and last.get("build") == BUILD:
            errors.append("上司の差し戻しのあと、成果物が変わっていません。指摘を直してから、もう一度 submit してください：" + "／".join(last["reasons"]))
        else:
            state, found, review = check_supervisor(job, d, stage, run_id, a.worker_id, basis)
            if state == "pending":
                job["attempts"][stage] -= 1
                waits = [e for e in job.get("events", []) if e.get("stage") == stage and e.get("kind") in ("review_wait", "pass", "fail", "review_return")]
                if not (waits and waits[-1]["kind"] == "review_wait"):
                    log(job, "review_wait", stage, run_id=run_id, worker_run_id=a.worker_id.strip(), line=f"上司が確かめる対象 {review['items'] + review['questions']}項目")
                elif run_id != text_of(waits[-1].get("run_id")) and not any(e.get("kind") == "take" and e.get("role") == "supervisor" and e.get("run_id") == run_id
                                                                          and e.get("stage") == stage and e.get("at", "") >= waits[-1]["at"] for e in job["events"]):
                    log(job, "take", stage, run_id=run_id, role="supervisor")  # 確かめる係が受け取った
                write_json(d / "job.json", job)
                line = research_line({"passes": [{"stage": "research", "summary": summary, "flags": flags}]}) if stage == "research" else ""
                print(supervisor_request(job, d, stage, review, line))
                return 2
            if state == "return":
                returns = job.setdefault("returns", [])
                (d / "reviews" / f"{stage}.json").replace(d / "reviews" / f"{stage}-returned-{len(returns) + 1}.json")
                returns.append({"stage": stage, "at": now(), "run_id": run_id, "worker_run_id": review["worker_run_id"], "reasons": review["reasons"], "basis": basis, "build": BUILD,
                                "soft": review.get("carry", [])})
                log(job, "review_return", stage, run_id=run_id, worker_run_id=review["worker_run_id"], reasons=review["reasons"])
                write_json(d / "job.json", job)
                print(f"↩ 上司の差し戻し：工程{STAGES.index(stage) + 1}/{len(STAGES)} {LABELS[stage]} をやり直します。上司は、次の指摘を言い換えずに担当へ渡します。")
                for r in review["reasons"]:
                    print("  - " + r)
                if review.get("carry"):
                    print("あわせて、仕上がりの指摘（差し戻しの理由ではない。今回直せるものは直す。残りは次の工程へ引き継がれる）")
                    for c in review["carry"]:
                        print(f"  ・{c['point']}：{c['note']}")
                print("直ったら、同じ submit をもう一度実行します。次の確認は、上の差し戻しの指摘が直ったかだけを見ます（この工程の差し戻しは1回まで。直らなかった指摘は、次の工程と検品へ引き継がれます）。")
                if job["attempts"][stage] >= 3:
                    print(f"\n同じ工程で{job['attempts'][stage]}回やり直しています。直せない場合は、基準をゆるめずに hold で保留にし、理由を書いて次の記事へ進んでください（止まらない）。")
                return 1
            errors += found
            if not errors and review["mode"] == "self":
                flags.append(f"上司の確認が、担当と同じ実行です（理由：{review['self_reason'][:40]}）")
    if errors:
        log(job, "fail", stage, run_id=run_id, worker_run_id=a.worker_id.strip(), reasons=[e[:300] for e in errors[:8]])
        write_json(d / "job.json", job)
        print(f"✗ 工程{STAGES.index(stage) + 1}/{len(STAGES)} {LABELS[stage]}：不合格（{len(errors)}件）。次の工程へは進めません。")
        for e in errors:
            print("  - " + e)
        if supervised(job) and stage in PRODUCTION and review is None:
            print("上司は、この不足の一覧を言い換えずに担当へ渡します。")
        if job["attempts"][stage] >= 3:
            print(f"\n同じ工程で{job['attempts'][stage]}回不合格です。直せない場合は、基準をゆるめずに hold で保留にし、理由を書いて次の記事へ進んでください（止まらない）。")
        return 1
    entry = {"stage": stage, "at": now(), "run_id": run_id, "agent_id": a.agent_id or "", "summary": summary, "flags": flags,
             "files": {n: sha(d / n) for n in files if (d / n).is_file()}, "inputs": inputs}
    if stage == "publish" and summary.get("status") == "future":
        if job.get("pending_publish") != summary:
            entry["superseded"] = True
            job["passes"].append(entry)
            job["pending_publish"] = summary
            log(job, "scheduled", stage, run_id=run_id, line="予約済み。予定日時後に同じ投稿の公開状態を照合")
            write_json(d / "job.json", job)
        print("予約済み。公開確認待ちです。公開・予約を再送しません。")
        return 0
    if stage == "publish":
        job.pop("pending_publish", None)
    if stage == "inspect":
        entry["article_sha256"] = sha(d / "article_final.html")
    if review is not None:
        entry["supervisor"] = {k: v for k, v in review.items() if k != "plan"}
        # 上司の指摘を引き継ぐ：仕上がりの指摘（1回目の差し戻しのときの分も）と、2回目の確認で直っていなかった指摘
        went = round_return(job, stage)
        notes = (rows(went[1].get("soft")) if went else []) + rows(review.get("carry"))
        answers = {text_of(q.get("id")): q.get("answer") for q in rows(json_file(d / "reviews" / f"{stage}.json", {}).get("questions"))}
        if answers.get("carried") is True:
            for c in open_carry(job, stage):
                c["done_at"] = now()   # 前の工程から引き継いだ指摘は、この工程で直ったと上司が確かめた
        set_carry(job, stage, notes)
        if notes:
            flags.append(f"上司の指摘{len(notes)}件を、{LABELS[CARRY_TO[stage]]}と検品へ引き継ぎ（{'・'.join(dict.fromkeys(n['point'] for n in notes))[:80]}）")
    job["passes"].append(entry)
    if came:
        came["cleared"] = True
    if stage == "inspect" and summary.get("verdict") == "return":
        back = summary["return_to"]
        for p in job["passes"]:
            if p["stage"] in STAGES[STAGES.index(back):] and p is not entry:
                p["superseded"] = True
        entry["superseded"] = True
        job["stage"] = back
        drop_carry(job, back)
        log(job, "inspect_return", "inspect", run_id=run_id, back=back, reasons=summary["reasons"])
        (d / "inspection.json").replace(d / f"inspection-returned-{len(job['passes'])}.json")
        write_json(d / "job.json", job)
        print(f"↩ 検品で差し戻し：工程「{LABELS[back]}」からやり直します。指摘：" + "／".join(summary["reasons"]) + "\n")
        print(brief(job, d))
        return 0
    log(job, "pass", stage, run_id=run_id, worker_run_id=(review or {}).get("worker_run_id") or a.worker_id.strip(), flags=flags,
        line=research_line(job) if stage == "research" else "",
        supervisor=f"上司の確認 {review['items'] + review['questions']}項目（{'担当と別の実行' if review['mode'] == 'separate' else '担当と同じ実行'}）" if review else "")
    if stage == "write":
        try:
            extra = [text_of(k) for k in json.loads((d / "meta.json").read_text(encoding="utf-8")).get("spinoffs", []) if text_of(k)]
            with locked(d.parent):
                plan = load_plan(d.parent)
                site = plan["sites"].get(job["floor_id"])
                new = [k for k in dict.fromkeys(extra) if site is not None and k not in site.get("keywords", []) and k != job["keyword"]]
                if new:
                    site.setdefault("keywords", []).extend(new)
                    write_json(d.parent / "plan.json", plan)
            if new:
                print("  別の記事にするキーワードを、ノルマ表に足しました：" + "、".join(new))
        except (OSError, ValueError, AttributeError, TypeError):
            pass
    last = STAGES.index(stage) == len(STAGES) - 1 or (stage == "inspect" and job.get("publish_mode") == "draft_only")
    if last:
        log(job, "done", stage)
        job["stage"], job["state"] = "done", "done" if stage == "publish" else "done_draft"
    else:
        job["stage"] = STAGES[STAGES.index(stage) + 1]
        seed(job, d, job["stage"])
    write_json(d / "job.json", job)
    print(f"✓ 工程{STAGES.index(stage) + 1}/{len(STAGES)} {LABELS[stage]}：合格")
    if stage == "research":
        print("  " + research_line(job) + "\n  この1行を、1日のまとめと台帳に書きます。")
    if review is not None:
        print(f"  上司の確認：{review['items'] + review['questions']}項目（" + ("担当と別の実行" if review["mode"] == "separate" else "担当と同じ実行") + "）")
    for fl in flags:
        print("  ・注意：" + fl)
    print()
    print("この記事は完了です。次の記事の作業票を start で作ってください。\n" + status_line(job) if last else brief(job, d))
    return 0


def category_notes(pairs):
    """合うカテゴリーがなくて足したもの（wordpress.json の category_added）。本人の返事を待たずに足すかわりに、まとめで必ず見えるようにする。"""
    out = []
    for job, d in pairs:
        made = json_file(Path(d) / "wordpress.json", {}).get("category_added")
        for row in made if isinstance(made, list) else [made] if made else []:
            name = text_of(row.get("name") if isinstance(row, dict) else row)
            slug = text_of(row.get("slug")) if isinstance(row, dict) else ""
            note = f"{job['floor_id']}「{name[:30]}」" + (f"（{slug[:40]}）" if slug else "")
            if name and note not in out:
                out.append(note)
    return out


def cmd_status(a):
    if a.open:
        me, found = f"python3 {Path(__file__).resolve()}", []
        for p in sorted(Path(a.jobs_dir).expanduser().resolve().glob("*/job.json")):
            j = load_job(p.parent)
            if j["stage"] != "done" and j["state"] != "held":
                found.append((("redo", "review", "working").index(article_view(j)["status"]), j["updated_at"], j, p.parent))
        found.sort(key=lambda x: (x[0], x[1]))
        if not found:
            print("途中の作業票はありません。次の記事の作業票を start で作ってください。")
            return 0
        print(f"途中の作業票：{len(found)}件。新しい記事を始める前に、上から順に進めます（やり直し中 → 上司の確認待ち → 受け取り待ち → 未着手 → 作業中）。")
        for _, _, j, d in found:
            print(status_line(j, d))
            print("\n".join(task_lines(j, d, me)[1]))
        print(HANDOFF_NOTE)
        print(agent_note(load_plan(Path(a.jobs_dir).expanduser().resolve())))
        return 0
    if a.job:
        pairs = [(load_job(Path(a.job).expanduser()), Path(a.job).expanduser())]
    else:
        pairs = [(load_job(p.parent), p.parent) for p in sorted(Path(a.jobs_dir).expanduser().glob("*/job.json"))]
        if a.since:
            pairs = [x for x in pairs if day_of(x[0]["updated_at"]) >= a.since]   # 日付は日本時間（0時〜9時に動いた作業票を、前の日に数えない）
    jobs = [j for j, _ in pairs]
    if a.json:
        print(json.dumps([{"job_id": j["job_id"], "floor_id": j["floor_id"], "keyword": j["keyword"], "stage": j["stage"], "state": j["state"],
                           "research": research_line(j), "supervisor": supervisor_note(j), "updated_at": j["updated_at"]} for j in jobs], ensure_ascii=False, indent=2))
    else:
        print("\n".join(status_line(j) for j in jobs) or "作業票はありません")
        added = category_notes(pairs)
        if added:
            print("足したカテゴリー（1日のまとめに載せる。本人が違う名前を望んだら、あとから直す）：" + "、".join(added))
    return 0


def cmd_hold(a):
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    if job["stage"] == "done" or job.get("hold_kind") in ("owner", "dropped"):
        sys.exit("完了・本人待ち・見送りの状態を保留で上書きしません")
    if len(a.reason.strip()) < 8:
        sys.exit("--reason に、保留にする理由と次に確かめることを書いてください")
    if a.kind == "owner" and SETTLED.search(a.reason):
        sys.exit("この理由では、本人待ちにできません（決まりで答えが出ています）。" + SETTLED_NOTE + "保留にせず、そのまま進めてください")
    if job["stage"] == "images" and SETTLED_IMAGE.search(a.reason) and not re.search(r"保存でき|受け取れ|上限|使えな|エラー|落ち", a.reason):
        sys.exit("この理由では、保留にできません。" + IMAGE_NOTE + "画像の道具そのものが使えない・ファイルを保存できないときだけ、その事実を理由に書いて保留にします")
    job.update(state="held", hold_kind=a.kind, hold_reason=a.reason.strip(), held_at=now(), updated_at=now())
    job.pop("drop_kind", None)
    log(job, "hold", reasons=[a.reason.strip()], hold_kind=a.kind)
    write_json(d / "job.json", job)
    print(("保留にしました（本人待ち）。本人にしかできない操作・判断を、社長室へ1件にまとめて出します。" if a.kind == "owner"
           else "保留にしました（次の起動で見直す）。本人の指示は待ちません。次の起動の today に出るので、理由が解消できれば resume、作らないと決めたら drop にします。")
          + "この記事は公開せず、次の記事へ進みます。\n" + status_line(job))
    print("\n" + write_board(d.parent))
    return 0


def wants_shots(job, d):
    """この記事で、公式画面のスクリーンショットを撮る仕事が残っているか。"""
    if job.get("assets") == "no_official" or job["stage"] not in ("write", "finish", "images") or job["state"] == "held":
        return False
    if isinstance(job.get("sides"), dict) and job["sides"].get("shots"):
        return False
    return not (job["stage"] == "images" and any((Path(d) / "images").glob("shot-*")))  # 画像の工程で、もう撮ってあるものは撮り直さない


def shots_running(job):
    """撮る係が受け取ってからの分。受け取っていなければ None。"""
    take = current_take(job, "shots")
    return minutes_since(take["at"]) if take and take["kind"] == "side_take" else None


def minutes_since(value):
    try:
        return max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(value)).total_seconds() // 60))
    except (TypeError, ValueError):
        return 0


# 通販サイト・比較サイト。そこに並んでいる商品の画像を、ページから撮らない・保存しない（そのサイト自体がテーマの記事は別）。APIが返した画像は使ってよい
SHOP_SITES = {
    "楽天市場": (("item.rakuten.co.jp", "www.rakuten.co.jp", "search.rakuten.co.jp", "product.rakuten.co.jp", "books.rakuten.co.jp", "biccamera.rakuten.co.jp", "brandavenue.rakuten.co.jp", "thumbnail.image.rakuten.co.jp", "image.rakuten.co.jp"), ("楽天", "rakuten")),
    "Amazon": (("amazon.co.jp", "amazon.com", "amzn.to", "amzn.asia", "media-amazon.com", "ssl-images-amazon.com"), ("amazon", "アマゾン", "プライム", "kindle", "audible", "fire tv", "fire hd", "echo", "alexa", "アレクサ")),
    "Yahoo!ショッピング": (("shopping.yahoo.co.jp", "paypaymall.yahoo.co.jp", "shopping.c.yimg.jp", "item-shopping.c.yimg.jp"), ("yahoo", "ヤフー", "paypay")),
    "価格.com": (("kakaku.com", "kakaku.k-img.com"), ("価格.com", "価格コム", "kakaku")),
    "Qoo10": (("qoo10.jp",), ("qoo10", "キューテン")),
    "au PAY マーケット": (("wowma.jp",), ("au pay", "wowma")),
    "メルカリ": (("mercari.com",), ("メルカリ", "mercari")),
}
MATERIAL_KINDS = ("product", "logo")
MATERIAL_AREA = 3000   # 商品写真・ロゴの最小の大きさ（例：100×30）。ページのスクリーンショットほどの大きさは求めない


def shop_site(job, url):
    """このURLが、通販サイト・比較サイトのページ（または、その画像置き場）なら、サイト名を返す。そのサイト自体がテーマの記事では返さない。"""
    host = host_of(url)
    words = (text_of(job.get("keyword")) + " " + text_of(job.get("main_term"))).lower()
    for name, (hosts, own) in SHOP_SITES.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return "" if any(w in words for w in own) else name
    return ""


def shop_error(job, rel, url):
    name = shop_site(job, url)
    return (f"{rel}：{name}のページから取った画像は使えません（通販サイト・比較サイトのページからは、撮らない・保存しない）。"
            "公式サイト（メーカー・ブランド・提供元）のページから取り直してください。APIが返した画像なら、materials に via を api、api にAPIの名前を書けば使えます") if name else ""


def check_materials(job, d, data):
    """商品写真・ロゴ（公式サイトのスクリーンショットか、APIの画像）。画像生成の素材にも、本文や表にそのまま載せるのにも使える。"""
    errors, files = [], []
    for m in rows(data.get("materials")):
        rel = text_of(m.get("file"))
        if not rel and not is_url(m.get("source_url")):
            continue    # ひな形の空行
        target = (d / rel).resolve()
        via = text_of(m.get("via"))
        if text_of(m.get("kind")) not in MATERIAL_KINDS:
            errors.append(f"素材 {rel or '（file が空）'}：kind に product（商品写真・パッケージ）か logo（ロゴ）を書いてください")
        elif via not in ("screenshot", "api"):
            errors.append(f"素材 {rel or '（file が空）'}：via に、取得方法（screenshot＝公式サイトのページを撮った／api＝APIが返した画像）を書いてください")
        elif not is_url(m.get("source_url")):
            errors.append(f"素材 {rel or '（file が空）'}：source_url に、取得元のURL（撮ったページ、またはAPIが返した画像のURL）を書いてください")
        elif via == "api":
            if len(text_of(m.get("api"))) < 2:
                errors.append(f"素材 {rel or text_of(m.get('source_url'))[:40]}：api に、画像を返したAPIの名前（例：楽天市場API）を書いてください")
            elif rel and not (d.resolve() in target.parents and target.is_file() and image_size(target)):
                errors.append(f"素材 {rel}：画像ファイルがありません（APIの画像をURLのまま載せるときは、file を空にする）")
            elif rel:
                files.append(rel)
        elif shop_site(job, m.get("source_url")):
            errors.append("素材 " + shop_error(job, rel, m.get("source_url")))
        elif not (rel and d.resolve() in target.parents and target.is_file() and image_size(target)):
            errors.append(f"素材 {rel or '（file が空）'}：画像ファイルがありません（images/mat-01.png のように、この作業票のフォルダに保存する）")
        else:
            w, h = image_size(target)
            if w * h < MATERIAL_AREA:
                errors.append(f"素材 {rel} は小さすぎます（{w}×{h}）。商品やロゴの形が分かる大きさで撮ってください")
            else:
                files.append(rel)
    return errors, files


def check_shots(job, d):
    errors, files = [], []
    data = json_file(d / "shots.json", {})
    if data.get("is_template") is not False:
        return ["shots.json を記入し、is_template を false にしてください"], files
    for shot in rows(data.get("shots")):
        rel = text_of(shot.get("file"))
        target = (d / rel).resolve()
        if not (rel and d.resolve() in target.parents and target.is_file() and image_size(target)):
            errors.append(f"{rel or '（file が空）'}：画像ファイルがありません（images/shot-01.png のように、この作業票のフォルダに保存する）")
        elif not is_url(shot.get("source_url")):
            errors.append(f"{rel}：source_url に、撮ったページのURLを書いてください")
        elif shop_site(job, shot.get("source_url")):
            errors.append(shop_error(job, rel, shot.get("source_url")))
        elif len(text_of(shot.get("shows"))) < 6:
            errors.append(f"{rel}：shows に、何の画面で、読者に何を見せるかを書いてください")
        else:
            w, h = image_size(target)
            if w * h < SHOT_AREA:
                errors.append(f"{rel} は小さすぎます（{w}×{h}）。ボタンや1行だけを切り抜かず、どのページのどこにあるかが分かる範囲（目安：横600×縦340以上）で撮ってください")
            elif target.stat().st_size < w * h * 0.035:
                errors.append(f"{rel} は、ほとんどが余白です。見せたい所が大きく写るように切り出してください")
            else:
                files.append(rel)
    if not files and not errors and not shortfall_ok(data.get("shortfall"), True):
        errors.append("スクリーンショットが1枚もありません。撮れないときは、shortfall に理由（reason）と試した方法を2つ以上（tried）書けば進めます（止まらない）")
    return errors, files


def carry_shots(d):
    """撮る係が撮ったものを、画像の工程の記録（まだひな形のとき）へ写す。"""
    shots, images = json_file(d / "shots.json", {}), json_file(d / "images.json", {})
    if images.get("is_template") is not True or shots.get("is_template") is not False:
        return
    listed = [{"file": text_of(x.get("file")), "source_url": text_of(x.get("source_url")), "used_in": "", "shows": text_of(x.get("shows"))} for x in rows(shots.get("shots")) if text_of(x.get("file"))]
    if listed:
        images["screenshots"] = listed
        if isinstance(images.get("hero"), dict):
            images["hero"]["inputs"] = [listed[0]["file"]]
    elif shortfall_ok(shots.get("shortfall"), True):
        images["screenshots"], images["screenshot_shortfall"] = [], shots["shortfall"]
    write_json(d / "images.json", images)


def cmd_shots(a):
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    me, run = f"python3 {Path(__file__).resolve()}", a.run_id.strip()
    if job["stage"] == "done" or job["state"] == "held":
        print("この作業票は、完了か保留です。スクリーンショットは撮りません。")
        return 0
    if job.get("assets") == "no_official":
        print("このサイトは「公式素材を使わない」設定です。スクリーンショットは撮りません。")
        return 0
    if not any(p["stage"] == "research" and not p.get("superseded") for p in job["passes"]):
        sys.exit("リサーチが合格してから実行してください（撮るページは、リサーチの記録から決めます）")
    if not run:
        sys.exit("--run-id に、この実行を区別できるIDを指定してください")
    active = current_take(job, "shots")
    if not a.submit and operation_blocked(d.parent, job["floor_id"], job.get("site_url"), "shots"):
        sys.exit("撮影の障害が記録されているため、対象の撮影を受け取りません")
    if a.submit:
        if not active or active["run_id"] != run:
            sys.exit("撮る係の実行IDが現在の担当と一致しません。重ねて提出しません")
        errors, files = check_shots(job, d)
        if errors:
            log(job, "side_fail", "shots", run_id=run, reasons=[e[:300] for e in errors[:8]])
            write_json(d / "job.json", job)
            print(f"✗ スクリーンショット：不合格（{len(errors)}件）")
            for e in errors:
                print("  - " + e)
            return 1
        job.setdefault("sides", {})["shots"] = {"at": now(), "run_id": run, "files": files}
        log(job, "side_pass", "shots", run_id=run, line=f"スクリーンショット {len(files)}枚" if files else "スクリーンショットなし（理由を記録）")
        job["updated_at"] = now()
        write_json(d / "job.json", job)
        carry_shots(d)
        print(f"✓ スクリーンショット：{len(files)}枚そろいました。" if files else "✓ スクリーンショットは撮れませんでした（理由を記録）。画像の工程は、スクリーンショットなしの型で進みます。")
        print("運営Dot本体へ「スクリーンショットを撮り終えた」とだけ返す。\n\n" + write_board(d.parent))
        return 0
    previous = getattr(a, "takeover_from", "").strip()
    gone = current_take(job, "shots") if not previous and not a.submit else None
    if gone and gone.get("run_id") != run and minutes_since(gone.get("at")) >= AUTO_TAKEOVER and stalled_take(job, d, "shots", gone):
        previous = text_of(gone.get("run_id"))
    taking = check_take(job, run, "shots", previous)
    if not (d / "shots.json").exists():
        write_json(d / "shots.json", {"is_template": True, "shots": [{"file": "images/shot-01.png", "source_url": "", "shows": "何の画面で、読者に何を見せるか"}],
                                      "shortfall": {"reason": "", "tried": []}})
    if taking:
        log(job, "side_take", "shots", run_id=run, replaces=previous, model=text_of(a.model)[:60])
        write_json(d / "job.json", job)
    res = json_file(d / "research.json", {})
    urls = list(dict.fromkeys([text_of(o.get("url")) for o in rows(res.get("official")) if is_url(o.get("url"))]
                              + [text_of(f.get("source_url")) for f in rows(res.get("facts")) if f.get("class") == "official" and is_url(f.get("source_url"))]))
    print(f"""■ スクリーンショット（撮る係）　｜　キーワード：{job['keyword']}　｜　作業票：{d}
書く係の執筆と同時に進める仕事。本文は書かない・読まない。目安は{TIME_LIMIT['shots']}分。

撮るもの
  公式ページの画面のうち、読者に見せると一目で分かるもの（答えの根拠になる画面、手続きの各画面、料金表・条件の表）。
  写真・キービジュアル・商品写真・アプリの画面を優先する。文章だけの画面は撮らない（文章で伝わる内容は、本文に書く）。
  公式サイトのほか、その会社のプレスリリース（PR TIMESなど）と、公式アプリのストアページ（App Store・Google Play）も探す。
  リサーチで開いた公式ページ（{d}/research.json の official と facts）から選ぶ：
""" + "\n".join("    " + u for u in urls[:10]) + ("" if urls else "    （記録に公式ページのURLがありません。research.json の answer と facts の出典から探す）") + f"""

守ること
  ・ボタンや1行だけを切り抜かない。どのページのどこにあるかが分かる範囲で撮る（目安：横600×縦340以上）。余白だらけにしない。
  ・アイキャッチに使う1枚（答えが一番よく分かる画面）を、必ず入れる。手順の記事は、手順の順に撮る。
  ・撮ったうち2枚以上は、本文にもそのまま載せる（読者に、本物の公式の絵を見せる。文章の切り抜きは数えない）。キャラクター・実在の人物が写った公式の画像も、撮ってよい（そのまま載せる）。その見出しの答えが写っている画面（料金表・条件の表・手続きの画面・キャンペーンの案内）を、
    本文にそのまま載せる分は、公式ページをスマホの幅（横390px前後）・表示倍率2倍で開いて撮る（PCの幅で撮った横長の画面は、スマホで半分以下に縮んで、文字が読めない）。
    スマホ表示のないページは、切り出す範囲の横幅を画面上で560px以内にする。画像の横幅は640px以上。撮ったあとの画像に、文字・図・別の画像を重ねない（赤枠が要るなら、撮る前にページの上で付ける）。
    ウィンドウの幅も表示倍率も指定できないブラウザでは、ページの拡大を250〜300%にして、画面をそのまま撮る（表示の幅＝ウィンドウ幅÷拡大率。画像はウィンドウ幅のまま）。撮った画像を、あとから引き伸ばさない。
    2倍でも拡大でも撮れない実行環境では、スマホ表示（横390px前後）を等倍のまま撮り、css_width に画像の横幅と同じ数を書く（横360〜639px。縦は520px以上が目安）。「2倍で撮れない」で止めない。
  ・商品写真が見つからない・取得できないページでは、公式サイトのヘッダー（最初に見える範囲。ロゴ・商品名・キービジュアルが写る所）を、PC表示とスマホ表示の両方で撮る（本人の指示。画像を理由に止めない）。
    スクリーンショットを撮る道具（ブラウザ）がない実行環境では、次のコマンドで保存する：{header_cmd(d)}
  ・商品写真・パッケージ・ロゴも撮る：公式サイト（メーカー・ブランド・提供元）のページで、商品やロゴが大きく写る範囲を撮る（画像の工程で、アイキャッチや表に使う）。
  ・楽天・Amazon・Yahoo!ショッピングなどの通販サイト、価格.comなどの比較サイトのページは撮らない（そのサイト自体がテーマの記事は別）。
  ・ログインしないと見られない画面や、個人情報が写る画面は撮らない。同意やCookieの確認が出たら、情報を渡さない側を選ぶ。
  ・ロボット確認（CAPTCHA）が出たページは、回避しない。撮れなかったページとして記録する。
  ・ブラウザを起動できない・ページを開けないとき（実行ファイルがない、ERR_EMPTY_RESPONSE、タイムアウト）は、ページのHTMLを curl か Python で取得し、
    ページにある公式の画像の原本（キービジュアル・商品写真・バナー・図・表の画像・ロゴ）を保存して、それを提出する（画面のスクリーンショットでなくてよい。
    source_url には、その画像が載っているページのURL）。保存できた原本があるのに、0枚で終わらせない。
  ・1ページに10分以上かけない。2通りの方法で撮れないページは、shortfall の tried に試した方法を書いて、次のページへ進む（止まらない）。

保存するもの
  {d}/images/shot-01.png、shot-02.png …（保存した原本は、.jpg・.webp のままでよい）
  {d}/shots.json（file・source_url＝撮ったページのURL・shows＝何の画面で、読者に何を見せるか。is_template を false に）

終わったら
  {me} shots --job {d} --run-id {run} --submit""")
    return 0


def cmd_back(a):
    """いまの工程の途中で、前の工程の成果物（根拠・本文など）に誤りを見つけたときに、その工程へ戻す。
    合格の記録は消さない。戻した工程から先の合格を「やり直し前」として残し、戻した理由をできごとに書く。"""
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    if job["stage"] == "done":
        sys.exit("完了した作業票は、工程を戻せません")
    if job["state"] == "held":
        sys.exit("保留中の作業票です。先に resume で保留を解いてから、工程を戻してください")
    cur, to, reason = job["stage"], a.to, a.reason.strip()
    if job.get("pending_publish"):
        sys.exit("予約済みのため、先に同じ投稿の公開状態を確認してください")
    if current_take(job) and current_take(job)["run_id"] != a.run_id.strip():
        sys.exit("現在の担当の実行IDと一致しないため、工程を戻しません")
    earlier = [st for st in PRODUCTION if STAGES.index(st) < STAGES.index(cur)]
    if to not in earlier:
        sys.exit(f"--to には、いまの工程（{LABELS[cur]}）より前の工程を指定してください：" + ("／".join(earlier) if earlier else "いまが最初の工程なので、戻せる工程がありません"))
    if not a.run_id.strip():
        sys.exit("--run-id に、この実行を区別できるIDを指定してください")
    if len(reason) < 20:
        sys.exit("--reason に、前の工程のどこが・どう違っていたか（何を見て分かったか）を、20字以上で具体的に書いてください")
    prior = next((p for p in reversed(job["passes"]) if p["stage"] == to and not p.get("superseded")), None)
    for p in job["passes"]:
        if p["stage"] in STAGES[STAGES.index(to):]:
            p["superseded"] = True
    job.setdefault("backs", []).append({"from": cur, "to": to, "at": now(), "run_id": a.run_id.strip(), "reason": reason, "basis": dict((prior or {}).get("files") or {})})
    job["stage"] = to
    job["updated_at"] = now()
    drop_carry(job, to)
    log(job, "self_return", cur, run_id=a.run_id.strip(), back=to, reasons=[reason])
    write_json(d / "job.json", job)
    print(f"↩ 工程を戻しました：「{LABELS[to]}」からやり直します（{LABELS[cur]}の途中で見つけた誤り：{reason}）。")
    print("合格の記録は消していません。やり直し前の合格として残り、進行ボードの記録に、戻した理由が出ます。"
          f"{LABELS[to]}の成果物を直すまで、この工程は合格になりません。そのあとの工程も、直した内容を反映してから順に submit します。\n")
    print(brief(job, d))
    print("\n" + write_board(d.parent))
    return 0


def cmd_drop(a):
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    if job.get("hold_kind") in ("owner", "dropped") or job.get("pending_publish"):
        sys.exit("本人待ち・見送り・予約中を上書きしません")
    if job["stage"] == "done":
        sys.exit("完了した作業票は、見送りにできません")
    if len(a.reason.strip()) < 8:
        sys.exit("--reason に、作らないと決めた理由を書いてください（同じ意図の記事があるなら、その記事が何に答えているか）")
    if a.kind == "duplicate" and not is_url(a.existing_url):
        sys.exit("--existing-url に、同じ検索意図に答えている既存の記事のURLを書いてください")
    job.update(state="held", hold_kind="dropped", drop_kind=a.kind, hold_reason=a.reason.strip() + (f"（既存の記事：{a.existing_url}）" if is_url(a.existing_url) else ""), held_at=now(), updated_at=now())
    log(job, "drop", reasons=[a.reason.strip()], drop_kind=a.kind)
    write_json(d / "job.json", job)
    print(f"見送りにしました（{DROP_KINDS[a.kind]}）。この記事は作りません。保留の数には入らず、本人の指示も待ちません。\n" + status_line(job))
    if a.kind == "duplicate":
        print("既存の記事が答えを担当しているので、新規にはしません。その記事を更新候補として台帳に載せます（rules/genre-keyword.md）。")
    print("\n" + write_board(d.parent))
    return 0


def cmd_permit(a):
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    if job.get("state") == "held":
        print(f"この作業票は保留中です（理由：{job.get('hold_reason', '')}）。許可証は出せません。")
        return 1
    plan = load_plan(d.parent)["sites"].get(job["floor_id"]) or {}
    if plan.get("publish_mode") == "draft_only" or operation_blocked(d.parent, job["floor_id"], job.get("site_url"), "publish"):
        print("サイトが下書き限定または停止中です。許可証は出せません。")
        return 1
    taken = current_take(job)
    if taken and taken["run_id"] != getattr(a, "run_id", "").strip():
        print("現在の公開担当の --run-id が必要です。許可証は出せません。")
        return 1
    fill_site(job, d)
    token, why, post_id = permit_token(job, d)
    if not token:
        print(f"公開の許可証を出せません：{why}")
        return 1
    (d / "permit.txt").write_text(token + "\n", encoding="utf-8")
    log(job, "permit", "publish", line=f"投稿ID {post_id}。72時間有効")
    job["updated_at"] = now()
    write_json(d / "job.json", job)
    (d / "permit_comment.txt").write_text(permit_comment(token) + "\n", encoding="utf-8")
    print(f"公開の許可証（投稿ID {post_id} 専用・72時間有効）。次の1行を、そのまま関所に渡します。\n\n{token}\n")
    print(f"付け方は3つ。使っている接続でできるものを1つ選びます。\n"
          f"付け方（どの接続でも使える）：次の1行を、投稿の本文の末尾にそのまま足して保存する。公開のときに関所が取り除くので、読者には見えません。\n\n{permit_comment(token)}\n\n"
          f"付け方（REST API）：POST <サイト>/wp-json/aio-gate/v1/permit に {{\"post_id\": {post_id}, \"token\": \"<上の1行>\"}}\n"
          f"付け方（WP-CLI）：wp aio-gate permit {post_id} <上の1行> --path=<WordPressの場所>\n付けたあと、同じ投稿を公開（または予約）します。"
          f"許可証は {d / 'permit.txt'} に、本文に足す1行は {d / 'permit_comment.txt'} にも保存しました。")
    return 0


def cmd_gate_zip(a):
    """関所（templates/wordpress/ai-office-gate.php）を、管理画面からアップロードできるプラグインZIPにする。"""
    import zipfile
    source = Path(__file__).resolve().parent.parent / "templates" / "wordpress" / "ai-office-gate.php"
    if not source.is_file():
        print(f"関所のファイルがありません：{source}")
        return 1
    out = Path(a.out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = out / "ai-office-gate.zip"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        info = zipfile.ZipInfo("ai-office-gate/ai-office-gate.php", date_time=(2026, 12, 14, 0, 0, 0))
        info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
        z.writestr(info, source.read_bytes())
    target.write_bytes(buffer.getvalue())
    version = (re.search(r"Version:\s*([0-9.]+)", source.read_text(encoding="utf-8")) or [None, "?"])[1]
    print(f"""関所のプラグインZIPを作りました（版 {version}）：{target}

入れるのは本人です（1〜2分。サーバーの知識は要りません）。このZIPを、本人がダウンロードできる形で渡してください。
  1. WordPressの管理画面で「プラグイン → 新規プラグインを追加 → プラグインのアップロード」を開く。
  2. このZIPを選び、「今すぐインストール」→「プラグインを有効化」を押す。
  3. 「ツール → AIオフィスの関所」に「動いています」と出ていれば、入っています。

本人が入れたら、rules/publish-gate.md の表の手順で、わざと止めさせて動くことを確かめます。
運営Dotは、本人の代わりに管理画面へログインして入れません。入れてもらうまでは、下書きまでで止めます。""")
    return 0


def cmd_resume(a):
    d = Path(a.job).expanduser().resolve()
    job = load_job(d)
    if job["state"] != "held" or job["stage"] == "done":
        sys.exit("保留中ではありません。現在の担当や完了記録は変更しません")
    if job.get("hold_kind") == "dropped" or job.get("drop_kind"):
        sys.exit("見送りの作業票は自動再開できません。既存記事への重複を確認してください")
    decision = getattr(a, "owner_decision", "").strip()
    if job.get("hold_kind") == "owner" and len(decision) < 8:
        sys.exit("本人待ちです。本人が回答した場合のみ --owner-decision に回答を記録してください")
    job.update(state="working", updated_at=now())
    for key in ("hold_kind", "hold_reason", "held_at"):
        job.pop(key, None)
    fill_site(job, d)
    # 票ごとの禁止や下書き限定を全体設定の変更で解除しない。
    site = load_plan(d.parent)["sites"].get(job["floor_id"])
    changed = [(k, job.get(k), strict) for k, strict in (("assets", "no_official"), ("publish_mode", "draft_only"))
               if isinstance(site, dict) and site.get(k) == strict and job.get(k) != strict]
    if job["stage"] == "publish" and (job.get("publish_mode") == "draft_only" or any(k == "publish_mode" for k, _, _ in changed)):
        sys.exit("下書き限定に変更されています。公開工程は再開しません")
    for key, _, new in changed:
        job[key] = new
    log(job, "resume", owner_decision=decision, **({"settings": {k: new for k, _, new in changed}} if changed else {}))
    write_json(d / "job.json", job)
    names = {"assets": "公式素材", "publish_mode": "公開の設定", "official_ok": "使う（本人が許可済み）", "no_official": "使わない", "auto": "公開まで", "draft_only": "下書きまで"}
    for key, old, new in changed:
        print(f"ノルマ表の今の設定に合わせました：{names[key]} {names.get(old, old)} → {names[new]}\n")
    print(brief(job, d))
    print("\n" + write_board(d.parent))
    return 0


def cmd_plan(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    if a.hints_file:
        try:
            new, old = json.loads(Path(a.hints_file).expanduser().read_text(encoding="utf-8")), {}
            if (base / "hints.json").is_file():
                old = json.loads((base / "hints.json").read_text(encoding="utf-8"))
            old.update({k: v for k, v in new.items() if isinstance(v, dict)})
            write_json(base / "hints.json", old)
            print(f"LSI・PAAを登録しました（{len(new)}キーワード。合計{len(old)}キーワード）。作業票を作るときに、リサーチのひな形へ入ります。")
        except (OSError, ValueError, AttributeError) as exc:
            print(f"LSI・PAAのファイルを読めません（キーワードごとに lsi・paa・source を書いたJSON）：{exc}")
    plan, changed = load_plan(base), False
    if a.parallel:
        plan["parallel"], changed = max(1, a.parallel), True
    for key, value in (("model", a.agent_model), ("effort", a.agent_effort)):
        if value:
            plan["agents"][key], changed = value.strip(), True
    for src in a.style_add_common or []:
        src = Path(src).expanduser()
        if src.is_file() and src.suffix.lower() in IMAGE_EXT and image_size(src):
            (base / "style" / "_common").mkdir(parents=True, exist_ok=True)
            (base / "style" / "_common" / src.name).write_bytes(src.read_bytes())
            print(f"共通のデザイン見本に登録しました：{src.name}（サイトごとの見本がないサイトで使われます）")
        else:
            print(f"見本に登録できません（PNG・JPEG・WebPの画像ファイルを指定してください）：{src}")
    for src in a.voice_add or []:
        src = Path(src).expanduser()
        if src.is_file() and src.stat().st_size >= 600:
            (base / "voice").mkdir(parents=True, exist_ok=True)
            (base / "voice" / src.name).write_bytes(src.read_bytes())
        else:
            print(f"文体見本に登録できません（読みやすいと感じた記事の本文を保存した、テキストかHTMLのファイルを指定してください）：{src}")
    for url in a.voice_url or []:
        if is_url(url) and url not in plan.setdefault("voice_urls", []):
            plan["voice_urls"].append(url)
            changed = True
    if a.floor:
        site = plan["sites"].setdefault(a.floor, {"site": "", "daily": 1, "publish_mode": "auto", "assets": "official_ok", "keywords": []})
        for src in a.style_add or []:
            src = Path(src).expanduser()
            if src.is_file() and src.suffix.lower() in IMAGE_EXT and image_size(src):
                style_dir(base, a.floor).mkdir(parents=True, exist_ok=True)
                (style_dir(base, a.floor) / src.name).write_bytes(src.read_bytes())
            else:
                print(f"見本に登録できません（PNG・JPEG・WebPの画像ファイルを指定してください）：{src}")
        if text_of(a.talk).strip().lower() == "off":
            site.pop("talk", None)
        elif text_of(a.talk).strip():
            names = [x.strip() for x in re.split(r"[,，、]", a.talk) if x.strip()]
            if len(names) != 2 or names[0] == names[1]:
                sys.exit("--talk には、読者役と案内役の名前を、カンマで区切って2つ書いてください（例：--talk \"ミナ,コウ先生\"）。やめるときは --talk off")
            site["talk"] = dict(site.get("talk") if isinstance(site.get("talk"), dict) else {}, reader=names[0], guide=names[1])
        for pair in a.talk_example or []:
            parts = [x.strip() for x in re.split(r"[|｜]", pair) if x.strip()]
            if not isinstance(site.get("talk"), dict) or len(parts) != 2:
                sys.exit("--talk-example は、--talk で読者役と案内役を決めてから、\"読者役の言葉|案内役の返事\" の形で書いてください")
            examples = [e for e in site["talk"].get("examples", []) if isinstance(e, dict)]
            site["talk"]["examples"] = (examples + [{"reader": parts[0][:200], "guide": parts[1][:300]}])[-5:]
        if text_of(a.talk_note).strip():
            if not isinstance(site.get("talk"), dict):
                sys.exit("--talk-note は、--talk で読者役と案内役を決めてから使います")
            site["talk"]["guide_note"] = text_of(a.talk_note).strip()[:300]
        if a.assets == "no_official" and site.get("assets") != "no_official" and len(text_of(a.assets_reason).strip()) < 10:
            sys.exit("「公式素材を使わない」設定にすると、画像は図解だけになり、公式ページのスクリーンショット・商品写真・ロゴが入りません。"
                     "本人がそのサイトについて「公式素材を使わない」と指示したときだけ設定します。--assets-reason に、本人の指示の文面をそのまま書いてください。"
                     "利用条件を確かめられない、という理由では設定しません（公式素材は、本人が使用を許可済みです）")
        if a.assets == "no_official":
            site["assets_reason"] = text_of(a.assets_reason).strip()[:200] or site.get("assets_reason", "")
        elif a.assets == "official_ok":
            site.pop("assets_reason", None)
        for key, value in (("site", a.site), ("daily", a.daily), ("publish_mode", a.publish_mode), ("assets", a.assets), ("body_size", a.body_size), ("pace", a.pace)):
            if value not in (None, ""):
                site[key] = value
        new = list(a.add or [])
        if a.add_file:
            new += Path(a.add_file).expanduser().read_text(encoding="utf-8").splitlines()
        site["keywords"] += [k for k in dict.fromkeys(x.strip() for x in new) if k and k not in site["keywords"]]
        changed = True
    if changed:
        write_json(base / "plan.json", plan)
    _, counts, _ = day_counts(base, plan)
    print(f"ノルマ表（サブエージェントの枠は{plan['parallel']}つ｜文体見本{len(voice_samples(base))}件｜サブエージェントは {'・推論レベル '.join(agent_spec(plan))}）")
    if not plan["sites"]:
        print("  まだサイトがありません。plan --floor <サイト名> --site <URL> --daily <1日の記事数> --add \"<キーワード>\" で登録します。")
    for floor in plan["sites"]:
        c = counts[floor]
        print(f"  {floor}｜{'1日' + str(c['daily']) + '記事まで' if c['pace'] == 'daily' else '1日' + str(c['daily']) + '記事以上（着手予定がある限り続ける）'}｜{'下書きまで' if c['publish_mode'] == 'draft_only' else '公開まで'}｜公式素材を{'使わない（画像は図解だけ。スクリーンショット・写真・ロゴなし）' if c['assets'] == 'no_official' else '使う（本人が許可済み）'}"
              + (f"｜会話形式（{plan['sites'][floor]['talk'].get('reader', '')}→{plan['sites'][floor]['talk'].get('guide', '')}）" if isinstance(plan["sites"].get(floor, {}).get("talk"), dict) else "")
              + f"｜キーワード残り{len(c['waiting'])}件｜デザイン見本{len(style_samples(base, floor))}枚｜{c['site']}")
    print("\n" + write_board(base))
    return 0


def block_applies(scope, floor, site):
    """対象なしは全体。*.example.org は配下のホストだけを指す。"""
    return not scope or scope == floor or (scope.startswith("*.") and host_of(site).endswith(scope[1:].lower()))


def dispatch_blocks(troubles, floor, site):
    """作業票外の障害が解決するまでは、該当する操作だけを配らない。"""
    blocked = {}
    for item in troubles:
        scope = text_of(item.get("block_scope", item.get("floor")))
        if not block_applies(scope, floor, site):
            continue
        op = item.get("block")
        if not op and item.get("kind") == "connection":
            # 旧記録。原因の明らかな保存失敗だけを扱う。グループは --bind で明示する。
            note = text_of(item.get("note"))
            if "画像" in note and re.search(r"ファイルは返らなかった|ファイル保存は.{0,30}未実行", note):
                op = "images"
            elif re.search(r"アイキャッチを登録できない|画像アップロードが 403", note):
                op = "media"
        if op in STAGES + ["media", "review", "shots"]:
            blocked["draft" if op == "media" else op] = "障害 " + text_of(item.get("id"))
    return blocked


def operation_blocked(base, floor, site, kind):
    """配布後、受け取りまでの間に障害が記録されていないか正本でもう一度確認。"""
    troubles = (e for e in load_office_log(base) if e.get("type") == "trouble" and not e.get("resolved_at"))
    conf = load_plan(base)["sites"].get(floor)
    if site_stopped(conf):
        return "サイト停止中"
    if kind == "publish" and (conf or {}).get("publish_mode") == "draft_only":
        return "下書き限定"
    site = (conf or {}).get("site") or site
    return dispatch_blocks(troubles, floor, site).get(kind)


def site_stopped(conf):
    return isinstance(conf, dict) and (conf.get("paused") or conf.get("stopped") or int(conf.get("daily") or 0) <= 0)


def fair_order(active):
    """工程の優先順位をサイト内で保ち、サイト間では一巡してから二番手を配る。"""
    seen, ranked = {}, []
    for row in active:
        floor = row[2]["floor_id"]
        turn = seen.get(floor, 0)
        ranked.append((turn, row))
        seen[floor] = turn + 1
    return [row for _, row in sorted(ranked, key=lambda pair: pair[0])]


def redo_new_images(job, d):
    """作り直しで、アップロードが要る画像（前回の作業票の画像と中身が違うもの）。前回のまま使う画像は数えない。"""
    data = json_file(d / "images.json", {})
    files = [text_of((data.get("hero") or {}).get("file"))] + [text_of(x.get("file")) for x in rows(data.get("body"))]
    prev = d.parent / Path(text_of(job.get("redo_of"))).name / "images"
    old = {sha(x) for x in prev.iterdir() if x.is_file()} if prev.is_dir() else set()
    return [rel for rel in files if rel and (d / rel).is_file() and sha(d / rel) not in old]


def redo_wait(job, d, kind, reason, routes):
    """公開したままの作り直し：下書きは作らない。画像のアップロードは、差し替える画像があるときだけ要る。"""
    able = lambda op: any(op in c.get("operations", []) and c.get("verified_at") for c in routes)
    if kind == "draft":
        new = redo_new_images(job, d)
        if not new:    # 本文だけの更新。下書き保存・画像入稿の障害や接続は、この記事に関係しない
            return None if text_of(reason).startswith("障害") else reason
        return reason or (None if able("media") else f"差し替える画像{len(new)}枚をアップロードできる接続を確認")
    return reason or (None if able("update") else "公開済みの本文を更新できる接続を確認")


OUTSIDE_MAX = 5      # 接続や障害の解決を待つ記事を、サイトごとにためてよい本数。これを超えたら、そのサイトの新しい記事は始めない
QUIET_MINUTES = 20   # 受け取った仕事で、保存が止まっていると見なすまでの時間
LANE_IDLE = 60       # 同じサイトで1件ずつ進める仕事（WordPress）で、先頭の票がこの分数進まなければ、後ろの票も配る
LANE_YIELD = 2       # 進まない票を飛ばして配る数の上限（同じサイトの同じ作業で）
AUTO_TAKEOVER = 120  # 受け取りからこの分数を超え、保存も止まっている仕事は、前の担当を指定しなくても、次に受け取った実行が引き継ぐ


def image_share(limit):
    """1つのサイトが、画像の制作に同時に使える枠の数（全体の半分。端数は切り上げ）。画像がたまったサイトが、ほかのサイトの枠まで使い切らないようにする。"""
    return max(1, (limit + 1) // 2)


def waits_outside(job, d, blocked, routes):
    """制作は進められるところまで終わっていて、接続や障害の解決だけを待っている記事か。制作枠には数えない。"""
    kind = job.get("stage")
    if kind == "done" or job.get("state") == "held" or job.get("pending_publish"):
        return False
    reason = blocked.get(kind)
    if kind not in ("draft", "publish"):
        return bool(reason)
    if job.get("redo_of"):
        return bool(redo_wait(job, d, kind, reason, routes))
    return bool(reason or route_problem(job, routes, kind, d.parent))


def stalled_take(job, d, kind, take):
    """受け取ったまま、時間の目安を超え、保存も止まっている仕事か。止まっていれば、新しい担当に引き継がせる。"""
    if not take or minutes_since(take.get("at")) <= TIME_LIMIT.get(kind, 30):
        return False
    try:
        files = [x for x in d.rglob("*") if x.is_file() and x.name != "job.json"]
        if kind == "shots":    # 撮る係は、書く係と同時に動く。書く係の保存で「動いている」と見なさない
            files = [x for x in files if x.name == "shots.json" or x.name.startswith("shot-")]
        newest = max((x.stat().st_mtime for x in files), default=0)
    except OSError:
        return False
    return time.time() - newest > QUIET_MINUTES * 60


def route_problem(job, routes, kind, base=None):
    if kind == "draft" and any(not any(op in c.get("operations", []) and c.get("verified_at") for c in routes) for op in ("draft", "media")):
        return "下書きと画像を保存できる接続を確認。本文だけの入稿はしない"
    if kind == "publish":
        able = [c for c in routes if "publish" in c.get("operations", []) and c.get("verified_at")]
        if job.get("publish_mode") != "auto" or not able:
            return "公開の委任・接続・関所の拒否テストを確認"
        # 関所は、入れたいサイトにだけ入れるもの（rules/publish-gate.md）。入っていないサイトでは、検品に合格した記事を、標準委任の範囲でそのまま公開する。
        # 入っているサイト・有無を確かめられないサイトでは、公開に使う接続で拒否テストを済ませてから公開する。
        no_gate = base is not None and gate_absent(base, job.get("floor_id"))
        if not any(c.get("gate_checked_at") or c.get("no_gate_at") or no_gate for c in able):
            return ("公開の委任・接続・関所の拒否テストを確認（関所を入れたサイトは、公開に使う接続で拒否テストをして connect --gate-blocked。"
                    "関所を入れていないサイトは、today がサイトを開いて確かめれば進む。作業票からサイトを開けない環境では、"
                    "<サイト>/wp-json/aio-gate/v1/status が見つからないことをWeb取得で確かめて connect --no-gate）")
    return None


def dispatch_work(active, me, limit, blocks, conns, suspect):
    """既に受け取った仕事は枠に含めて再配布しない。画面撮影にも別に枠を確保する。"""
    jobs, lanes, taken, painting, share = [], set(), 0, {}, image_share(limit)
    for _, _, j, d in fair_order(active):
        t, lines = task_lines(j, d, me)
        floor, kind = j["floor_id"], t["kind"]
        lane = (floor, "wp" if kind in ("draft", "publish") else kind) if not t["slot"] else None
        busy = dispatch_taken(j, kind)
        stale = stalled_take(j, d, kind, busy)
        shooter = dispatch_taken(j, "shots") if len(lines) > 2 else None
        if shooter and stalled_take(j, d, "shots", shooter):
            camera = False     # 撮る係が止まっている。枠を空け、下で引き継ぎのコマンドを出す
        else:
            camera, shooter = bool(shooter), None
        taken += int(t["slot"] and bool(busy) and not stale) + int(camera)
        if kind == "images" and busy and not stale:
            painting[floor] = painting.get(floor, 0) + 1
        if lane and busy and not stale:
            lanes.add(lane)
        jobs.append((j, d, t, lines, lane, busy, camera, stale, shooter))

    slots, assigned, passed = max(0, limit - taken), 0, {}
    for j, d, t, lines, lane, busy, camera, stale, shooter in jobs:
        floor, kind = j["floor_id"], t["kind"]
        blocked = blocks.get(floor, {})
        reason = blocked.get(kind)
        if j.get("pending_publish"):
            try:
                due = datetime.fromisoformat(j["pending_publish"].get("scheduled_for", "").replace("Z", "+00:00"))
                if due > datetime.now(timezone.utc):
                    reason = "予約時刻後に確認。再投稿禁止"
            except (TypeError, ValueError, AttributeError):
                reason = "予約時刻を確認。再投稿禁止"
        elif kind in ("draft", "publish"):
            routes = conns.get(floor, [])
            if floor in suspect:
                reason = "台帳と投稿の突き合わせ待ち"
            elif j.get("redo_of"):
                reason = redo_wait(j, d, kind, reason, routes)
            else:
                reason = reason or route_problem(j, routes, kind, d.parent)
        print("  " + status_line(j, d))
        if busy and not stale:
            print(f"    ［受取済］再配布しない。前担当 {busy.get('run_id')}。" + clock_note(j, kind))
        elif reason:
            print(f"    ［待機］{reason}")
        elif lane and lane in lanes:
            print("    ［順番待ち］同じサイトの同じ作業は1件ずつ")
        elif kind == "images" and painting.get(floor, 0) >= share:
            print(f"    ［順番待ち］同じサイトの画像は同時に{share}件まで（ほかのサイトの枠を空けておく）")
        elif t["slot"] and not slots:
            print("    ［順番待ち］サブエージェントの空き待ち")
        else:
            if stale:
                print(f"{lines[0]} --takeover-from {shlex.quote(text_of(busy.get('run_id')))}")
                print(f"      ［引き継ぎ］前担当 {busy.get('run_id')} は、受け取りから{minutes_since(busy.get('at'))}分たち、保存も{QUIET_MINUTES}分以上止まっている。打ち切って、新しい担当に上のコマンドで引き継がせる"
                      + ("（WordPressの操作は、先に接続先を照合する：投稿は全ステータスをスラッグとタイトルで検索、画像はメディア一覧をファイル名で検索。見つかればそのIDを使い、0件なら届いていないと決めて送り直す。照合が0件なのに「結果を確定できない」と止めない）。" if kind in ("draft", "publish") else "（保存済みのファイルは残っているので、続きから進める。前の担当が動いているかは、確かめなくてよい）。"))
            else:
                print("\n".join(lines[:2]))
            assigned += 1
            slots -= int(t["slot"])
            if kind == "images":
                painting[floor] = painting.get(floor, 0) + 1
            waited = (minutes_since(busy.get("at")) if stale else minutes_since(handoff(j)["opened_at"])) if lane else 0
            if lane and waited >= LANE_IDLE and passed.get(lane, 0) < LANE_YIELD:
                # 先頭の票が進まないまま、同じサイトの後ろの票を何時間も待たせない（一案件の停止を、ほかの案件へ連鎖させない）
                passed[lane] = passed.get(lane, 0) + 1
                print(f"      ［進んでいない］この票は{waited}分、進んでいない。後ろの票を止めないよう、同じサイトの次の票も配る。"
                      "この票をいま進められない理由があるなら、hold（--kind retry＝次の起動で見直す。本人待ちにしない）にして、次の票へ進む。同じ票で止まり続けない。")
            elif lane:
                lanes.add(lane)
        if len(lines) > 2:
            if camera:
                print("    ［撮影受取済］再配布しない。" + clock_note(j, "shots"))
            elif "shots" in blocked:
                print("    ［撮影待機］" + blocked["shots"])
            elif slots:
                if shooter:
                    print(lines[2].split("\n")[0] + f" --takeover-from {shlex.quote(text_of(shooter.get('run_id')))}")
                    print(f"      ［引き継ぎ］撮る係 {shooter.get('run_id')} は、受け取りから{minutes_since(shooter.get('at'))}分たち、スクリーンショットの保存も{QUIET_MINUTES}分以上止まっている。"
                          "打ち切って、新しい撮る係に上のコマンドで引き継がせる（撮れた分は残っている）。")
                else:
                    print(lines[2])
                assigned += 1
                slots -= 1
    return slots, assigned


def dispatch_taken(job, kind):
    return current_take(job, {"review": "supervisor", "shots": "shots"}.get(kind, ""))


def shell_text(value):
    """既存の表示形式を保ち、外部から入ったキーワード等のシェル展開を防ぐ。"""
    value = str(value)
    if any(c in value for c in "\r\n\x00"):
        raise ValueError("キーワードやサイト名に改行・NULを含めることはできません")
    if any(c in value for c in '\"`$\\'):
        return shlex.quote(value)
    return '"' + value + '"'


def cmd_today(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    OFFLINE[0] = bool(getattr(a, "offline", False))
    if OFFLINE[0]:
        print("（--offline：サイトへ接続せずに、仕事を配ります。公開済みの記事との突き合わせと、カテゴリーの確認は、接続できる起動で行います）")
    plan = load_plan(base)
    me, limit = f"python3 {shlex.quote(str(Path(__file__).resolve()))}", max(1, a.parallel or plan["parallel"])
    today, counts, jobs = day_counts(base, plan)
    planned = [c for c in counts.values() if c["planned"]]
    active = sorted(((("redo", "review", "working").index(article_view(j)["status"]), j["updated_at"], j, d) for j, d in jobs if j["stage"] != "done" and j["state"] != "held"),
                    key=lambda x: (x[0], -STAGES.index(x[2]["stage"]), x[1]))  # 同じ状態なら、進んだ工程の記事を先に（終わりに近い記事から片づける）
    print(f"今日（{today[5:7]}/{today[8:]}）：{len(planned)}サイト｜1日の最低ライン 合計{sum(c['daily'] for c in planned)}記事｜完了{sum(c['done_today'] for c in planned)}"
          f"・進行中{len(active)}・着手予定{sum(c['room'] for c in planned)}｜サブエージェントの枠は{limit}つ（空いたらすぐ次を配る）｜時間帯を問わず、着手予定がある限り続ける")
    low = disk_note(base)
    if low:
        print("\n" + low)
    seen = text_of(getattr(a, "vault_latest", "")).strip()
    if seen:
        try:
            newest, here = datetime.fromisoformat(seen.replace("Z", "+00:00")), latest_event(base)
            behind = newest.tzinfo is not None and (not here or datetime.fromisoformat(here) < newest)
        except ValueError:
            behind = None
        if behind:
            print(f"\n止まってください：この作業領域は、保管庫のいちばん新しい写し（{stamp(seen)}）より古い状態です（ここでいちばん新しい記録は {stamp(here) if here else 'なし'}）。"
                  "\n  再接続などで、作業領域が前の状態に戻っています。このまま進めると、公開済みの記事をもう一度投稿したり、新しい記録を古い内容で上書きしたりします。"
                  f"\n  何も配らず、保管庫から写しを取り寄せて戻してから、もう一度 today を実行します：{me} restore --jobs-dir {base} --from <完全な写しのZIPか目録> [--then <変わった分だけの写し>]"
                  f"\n  戻したあとは、写しより後に公開した記事がないかを突き合わせます：{me} reconcile --jobs-dir {base}")
            return 1
        if behind is None:
            print(f"\n注意：--vault-latest の値を日時として読めませんでした（{seen[:40]}）。保管庫の目録の latest_event を、そのまま渡してください。")
    open_troubles = [e for e in load_office_log(base) if e.get("type") == "trouble" and not e.get("resolved_at")]
    if open_troubles:
        print(f"\n作業票の外の詰まり（未解決 {len(open_troubles)}件。解決したら trouble --resolve <番号>）")
        for e in open_troubles[:6]:
            print(f"  {e.get('id', '')}｜{TROUBLE_KINDS.get(e.get('kind'), TROUBLE_KINDS['other'])}｜{text_of(e.get('floor')) or 'オフィス全体'}｜{text_of(e.get('note'))[:80]}")
    blocks = {floor: dispatch_blocks(open_troubles, floor, c["site"]) for floor, c in counts.items()}
    for floor, conf in plan["sites"].items():
        if site_stopped(conf):
            blocks[floor] = dict.fromkeys(STAGES + ["shots", "review"], "サイト停止中")
        elif conf.get("publish_mode") == "draft_only":
            blocks[floor]["publish"] = "下書き限定"
    held = [(j, d) for j, d in jobs if j["state"] == "held" and (j.get("hold_kind") or "retry") != "dropped"]
    review = sorted((x for x in held if (x[0].get("hold_kind") or "retry") == "retry"), key=lambda x: x[0].get("held_at", ""))
    if review:
        print(f"\n保留の見直し（{len(review)}件。本人の指示を待たずに、1件ずつどれかに決める）\n"
              "  理由が解消できる → resume --job <作業票>　｜　作らないと決めた（同じ検索意図の記事がある・根拠が足りない）→ drop --job <作業票> --kind <duplicate|evidence|other> --reason \"…\"\n"
              "  本人にしかできない操作・判断が要る → hold --job <作業票> --kind owner --reason \"…\"　｜　決まりどうしが食い違っている → trouble --kind policy に書いて、依存しない記事を進める\n"
              "  前の工程の根拠や成果物に誤りを見つけて止めていた → resume のあと back --job <作業票> --to <工程> --reason \"…\" --run-id <実行ID> で、その工程からやり直す")
        print("  いまは解消できないものは、そのままにして次の起動でもう一度見直す。保留のまま2日を超えたら原因を切り分ける。経過時間だけで見送りや本人待ちに変更しない。")
        for j, d in review[:8]:
            try:
                days = (datetime.now(timezone.utc) - datetime.fromisoformat(j.get("held_at") or j["updated_at"])).days
            except (TypeError, ValueError):
                days = 0
            print(f"  {d}｜{j['keyword']}｜工程{STAGES.index(j['stage']) + 1}/7｜保留から{days}日｜{text_of(j.get('hold_reason'))[:70]}")
        if len(review) > 8:
            print(f"  ほか{len(review) - 8}件（status --open で全件）")
    def is_settled(j):
        why = text_of(j.get("hold_reason"))
        return ((j.get("hold_kind") or "retry") == "retry" and j["stage"] == "images"
                and "images" not in blocks.get(j["floor_id"], {}) and SETTLED_IMAGE.search(why)
                and not re.search(r"保存でき|受け取れ|上限|使えな|エラー|落ち", why))
    settled = [(j, d) for j, d in held if is_settled(j)]
    if settled:
        print(f"\n保留のうち{len(settled)}件は、決まりで答えが出ています。保留理由の解消と再開条件を確認し、満たす分だけ resume します。\n  " + SETTLED_NOTE + "\n  " + IMAGE_NOTE)
        for j, d in settled[:14]:
            print(f"  {j['floor_id']}｜{j['keyword']}｜{LABELS[j['stage']]}｜{text_of(j.get('hold_reason'))[:44]}\n    → {me} resume --job {shlex.quote(str(d))}")
    owner = [j for j, _ in held if j.get("hold_kind") == "owner"]
    if owner:
        print(f"\n本人待ちの保留：{len(owner)}件（1日のまとめに、まとめて1回だけ載せる。返事を待つあいだも、ほかの記事を進める）")
    memo, suspect = json_file(base / "reconcile.json", {}), {}
    for c in planned:
        seen = memo.get(c["floor"]) if isinstance(memo.get(c["floor"]), dict) else {}
        try:
            fresh = ("gate" in seen or seen.get("reach") is False) and not seen.get("signs") and datetime.now(timezone.utc) - datetime.fromisoformat(seen["checked_at"]) < timedelta(minutes=20)
        except (KeyError, TypeError, ValueError):
            fresh = False
        if c["site"] and not fresh:
            _, signs, _ = rollback_signs(base, c["floor"], jobs)
            if signs:
                suspect[c["floor"]] = signs
    for floor, signs in suspect.items():
        print(f"\n止まってください：{floor} は、作業票の保存先が古い状態へ戻った疑いがあります。二重投稿を防ぐため、このサイトでは新しい記事を始めません。")
        for line in signs:
            print("  ・" + line)
        print(f"  {me} reconcile --jobs-dir {base} --floor \"{floor}\" で突き合わせ、公開済みなのに途中の作業票は adopt で記録します。食い違いが解けたら、自動で再開します。")
    memo = json_file(base / "reconcile.json", {})
    nocat = []
    for c in planned:
        seen = memo.get(c["floor"]) if isinstance(memo.get(c["floor"]), dict) else {}
        if c["site"] and seen.get("reach") is not False and category_count(base, c["floor"], c["site"]) == 0:
            nocat.append(c["floor"])
    if nocat:
        print(f"\n止まってください：次のサイトでは新しい記事を始めません（{'、'.join(nocat[:12])}{' ほか' if len(nocat) > 12 else ''}）。\n  {CATEGORY_STOP}")
    passed = json_file(base / "setup.json", {}).get("passed")
    moved, bk = backup_gap(base)
    if moved and (text_of(bk.get("file")) or moved >= 2):
        print(f"\n注意：保存先の写し（バックアップ）より後に動いた作業票が{moved}件あります。保存先が消えても戻せるように、{me} backup --jobs-dir {base} --changed で、変わった分だけの写しを作り（完全な写しは1日1回）、"
              "消えない場所（接続しているクラウドストレージの保管庫）へ置いて、--stored で場所を記録します。保管先に置けないときも、記事の作業は止めません。")
    elif text_of(bk.get("file")) and not text_of(bk.get("stored")):
        print(f"\n注意：最後の写しを、消えない場所へ置いた記録がありません。置いたら {me} backup --jobs-dir {base} --stored \"<置いた場所>\" で記録します。")
    unchecked = [c["floor"] for c in planned if not isinstance(passed, dict) or c["floor"] not in passed]
    if unchecked:
        print(f"\n注意：導入チェックがまだです（{'、'.join(unchecked[:12])}{' ほか' if len(unchecked) > 12 else ''}）。サイトごとに {me} doctor --jobs-dir {base} --floor \"<サイト名>\" で、始める前提がそろっているかを確かめます。")
    conns = load_connections(base)
    nomedia = []
    for c in planned:
        mine = conns.get(c["floor"]) or []
        if not mine:
            print(f"\n注意：{c['floor']} は接続の一覧が未登録です。どの接続で下書き保存・画像・公開をするかを、connect で登録します（rules/access-keys.md の6節）。")
        elif not any("media" in x.get("operations", []) for x in mine):
            nomedia.append(c["floor"])
    # 同じ名前の接続が、ほかのサイトでは画像のアップロードに使えている：足りないのは接続ではなく、このサイトでの確かめと登録。本人を待たずに、いま確かめる
    proven = {}
    for floor, rows_ in conns.items():
        for x in rows_ if isinstance(rows_, list) else []:
            if isinstance(x, dict) and "media" in x.get("operations", []) and x.get("verified_at"):
                proven.setdefault(text_of(x.get("name")), (floor, x))
    todo = []
    for floor in list(nomedia):
        same = next(((x, proven[text_of(x.get("name"))]) for x in conns.get(floor) or [] if isinstance(x, dict) and text_of(x.get("name")) in proven), None)
        if same:
            mine, (other, full) = same
            nomedia.remove(floor)
            todo.append(f"  ・{floor}：接続「{mine['name']}」は、{other} では画像のアップロードに使えています。このサイトでも同じ接続で、画像1枚のアップロードと読み戻し・下書き保存を1回試し、"
                        f"できたら {me} connect --jobs-dir {base} --floor {shlex.quote(floor)} --name {shlex.quote(text_of(mine['name']))} --ops {','.join(full.get('operations', []))} --verified で登録する")
    if todo:
        print("\nいま確かめて登録する接続（本人を待たない。ほかのサイトで使えている同じ接続を、このサイトでも確かめるだけ。試した画像は、使わなければメディアライブラリに残してよい）\n" + "\n".join(todo)
              + "\n  公開の関所の確かめ（--gate-blocked／--no-gate）は、これまでどおりサイトごとに行う。")
    if nomedia:
        print(f"\n入稿で待つ原因：{'、'.join(nomedia)} には、画像をアップロードできる接続がありません（登録済みの接続は、本文の保存・書き換えだけ）。"
              f"調査・執筆・画像までは止めずに進め、入稿の手前で待たせる（制作枠には数えない。サイトごとに{OUTSIDE_MAX}本まで）。"
              "\n  以前に画像つきで入稿できた方法があるなら、その接続を connect で登録して使う。ないなら、本人に「画像をアップロードできる接続（アイキャッチ・カテゴリー・公開もできるもの）」を頼む。"
              "1日のまとめの先頭に、この1行を書く。接続が使えるようになったら、待たせた記事から入稿する。作り直し（公開済みの本文の更新）は、いまの接続で進める。")
    slots, assigned = limit, 0
    if active:
        print(f"\n1. 途中の作業票を先に進める（{len(active)}件。サイトを一巡しながら、各サイトで差し戻し・確認・終わりに近い工程を優先）"
              f"\n   ［枠］の仕事は、空いている枠の数だけ、上から同時に配る（枠は{limit}つ。順番に1本ずつ進めない）。画像も［枠］の仕事で、同じサイトの記事でも同時に進める（1サイト{image_share(limit)}件まで）。同じサイトのWordPress操作は1件ずつ（先頭の票が{LANE_IDLE}分進まなければ、次の票も配る）。")
        slots, assigned = dispatch_work(active, me, limit, blocks, conns, suspect)
        print(HANDOFF_NOTE)
    picks, blocked_new, waiting_outside = [], [], []
    for c in planned:
        floor = c["floor"]
        c["had"] = len(c["waiting"])
        cap = wip_limit(plan["sites"][floor])
        outside = sum(j["floor_id"] == floor and waits_outside(j, d, blocks.get(floor, {}), conns.get(floor, [])) for j, d in jobs)
        used = max(0, c["open"] + sum(j["floor_id"] == floor for j, _ in review) - outside)
        c["room"] = min(c["room"], max(0, cap - used))
        if floor in suspect or floor in nocat or outside >= OUTSIDE_MAX or "research" in blocks.get(floor, {}) or c["daily"] <= 0:
            c["room"] = 0
        if outside:
            waiting_outside.append(f"{floor} {outside}本" + ("（上限。新しい記事は、解決してから）" if outside >= OUTSIDE_MAX else ""))
        if used >= cap:
            blocked_new.append(f"{floor} {used}/{cap}")
    if waiting_outside:
        print(f"\n接続・障害の解決を待っている記事（制作枠には数えず、ほかの記事を進める。サイトごとに{OUTSIDE_MAX}本まで）\n  " + "、".join(waiting_outside))
    if blocked_new:
        print("\nサイト別の新規着手上限（進行中＋再試行保留）。このサイトの既存分から進めます。\n  " + "、".join(blocked_new))

    def hand_out(c):
        nonlocal slots
        picks.append((c, c["waiting"].pop(0)))
        c["room"] -= 1
        c["left_today"] = max(0, c["left_today"] - 1)
        slots -= 1
    # 1巡目：進行中の記事がないサイトへ1本ずつ配る（サイトを並列にする。今日の完了が少ないサイトから）。枠が余れば、2巡目から同じサイトにも配る
    busy = {j["floor_id"] for _, _, j, _ in active}
    order = sorted(planned, key=lambda c: c["done_today"])
    for c in order:
        if slots and c["room"] and c["waiting"] and c["floor"] not in busy:
            hand_out(c)
    while slots and any(c["room"] and c["waiting"] for c in planned):
        for c in order:
            if slots and c["room"] and c["waiting"]:
                hand_out(c)
    if picks:
        print(f"\n2. 新しく始める記事（{len(picks)}件。start を実行したら、記事ごとに調べる係（新しいサブエージェント）を立てて、同時に渡す）")
        for c, kw in picks:
            site = " --site " + shlex.quote(c["site"]) if c["site"] else ""
            body = " --body-size " + shlex.quote(c["body_size"]) if c["body_size"] else ""
            try:
                floor, key = shell_text(c["floor"]), shell_text(kw)
            except ValueError as error:
                print(f"  新規候補をスキップしました。{error}")
                continue
            print(f"  {c['floor']}：{me} start --jobs-dir {shlex.quote(str(base))} --floor {floor}{site} --keyword {key} --publish-mode {shlex.quote(c['publish_mode'])} --assets {shlex.quote(c['assets'])}{body}")
    elif any(c["room"] and c["waiting"] for c in planned):
        print("\n2. 同時に進める上限に達しています。サブエージェントの枠が1つ空いたら（仕事が1つ終わった・保留にした）、ほかの担当を待たずに、もう一度 today を実行します。")
    short = [c for c in planned if c["left_today"] and not c["waiting"]]
    for c in planned:
        if c["daily"] > 0 and len(c["waiting"]) < 2 * c["daily"]:
            print(f"\n注意：{c['floor']} はキーワードが足りません（着手予定の残り{len(c['waiting'])}本・1日の最低ライン{c['daily']}本" + (f"・今日あと{c['left_today']}記事分" if c in short else "") + "）。"
                  f"許可された範囲で最大3日分（あと{3*c['daily']-len(c['waiting'])}本）を目安に、指定済みのキーワード候補を先に確認。自動選定も委任されていれば、本人に聞かずに、rules/genre-keyword.md の手順で次のキーワードを選び、plan --floor {shell_text(c['floor'])} --add で足す。"
                  "足す前に、(1) 同じ検索意図に答えている記事がサイトにない、(2) 公式・販売店のページを開いて確かめられる、の2つを確かめる。"
                  "既存の記事が答えを担当しているキーワードは、新規にせず、更新候補として台帳に載せる。選べなかったときだけ、理由を1日のまとめへ書く。")
    for c in planned:
        if c["daily"] and c["done_today"] >= c["daily"]:
            more = "" if c["pace"] == "daily" or not c["had"] else f"（最低ラインは達成。着手予定があと{c['had']}件あるので続ける）"
            print(f"\n達成：{c['floor']} 今日 {c['done_today']}/{c['daily']}{more}")
    due = upkeep_due(base, jobs)
    if due:
        print("\n保守（期日が来ています。記事の作業は止めず、手の空いた担当で行い、終わったら upkeep で記録する。rules/maintenance.md）")
        for line in due[:6]:
            print("  " + line)
    if not planned:
        print("\nノルマ表がありません。plan でサイトと1日の記事数を登録してください。")
    elif not picks and not assigned:
        if active or held or any(c["waiting"] and (c["pace"] != "daily" or c["left_today"]) for c in planned):
            print("\n今回配れる作業はありません。完了扱いにせず、受取済み・保留・接続障害・上限の理由を記録。担当の完了、障害の解消または次の定期実行で today を見直します。空回りの連続実行は禁止です。")
        elif any(c["pace"] == "daily" and c["waiting"] for c in planned):
            print("\n1日の記事数で止める設定のサイトは、今日の分が終わりました。日付が変わったら、続きをすぐ始めます。")
        else:
            print("\n着手予定の記事は、すべて終わりました。上の注意のとおりキーワードを補充したら、時間帯を問わず、すぐにもう一度 today を実行します。" if not short else "\nいま進められる記事はここまでです（キーワードの補充が先。上の注意）。")
    else:
        print(agent_note(plan, limit))
        print("\n表示された作業が終わったら、すぐにもう一度 today を実行します。昼夜を問わず、「着手予定の記事は、すべて終わりました」と表示されるまで繰り返します。合格を報告しただけで止まりません。次の定期実行を待ちません。同じ作業の連続配布は禁止。新しい成果物も状態変化もなければ、理由を残し次の起動まで待ちます。")
    behind = audit_rows(base, jobs)
    if behind:
        print(f"\n手直し：公開済みで、いまの基準（字数・H3・公式の絵）に届かない記事が{len(behind)}本あります。新しい記事の合間に、枠が空いたら上から順に作り直します（公開したまま、同じ投稿を更新。同時に進める作り直しは3本まで）。"
              f"\n  一覧とコマンド：{me} audit --jobs-dir {shlex.quote(str(base))}")
    return 0


def cmd_board(a):
    print(write_board(Path(a.jobs_dir).expanduser().resolve(), a.out_dir))
    return 0


def audit_job(job, d):
    """公開済みの記事1本を、いまの基準で数え直す。届かない点（短い文の一覧）と、リサーチからやり直すほうがよいかを返す。"""
    final = next((d / n for n in ("article_final.html", "article_finished.html", "article.html") if (d / n).is_file()), None)
    if final is None:
        return [], False   # 本文が残っていない作業票は、数え直せない（公開ページを見て判断する）
    html = final.read_text(encoding="utf-8", errors="replace")
    chars = len(strip_tags(html))
    lacks = [e.split("。")[0][:70] for e in depth_check(html)[0]]
    data = json_file(d / "images.json", {})
    if job.get("assets") != "no_official" and isinstance(data, dict):
        given = {text_of(x.get("file")) for x in rows(data.get("screenshots")) + rows(data.get("materials")) if text_of(x.get("file"))}
        pictures = [x for x in [data.get("hero")] + rows(data.get("body")) if isinstance(x, dict)]
        bare = [x for x in pictures if text_of(x.get("made")) != "official"
                and not given.intersection(text_of(i) for i in (x.get("inputs") if isinstance(x.get("inputs"), list) else []))]
        if pictures and bare:
            lacks.append(f"公式の素材を渡さずに作った画像が{len(bare)}枚（{len(pictures)}枚のうち）")
        as_is = [x for x in rows(data.get("screenshots")) if text_of(x.get("show")) == "as_is"]
        shown = [x for x in pictures if text_of(x.get("made")) == "official"] + [x for x in as_is if text_of(x.get("kind")) in SHOW_KINDS and text_of(x.get("kind")) != "text"]
        unknown = [x for x in as_is if text_of(x.get("kind")) not in SHOW_KINDS]
        if pictures and len(shown) < OFFICIAL_SHOWN:
            lacks.append(f"本文にそのまま載せた公式の絵が{len(shown)}枚" + (f"（何の絵か記録のない画像が{len(unknown)}枚。文章の切り抜きなら数えない）" if unknown else ""))
    host = host_of(job.get("site_url"))
    inner = {u.split("#")[0].rstrip("/") for u in re.findall(r"<a\b[^>]*href=[\"'](https?://[^\"']+)", html, flags=re.I) if host and host_of(u) == host} - {text_of(job.get("site_url")).rstrip("/")}
    if host and len(inner) < 2:
        lacks.append(f"関連記事への内部リンクが{len(inner)}本")
    lived = [f for f in load_facts(d)[0].values() if text_of(f.get("class")) == "experience" and text_of(f.get("grade")).upper().startswith("A")]
    return lacks, chars < LENGTH[0] + 500 or len(lived) < 2


def audit_rows(base, jobs, floor="", since=""):
    """公開済みで、いまの基準に届かない記事の一覧。作り直しが始まっている記事は入れない。届かない点が多い順。"""
    me = f"python3 {shlex.quote(str(Path(__file__).resolve()))}"
    replaced = {Path(text_of(j.get("redo_of"))).name for j, _ in jobs if j.get("redo_of")}
    out = []
    for job, d in jobs:
        if job.get("stage") != "done" or d.name in replaced or (floor and job.get("floor_id") != floor) or (since and day_of(job.get("updated_at")) < since):
            continue
        lacks, again = audit_job(job, d)
        if lacks:
            out.append({"floor": text_of(job.get("floor_id")), "keyword": job["keyword"], "job": str(d), "lacks": lacks, "research_again": again, "updated_at": text_of(job.get("updated_at")),
                        "command": f"{me} start --jobs-dir {shlex.quote(str(base))} --floor {shlex.quote(text_of(job.get('floor_id')))} --keyword {shlex.quote(job['keyword'])}"
                                   + (f" --site {shlex.quote(job['site_url'])}" if job.get("site_url") else "") + " --redo" + ("" if again else " --reuse-research")})
    out.sort(key=lambda r: (-len(r["lacks"]), r["updated_at"]))
    return out


def cmd_audit(a):
    base = Path(a.jobs_dir).expanduser().resolve()
    jobs = all_jobs(base)
    found = audit_rows(base, jobs, a.floor, a.since)
    done = sum(1 for j, _ in jobs if j.get("stage") == "done" and (not a.floor or j.get("floor_id") == a.floor))
    if a.json:
        print(json.dumps({"checked": done, "behind": found}, ensure_ascii=False, indent=2))
        return 0
    if not found:
        print(f"いまの基準に届かない公開済みの記事は、ありません（完了した作業票 {done}本を確かめた）。")
        return 0
    print(f"いまの基準に届かない公開済みの記事：{len(found)}本（完了した作業票 {done}本を確かめた）。\n"
          "作り直しは、公開したまま、同じ投稿を更新します（投稿を増やさない・下書きに戻さない）。新しい記事の合間に、上から順に進めます（同時に進める作り直しは3本まで）。\n"
          "「--reuse-research」が付いた記事は、前回のリサーチを引き継いで執筆からやり直します。付いていない記事は、字数か実体験の事実が足りないので、リサーチからやり直します。")
    for i, r in enumerate(found[:max(1, a.limit)], 1):
        print(f"\n{i}. {r['floor']}｜{r['keyword']}\n   " + "\n   ".join("・" + x for x in r["lacks"]) + f"\n   {r['command']}")
    if len(found) > a.limit:
        print(f"\nほか{len(found) - a.limit}本（--limit で増やせます）")
    return 0


def main(argv=None):
    UNREACHED[0] = 0
    OFFLINE[0] = False
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--floor", required=True)
    s.add_argument("--keyword", required=True)
    s.add_argument("--site", default="")
    s.add_argument("--review-level", choices=["standard", "full"], default="standard")
    s.add_argument("--body-size", default="", help="本文の画像の寸法（例：1200x675）。省くと1200x630")
    s.add_argument("--redo", action="store_true", help="完了した記事を、同じキーワードで作り直す（同じ投稿を更新する）")
    s.add_argument("--reuse-research", action="store_true", help="--redo と一緒に使う。前回のリサーチを引き継ぎ、執筆からやり直す（文章や画像だけを直したいとき）")
    s.add_argument("--assets", choices=["official_ok", "no_official"], default="official_ok", help="公式の商品名・商品写真・ロゴをそのまま使うか。標準は本人が許可済み（official_ok）")
    s.add_argument("--board-dir", default="", help="進行ボード（progress.html）を置く場所。本人が画面を開ける配信先のフォルダ。1回指定すると覚える")
    s.add_argument("--supervise", choices=["on", "off"], default="on", help="上司の確認。off は本人が指定したときだけ使う（まとめに「上司確認なし」と表示される）")
    s.add_argument("--publish-mode", choices=["auto", "draft_only"], default="auto")
    s.set_defaults(fn=cmd_start)
    s = sub.add_parser("gate-zip")
    s.add_argument("--out", required=True, help="ZIPを書き出すフォルダ")
    s.set_defaults(fn=cmd_gate_zip)
    for name, fn in (("next", cmd_next), ("resume", cmd_resume), ("permit", cmd_permit)):
        s = sub.add_parser(name)
        s.add_argument("--job", required=True)
        if name == "next":
            s.add_argument("--takeover-from", default="", help="時間超過後、停止と外部処理を確認した前の実行ID")
            s.add_argument("--prev-ended", default="", help="前の実行が、何も保存できずに終了した理由（読み取り専用の環境だった、など）。--takeover-from と一緒に付けると、時間の目安を待たずに引き継ぐ")
            s.add_argument("--run-id", default="", help="この工程を受け取る担当の実行ID。付けると「受け取った」と記録される")
            s.add_argument("--model", default="", help="この担当が動いているモデルと推論レベル（例：GPT-6.3 Astra・Extra High）。受け取りと一緒に記録される")
        if name == "resume":
            s.add_argument("--owner-decision", default="", help="本人待ちを解くときの本人の回答")
        if name == "permit":
            s.add_argument("--run-id", default="", help="現在の公開担当の実行ID")
        s.set_defaults(fn=fn)
    s = sub.add_parser("submit")
    s.add_argument("--job", required=True)
    s.add_argument("--run-id", required=True)
    s.add_argument("--agent-id", default="")
    s.add_argument("--worker-id", default="", help="成果物を作った担当の実行ID（上司が submit するときに付ける）")
    s.add_argument("--takeover-from", default="", help="停止確認済みの旧確認担当の実行ID。--worker-id と併用")
    s.set_defaults(fn=cmd_submit)
    s = sub.add_parser("status")
    s.add_argument("--job")
    s.add_argument("--jobs-dir")
    s.add_argument("--since", help="YYYY-MM-DD 以降に動いた作業票だけ")
    s.add_argument("--json", action="store_true")
    s.add_argument("--open", action="store_true", help="途中の作業票（完了・保留以外）だけを、進める順に、続きのコマンドつきで出す")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("plan")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--floor", default="", help="サイト名（フロア）。省くと表示だけ")
    s.add_argument("--site", default="")
    s.add_argument("--daily", type=int, default=None, help="1日に作る記事数")
    s.add_argument("--publish-mode", choices=["auto", "draft_only"], default=None)
    s.add_argument("--assets", choices=["official_ok", "no_official"], default=None)
    s.add_argument("--assets-reason", default="", help="--assets no_official のとき：本人の指示の文面")
    s.add_argument("--talk", default="", help="会話形式にする：読者役と案内役の名前をカンマで区切る（例：\"ミナ,コウ先生\"）。やめるときは off")
    s.add_argument("--talk-note", default="", help="案内役の人格（年代・立場・口調・口ぐせなど）。記事全体をこの人格で書く")
    s.add_argument("--talk-example", action="append", help="会話の見本（本人が決めた人格のレベル）。\"読者役の言葉|案内役の返事\" の形で、5つまで")
    s.add_argument("--style-add-common", action="append", help="どのサイトにも使うデザイン見本の画像を登録する（サイトごとの見本がないサイトで使われる）")
    s.add_argument("--add", action="append", help="キーワードを足す（何回でも指定できる）")
    s.add_argument("--hints-file", default="", help="キーワードごとのLSI・PAAを書いたJSON（{\"キーワード\": {\"lsi\": [], \"paa\": [], \"source\": \"ラッコキーワード\"}}）")
    s.add_argument("--voice-add", action="append", help="本人が読みやすいと選んだ記事の本文（テキストかHTMLのファイル）を、文体見本として登録する（全サイト共通）")
    s.add_argument("--voice-url", action="append", help="文体見本にする記事のURL（全サイト共通）")
    s.add_argument("--style-add", action="append", help="本人が選んだデザイン見本の画像ファイルを登録する（何回でも指定できる）")
    s.add_argument("--body-size", default=None, help="本文の画像の寸法（例：1200x675）")
    s.add_argument("--add-file", default="", help="キーワードを1行に1つ書いたファイル")
    s.add_argument("--parallel", type=int, default=0, help="同時に動かすサブエージェントの上限＝並列で進めるサイトの数（標準5）")
    s.add_argument("--pace", choices=["continuous", "daily"], default=None, help="continuous（標準）＝着手予定がある限り続ける。daily＝1日の記事数で止める")
    s.add_argument("--agent-model", default="", help=f"サブエージェントのモデル（標準 {AGENT_DEFAULT[0]}）。オフィス全体に効く")
    s.add_argument("--agent-effort", default="", help=f"サブエージェントの推論レベル（標準 {AGENT_DEFAULT[1]}）。オフィス全体に効く")
    s.set_defaults(fn=cmd_plan)
    s = sub.add_parser("today")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--parallel", type=int, default=0)
    s.add_argument("--offline", action="store_true", help="サイトへ接続しない。実行環境が外への接続を拒否して today が中断されるときに付ける（仕事の配り方は同じ）")
    s.add_argument("--vault-latest", default="", help="保管庫のいちばん新しい写しの目録にある latest_event。作業領域がそれより古い状態なら、何も配らずに止まる")
    s.set_defaults(fn=cmd_today)
    s = sub.add_parser("board")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--out-dir", default="", help="進行ボードを置く場所（本人が画面を開ける配信先のフォルダ）。1回指定すると覚える")
    s.set_defaults(fn=cmd_board)
    s = sub.add_parser("hold")
    s.add_argument("--job", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--kind", choices=list(HOLD_KINDS), default="retry", help="owner＝本人にしかできない操作・判断を待つ。retry＝次の起動で運営Dotが見直す（標準）")
    s.set_defaults(fn=cmd_hold)
    s = sub.add_parser("doctor")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--floor", required=True)
    s.add_argument("--confirm", choices=list(SETUP_ITEMS) + list(SETUP_OPTIONAL), default=None, help="実際に1回行って確かめた項目を記録する")
    s.add_argument("--note", default="", help="--confirm のとき：何をして、どうなったか")
    s.set_defaults(fn=cmd_doctor)
    s = sub.add_parser("reconcile")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--floor", default="")
    s.add_argument("--accept", default="", help="作業票で作っていない公開だと確かめたとき：どの記事を、誰が、どの手段で公開したか")
    s.set_defaults(fn=cmd_reconcile)
    s = sub.add_parser("adopt")
    s.add_argument("--job", default="")
    s.add_argument("--jobs-dir", default="", help="作業票のフォルダが残っていないとき：作業票の保存先")
    s.add_argument("--floor", default="")
    s.add_argument("--keyword", default="")
    s.add_argument("--url", required=True, help="サイトで公開済みの、この記事のURL")
    s.add_argument("--reason", required=True, help="なぜ作業票が途中のままなのか")
    s.set_defaults(fn=cmd_adopt)
    s = sub.add_parser("backup")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--out", default="", help="写しのZIPを書き出すフォルダ（標準は、保存先の隣の aio-backup）")
    s.add_argument("--stored", default="", help="最後の写しを置いた、消えない場所（例：Google Drive / AIオフィスの写し / ファイル名）")
    s.add_argument("--checked", nargs="+", default=[], help="--stored と一緒に使う。保管先から取り直した照合用のファイル（かフォルダ）。目録と合えば記録し、照合用のファイルを消す")
    s.add_argument("--changed", action="store_true", help="最後の完全な写しのあと動いた作業票だけを入れる（提出の前に保存しただけの作業票も入る。小さい。戻すときは、完全な写しと組み合わせる）")
    s.add_argument("--keep-old", action="store_true", help="作業ディスクの古い写しを片づけない")
    s.set_defaults(fn=cmd_backup)
    s = sub.add_parser("trim")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--days", type=int, default=TRIM_DAYS, help="公開から何日たった記事を対象にするか（1以上）")
    s.add_argument("--owner-decision", default="", help="自動の片づけを許可した、本人の返事")
    s.add_argument("--stop", action="store_true", help="自動の片づけを止める")
    s.set_defaults(fn=cmd_trim)
    s = sub.add_parser("restore")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--from", dest="source", required=True, help="backup で作った写しのZIP、または目録（manifest.json。分けたファイルを同じフォルダーに置く）")
    s.add_argument("--then", default="", help="変わった分だけの写し（backup --changed）のZIPか目録。--from の完全な写しの上に重ねる")
    s.add_argument("--force", action="store_true", help="いまの保存先のほうが新しくても、写しの内容で上書きする")
    s.set_defaults(fn=cmd_restore)
    s = sub.add_parser("shots")
    s.add_argument("--takeover-from", default="", help="時間超過後、停止を確認した前の実行ID")
    s.add_argument("--job", required=True)
    s.add_argument("--run-id", required=True)
    s.add_argument("--model", default="")
    s.add_argument("--submit", action="store_true", help="撮ったスクリーンショットを検査する")
    s.set_defaults(fn=cmd_shots)
    s = sub.add_parser("back")
    s.add_argument("--job", required=True)
    s.add_argument("--to", required=True, choices=PRODUCTION, help="戻る先の工程（いまの工程より前）")
    s.add_argument("--reason", required=True, help="前の工程のどこが・どう違っていたか")
    s.add_argument("--run-id", required=True)
    s.set_defaults(fn=cmd_back)
    s = sub.add_parser("drop")
    s.add_argument("--job", required=True)
    s.add_argument("--kind", choices=list(DROP_KINDS), required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--existing-url", default="", help="同じ検索意図に答えている既存の記事（--kind duplicate のとき）")
    s.set_defaults(fn=cmd_drop)
    s = sub.add_parser("connect")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--floor", default="", help="サイト名（フロア）。省くと全サイトの一覧を表示する")
    s.add_argument("--name", default="", help="接続の呼び名（例：WordPress.com連携）。作業票の via に書く名前になる")
    s.add_argument("--kind", choices=list(CONNECTION_KINDS), default=None)
    s.add_argument("--ops", default="", help="使い道をカンマ区切りで（draft,media,update,publish,server）")
    s.add_argument("--note", default="")
    s.add_argument("--verified", action="store_true", help="この接続で、実際に読み取りか小さな操作を1回行って確かめた")
    s.add_argument("--gate-blocked", action="store_true", help="この接続で関所の拒否テストを行い、許可証なしの公開が止まることを確かめた")
    s.add_argument("--no-gate", action="store_true", help="このサイトに公開の関所が入っていないことを、<サイト>/wp-json/aio-gate/v1/status を開いて確かめた（作業票からサイトを開けない環境で使う）")
    s.add_argument("--remove", action="store_true")
    s.set_defaults(fn=cmd_connect)
    s = sub.add_parser("trouble")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--kind", choices=list(TROUBLE_KINDS), default="other")
    s.add_argument("--floor", default="")
    s.add_argument("--note", default="", help="何をしようとして、何が起きて、何が足りないか")
    s.add_argument("--resolve", default="", help="解決済みにする記録の番号（例：T001）")
    s.add_argument("--block", choices=STAGES + ["media", "review", "shots"], help="解決するまで配らない操作。media は下書き保存も待つ。--floor にサイト名または '*.example.org'。新規で範囲を省くと全体")
    s.add_argument("--bind", default="", help="既存の未解決記録へ --block を付ける。--floor を省くと元の範囲を使う")
    s.set_defaults(fn=cmd_trouble)
    s = sub.add_parser("upkeep")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--floor", required=True)
    s.add_argument("--kind", choices=list(UPKEEP_KINDS), required=True)
    s.add_argument("--keyword", default="", help="対象の記事のキーワード（1本の記事を確かめたとき）")
    s.add_argument("--url", default="")
    s.add_argument("--note", required=True, help="何を確かめて、どうだったか")
    s.set_defaults(fn=cmd_upkeep)
    s = sub.add_parser("retro")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--days", type=int, default=RETRO_DAYS)
    s.add_argument("--floor", default="")
    s.add_argument("--share", action="store_true", help="講師へ渡す用。キーワード・URL・サイト名・自由記述の理由を載せない")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_retro)

    s = sub.add_parser("audit")
    s.add_argument("--jobs-dir", required=True)
    s.add_argument("--floor", default="")
    s.add_argument("--since", default="", help="YYYY-MM-DD 以降に動いた作業票だけ")
    s.add_argument("--limit", type=int, default=20, help="表示する本数")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_audit)
    a = p.parse_args(argv)
    if a.cmd == "status" and not (a.job or a.jobs_dir):
        p.error("status には --job か --jobs-dir が必要です")
    if a.cmd in ("gate-zip", "status", "retro", "audit"):
        return a.fn(a)
    job = getattr(a, "job", None)
    base = Path(job).expanduser().resolve().parent if job else getattr(a, "jobs_dir", None)
    if not base:
        p.error("作業票のフォルダか保存先が必要です")
    with locked(base):
        return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
