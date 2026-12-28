import base64
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import article_job as aj

# テストでは外のサイトへつながない。公開の確認は、保存した公開ページ（published.html）との照合で行う。
aj.fetch_public = lambda url: (None, "テストでは外へつなぎません")
# 記事の厚み（字数・H3・本編の分量）は、DepthTests で、実際の基準に戻して確かめる。ほかのテストの小さな見本記事には求めない。
REAL_DEPTH = (aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE)
aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE = (0, 0), 0, 0
# 保存先の空きは、テストを動かす機械の状態に左右されないようにする（空きが少ないときの知らせは、専用のテストで確かめる）。
REAL_DISK_FREE = aj.disk_free
aj.disk_free = lambda base: 100000

ARTICLE = """<!-- wp:paragraph -->
<p>ケノンは公式ショップで買うのが一番お得です。</p>
<!-- /wp:paragraph -->
<!-- wp:paragraph -->
<p>公式ショップは保証が3年付き、価格は69,800円です。</p>
<!-- /wp:paragraph -->
<!-- wp:paragraph -->
<p>※2026年12月11日時点の情報です。</p>
<!-- /wp:paragraph -->
<!-- wp:list -->
<ul class="wp-block-list has-border -border01"><li><a href="#price">価格は69,800円</a></li><li><a href="#faq">保証は3年</a></li><li><a href="https://kenon.example.org/shop" target="_blank" rel="noopener">公式ショップを開く</a></li></ul>
<!-- /wp:list -->
<!-- wp:heading -->
<h2 class="wp-block-heading" id="price">ケノンの価格は公式ショップで69,800円</h2>
<!-- /wp:heading -->
MARK1
<!-- wp:paragraph -->
<p>ケノンの価格は公式ショップで69,800円です。</p>
<!-- /wp:paragraph -->
<!-- wp:table -->
<figure class="wp-block-table"><table><thead><tr><th>状況</th><th>やること</th></tr></thead><tbody><tr><th scope="row">保証を重視する人</th><td>公式ショップで買う</td></tr></tbody></table></figure>
<!-- /wp:table -->
<!-- wp:list {"className":"has-border -border01"} -->
<ul class="wp-block-list has-border -border01"><li><strong>価格は69,800円</strong></li><li>保証は3年</li></ul>
<!-- /wp:list -->
<!-- wp:heading -->
<h2 class="wp-block-heading" id="faq">ケノンのよくある質問</h2>
<!-- /wp:heading -->
<!-- wp:loos/faq -->
<dl class="swell-block-faq"><div class="swell-block-faq__item"><dt class="faq_q">ケノンの保証は何年ですか</dt><dd class="faq_a"><p>ケノンの保証は公式ショップで3年です。</p></dd></div><div class="swell-block-faq__item"><dt class="faq_q">ケノンはどこで買うのが安いですか</dt><dd class="faq_a"><p>ケノンは公式ショップが安いです。</p></dd></div><div class="swell-block-faq__item"><dt class="faq_q">ケノンは本当にお得ですか</dt><dd class="faq_a"><p>ケノンは公式ショップならお得です。</p></dd></div></dl>
<!-- /wp:loos/faq -->
<!-- wp:heading -->
<h2 class="wp-block-heading" id="matome">ケノンの価格まとめ</h2>
<!-- /wp:heading -->
MARK2
<!-- wp:paragraph -->
<p>ケノンは公式ショップで買うと保証が3年付きます。</p>
<!-- /wp:paragraph -->
<!-- wp:paragraph -->
<p><a href="#price">価格を見直す</a>／<a href="#faq">質問を見直す</a></p>
<!-- /wp:paragraph -->
"""
DRAFT = ARTICLE.replace("MARK1", "<!-- 画像候補：図解｜ケノンの価格 -->\n<!-- 装飾候補：結論 -->").replace("MARK2", "<!-- 画像候補：図解｜ケノンの保証 -->")
FINISHED = (ARTICLE.replace("MARK1", "<!-- 画像：GPT依頼 No.2｜挿絵｜ケノンの価格 -->").replace("MARK2", "<!-- 画像：GPT依頼 No.3｜挿絵｜ケノンの保証 -->")
            .replace("価格は69,800円です", "価格は<strong>69,800円</strong>です").replace("一番お得です", "<strong>一番お得</strong>です").replace("保証が3年付きます", "<strong>保証が3年</strong>付きます"))
IMG = '<!-- wp:image -->\n<figure class="wp-block-image"><img src="https://example.com/wp-content/uploads/{0}.png" alt="ケノンの{0}"/></figure>\n<!-- /wp:image -->'
FINAL = ARTICLE.replace("MARK1", IMG.format("価格") + IMG.format("公式ショップの商品ページ")).replace("MARK2", IMG.format("保証"))   # 見出しの画像2枚＋そのまま載せる公式スクリーンショット1枚
REQUESTS = "# 画像依頼リスト：ケノン\n\n## No.1 アイキャッチ（1200×630）\n- 依頼文：ケノンのアイキャッチ\n- 素材：https://example.com/official\n\n## No.2 挿絵（1200×630）\n- 依頼文：ケノンの価格\n- 素材：https://example.com/official\n\n## No.3 挿絵（1200×630）\n- 依頼文：ケノンの保証\n- 素材：https://example.com/official\n"


def noisy_png(width, height):
    """中身の詰まった画像（実際の画面を撮ったスクリーンショットの代わり）。"""
    raw = b"".join(b"\x00" + os.urandom(width) for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b"")


def png(width, height, seed):
    raw = b"".join(b"\x00" + bytes([(seed + y) % 251]) * width for y in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b"")


def research(youtube=45, chiebukuro=42):
    yt = [{"url": f"https://www.youtube.com/watch?v=vid{i:08d}", "title": f"動画{i}"} for i in range(youtube)]
    cb = [{"url": f"https://detail.chiebukuro.yahoo.co.jp/qa/question_detail/q{10000000000 + i}", "title": f"質問{i}"} for i in range(chiebukuro)]
    return {
        "is_template": False, "keyword": "ケノン 口コミ", "intent": "ケノンを買うか迷う人が、口コミから買ってよいかを判断できる", "answer": {"text": "ケノンは公式ショップで買うのが一番お得です。", "source_url": "https://example.com/official"}, "type": "pinpoint",
        "reader_questions": [{"q": q, "worst": i >= 3} for i, q in enumerate(QUESTIONS)],
        "lsi": LSI, "paa": PAA, "hint_source": "ラッコキーワード", "conditions": [{"text": t, "must": i == 0} for i, t in enumerate(CONDS)],
        "originals": [{"text": f"上位記事にない情報{i}", "source_url": "https://example.com/official"} for i in range(1, 4)],
        "situations": SITS, "serp_diff": {"top_have": ["価格と保証の表", "公式ショップとモールの違い"], "lower_lack": ["保証の条件"], "takeaway": "価格と保証を表で比べ、買う店を言い切る記事が上位にある"},
        "other_voices": VOICES if youtube < 40 or chiebukuro < 40 else [],
        "official_names": ["ケノン"], "main_term": "ケノン", "duplicate_check": {"checked": True, "existing_url": None},
        "serp": {"checked_at": "2026-12-11T09:00:00+09:00", "method": "ブラウザでGoogle検索", "results": [{"rank": i + 1, "url": f"https://media{i}.example.com/kenon", "title": f"記事{i}"} for i in range(10)]},
        "competitors_read": [{"url": f"https://media{i}.example.com/kenon", "chars": 5000 + i, "points": ["価格", "保証"]} for i in range(5)],
        "official": [{"url": "https://example.com/official", "checked_at": "2026-12-11", "facts": ["価格は69,800円"]}],
        "youtube": {"listed": yt, "deep": [{"url": y["url"], "transcript": True, "comments": 20, "findings": ["届くまで3日"]} for y in yt[:5]]},
        "chiebukuro": {"listed": cb, "deep": [{"url": c["url"], "question": True, "answers": 2, "findings": ["保証の連絡先"]} for c in cb[:5]]},
        "voice_policy": {"decision": "required", "reason": "口コミのキーワードのため"},
        "facts": [{"id": f"F{i}", "text": f"事実{i}", "source_url": "https://example.com/official", "checked_at": "2026-12-11", "class": "official"} for i in range(1, 6)]
               + [{"id": "F6", "text": "届くまで3日だった", "source_url": yt[0]["url"] if yt else "https://example.com/x", "checked_at": "2026-12-11", "class": "experience", "grade": "A", "posted_at": "2026-11-20"}],
    }


SITS = [{"who": "保証を重視して買いたい人", "wants": "どこで買えば保証が付くか", "answer": "ケノンは公式ショップで買うのがよいです"}, {"who": "できるだけ安く買いたい人", "wants": "一番安い店はどこか", "answer": "ケノンは公式ショップで買うのがよいです"},
        {"who": "すぐに使い始めたい人", "wants": "何日で届くか", "answer": "ケノンは公式ショップで買うのがよいです"}]
SIT_Q = ["【状況】" + x["who"] + "：" + x["wants"] for x in SITS]
VOICES = [{"url": f"https://blog{i}.example.net/kenon", "source": "個人ブログ", "finding": "届くまで3日ほどかかった"} for i in range(5)]
QUESTIONS = ["ケノンはどこで買うのが安いか", "ケノンの保証は何年か", "ケノンは本当に効果があるか", "ケノンが壊れたらどうなるか", "ケノンの偽物を買わない方法"]
LSI = ["ケノン 価格", "ケノン 保証", "ケノン 公式ショップ", "ケノン 69,800円", "ケノン 3年", "ケノン お得", "ケノン まとめ", "ケノン 買う"]
CONDS = ["公式の保証を受けたい", "できるだけ安く買いたい", "すぐに届けてほしい"]
COND_Q = ["【条件・必須】" + CONDS[0], "【条件・希望】" + CONDS[1], "【条件・希望】" + CONDS[2]]
PAA = ["ケノンの保証は何年ですか", "ケノンはどこで買うのが安いですか", "ケノンは本当にお得ですか"]
META = {"is_template": False, "title": "ケノンの口コミは本当？買う前に確認したい保証と価格", "title_candidates": ["a", "b", "c"], "title_reason": "答えが入っているため", "slug": "kenon-kuchikomi", "category": "美容家電", "category_fit": "ケノンは家庭用の脱毛器で、美容家電の記事だから",
        "description": "ケノンの口コミを調べ、公式ショップの価格69,800円と3年保証、買う前に確認したい点をまとめました。どこで買うのが一番お得かも分かります。",
        "lead_answers": ["公式ショップ", "一番お得"], "lsi_skip": {},
        "originals_used": [{"text": "上位記事にない情報1", "quote": "ケノンは公式ショップで買うのが一番お得です。"}, {"text": "上位記事にない情報2", "quote": "ケノンの価格は公式ショップで69,800円です。"}],
        "strong_claims": [], "spinoffs": [], "coverage": [{"q": q, "heading": "ケノンの価格は公式ショップで69,800円", "quote": "ケノンの価格は公式ショップで69,800円です。"} for q in QUESTIONS + PAA + aj.required_topics("ケノン 口コミ") + COND_Q + SIT_Q]}
WP = {"is_template": False, "site": "https://example.com", "post_id": 123, "status": "draft", "featured_media": 55, "categories": ["美容家電"], "slug": "kenon-kuchikomi",
      "internal_links_shortfall": "関連する記事がまだないサイト",
      "internal_links_checked": ["https://example.com/category/beauty/", "https://example.com/?s=ケノン", "https://example.com/sitemap/"], "verified_on": "2026-12-11", "read_back": {"at": "2026-12-11T10:00:00+09:00", "h2": 3}}
SHOTS = [{"file": "images/shot-01.png", "source_url": "https://example.com/official", "used_in": "アイキャッチ",
          "show": "as_is", "kind": "screen", "h2": "ケノンの価格は公式ショップで69,800円", "alt": "ケノン公式ショップの商品ページ。価格は69,800円", "css_width": 390}]   # 1枚は、本文にもそのまま載せる
AI_MADE = {"made": "ai_one_shot", "inputs": ["images/shot-01.png"], "prompt": "ケノンの価格を、見本と同じテイストで大きく見せる"}   # 公式の素材を渡して、AIに1枚まるごと作らせた画像の記録
NO_MATERIAL = {"reason": "公式ページが画像の保存を拒否し、公式の素材が1つも取れなかった", "tried": ["Dotのブラウザーで撮影", "プレスリリースを検索", "公式アプリのストアページを確認"]}
HEADER_FAILED = {"kind": "aio-header-shot", "url": "https://example.com/official", "made_at": "2026-12-23T08:00:00+00:00", "service": "mshots", "shots": [],
                 "failed": [{"view": "pc", "why": "画像を作れませんでした（HTTP 403）"}, {"view": "sp", "why": "画像を作れませんでした（HTTP 403）"}]}
ONE_SHOWN = {"reason": "見せる意味のある公式の絵は、商品ページの1枚だけだった", "tried": ["公式サイトのヘッダーをスマホ表示で撮影", "公式サイトの商品ページ", "プレスリリース", "公式アプリのストアページ"]}   # そのまま載せる公式の絵が2枚に届かないときの記録


def SEARCHES(n):
    return [{"query": "ケノン", "found": n}, {"query": "ケノン 口コミ", "found": min(n, 7)}, {"query": "ケノン 解約", "found": 0}]


DB = "# リサーチDB：ケノン 口コミ\n## 1. 読者\n## 2. 競合の状況\n## 3. 事実表\n## 4. 選択肢の比較メモ\n## 5. 実体験から分かったこと\n## 6. 内部リンク候補・重複記事\n## 7. 未確認・要人間確認\n" + "本文の材料。" * 300
CONCLUSION = "# 結論シート：ケノン 口コミ\n## 記事の主張（1文）\nケノンは公式ショップがよい。\n## 読者タイプ別のおすすめ\n- CTAを置く流れ：結論の直後\n" + "判断の根拠。" * 80


class Job:
    def __init__(self, test, **start):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        args = ["start", "--jobs-dir", self.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com"]
        start.setdefault("supervise", "off")
        self.sup = start["supervise"] == "on" or start.get("review_level") == "full"
        for k, v in start.items():
            args += ["--" + k.replace("_", "-"), v]
        self.code, self.out = run(args)
        self.dir = next(p for p in Path(self.tmp.name).iterdir() if p.is_dir())

    def put(self, name, data):
        path = self.dir / name
        path.parent.mkdir(exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def submit(self, run_id="maker-1", worker=None):
        return run(["submit", "--job", str(self.dir), "--run-id", run_id] + (["--worker-id", worker] if worker else []))

    def review(self, stage, run_id="boss-1", **over):
        """上司が、作業票の選んだ対象を自分で確かめて記入する。"""
        rev = json.loads((self.dir / "reviews" / f"{stage}.json").read_text(encoding="utf-8"))
        quotes = {"write": "公式ショップは保証が3年付き、価格は69,800円です。", "finish": "依頼文：ケノンの価格"}
        for i in rev["items"]:
            if i.get("skipped"):
                i.update(match=True, note="この記事の目的とは違う質問")
            elif "quote" in i:
                i.update(quote=quotes[stage], match=True)
            else:
                i.update(opened=True, seen="上司が開いて見えた内容 " + i["id"], match=True)
        for q in rev["questions"]:
            q["answer"] = True
            q.update({"quote": "ケノンは公式ショップで買うのが一番お得です。"} if "quote" in q else {"note": "本文を読んで確かめた"})
        if "peer" in rev:
            rev["peer"] = {"run_id": "peer-1", "verdict": "pass", "note": "件数と根拠を照合した"}
        rev.update(is_template=False, supervisor_run_id=run_id, verdict="pass")
        if over.get("verdict") == "return" and "items" not in over and "questions" not in over:
            # 差し戻せるのは、間違いに当たる確認に×が付いたときだけ。上司は、見つけた間違いの確認を false にする
            for q in rev["questions"]:
                if q["id"] == "mistake":
                    q["answer"] = False
        rev.update(over)
        self.put(f"reviews/{stage}.json", rev)
        return rev

    @property
    def job(self):
        return json.loads((self.dir / "job.json").read_text(encoding="utf-8"))

    def do_research(self, **kw):
        self.put("research.json", research(**kw))
        self.put("research_db.md", DB)
        self.put("conclusion.md", CONCLUSION)

    def do_write(self):
        self.put("article.html", DRAFT)
        self.put("meta.json", META)
        self.put("facts_check.json", {"is_template": False, "rows": [{"claim": f"記述{i}", "fact_id": f"F{i}", "match": True} for i in range(1, 7)]})   # F6 は実体験の事実

    def do_finish(self):
        self.put("article_finished.html", FINISHED)
        self.put("image_requests.md", REQUESTS)

    def do_images(self):
        self.put("images/hero.png", png(1200, 630, 1))
        self.put("images/h2-01.png", png(1200, 630, 2))
        self.put("images/h2-02.png", png(1200, 630, 3))
        self.put("images/shot-01.png", noisy_png(640, 360))
        self.put("images/shot-header.json", HEADER_FAILED)   # ヘッダーの保存を2ページで試して、できなかった記録（header_shot.py が残す）
        self.put("images/shot-header-2.json", dict(HEADER_FAILED, url="https://example.com/official/product"))
        self.put("images.json", {"is_template": False, "viewed": True, "engine": "Gemini", "screenshots": SHOTS, "as_is_skip": ONE_SHOWN, "style_refs": ["https://example.com/kenon-review/"], "hero": dict(AI_MADE, file="images/hero.png", alt="ケノンの口コミ", inputs=["images/shot-01.png"]),
                                 "body": [dict(AI_MADE, h2="ケノンの価格は公式ショップで69,800円", file="images/h2-01.png", alt="ケノンの価格"), dict(AI_MADE, h2="ケノンの価格まとめ", file="images/h2-02.png", alt="ケノンの保証")]})

    def do_draft(self):
        self.put("article_final.html", FINAL)
        self.put("wordpress.json", WP)

    def do_inspect(self, run_id="checker-1", **over):
        data = {"is_template": False, "run_id": run_id, "article_sha256": hashlib.sha256((self.dir / "article_final.html").read_bytes()).hexdigest(),
                "checks": {k: {"result": "pass", "note": "実際に開いて確かめた"} for k in aj.INSPECTION_CHECKS}, "verdict": "pass",
                "walkthrough": [{"who": x["who"], "quote": "ケノンの価格は公式ショップで69,800円です。", "unclear": ""} for x in SITS]}
        data.update(over)
        self.put("inspection.json", data)

    def do_publish(self):
        self.put("publish.json", {"is_template": False, "post_id": 123, "status": "publish", "url": "https://example.com/kenon-kuchikomi/", "verified": True, "verified_at": "2026-12-11T11:00:00+09:00"})
        self.put("published.html", public_page((self.dir / "article_final.html").read_text(encoding="utf-8")))

    def through(self, stage):
        for name in aj.STAGES:
            if name == stage:
                return
            getattr(self, "do_" + name)()
            who = ("checker-1", None) if name == "inspect" else ("boss-1", "maker-1") if self.sup else ("maker-1", None)
            code, out = self.submit(*who)
            if code == 2:
                self.review(name)
                code, out = self.submit(*who)
            assert code == 0, out


def public_page(article, url="https://example.com/kenon-kuchikomi/"):
    """テーマの枠に入った公開ページ。WordPressが引用符を書き換えた状態もまねる。"""
    return (f'<!doctype html><html><head><title>記事</title><link rel="canonical" href="{url}"><style>h2{{color:red}}</style></head><body><header>サイトの名前</header>'
            f'<main>{article.replace(chr(34) + "ケノン", "“ケノン")}</main><footer>運営者情報</footer><script>var h2="<h2>うその見出し</h2>";</script></body></html>')


def run(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = aj.main(args)
    return code, buf.getvalue()


class ArticleJobTests(unittest.TestCase):
    def test_start_shows_research_brief_and_template_cannot_pass(self):
        j = Job(self)
        self.assertIn("工程1/7 リサーチ", j.out)
        self.assertIn("この工程が合格するまで、本文を書かない", j.out)
        self.assertIn("yamaken-seo-research/references/research_guide.md", j.out)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("ひな形のまま", out)
        self.assertEqual(j.job["stage"], "research")

    def test_writing_cannot_start_before_research_passes(self):
        j = Job(self)
        j.do_write()
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertEqual(j.job["stage"], "research")
        self.assertEqual(j.job["passes"], [])

    def test_thin_research_is_rejected_with_specific_counts(self):
        j = Job(self)
        j.do_research(youtube=3, chiebukuro=0)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("YouTubeが一覧3件・深読み3件", out)
        self.assertIn("Yahoo!知恵袋が一覧0件・深読み0件", out)
        self.assertIn("方法を2つ以上", out)

    def test_shortfall_with_reason_proceeds_and_is_reported(self):
        j = Job(self)
        data = research(youtube=12, chiebukuro=0)
        data["youtube"]["shortfall"] = {"reason": "該当する動画が12本しかなかった", "tried": ["YouTubeの検索結果をブラウザで開いた"], "searches": SEARCHES(12)}
        data["chiebukuro"]["shortfall"] = {"reason": "確認画面が出て一覧を開けなかった", "tried": ["ブラウザで開いた", "Web検索で質問を探した"],
                                           "searches": [{"query": q, "found": None, "blocked": "確認画面が出て結果を開けなかった"} for q in ("ケノン", "ケノン 口コミ", "ケノン 保証")]}
        j.put("research.json", data)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("YouTube 一覧12・深読み5", out)
        self.assertIn("不足：YouTube 一覧12件", out)
        self.assertEqual(j.job["stage"], "write")
        self.assertIn("工程2/7 構成・執筆", out)

    def test_research_rejects_placeholder_urls_duplicates_and_existing_article(self):
        j = Job(self)
        data = research()
        data["youtube"]["listed"] = [{"url": "https://www.youtube.com/watch?v=samevideo01", "title": "x"}] * 45
        data["chiebukuro"]["listed"] = [{"url": "https://example.com/not-chiebukuro", "title": "x"}] * 42
        data["duplicate_check"]["existing_url"] = "https://example.com/old/"
        j.put("research.json", data)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("YouTubeが一覧1件", out)
        self.assertIn("Yahoo!知恵袋のURLとして読めない行が42件", out)
        self.assertIn("同じ検索意図の記事が既にあります", out)

    def test_full_run_reaches_done_and_status_reports_research_counts(self):
        j = Job(self)
        j.through(None)
        self.assertEqual((j.job["stage"], j.job["state"]), ("done", "done"))
        code, out = run(["status", "--jobs-dir", j.tmp.name])
        self.assertIn("完了｜検索10／競合5／公式1／YouTube 一覧45・深読み5／知恵袋 一覧42・深読み5／事実6｜不足なし", out)
        self.assertTrue((j.dir / "checks/check_article.json").is_file())
        self.assertTrue((j.dir / "checks/check_decoration.json").is_file())

    def test_write_runs_original_checker_and_blocks_grade_b_facts(self):
        j = Job(self)
        j.do_research()
        data = research()
        data["facts"].append({"id": "F7", "text": "未確認の話", "source_url": "https://example.com/official", "checked_at": "2026-12-11", "class": "experience", "grade": "B"})
        j.put("research.json", data)
        self.assertEqual(j.submit()[0], 0)
        j.do_write()
        j.put("article.html", DRAFT.replace("まとめ", "おわりに"))
        j.put("facts_check.json", {"is_template": False, "rows": [{"claim": f"記述{i}", "fact_id": f"F{i}", "match": True} for i in range(1, 8)]})
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("本文チェック：最後のH2に「まとめ」が入っていません", out)
        self.assertIn("信頼度Bの事実（F7）", out)

    def test_finish_rejects_leftover_marks(self):
        j = Job(self)
        j.through("finish")
        j.put("article_finished.html", DRAFT)
        j.put("image_requests.md", REQUESTS)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("装飾チェック：②の目印が", out)

    def test_images_need_every_h2_right_size_and_distinct_files(self):
        j = Job(self)
        j.through("images")
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        data["body"] = data["body"][:1]
        j.put("images.json", data)
        self.assertIn("画像のないH2が1個あります：ケノンの価格まとめ", j.submit()[1])
        j.do_images()
        j.put("images/h2-02.png", png(1080, 1080, 3))
        self.assertIn("寸法が1080×1080です", j.submit()[1])
        j.do_images()
        j.put("images/h2-02.png", png(1200, 630, 2))
        self.assertIn("と同じ画像です", j.submit()[1])
        j.do_images()
        self.assertEqual(j.submit()[0], 0)

    def test_draft_rejects_placeholders_and_early_publish(self):
        j = Job(self)
        j.through("draft")
        j.do_draft()
        j.put("article_final.html", FINAL + '<a href="AFF_LINK" rel="noopener sponsored">申し込む</a>')
        wp = json.loads((j.dir / "wordpress.json").read_text(encoding="utf-8"))
        wp["status"] = "publish"
        j.put("wordpress.json", wp)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("仮の広告リンク（AFF_LINK）", out)
        self.assertIn("この工程では下書き（draft）で保存します", out)

    def test_inspection_needs_a_different_run_and_the_inspected_version(self):
        j = Job(self)
        j.through("inspect")
        j.do_inspect(run_id="maker-1")
        self.assertIn("制作（担当・上司）と同じ実行では検品できません", j.submit("maker-1")[1])
        j.do_inspect(article_sha256="0" * 64)
        self.assertIn("article_sha256 が、いまの article_final.html と一致しません", j.submit("checker-1")[1])
        j.do_inspect(checks={"facts": {"result": "pass", "note": "照合した。問題なし"}})
        self.assertIn("検品項目", j.submit("checker-1")[1])
        j.do_inspect()
        self.assertEqual(j.submit("checker-1")[0], 0)
        self.assertEqual(j.job["stage"], "publish")

    def test_publish_is_blocked_when_article_changed_after_inspection(self):
        j = Job(self)
        j.through("publish")
        j.put("article_final.html", FINAL.replace("69,800円", "59,800円"))
        j.do_publish()
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("検品に合格した後で article_final.html が変わっています", out)

    def test_publish_must_use_the_same_post(self):
        j = Job(self)
        j.through("publish")
        j.do_publish()
        data = json.loads((j.dir / "publish.json").read_text(encoding="utf-8"))
        data["post_id"] = 999
        j.put("publish.json", data)
        self.assertIn("新しく投稿し直さず", j.submit()[1])

    def test_return_sends_job_back_and_requires_downstream_updates(self):
        j = Job(self)
        j.through("inspect")
        j.do_inspect(verdict="return", return_to="write", return_reasons=["価格が公式と違う"])
        code, out = j.submit("checker-1")
        self.assertEqual(code, 0, out)
        self.assertIn("検品で差し戻し", out)
        self.assertEqual(j.job["stage"], "write")
        self.assertTrue(all(p.get("superseded") for p in j.job["passes"] if p["stage"] != "research"))
        j.put("article.html", DRAFT.replace("3年付き、", "3年付きで、"))
        self.assertEqual(j.submit()[0], 0)
        code, out = j.submit()  # finish: article.html が変わったのに article_finished.html が前回のまま
        self.assertEqual(code, 1)
        self.assertIn("前の工程の成果物（article.html）が変わっています", out)
        j.put("article_finished.html", FINISHED.replace("3年付き、", "3年付きで、"))
        self.assertEqual(j.submit()[0], 0)

    def test_draft_only_mode_ends_after_inspection(self):
        j = Job(self, publish_mode="draft_only")
        j.through("publish")
        self.assertEqual((j.job["stage"], j.job["state"]), ("done", "done_draft"))
        self.assertIn("完了（下書きまで）", run(["status", "--job", str(j.dir)])[1])

    def test_supervisor_gets_the_brief_to_hand_over_and_must_check_after_machine_pass(self):
        j = Job(self, supervise="on")
        for text in ("【運営Dot本体がすること】この工程は、調べる係（新しいサブエージェント）に任せる", "運営Dot本体は、資料や本文を読まない・成果物を作らない", "―― 担当への指示（ここから）――",
                     "担当が自分で実行する（機械の検査）", "submit --job " + str(j.dir) + " --run-id <担当の実行ID>\n", "運営Dot本体へ「工程1：上司の確認待ち」とだけ返す", "確認の記録（reviews/）は、担当が書かない",
                     "確かめる係（担当とは別の、新しいサブエージェント）を立てて実行させる", "--run-id <確かめる係の実行ID> --worker-id <担当の実行ID>", "読んだそばから research.json に書き足す"):
            self.assertIn(text, j.out)
        j.do_research()
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2)
        for text in ("機械の検査は合格。上司の確認待ちです", "検索10／競合5／公式1", "［公式・販売店］https://example.com/official", "担当の記録：価格は69,800円", "［YouTube］", "［Yahoo!知恵袋］", "［事実表］", "reviews/research.json"):
            self.assertIn(text, out)
        self.assertEqual((j.job["stage"], j.job["attempts"]["research"]), ("research", 0))
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)  # 記入するまで進めない
        rev = j.review("research")
        self.assertEqual([i["kind"] for i in rev["items"]], ["公式・販売店", "競合記事", "YouTube", "Yahoo!知恵袋", "事実表", "事実表"])
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)
        self.assertIn("上司の確認：7項目（担当と別の実行）", out)
        self.assertIn("工程2/7 構成・執筆", out)
        self.assertIn("｜上司確認1/4", run(["status", "--job", str(j.dir)])[1])
        self.assertEqual(j.job["passes"][0]["supervisor"]["worker_run_id"], "maker-1")

    def test_thin_listing_needs_broad_searches_and_cannot_hide_what_was_found(self):
        j = Job(self)
        data = research(youtube=0, chiebukuro=1)
        why = {"reason": "解約の動画は見つからなかった", "tried": ["YouTubeで検索した", "Googleの動画検索でも探した"]}
        data["youtube"]["shortfall"] = dict(why)
        data["chiebukuro"]["shortfall"] = dict(why, searches=SEARCHES(1))
        data["facts"][-1]["source_url"] = "https://example.com/official"
        j.put("research.json", data)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("YouTube：キーワードそのままの検索だけで終わりにしないでください", out)
        self.assertNotIn("Yahoo!知恵袋：キーワードそのまま", out)
        data["youtube"]["shortfall"]["searches"] = [{"query": "ケノン 解約", "found": 0}, {"query": "ケノン 解約 方法", "found": 0}, {"query": "ケノン 解約できない", "found": 0}]
        j.put("research.json", data)
        self.assertIn("うち1つは正式名称だけ", j.submit()[1])
        data["youtube"]["shortfall"]["searches"] = SEARCHES(15)
        j.put("research.json", data)
        self.assertIn("「ケノン」で関係のある結果が15件あったと記録しているのに、一覧は0件です", j.submit()[1])
        data["youtube"]["shortfall"]["searches"] = SEARCHES(0)
        j.put("research.json", data)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("YouTube 一覧0件・深読み0件", out)

    def test_supervisor_repeats_the_search_when_a_shortfall_is_claimed(self):
        j = Job(self, supervise="on")
        self.assertIn("作業票の版：", j.out)
        self.assertIn("上司の確認：あり", j.out)
        data = research(youtube=0, chiebukuro=42)
        data["youtube"]["shortfall"] = {"reason": "解約の動画は見つからなかった", "tried": ["YouTubeで検索した", "Googleの動画検索でも探した"], "searches": SEARCHES(0)}
        data["facts"][-1]["source_url"] = "https://example.com/official"
        j.put("research.json", data)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        self.assertIn("［不足の確認（YouTube）］https://www.youtube.com/results?search_query=%E3%82%B1%E3%83%8E%E3%83%B3", out)
        self.assertIn("担当の記録：「ケノン」で検索：関係のある結果 0件／一覧 0件", out)
        rev = j.review("research")
        check = next(i for i in rev["items"] if i["kind"].startswith("不足の確認"))
        others = [i for i in rev["items"] if i is not check]
        self.assertIn("found に、上司が同じ語で検索して見えた", j.submit("boss-1", "maker-1")[1])
        j.review("research", items=others + [dict(check, found=18)])
        self.assertIn("上司が見た件数（18件）が担当の一覧（0件）より多いのに、match が true です", j.submit("boss-1", "maker-1")[1])
        j.review("research", items=others + [dict(check, found=18, match=False)])
        self.assertIn("合っていない項目があるのに verdict が pass です", j.submit("boss-1", "maker-1")[1])
        j.review("research", items=others + [dict(check, found=18, match=False)], verdict="return", return_reasons=["「ケノン」でYouTubeを検索すると関係のある動画が18件ある。一覧に入れて深読みすること"])
        code, out = j.submit("boss-1", "maker-1")
        self.assertIn("↩ 上司の差し戻し", out)
        j.put("research.json", research())
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        j.review("research")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)

    def test_every_move_is_logged_and_the_progress_board_is_rebuilt(self):
        j = Job(self, supervise="on")
        board = Path(j.tmp.name) / "progress.html"
        self.assertIn("進行ボード：", j.out)
        self.assertIn("受け取り待ち｜工程1/7 リサーチ", board.read_text(encoding="utf-8"))
        j.do_research(youtube=3)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("進行ボード：", out)
        page = board.read_text(encoding="utf-8")
        for text in ("やり直し：受け取り待ち｜工程1/7 リサーチ", "やり直し：リサーチ 不合格1回", "リサーチ：不合格（", "YouTubeが一覧3件・深読み3件", "上司 boss-1／担当 maker-1"):
            self.assertIn(text, page)
        j.do_research()
        j.submit("boss-1", "maker-1")
        j.submit("boss-1", "maker-1")  # 記入前にもう一度実行しても、同じ記録を重ねない
        self.assertIn("上司の確認待ち｜工程1/7 リサーチ", board.read_text(encoding="utf-8"))
        j.review("research", verdict="return", return_reasons=["S3のYouTubeは別の商品の動画だった"])
        j.submit("boss-1", "maker-1")
        page = board.read_text(encoding="utf-8")
        self.assertIn("やり直し：リサーチ 不合格1回・差し戻し1回", page)
        self.assertIn("S3のYouTubeは別の商品の動画だった", page)
        data = research()
        data["youtube"]["deep"][0]["findings"] = ["届くまで4日"]
        j.put("research.json", data)
        j.submit("boss-1", "maker-1")
        j.review("research")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        self.assertEqual([e["kind"] for e in j.job["events"]], ["start", "fail", "review_wait", "review_return", "review_wait", "pass"])
        page = board.read_text(encoding="utf-8")
        for text in ("受け取り待ち｜工程2/7 構成・執筆", "リサーチ：合格", "上司が確かめた内容（8項目）", "リサーチ：上司の判定は差し戻し（7項目）", "リサーチ：上司の判定は合格（1項目）", '<a href="https://example.com/official" rel="noopener">', "上司が見た内容：上司が開いて見えた内容 S1", '<span class="ok">合う</span>', "30分以上動きのない記事があります", "data-open>最後の動き", "上司の確認 1項目（担当と別の実行）", "検索10／競合5／公式1", "上司確認1/4（差し戻し1）"):
            self.assertIn(text, page)
        state = json.loads((Path(j.tmp.name) / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual((state["totals"]["sites"], state["totals"]["articles"], state["totals"]["working"]), (1, 1, 1))
        self.assertEqual([x["state"] for x in state["floors"][0]["articles"][0]["steps"]][:3], ["pass", "now", "todo"])

    def test_board_covers_all_sites_escapes_text_and_copies_to_the_published_folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        jobs, out = Path(tmp.name) / "jobs", Path(tmp.name) / "site"
        run(["start", "--jobs-dir", str(jobs), "--floor", "サブスクの窓口", "--site", "https://a.example.com", "--keyword", "<script>alert(1)</script> 解約", "--board-dir", str(out)])
        run(["start", "--jobs-dir", str(jobs), "--floor", "みんシム", "--site", "javascript:alert(1)", "--keyword", "ahamo 評判"])
        held = next(p for p in jobs.iterdir() if p.is_dir() and "ahamo" in (p / "job.json").read_text(encoding="utf-8"))
        code, text = run(["hold", "--job", str(held), "--reason", "公式ページが開けず確認できない"])
        self.assertIn(str(out / "progress.html"), text)
        page = (out / "progress.html").read_text(encoding="utf-8")
        self.assertEqual(page, (jobs / "progress.html").read_text(encoding="utf-8"))
        for text in ("2サイト・2記事", "サブスクの窓口（1）", "みんシム（1）", "&lt;script&gt;alert(1)&lt;/script&gt; 解約", "保留の理由：公式ページが開けず確認できない", "https://a.example.com"):
            self.assertIn(text, page)
        self.assertNotIn("<script>alert", page)
        self.assertEqual(page.count("<script"), 1)
        self.assertNotIn("javascript:", page)
        (out / "progress.html").unlink()
        code, text = run(["board", "--jobs-dir", str(jobs)])
        self.assertEqual(code, 0)
        self.assertTrue((out / "progress.html").is_file())

    def test_open_jobs_are_listed_first_with_the_command_to_continue(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertIn("途中の作業票はありません", run(["status", "--jobs-dir", tmp.name, "--open"])[1])
        for kw in ("記事A", "記事B", "記事C"):
            run(["start", "--jobs-dir", tmp.name, "--floor", "floor-1", "--keyword", kw, "--supervise", "off"])
        dirs = {json.loads((p / "job.json").read_text(encoding="utf-8"))["keyword"]: p for p in Path(tmp.name).iterdir() if p.is_dir()}
        run(["submit", "--job", str(dirs["記事B"]), "--run-id", "maker-1"])  # ひな形のままなので不合格 → やり直し中
        run(["hold", "--job", str(dirs["記事C"]), "--reason", "公式ページが開けず確認できない"])
        code, out = run(["status", "--jobs-dir", tmp.name, "--open"])
        self.assertIn("途中の作業票：2件", out)
        self.assertLess(out.index("記事B"), out.index("記事A"))
        self.assertNotIn("記事C", out)
        self.assertIn(f"next --job {dirs['記事B']}", out)

    def test_job_made_by_an_older_version_keeps_its_history_when_continued(self):
        j = Job(self)
        j.through("finish")
        job = j.job
        del job["events"]
        j.put("job.json", job)
        j.do_finish()
        self.assertEqual(j.submit()[0], 0)
        self.assertEqual([(e["stage"], e["kind"]) for e in j.job["events"]], [("research", "pass"), ("write", "pass"), ("finish", "pass")])

    def test_official_assets_are_pre_approved_unless_the_site_turns_them_off(self):
        j = Job(self)
        self.assertEqual(j.job["assets"], "official_ok")
        j.through("finish")
        out = run(["next", "--job", str(j.dir)])[1]
        for text in ("公式素材：本人が使用を許可済み", "改変せずそのまま使う", "止めない・保留にしない・本人に質問しない"):
            self.assertIn(text, out)
        self.assertNotIn("公式素材：", j.out)  # リサーチの指示には出さない
        k = Job(self, assets="no_official")
        k.through("finish")
        self.assertIn("公式素材：このサイトでは使わない設定", run(["next", "--job", str(k.dir)])[1])

    def test_since_counts_the_day_in_japan_not_in_utc(self):
        # 記録の時刻はUTC。日本時間の0時〜9時に動いた作業票を、前の日に数えない
        self.assertEqual(aj.day_of("2026-12-21T20:00:00+00:00"), "2026-12-22")
        self.assertEqual(aj.day_of("2026-12-21T14:59:59Z"), "2026-12-21")
        self.assertEqual(aj.day_of("2026-12-22"), "2026-12-22")
        self.assertEqual(aj.day_of(None), "")
        j = Job(self)
        job = json.loads((j.dir / "job.json").read_text(encoding="utf-8"))
        real = aj.load_job
        aj.load_job = lambda d: dict(real(d), updated_at="2026-12-21T20:00:00+00:00")     # 日本時間では 12/22 05:00
        self.addCleanup(lambda: setattr(aj, "load_job", real))
        self.assertIn(job["keyword"], run(["status", "--jobs-dir", j.tmp.name, "--since", "2026-12-22"])[1])
        self.assertIn("作業票はありません", run(["status", "--jobs-dir", j.tmp.name, "--since", "2026-12-23"])[1])

    def test_running_out_of_disk_space_is_said_before_the_work_stops(self):
        # 空きがなくなってから気づくと、作業票も提出も書けず、全部の記事が止まる。減ってきた時点で知らせる
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        jobs = tmp.name
        run(["plan", "--jobs-dir", jobs, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1", "--add", "A1"])
        free = [100000]
        real = aj.disk_free
        aj.disk_free = lambda base: free[0]
        self.addCleanup(lambda: setattr(aj, "disk_free", real))
        self.assertNotIn("［容量］", run(["today", "--jobs-dir", jobs])[1])
        free[0] = 300
        out = run(["today", "--jobs-dir", jobs])[1]
        self.assertIn("［容量］作業票の保存先の空きが、300MiBに減っています（500MiBを切ると知らせます）。作業は続ける。", out)
        self.assertIn("1日のまとめで本人へ知らせる（消してよい候補と、空く量を添える）", out)
        self.assertIn(" start --jobs-dir ", out)                    # 知らせるだけで、仕事は配る
        free[0] = 3
        out = run(["today", "--jobs-dir", jobs])[1]
        self.assertIn("［容量］作業票の保存先の空きが、あと3MiBです。このままでは、成果物・作業票・提出の記録を保存できません。", out)
        for word in ("新しい記事は始めず、進行中の記事の提出を先に終える", "本人へのお願いを1回だけ出す", "本人の返事なしには消さない"):
            self.assertIn(word, out)
        doctor = run(["doctor", "--jobs-dir", jobs, "--floor", "floor-1"])[1]
        self.assertIn("× 保存先の空き：あと3MiB。成果物や作業票を保存できなくなる。空きを作ってから始める", doctor)
        free[0] = 300
        self.assertIn("△ 保存先の空き：あと300MiB。", run(["doctor", "--jobs-dir", jobs, "--floor", "floor-1"])[1])
        free[0] = None                                               # 空きを調べられない実行環境では、何も言わない
        self.assertNotIn("［容量］", run(["today", "--jobs-dir", jobs])[1])
        self.assertGreaterEqual(REAL_DISK_FREE(jobs), 0)               # 本物は、保存先の空きをMiBで返す
        self.assertIsNone(REAL_DISK_FREE(str(Path(jobs) / "no" / "such" / "folder")))

    def test_daily_plan_hands_out_work_across_sites_within_the_parallel_limit(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        jobs = tmp.name
        self.assertIn("ノルマ表がありません", run(["today", "--jobs-dir", jobs])[1])
        run(["plan", "--jobs-dir", jobs, "--floor", "サイトA", "--site", "https://a.example.com", "--daily", "3", "--add", "A1", "--add", "A2", "--add", "A3", "--add", "A4"])
        run(["plan", "--jobs-dir", jobs, "--floor", "サイトB", "--site", "https://b.example.com", "--daily", "2", "--publish-mode", "draft_only", "--add", "B1"])
        code, out = run(["plan", "--jobs-dir", jobs, "--floor", "サイトC", "--daily", "1", "--assets", "no_official", "--assets-reason", "本人の指示「このサイトは公式の写真とロゴを使わないで」", "--add", "C1", "--add", "C1", "--parallel", "4"])
        for text in ("ノルマ表（サブエージェントの枠は4つ｜", "サイトA｜1日3記事以上（着手予定がある限り続ける）｜公開まで｜公式素材を使う（本人が許可済み）｜キーワード残り4件", "サイトB｜1日2記事以上（着手予定がある限り続ける）｜下書きまで", "サイトC｜1日1記事以上（着手予定がある限り続ける）｜公開まで｜公式素材を使わない（画像は図解だけ。スクリーンショット・写真・ロゴなし）｜キーワード残り1件"):
            self.assertIn(text, out)
        code, out = run(["today", "--jobs-dir", jobs])
        self.assertIn("3サイト｜1日の最低ライン 合計6記事｜完了0・進行中0・着手予定6｜サブエージェントの枠は4つ（空いたらすぐ次を配る）｜時間帯を問わず、着手予定がある限り続ける", out)
        self.assertIn("2. 新しく始める記事（4件。start を実行したら、記事ごとに調べる係（新しいサブエージェント）を立てて、同時に渡す）", out)
        starts = [line for line in out.splitlines() if " start --jobs-dir " in line]
        self.assertEqual([line.split("：")[0].strip() for line in starts], ["サイトA", "サイトB", "サイトC", "サイトA"])
        self.assertIn('--floor "サイトB" --site https://b.example.com --keyword "B1" --publish-mode draft_only --assets official_ok', out)
        self.assertIn("注意：サイトB はキーワードが足りません（着手予定の残り0本・1日の最低ライン2本・今日あと1記事分）", out)
        self.assertIn("本人に聞かずに、rules/genre-keyword.md の手順で次のキーワードを選び、plan --floor \"サイトB\" --add で足す", out)
        self.assertIn("(1) 同じ検索意図に答えている記事がサイトにない、(2) 公式・販売店のページを開いて確かめられる", out)
        for floor, kw, extra in (("サイトA", "A1", []), ("サイトB", "B1", ["--publish-mode", "draft_only"]), ("サイトC", "C1", ["--assets", "no_official"]), ("サイトA", "A2", [])):
            run(["start", "--jobs-dir", jobs, "--floor", floor, "--keyword", kw, "--supervise", "off"] + extra)
        code, out = run(["today", "--jobs-dir", jobs])
        self.assertIn("完了0・進行中4・着手予定2", out)
        self.assertIn("1. 途中の作業票を先に進める（4件", out)
        self.assertIn("2. 同時に進める上限に達しています", out)
        held = next(p for p in Path(jobs).iterdir() if p.is_dir() and json.loads((p / "job.json").read_text(encoding="utf-8"))["keyword"] == "C1")
        run(["hold", "--job", str(held), "--reason", "公式ページが開けず確認できない"])
        code, out = run(["today", "--jobs-dir", jobs])  # 保留はノルマに数えず、空いた枠で次の記事を始める
        self.assertIn('--floor "サイトA" --site https://a.example.com --keyword "A3"', out)
        page = (Path(jobs) / "progress.html").read_text(encoding="utf-8")
        for text in ("今日のノルマ 0/6記事", '<table class="ov">', "今日 0/3・進行中2・保留0・完了0・キーワード残り2", "保留1件は、運営Dotが次の起動で見直します"):
            self.assertIn(text, page)

    def test_work_continues_past_the_daily_minimum_while_keywords_remain(self):
        j = Job(self)
        jobs = j.tmp.name
        run(["plan", "--jobs-dir", jobs, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1", "--add", "ケノン 口コミ", "--add", "K2", "--add", "K3"])
        j.through(None)
        code, out = run(["today", "--jobs-dir", jobs])
        self.assertIn("達成：floor-1 今日 1/1（最低ラインは達成。着手予定があと2件あるので続ける）", out)
        self.assertIn("2. 新しく始める記事（2件。", out)
        for word in ('--keyword "K2"', '--keyword "K3"', "昼夜を問わず、「着手予定の記事は、すべて終わりました」と表示されるまで繰り返します", "次の定期実行を待ちません"):
            self.assertIn(word, out)
        code, out = run(["plan", "--jobs-dir", jobs, "--floor", "floor-1", "--pace", "daily"])   # 1日の本数で止めたいサイトは、そう設定できる
        self.assertIn("floor-1｜1日1記事まで｜", out)
        code, out = run(["today", "--jobs-dir", jobs])
        self.assertNotIn(" start --jobs-dir ", out)
        self.assertIn("達成：floor-1 今日 1/1\n", out + "\n")
        self.assertIn("今日の分が終わりました。日付が変わったら、続きをすぐ始めます", out)
        run(["plan", "--jobs-dir", jobs, "--floor", "floor-1", "--pace", "continuous"])
        for kw in ("K2", "K3"):
            run(["start", "--jobs-dir", jobs, "--floor", "floor-1", "--keyword", kw, "--supervise", "off"])
        for d in Path(jobs).iterdir():
            if d.is_dir() and (d / "job.json").is_file() and json.loads((d / "job.json").read_text(encoding="utf-8"))["stage"] != "done":
                run(["hold", "--job", str(d), "--reason", "公式ページが開けず確認できないため保留"])
        out = run(["today", "--jobs-dir", jobs])[1]
        self.assertIn("今回配れる作業はありません。完了扱いにせず", out)
        self.assertNotIn("着手予定の記事は、すべて終わりました", out)
        self.assertIn("注意：floor-1 はキーワードが足りません（着手予定の残り0本・1日の最低ライン1本）", out)
        self.assertIn("保留の見直し（2件。本人の指示を待たずに、1件ずつどれかに決める）", out)

    def test_sub_agents_are_named_with_their_model_and_recorded_when_they_take_a_job(self):
        j = Job(self, supervise="on")
        jobs = j.tmp.name
        code, out = run(["plan", "--jobs-dir", jobs, "--floor", "floor-1", "--daily", "1", "--add", "K2"])
        self.assertIn("サブエージェントは GPT-6.3 Astra・推論レベル Extra High", out)
        for cmd in (["today", "--jobs-dir", jobs], ["status", "--open", "--jobs-dir", jobs]):
            out = run(cmd)[1]
            for word in ("サブエージェントの枠は5つ。役割は工程で分けるが、サブエージェントを役割に固定しない", "仕事1つごとに新しいサブエージェントを立て、終わったら枠を空ける",
                         "調べる係＝リサーチと分析（工程1）｜書く係＝執筆と装飾（工程2・3）｜撮る係＝公式画面のスクリーンショット（執筆と同時に進める）｜画像の係＝画像の制作（工程4）｜確かめる係＝工程ごとの上司の確認と、検品（工程6）",
                         "画像（工程4）も、枠を使って、画像の係（新しいサブエージェント）に配る", "同じサイトの記事でも、枠が空いていれば同時に進める", "運営Dot本体は、画像を抱えない",
                         "サブエージェントが画像を生成できない環境だけ、運営Dot本体が新規チャットで生成して、ファイルを作業票に保存する（止めない）",
                         "下書き保存と公開（工程5・7）は、WordPressの接続を使える新規チャットで行う（サブエージェントの枠を使わない。同じサイトでは1件ずつ）",
                         "運営Dot本体は、配るだけにする", "資料や本文を読まない・成果物を作らない・確認もしない", "枠が1つ空いたら、ほかの担当の完了を待たずに today を実行して", "仕事ごとに時間の目安がある",
                         "サブエージェントは「GPT-6.3 Astra・推論レベル Extra High」で起動する", "指定にいちばん近い、使える組み合わせで進め", "指定より上の推論レベルへ、勝手に上げない",
                         "同じ投稿の編集と公開は、1人ずつ", '--model "<使ったモデル・推論レベル>"'):
                self.assertIn(word, out)
        self.assertIn("サブエージェントに分けて並列で進めてよい", run(["next", "--job", str(j.dir)])[1])
        run(["next", "--job", str(j.dir), "--run-id", "maker-1", "--model", "GPT-6.3 Astra・Extra High"])
        self.assertEqual(j.job["events"][-1]["model"], "GPT-6.3 Astra・Extra High")
        self.assertIn("（実行 maker-1｜GPT-6.3 Astra・Extra High）", (Path(jobs) / "progress.html").read_text(encoding="utf-8"))
        code, out = run(["plan", "--jobs-dir", jobs, "--agent-model", "自分の契約で使える最上位モデル", "--agent-effort", "High"])   # 使えるモデルが違う人は、自分のものに変えられる
        self.assertIn("サブエージェントは 自分の契約で使える最上位モデル・推論レベル High", out)
        self.assertIn("サブエージェントは「自分の契約で使える最上位モデル・推論レベル High」で起動する", run(["today", "--jobs-dir", jobs])[1])

    def test_finished_articles_from_earlier_days_are_folded_into_one_line_each(self):
        j = Job(self)
        j.through(None)
        job = j.job
        job["updated_at"] = "2026-01-05T03:00:00+00:00"
        j.put("job.json", job)
        run(["board", "--jobs-dir", j.tmp.name])
        page = (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8")
        self.assertIn("これまでに完了した記事（1件。新しい順に1件を表示）", page)
        self.assertIn("01/05 12:00　ケノン 口コミ　公開済み", page)
        self.assertNotIn("これまでの動き", page)
        state = json.loads((Path(j.tmp.name) / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual((state["totals"]["articles"], state["totals"]["done"], state["floors"][0]["articles"]), (1, 1, []))

    def test_review_findings_are_enforced_lead_answers_reader_questions_and_no_review_links(self):
        j = Job(self)
        data = research()
        data["reader_questions"] = data["reader_questions"][:4]
        j.put("research.json", data)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        self.assertIn("reader_questions に、このキーワードで検索する人の疑問を5つ以上", j.submit()[1])
        j.do_research()
        self.assertEqual(j.submit()[0], 0)
        self.assertIn("導入文（最初のH2より前）の最初に、検索した人が一番知りたい答えを", run(["next", "--job", str(j.dir)])[1])
        j.do_write()
        cases = (
            (dict(META, lead_answers=["公式ショップ"]), None, "導入文に答えがありません"),
            (dict(META, lead_answers=["公式ショップ", "0120-000-000"]), None, "導入文にない語：0120-000-000"),
            (dict(META, coverage=META["coverage"][:3] + [{"q": QUESTIONS[3], "heading": "本文にない見出し"}, {"q": QUESTIONS[4], "skip_reason": "別の記事で扱うため"}] + META["coverage"][5:]), None, "読者の疑問に答える見出しがありません（1件）"),
            (dict(META, coverage=[c for c in META["coverage"] if c["q"] != PAA[0] and "悪い口コミ" not in c["q"]]), None, "読者の疑問に答える見出しがありません（2件）"),
            (dict(META, title="ケノンの口コミ"), None, "タイトルは20〜45字で、キーワードの語（ケノン・口コミ）をすべて入れてください（いま7字）"),
            (dict(META, description="短い"), None, "description（検索結果に出る説明文）を、60〜130字で"),
            (dict(META, originals_used=[{"text": "x", "quote": "本文にない作り話の一文です"}]), None, "上位記事にない情報（research.json の originals）が、本文で使われていません"),
            (META, DRAFT.replace("wp:loos/faq", "wp:paragraph").replace("swell-block-faq", "x"), "「よくある質問」を、テーマのFAQブロック"),
            (META, DRAFT.replace('<div class="swell-block-faq__item"><dt class="faq_q">ケノンは本当にお得ですか</dt><dd class="faq_a"><p>ケノンは公式ショップならお得です。</p></dd></div>', ""), "よくある質問が3問未満です"),
            (dict(META, coverage=[dict(c, quote="本文にない作り話の一文です") if c["q"] == QUESTIONS[0] else c for c in META["coverage"]]), None, "見出しを当てはめるだけでは通りません"),
            (META, DRAFT + '<p><a href="https://shop.example.com/review/574550.html">購入した人の例</a></p>', "レビューへのリンクが本文にあります"),
            (META, DRAFT.replace("価格は公式ショップで69,800円です。</p>", "価格は公式ショップで69,800円です。購入確認済みの例もあります。</p>", 1), "出どころが分かる形で本文に書いています"),
            (dict(META, category="未分類"), None, "未分類のままにしない"),
            (dict(META, category_fit=""), None, "category_fit に、そのカテゴリーにした理由"),
            (dict(META, category_fit="なんとなく"), None, "合わないカテゴリーへ入れません"),
            (META, DRAFT + '<p><a href="https://review.rakuten.co.jp/item/1/1/">購入者のレビュー</a></p>', "レビューへのリンクが本文にあります"),
        )
        for meta, article, message in cases:
            j.put("meta.json", meta)
            j.put("article.html", article or DRAFT)
            code, out = j.submit()
            self.assertEqual(code, 1, message)
            self.assertIn(message, out)
        j.do_write()
        self.assertEqual(j.submit()[0], 0)

    def test_images_need_official_screenshots_site_style_and_site_size(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sample = Path(tmp.name) / "見本1.png"
        sample.write_bytes(png(1200, 675, 7))
        j = Job(self, body_size="1200x675")
        j.through("images")
        self.assertIn("すべてのH2に1枚ずつ（1200×675）", run(["next", "--job", str(j.dir)])[1])
        j.do_images()
        self.assertIn("寸法が1200×630です。1200×675で作ってください", j.submit()[1])
        j.put("images/h2-01.png", png(1200, 675, 2))
        j.put("images/h2-02.png", png(1200, 675, 3))
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        j.put("images.json", dict(data, screenshots=[], engine=""))
        out = j.submit()[1]
        self.assertIn("公式ページのスクリーンショットがありません", out)
        j.put("images/blank.png", png(1200, 675, 9))
        j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], file="images/blank.png")]))
        self.assertIn("スクリーンショット images/blank.png は、ほとんどが余白です", j.submit()[1])
        j.put("images/crop.png", noisy_png(546, 80))
        j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], file="images/crop.png")]))
        self.assertIn("スクリーンショット images/crop.png は小さすぎます（546×80）", j.submit()[1])
        self.assertNotIn("作り直しの記事：前回の画像", run(["next", "--job", str(j.dir)])[1])
        self.assertIn("engine に、画像を作った道具の名前", out)
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--style-add", str(sample), "--style-add", str(Path(tmp.name) / "ない.png")])
        self.assertIn("デザイン見本1枚", run(["plan", "--jobs-dir", j.tmp.name])[1])
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("デザイン見本を参照画像として渡し、同じテイストで作る", brief)
        self.assertIn("見本1.png", brief)
        j.put("images.json", data)
        self.assertIn("見本を参照画像として渡して同じテイストで作り、style_refs に", j.submit()[1])
        none = dict(data, style_refs=["見本1.png"], screenshots=[], screenshot_shortfall={"reason": "公式ページが画像の保存を拒否した", "tried": ["Dotのブラウザーで撮影", "別のページで撮影"]})
        j.put("images.json", none)
        code, out = j.submit()
        self.assertEqual(code, 1, out)   # 公式の素材なしで作った画像は、試した方法を3つ以上書くまで通らない（文字とアイコンだけの画像に逃げない）
        self.assertIn("公式の素材（screenshots か materials に書いたファイル）を inputs に入れていない画像が3枚あります（アイキャッチ、本文の画像1、本文の画像2）", out)
        j.put("images.json", dict(none, material_shortfall=NO_MATERIAL))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("公式ページのスクリーンショットなし", out)
        self.assertIn("公式の素材を渡していない画像が3枚（理由：公式ページが画像の保存を拒否し", out)

    def test_draft_needs_alt_category_planned_slug_and_internal_links(self):
        j = Job(self)
        j.through("draft")
        j.do_draft()
        self.assertIn("保存するときに守ること", run(["next", "--job", str(j.dir)])[1])
        link = '<p><a href="https://example.com/{}/">関連記事</a></p>'
        cases = (
            (FINAL.replace('alt="ケノンの価格"', 'alt=""'), WP, "alt（画像の説明）のない画像が1枚あります"),
            (FINAL, dict(WP, categories=["未分類"]), "未分類のまま保存しません"),
            (FINAL, dict(WP, categories=["アパレル"]), "執筆の工程で決めたカテゴリー「美容家電」がありません"),
            (FINAL, dict(WP, slug="kenon-kuchikomi-44454"), "決めたスラッグ（kenon-kuchikomi）と違います"),
            (FINAL + link.format("a"), dict(WP, internal_links_shortfall=""), "関連記事への内部リンクが1本です"),
            (FINAL, dict(WP, internal_links_checked=["https://example.com/category/beauty/", "https://other.example.org/a/", "https://other.example.org/b/"]),
             "internal_links_checked に、確かめた同じサイトのページ（カテゴリーの一覧、サイト内検索の結果など）のURLを3つ以上"),
        )
        for article, wp, message in cases:
            j.put("article_final.html", article)
            j.put("wordpress.json", wp)
            code, out = j.submit()
            self.assertEqual(code, 1, message)
            self.assertIn(message, out)
        j.put("article_final.html", FINAL + link.format("a") + link.format("b"))
        j.put("wordpress.json", dict(WP, internal_links_shortfall=""))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertNotIn("注意：関連記事", out)

    def test_finished_article_can_be_redone_on_the_same_post(self):
        j = Job(self)
        j.through(None)
        code, out = run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com", "--redo", "--supervise", "off"])
        self.assertIn("作り直し：前回の作業票は", out)
        self.assertIn("公開したまま進めます。投稿を下書きに戻しません・新しい投稿を作りません・URL（スラッグ）を変えません", out)
        self.assertIn("合格したあとの公開の工程で、公開中の本文を一度で上書きします", out)
        dirs = [p for p in Path(j.tmp.name).iterdir() if p.is_dir() and (p / "job.json").is_file()]
        self.assertEqual(len(dirs), 2)
        new = next(json.loads((p / "job.json").read_text(encoding="utf-8")) for p in dirs if p != j.dir)
        self.assertEqual((new["stage"], new["redo_of"]), ("research", str(j.dir)))

    def test_lsi_paa_originals_and_topic_set_are_collected_and_checked_against_the_article(self):
        hints = Path(tempfile.mkdtemp()) / "hints.json"
        hints.write_text(json.dumps({"ケノン 口コミ": {"lsi": ["ケノン 価格"], "paa": ["ケノンの保証は何年ですか"], "source": "ラッコキーワード"}}, ensure_ascii=False), encoding="utf-8")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertIn("LSI・PAAを登録しました（1キーワード", run(["plan", "--jobs-dir", tmp.name, "--hints-file", str(hints)])[1])
        code, out = run(["start", "--jobs-dir", tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--supervise", "off"])
        for text in ("7. LSI・PAA：", "8. 上位記事にない情報（originals）"):
            self.assertIn(text, out)
        d = next(p for p in Path(tmp.name).iterdir() if p.is_dir())
        seeded = json.loads((d / "research.json").read_text(encoding="utf-8"))
        self.assertEqual((seeded["lsi"], seeded["paa"], seeded["hint_source"]), (["ケノン 価格"], ["ケノンの保証は何年ですか"], "ラッコキーワード"))
        j = Job(self)
        data = research()
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        j.put("research.json", dict(data, lsi=LSI[:3], originals=[]))
        out = j.submit()[1]
        self.assertIn("LSIが3件・PAAが3件です", out)
        self.assertIn("originals が0件です", out)
        why = {"reason": "検索結果に関連語の表示がなかった", "tried": ["Googleの検索結果を開いた", "サジェストを確かめた"]}
        j.put("research.json", dict(data, lsi=LSI[:3], hints_shortfall=why, originals=[], originals_shortfall=why, other_voices=VOICES))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("LSI 3件・PAA 3件（目標 LSI 8件・PAA 3件）", out)
        self.assertIn("上位記事にない情報 0件（目標3件）", out)
        k = Job(self, supervise="on")
        k.through("write")
        seeded = json.loads((k.dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(len(seeded["coverage"]), 5 + 3 + 5 + 3 + 3)  # 疑問5・PAA3・必須の話題5・条件3・読者の状況3
        self.assertIn("【必須】悪い口コミから分かること", [c["q"] for c in seeded["coverage"]])
        k.do_write()
        k.put("research.json", dict(research(), lsi=LSI + ["ケノン 返品"]))
        self.assertIn("本文で触れていない語が1個あります", k.submit("boss-1", "maker-1")[1])
        k.put("meta.json", dict(META, lsi_skip={"ケノン 返品": "返品は別の記事で扱う"}))
        code, out = k.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        self.assertEqual(out.count("［PAAへの答え］質問「"), 2)
        self.assertIn("質問 original〔引き継ぎ〕：検索上位の記事の言い換えだけになっていないか", out)

    def test_finish_needs_decoration_and_steps_need_a_screenshot_in_the_body(self):
        j = Job(self)
        j.through("finish")
        self.assertIn("装飾で守ること", run(["next", "--job", str(j.dir)])[1])
        j.do_finish()
        j.put("article_finished.html", FINISHED.replace("<strong>", "").replace("</strong>", ""))
        self.assertIn("文字の装飾がほとんどありません", j.submit()[1])
        steps = FINISHED.replace("ケノンの価格は公式ショップで69,800円</h2>", "ケノンを買う手順</h2>")
        j.put("article_finished.html", steps)
        j.put("image_requests.md", REQUESTS)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        data["body"][0]["h2"] = "ケノンを買う手順"
        j.put("images.json", data)
        self.assertIn("手順を説明する見出しに、公式の画面のスクリーンショットがありません", j.submit()[1])
        used_inside = {k: v for k, v in SHOTS[0].items() if k not in ("show", "alt")}     # 本文にはそのまま載せず、見出しの画像の中で見せる
        not_given = [dict(data["body"][0], inputs=[])] + data["body"][1:]
        j.put("images.json", dict(data, body=not_given, screenshots=[dict(used_inside, h2="ケノンを買う手順")]))
        # その見出しの画像は、スクリーンショットを素材に渡して作る（あとから貼り重ねない）
        self.assertIn("スクリーンショット images/shot-01.png を置く見出し「ケノンを買う手順」の画像の inputs に、このファイルがありません", j.submit()[1])
        # 本文にそのまま載せる（show が as_is）なら、その見出しで本物の画面を見せているので、素材に渡していなくても通る
        j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], h2="ケノンを買う手順")]))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("本文にそのまま載せる公式の絵が1枚（理由：見せる意味のある公式の絵は、商品ページの1枚だけ", out)

    def test_a_screenshot_shown_as_it_is_must_be_readable_on_a_phone(self):
        """PCの幅で撮った横長の画面は、スマホで半分以下に縮んで読めない。スマホの幅・2倍で撮らせる（本人：小さいと高齢の人には見えない）。"""
        j = Job(self)
        j.through("images")
        brief = run(["next", "--job", str(j.dir)])[1]
        for words in ("スマホの幅（横390px前後）・表示倍率2倍で開いて撮る", "css_width に、切り出した範囲の画面上の横幅（px）を書く"):
            self.assertIn(words, brief)
        self.assertEqual(json.loads((j.dir / "images.json").read_text(encoding="utf-8"))["screenshots"][0]["css_width"], 390)
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        for css, size, shown in ((None, (640, 360), "css_width：未記入"), (1010, (1010, 364), "css_width：1010"), (True, (640, 360), "css_width：True"),
                                 (390, (500, 420), "いまの画像：500×420"), (300, (1200, 400), "いまの画像：1200×400")):
            j.put("images/shot-01.png", noisy_png(*size))
            shot = {k: v for k, v in SHOTS[0].items() if k != "css_width"}
            j.put("images.json", dict(data, screenshots=[dict(shot, **({} if css is None else {"css_width": css}))]))
            code, out = j.submit()
            self.assertEqual(code, 1, (css, size))
            self.assertIn("本文にそのまま載せる画像は、スマホで文字が読める形で撮ってください", out)
            self.assertIn(shown, out)
        for css, size in ((390, (780, 520)), (560, (1120, 400)), (430, (1290, 600))):
            j.put("images/shot-01.png", noisy_png(*size))
            j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], css_width=css)]))
            code, out = j.submit()
            self.assertEqual(code, 0, (css, size, out))
            if (css, size) != (430, (1290, 600)):
                j2 = None
                # 次の組を試すために、画像の工程へ戻す
                self.assertEqual(run(["back", "--job", str(j.dir), "--to", "images", "--reason", "スクリーンショットの大きさの確認をやり直すため", "--run-id", "maker-1"])[0], 0)

    def test_cannot_capture_is_checked_against_the_record_of_the_header_tool(self):
        """「撮る道具がない」で公式の絵を0枚にしない。ブラウザなしでヘッダーを保存する道具（header_shot.py）の記録で確かめる。"""
        j = Job(self)
        j.through("images")
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn(f"header_shot.py --url '<公式ページのURL>' --out {j.dir}/images/shot-header", brief)
        self.assertIn("「撮る道具がない」「載せてよいか分からない」を理由に、公式の絵を0枚にしない", brief)
        # 本人の方針（2026-12-24）：公式の画像は引用の形で載せる。規約を調べて外さない。商品を悪く言う箇所の挿絵にはしない
        self.assertIn("載せ方は、引用の形にする（本人の方針）", brief)
        self.assertIn("出どころは記事の最後にまとめて書く", brief)
        self.assertIn("悪く言う箇所（悪い口コミ・欠点の指摘・トラブルの話）の挿絵には、公式の画像を使わない", brief)
        self.assertIn("各サイトの規約を調べて公式の画像を外す必要はない", brief)
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        inside_only = [{k: v for k, v in SHOTS[0].items() if k not in ("show", "h2", "alt")}]
        skip = {"reason": "Chromiumがなく、公式サイトのスクリーンショットを撮れなかった", "tried": ["公式サイトのヘッダーの撮影", "プレスリリース", "公式アプリのストアページ"]}
        # 記録がなければ、「撮れなかった」という申告だけでは進めない
        for name in ("shot-header.json", "shot-header-2.json"):
            (j.dir / "images" / name).unlink()
        j.put("images.json", dict(data, screenshots=inside_only, as_is_skip=skip))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("as_is_skip で進める前に、公式サイトのヘッダーを保存してください", out)
        self.assertIn(f"header_shot.py --url '<公式ページのURL>' --out {j.dir}/images/shot-header", out)
        # 保存できているのに、載せても・載せない理由を書いてもいなければ、進めない
        shot = noisy_png(640, 360)
        j.put("images/shot-header-pc.png", shot)
        j.put("images/shot-header.json", {"kind": "aio-header-shot", "url": "https://example.com/official", "failed": [{"view": "sp", "why": "時間内に画像ができませんでした（作成中のまま）"}],
                                          "shots": [{"view": "pc", "file": "shot-header-pc.png", "width": 640, "height": 360, "bytes": len(shot), "sha256": hashlib.sha256(shot).hexdigest()}]})
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("公式サイトのヘッダーを保存できています（images/shot-header-pc.png）。開いて見て、記事の内容に合うものは本文にそのまま載せてください", out)
        self.assertIn("as_is_skip の unused に file と why（何が写っていて、なぜ合わないか。15字以上）を書けば、載せずに進めます", out)
        self.assertIn(f"--out {j.dir}/images/shot-header-2", out)
        # 保存できたことと、記事に合うことは別。ただし、権利・規約は載せない理由にできない（本人が判断を済ませている）
        def unused(why):
            return dict(skip, unused=[{"file": "images/shot-header-pc.png", "why": why}])
        j.put("images.json", dict(data, screenshots=inside_only, as_is_skip=unused("公式サイトの規約で、画像の無断転載が禁止されているため")))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("保存できたヘッダー（images/shot-header-pc.png）を載せない理由に、権利・規約は使えません", out)
        self.assertIn("本人が判断を済ませています（rules/image-production.md）", out)
        j.put("images.json", dict(data, screenshots=inside_only, as_is_skip=unused("合わない")))
        self.assertIn("公式サイトのヘッダーを保存できています（images/shot-header-pc.png）", j.submit()[1])
        # 公式の絵が0枚のまま進めるなら、記事に合う別の公式ページも試す
        ads = unused("別の商品のキャンペーン広告と人物が大きく写り、解約の説明にならない")
        j.put("images.json", dict(data, screenshots=inside_only, as_is_skip=ads))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("公式の絵が0枚のまま進める前に、別の公式ページのヘッダーも保存してください（試したのは1ページ）", out)
        j.put("images/shot-header-2.json", dict(HEADER_FAILED, url="https://example.com/official/cancel"))
        self.assertEqual(aj.header_tries(j.dir), (2, ["images/shot-header-pc.png"]))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("本文にそのまま載せる公式の絵が0枚（理由：Chromiumがなく", out)
        self.assertIn("ヘッダーは2ページで保存を試した。保存できた1枚は、記事に合わず載せていない", out)

    def test_a_saved_header_that_is_shown_lets_the_work_go_on_with_one_official_picture(self):
        j = Job(self)
        j.through("images")
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        inside_only = [{k: v for k, v in SHOTS[0].items() if k not in ("show", "h2", "alt")}]
        skip = {"reason": "公式の商品写真は、商品ページの1枚しか見つからなかった", "tried": ["公式サイトのヘッダーの撮影", "プレスリリース", "公式アプリのストアページ"]}
        shot = noisy_png(640, 360)
        j.put("images/shot-header-pc.png", shot)
        j.put("images/shot-header.json", {"kind": "aio-header-shot", "url": "https://example.com/official", "failed": [{"view": "sp", "why": "画像を作る仕組みが混んでいます（HTTP 429）"}],
                                          "shots": [{"view": "pc", "file": "shot-header-pc.png", "width": 640, "height": 360, "bytes": len(shot), "sha256": hashlib.sha256(shot).hexdigest()}]})
        header = {"file": "images/shot-header-pc.png", "source_url": "https://example.com/official", "show": "as_is", "kind": "visual",
                  "h2": "ケノンの価格は公式ショップで69,800円", "alt": "ケノン公式サイトのトップページ（最初に見える範囲）"}
        j.put("images.json", dict(data, screenshots=inside_only + [header], as_is_skip=skip))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("本文にそのまま載せる公式の絵が1枚（理由：公式の商品写真は、商品ページの1枚しか", out)
        self.assertIn("ヘッダーは2ページで保存を試した）", out)
        # 中身を差し替えた画像は、保存できた画像に数えない（記録のSHA-256と合わない）
        self.assertEqual(aj.header_tries(j.dir), (2, ["images/shot-header-pc.png"]))
        j.put("images/shot-header-pc.png", noisy_png(640, 360))
        self.assertEqual(aj.header_tries(j.dir), (2, []))

    def test_when_twice_the_size_cannot_be_taken_the_phone_view_header_is_used_and_work_goes_on(self):
        """本人：公式サイトのヘッダーをスクショで撮って載せたり、スマホ表示に切り替えて撮ったりして、応用して進める。画像を理由に止めない。"""
        j = Job(self)
        j.through("images")
        brief = run(["next", "--job", str(j.dir)])[1]
        for words in ("7. 公式の商品写真が手に入らない・保存した画像が合っていない・2倍で撮れないときは、公式サイトのヘッダー",
                      "スマホ表示（横390px前後）を等倍のまま撮り、css_width に画像の横幅と同じ数を書く", "撮れないことを理由に保留にしない",
                      "公式の商品写真・素材が見つからない／取得が時間切れになる／保存してあった画像が別の商品だった", "ヘッダー（最初に見える範囲。ロゴ・商品名・キービジュアルが写る所）を撮って、そのまま載せる",
                      "「転載できる公式素材がない」で止めない"):
            self.assertIn(words, brief)
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        # スマホ表示を等倍で撮った画面（横390px）：css_width に同じ数を書けば通る。まとめには、等倍で撮ったことが出る
        for kind in ("screen", "visual"):
            j.put("images/shot-01.png", noisy_png(390, 560))
            j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], kind=kind, css_width=390)]))
            code, out = j.submit()
            self.assertEqual(code, 0, (kind, out))
            self.assertIn("スマホ表示を等倍で撮った画像が1枚（2倍で撮れない実行環境", out)
            self.assertEqual(run(["back", "--job", str(j.dir), "--to", "images", "--reason", "スクリーンショットの大きさの確認をやり直すため", "--run-id", "maker-1"])[0], 0)
        # 等倍と書いていない小さい画像・1行だけの切り抜き・小さすぎる画像は、これまでどおり通さない
        for kind, css, size, shown in (("visual", None, (390, 560), "横600px以上で取得してください"), ("screen", 390, (350, 700), "いまの画像：350×700"),
                                       ("screen", 300, (390, 560), "いまの画像：390×560"), ("visual", 390, (390, 400), "小さすぎます（390×400）")):
            j.put("images/shot-01.png", noisy_png(*size))
            shot = {k: v for k, v in SHOTS[0].items() if k != "css_width"}
            j.put("images.json", dict(data, screenshots=[dict(shot, kind=kind, **({} if css is None else {"css_width": css}))]))
            code, out = j.submit()
            self.assertEqual(code, 1, (kind, css, size))
            self.assertIn(shown, out)
            if "小さすぎます" not in shown:                       # 大きさの不合格には、等倍で撮る進め方を添える
                self.assertIn("スマホ表示（横390px前後）を等倍のまま撮り、css_width に画像の横幅と同じ数を書けば通ります", out)

    def test_screenshot_size_is_not_asked_of_jobs_that_already_passed_images(self):
        j = Job(self)
        j.through("draft")
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        j.put("images.json", dict(data, screenshots=[{k: v for k, v in SHOTS[0].items() if k != "css_width"}]))
        job = json.loads((j.dir / "job.json").read_text(encoding="utf-8"))
        errors = aj.check_images(job, j.dir)[0]
        self.assertFalse([e for e in errors if "スマホで文字が読める形" in e], errors)

    def test_an_official_screenshot_is_shown_as_it_is_in_the_body_by_default(self):
        # 公式の画面は、AIが描き直した絵の中だけでなく、本物を本文でも見せる（本人の指示）
        j = Job(self)
        j.through("images")
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("本文にそのまま載せる公式の絵は、記事全体で2枚以上", brief)
        self.assertIn("文章の切り抜き（kind が text）は1枚までで、枚数に数えない", brief)
        self.assertIn('"show": "as_is"', brief)
        seeded = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        self.assertEqual(seeded["screenshots"][0]["show"], "as_is")
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        data.pop("as_is_skip")
        inside_only = [{k: v for k, v in SHOTS[0].items() if k not in ("show", "h2", "alt")}]
        j.put("images.json", dict(data, screenshots=inside_only))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("本文にそのまま載せる公式の絵が0枚です。2枚以上にしてください", out)
        self.assertIn("screenshots の画像に show を as_is・kind・h2・alt を書きます", out)
        # 1枚では足りない。何の絵かを書く。文章の切り抜きは数えない
        j.put("images.json", dict(data))
        self.assertIn("本文にそのまま載せる公式の絵が1枚です", j.submit()[1])
        j.put("images.json", dict(data, screenshots=[{k: v for k, v in SHOTS[0].items() if k != "kind"}]))
        self.assertIn("kind に、何の絵かを書いてください", j.submit()[1])
        j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], kind="text")]))
        self.assertIn("本文にそのまま載せる公式の絵が0枚です", j.submit()[1])
        # 載せる見出しと、何の画面かの説明が要る
        j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], h2="本文にない見出し")]))
        self.assertIn("h2 に、載せる見出し（H2）の文をそのまま書いてください", j.submit()[1])
        j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], alt="画面")]))
        self.assertIn("alt に「どの公式ページの、何の画面か」を書いてください", j.submit()[1])
        # 見せる意味のある画面が公式にないときだけ、理由を書いて進める
        why = "公式ページは文章だけで、本文で見せる意味のある画面や表がないため"
        for skip in ("短い", why, {"reason": why, "tried": ["公式サイト", "プレスリリース"]}):   # 理由だけ・試した方法が2つでは進めない
            j.put("images.json", dict(data, screenshots=inside_only, as_is_skip=skip))
            self.assertEqual(j.submit()[0], 1, skip)
        (j.dir / "images" / "shot-header-2.json").unlink()
        j.put("images.json", dict(data, screenshots=inside_only, as_is_skip={"reason": why, "tried": ["公式サイトのヘッダー", "プレスリリース", "公式アプリのストアページ"]}))
        code, out = j.submit()
        self.assertEqual(code, 1)   # 0枚のまま進めるなら、ヘッダーの保存を2ページで試す
        self.assertIn("別の公式ページのヘッダーも保存してください（試したのは1ページ）", out)
        j.put("images/shot-header-2.json", dict(HEADER_FAILED, url="https://example.com/official/faq"))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("本文にそのまま載せる公式の絵が0枚（理由：公式ページは文章だけで", out)

    def test_the_draft_must_contain_the_screenshots_that_are_shown_as_they_are(self):
        j = Job(self)
        j.through("draft")
        self.assertIn("show が as_is の画像（公式ページのスクリーンショット）は、その h2 の本文の、その画面の話をしている段落の近くに、そのまま載せる", run(["next", "--job", str(j.dir)])[1])
        j.do_draft()
        without = FINAL.replace(IMG.format("公式ショップの商品ページ"), "")
        j.put("article_final.html", without)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("本文の画像が2枚で、見出しの画像（2枚）と、そのまま載せる公式スクリーンショット（1枚）の合計より少ないです", out)
        j.put("article_final.html", FINAL)
        self.assertEqual(j.submit()[0], 0)

    def test_jobs_that_already_passed_the_image_stage_are_not_asked_for_it_afterwards(self):
        # 画像の工程に合格済みの途中の記事には、さかのぼって求めない（途中の記事を止めない）
        j = Job(self)
        j.through("images")
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        data.pop("as_is_skip")
        j.put("images.json", dict(data, screenshots=[{k: v for k, v in SHOTS[0].items() if k not in ("show", "h2", "alt")}]))
        asked = "本文にそのまま載せる公式の絵が0枚です"
        self.assertTrue(any(asked in e for e in aj.check_images(j.job, j.dir)[0]))              # これから合格する記事には求める
        passed = dict(j.job, passes=j.job["passes"] + [{"stage": "images", "at": "2026-12-20T10:00:00+00:00", "files": {}, "flags": [], "summary": {}}])
        self.assertFalse(any(asked in e for e in aj.check_images(passed, j.dir)[0]))            # 合格済みの記事には求めない
        # 入稿の検査も、そのまま載せる指定がない記事には、画像の追加を求めない
        j.put("article_final.html", FINAL.replace(IMG.format("公式ショップの商品ページ"), ""))
        self.assertFalse(any("そのまま載せる公式スクリーンショット" in e for e in aj.check_draft(passed, j.dir)[0]))

    def test_rater_guideline_points_conditions_strong_claims_freshness_and_spinoffs(self):
        j = Job(self)
        data = research()
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        j.put("research.json", dict(data, conditions=[{"text": t, "must": False} for t in CONDS]))
        self.assertIn("conditions に、このキーワードで検索する人がつける条件を3つ以上", j.submit()[1])
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--daily", "1"])
        j.do_research()
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("9. 検索する人の条件（conditions）", j.out)
        j.do_write()
        skip = lambda q: [dict(c, heading="", skip_reason="別の記事で扱うため") if c["q"] == q else c for c in META["coverage"]]
        j.put("meta.json", dict(META, coverage=skip(COND_Q[0])))
        self.assertIn("読者の疑問に答える見出しがありません（1件）", j.submit()[1])  # 必須の条件は省けない
        j.put("meta.json", dict(META, coverage=skip(COND_Q[1]), spinoffs=["ケノン 最安値", "ケノン 口コミ"]))
        j.put("article.html", DRAFT.replace("一番お得です。", "一番お得です。誰でも絶対に満足できます。"))
        out = j.submit()[1]
        self.assertIn("根拠の記録がない強い言い方があります：誰でも、絶対", out)
        j.put("meta.json", dict(META, coverage=skip(COND_Q[1]), spinoffs=["ケノン 最安値", "ケノン 口コミ"],
                                strong_claims=[{"phrase": "誰でも", "fact_id": "F1"}, {"phrase": "絶対", "reason": "満足度調査の結果を示す文脈のため"}]))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("別の記事にするキーワードを、ノルマ表に足しました：ケノン 最安値", out)
        self.assertEqual(json.loads((Path(j.tmp.name) / "plan.json").read_text(encoding="utf-8"))["sites"]["floor-1"]["keywords"], ["ケノン 最安値"])
        j.put("research.json", dict(research(), type="roundup"))
        k = Job(self)
        k.through("draft")
        k.do_draft()
        k.put("wordpress.json", dict(WP, verified_on=""))
        self.assertIn("verified_on に、本文の事実を最後に確かめた日", k.submit()[1])
        k.do_draft()
        self.assertEqual(k.submit()[0], 0)

    def test_redo_needs_a_note_of_what_changed(self):
        j = Job(self)
        j.through(None)
        run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com", "--redo", "--supervise", "off"])
        r = object.__new__(Job)
        r.tmp, r.sup = j.tmp, False
        r.dir = next(p for p in Path(j.tmp.name).iterdir() if p.is_dir() and p != j.dir and (p / "job.json").is_file())
        r.through("draft")
        brief = run(["next", "--job", str(r.dir)])[1]
        for word in ("作り直しの記事：公開したまま進める。投稿を下書きに戻さない・新しい投稿を作らない。この工程では、公開中の本文をまだ書き換えない", "live_before.html",
                     "検品は、WordPressに書く前に、この article_final.html と画像で行う"):
            self.assertIn(word, brief)
        seeded = json.loads((r.dir / "wordpress.json").read_text(encoding="utf-8"))
        self.assertEqual((seeded["post_id"], seeded["status"]), (123, "publish"))   # 前回と同じ投稿。公開のまま
        r.do_draft()                                                                  # 新しい記事と同じ記録（下書きに戻した形）は、通さない
        out = r.submit()[1]
        self.assertIn("作り直しは、公開したまま進めます。投稿を下書きに戻しません", out)
        self.assertIn("いまの本文を読み出して live_before.html に保存してください", out)
        self.assertIn("内容のどこを変えたかを wordpress.json の change_note に", out)
        live = dict(WP, status="publish", read_back={"at": "2026-12-19T10:00:00+09:00"})
        r.put("live_before.html", "<p>" + "更新する前の、公開中の本文。" * 30 + "</p>")
        r.put("wordpress.json", live)
        self.assertIn("内容のどこを変えたかを wordpress.json の change_note に", r.submit()[1])
        r.put("wordpress.json", dict(live, change_note="すべてのH2に商標ワードを入れ、吹き出しの中の名前を消した"))
        code, out = r.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("作り直しの記事：WordPressの下書きはない。公開記事に上書きする前の article_final.html と画像を開いて確かめる", out)
        # 作り直しの本文を、テーマの見た目で確かめる方法がある（表示確認のURLもログインも要らない）。「表示できない」で止まらない
        self.assertIn(f"python3 {ROOT / 'scripts' / 'preview_offline.py'} --url 'https://example.com/kenon-kuchikomi/' --body {r.dir}/article_final.html --out {r.dir}/preview", out)
        for word in ("公開中の記事は読むだけで、書き換えない", "静的確認がエラー0件なら pass にしてよい", "「改稿した本文を表示できる接続がない」ことを理由に、保留にしない"):
            self.assertIn(word, out)
        checks = {k: {"result": "pass", "note": "実際に開いて確かめた"} for k in aj.INSPECTION_CHECKS}
        checks["display"] = {"result": "pass", "note": "静的確認。画像2枚・表1つ・ボタン0個、エラー0件"}
        r.do_inspect(checks=checks)
        report = {"method": "static", "source": "page", "final_sha256": hashlib.sha256((r.dir / "article_final.html").read_bytes()).hexdigest(), "shots": [], "counts": {}, "errors": [], "warnings": []}
        r.put("preview/display_static.json", report)
        # 公開中のページをそのまま確かめても、前の本文を見ただけ。上書きする本文を入れて確かめたものだけを通す
        self.assertIn("作り直しの静的確認は、公開中のページに、上書きする前の本文を入れて行います", r.submit("checker-1")[1])
        r.put("preview/display_static.json", dict(report, source="body"))
        code, out = r.submit("checker-1")
        self.assertEqual(code, 0, out)
        for word in ("公開中の同じ投稿の本文を、検品に合格した article_final.html で上書きする。状態は公開のまま", "本文だけを書き換えられる接続でよい",
                     "公開済みの記事の更新なので、関所（公開ゲート）の許可証は要らない", "live_before.html の本文へすぐ戻してから"):
            self.assertIn(word, out)
        self.assertNotIn("permit --job", out)
        r.put("publish.json", {"is_template": False, "post_id": 123, "status": "future", "scheduled_for": "2026-12-20T07:00:00+09:00", "url": "https://example.com/kenon-kuchikomi/", "verified": True, "verified_at": "2026-12-19T11:00:00+09:00"})
        self.assertIn("status は publish（公開のまま）にしてください。下書きや予約に変えません", r.submit()[1])
        r.do_publish()
        code, out = r.submit()
        self.assertEqual(code, 0, out)
        self.assertEqual(r.job["stage"], "done")

    def test_supervised_and_published_job_shows_done_on_the_board(self):
        j = Job(self, supervise="on")
        j.through(None)
        page = (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8")
        for text in ('<span class="chip done">公開済み</span>', "https://example.com/kenon-kuchikomi/", "やり直し：なし", "上司確認4/4", "検品（別の実行）：合格", "完了"):
            self.assertIn(text, page)

    def test_boss_checks_the_reason_instead_of_an_answer_for_questions_left_out_as_off_intent(self):
        j = Job(self, supervise="on")
        j.through("write")
        j.do_write()
        off = [dict(c, heading="", quote="", skip_reason="検索の目的と違う（別の記事で扱う）") if c["q"] in PAA[:2] else c for c in META["coverage"]]
        j.put("meta.json", dict(META, coverage=off, spinoffs=["ケノン 保証"]))
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        self.assertEqual(out.count("［PAAへの答え］質問「"), 1)
        self.assertIn(f"［PAAへの答え］質問「{PAA[2]}」", out)
        self.assertEqual(out.count("［外した質問の確認］質問「"), 2)
        self.assertIn("担当の記録：外した理由：検索の目的と違う（別の記事で扱う）", out)
        rev = j.review("write")
        for i in rev["items"]:
            if i.get("skipped"):
                i["note"] = ""
        j.put("reviews/write.json", rev)
        self.assertIn("match（外してよい質問か。", j.submit("boss-1", "maker-1")[1])
        rev = j.review("write")
        next(i for i in rev["items"] if i.get("skipped"))["match"] = False
        j.put("reviews/write.json", rev)
        self.assertIn("この記事で答えるべき質問が外されている", j.submit("boss-1", "maker-1")[1])
        j.review("write")
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)

    def test_a_review_sheet_from_an_older_build_is_reissued_when_its_targets_changed(self):
        j = Job(self, supervise="on")
        j.through("write")
        j.do_write()
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        rev = j.review("write")
        self.assertEqual(rev["build"], aj.BUILD)
        stale = dict(rev, build="2026-12-13e", items=rev["items"] + [{"id": "S9", "kind": "PAAへの答え", "question": "ケノンの効果はありますか", "quote": "", "match": None}])
        j.put("reviews/write.json", stale)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        self.assertIn("上司の確認待ちです", out)
        self.assertNotIn("ケノンの効果はありますか", out)
        fresh = json.loads((j.dir / "reviews" / "write.json").read_text(encoding="utf-8"))
        self.assertTrue(fresh["is_template"])
        self.assertEqual(fresh["build"], aj.BUILD)
        same = dict(j.review("write"), build="2026-12-13e")
        j.put("reviews/write.json", same)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)

    def test_a_return_made_by_an_older_build_is_rechecked_without_forcing_a_change(self):
        j = Job(self, supervise="on")
        j.through("write")
        j.do_write()
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        j.review("write", verdict="return", return_reasons=["PAAの2問に本文の答えがない"])
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 1)
        self.assertIn("成果物が変わっていません", j.submit("boss-1", "maker-1")[1])
        job = j.job
        self.assertEqual(job["returns"][-1]["build"], aj.BUILD)
        del job["returns"][-1]["build"]
        j.put("job.json", job)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        self.assertIn("上司の確認待ちです", out)
        j.review("write")
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)

    def backdate(self, j, minutes=10):
        """作業票の記録を過去へずらす（工程が開いてから時間がたった状態を作る）。"""
        job = j.job
        shift = lambda v: (datetime.fromisoformat(v) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        for e in job["events"]:
            e["at"] = shift(e["at"])
        job["created_at"], job["updated_at"] = shift(job["created_at"]), shift(job["updated_at"])
        j.put("job.json", job)

    def test_board_separates_received_started_and_submitted(self):
        j = Job(self, supervise="on")
        text = lambda: (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8")
        totals = lambda: json.loads((Path(j.tmp.name) / "progress.json").read_text(encoding="utf-8"))["totals"]
        kinds = lambda: [e["kind"] for e in j.job["events"]]
        self.assertIn("受け取り待ち｜工程1/7 リサーチ", text())
        self.assertIn("受け取り：まだ", text())
        out = run(["next", "--job", str(j.dir)])[1]                       # 実行IDなしでは、受け取りにならない
        self.assertIn("受け取りは未記録です", out)
        self.assertEqual(kinds(), ["start"])
        out = run(["next", "--job", str(j.dir), "--run-id", "maker-1"])[1]  # 担当が実行IDを付けて受け取る
        self.assertIn("受け取りを記録しました（実行 maker-1）", out)
        self.assertIn("進行ボード：", out)
        run(["next", "--job", str(j.dir), "--run-id", "maker-1"])           # 同じ担当の2回目は、記録を増やさない
        self.assertEqual(kinds(), ["start", "take"])
        self.assertIn("受け取った（未着手）｜工程1/7 リサーチ", text())
        self.assertIn("（実行 maker-1）", text())
        self.assertEqual((totals()["waiting"], totals()["taken"], totals()["doing"], totals()["working"]), (0, 1, 0, 1))
        j.do_research()                                                    # 開いた直後の保存は、ひな形と見分けられないので数えない
        run(["board", "--jobs-dir", j.tmp.name])
        self.assertIn("受け取った（未着手）｜工程1/7 リサーチ", text())
        self.backdate(j)                                                   # 時間がたってから保存ファイルが動いた → 作業中
        run(["board", "--jobs-dir", j.tmp.name])
        self.assertIn("作業中｜工程1/7 リサーチ", text())
        self.assertNotIn("着手：まだ", text())
        self.assertEqual((totals()["taken"], totals()["doing"]), (0, 1))
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)              # 提出。着手の時刻が、証拠から履歴に入る
        self.assertEqual(kinds(), ["start", "take", "begin", "review_wait"])
        run(["next", "--job", str(j.dir), "--run-id", "boss-1"])           # 確認待ちの間に受け取るのは上司
        self.assertEqual((j.job["events"][-1]["kind"], j.job["events"][-1]["role"]), ("take", "supervisor"))
        j.review("research")
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)
        self.assertEqual(kinds().count("begin"), 1)
        for word in ("受け取り待ち｜工程2/7 構成・執筆", "リサーチ：担当が受け取った", "リサーチ：着手（保存ファイルが動いた）", "リサーチ：上司が受け取った", "リサーチ：合格"):
            self.assertIn(word, text())
        self.assertEqual((totals()["waiting"], totals()["taken"], totals()["doing"]), (1, 0, 0))

    def test_redo_also_shows_whether_it_was_received_and_started(self):
        j = Job(self, supervise="on")
        text = lambda: (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8")
        j.put("research.json", {"intent": ""})
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 1)
        self.assertIn("やり直し：受け取り待ち｜工程1/7 リサーチ", text())
        run(["next", "--job", str(j.dir), "--run-id", "maker-2"])
        self.assertIn("やり直し：受け取った（未着手）｜工程1/7 リサーチ", text())
        self.backdate(j)
        j.do_research()
        run(["board", "--jobs-dir", j.tmp.name])
        self.assertIn("やり直し中｜工程1/7 リサーチ", text())
        self.assertEqual(j.submit("boss-1", "maker-2")[0], 2)
        self.assertEqual([e["kind"] for e in j.job["events"]], ["start", "fail", "take", "begin", "review_wait"])

    def test_open_list_tells_the_worker_to_take_the_job_with_its_own_run_id(self):
        j = Job(self, supervise="on")
        out = run(["status", "--open", "--jobs-dir", j.tmp.name])[1]
        for word in ("工程1/7 リサーチ（受け取り待ち）", f"next --job {j.dir} --run-id <担当の実行ID>", "やり直し中 → 上司の確認待ち → 受け取り待ち → 未着手 → 作業中", "渡したつもりで届いていない"):
            self.assertIn(word, out)
        run(["next", "--job", str(j.dir), "--run-id", "maker-1"])
        self.assertIn("工程1/7 リサーチ（受け取った（未着手））", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])

    def test_supervisor_cannot_rubber_stamp(self):
        j = Job(self, supervise="on")
        j.do_research()
        j.submit("boss-1", "maker-1")
        rev = j.review("research")
        claim = rev["items"][0]["claim"]
        cases = (
            ({"supervisor_run_id": "someone"}, "supervisor_run_id が、--run-id と一致しません"),
            ({"verdict": "ok"}, "verdict は pass（合格）か return（差し戻し）"),
            ({"items": [dict(rev["items"][0], seen=claim)] + rev["items"][1:]}, "担当の記録の写しは不可"),
            ({"items": [dict(rev["items"][0], opened=None)] + rev["items"][1:]}, "opened に、上司が自分で開けたか"),
            ({"items": [dict(rev["items"][0], opened=False)] + rev["items"][1:]}, "合っていない項目があるのに verdict が pass です"),
            ({"items": [dict(rev["items"][0], match=False)] + rev["items"][1:]}, "合っていない項目があるのに verdict が pass です"),
            ({"items": [dict(rev["items"][0], url="https://example.com/easy")] + rev["items"][1:]}, "確かめる対象が書き換えられています"),
            ({"items": rev["items"][1:]}, "確かめる対象が書き換えられています"),
        )
        for over, message in cases:
            j.review("research", **over)
            code, out = j.submit("boss-1", "maker-1")
            self.assertEqual(code, 1, over)
            self.assertIn(message, out)
        self.assertEqual(j.job["stage"], "research")

    def test_supervisor_return_goes_back_to_worker_and_needs_a_real_fix(self):
        j = Job(self, supervise="on")
        j.do_research()
        j.submit("boss-1", "maker-1")
        j.review("research", verdict="return")
        self.assertIn("return_reasons に具体的な指摘を書いてください", j.submit("boss-1", "maker-1")[1])
        j.review("research", verdict="return", return_reasons=["S3のYouTubeは開くと別の商品の動画だった"])
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("↩ 上司の差し戻し", out)
        self.assertIn("S3のYouTubeは開くと別の商品の動画だった", out)
        self.assertTrue((j.dir / "reviews/research-returned-1.json").is_file())
        self.assertIn("成果物が変わっていません", j.submit("boss-1", "maker-1")[1])
        data = research()
        data["youtube"]["deep"][0]["findings"] = ["届くまで4日"]
        j.put("research.json", data)
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        j.review("research")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        self.assertIn("上司確認1/4（差し戻し1）", run(["status", "--job", str(j.dir)])[1])

    def test_same_run_supervision_needs_a_reason_and_is_reported(self):
        j = Job(self, supervise="on")
        j.do_research()
        j.submit("solo-1")
        j.review("research", run_id="solo-1")
        self.assertIn("担当と上司が同じ実行です", j.submit("solo-1")[1])
        j.review("research", run_id="solo-1", self_reason="この環境では別の実行を起動できない")
        code, out = j.submit("solo-1")
        self.assertEqual(code, 0, out)
        self.assertIn("上司の確認が、担当と同じ実行です", out)
        self.assertIn("上司確認1/4（同じ実行1）", run(["status", "--job", str(j.dir)])[1])

    def test_supervisor_quotes_must_exist_in_the_article_and_plan(self):
        j = Job(self, supervise="on")
        j.through("write")
        j.do_write()
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2)
        self.assertIn("［本文と事実表］事実 F", out)
        self.assertIn("質問 lead〔差し戻し〕：導入文", out)
        rev = j.review("write")
        j.review("write", items=[dict(rev["items"][0], quote="本文にない作り話の一文です")] + rev["items"][1:])
        self.assertIn("article.html の一文をそのまま写してください", j.submit("boss-1", "maker-1")[1])
        j.review("write", questions=[dict(rev["questions"][0], quote="ケノンの価格は公式ショップで69,800円です。")] + rev["questions"][1:])
        self.assertIn("導入文（最初のH2より前）の結論の一文をそのまま写してください", j.submit("boss-1", "maker-1")[1])
        j.review("write", questions=[dict(rev["questions"][0], answer=False)] + rev["questions"][1:])
        self.assertIn("質問 lead", j.submit("boss-1", "maker-1")[1])
        j.review("write")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        j.do_finish()
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        rev = j.review("finish")
        j.review("finish", items=[dict(rev["items"][0], quote="計画にない一文を書いた")] + rev["items"][1:])
        self.assertIn("image_requests.md の一文をそのまま写してください", j.submit("boss-1", "maker-1")[1])

    def test_supervised_job_runs_to_done_and_inspector_differs_from_worker_and_supervisor(self):
        j = Job(self, supervise="on")
        j.through("inspect")
        self.assertEqual([p["supervisor"]["items"] for p in j.job["passes"][:4]], [6, 5, 2, 3])
        for same in ("boss-1", "maker-1"):
            j.do_inspect(run_id=same)
            self.assertIn("制作（担当・上司）と同じ実行では検品できません", j.submit(same)[1])
        j.do_inspect()
        self.assertEqual(j.submit("checker-1")[0], 0)
        j.do_publish()
        self.assertEqual(j.submit("boss-1")[0], 0)
        self.assertIn("完了｜", run(["status", "--job", str(j.dir)])[1])
        self.assertIn("｜上司確認4/4", run(["status", "--job", str(j.dir)])[1])

    def test_supervision_off_is_reported_in_status(self):
        j = Job(self)
        self.assertNotIn("がすること】", j.out)
        self.assertIn("｜上司確認なし", run(["status", "--job", str(j.dir)])[1])

    def test_full_review_level_also_requires_a_separate_peer(self):
        j = Job(self, review_level="full", supervise="off")
        self.assertEqual(j.job["supervision"], "on")
        j.do_research()
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        j.review("research", peer={"run_id": "", "verdict": "", "note": ""})
        self.assertIn("社員B（peer）の run_id、verdict（pass）、note（確かめた内容）が必要です", j.submit("boss-1", "maker-1")[1])
        j.review("research", peer={"run_id": "maker-1", "verdict": "pass", "note": "件数と根拠を照合した"})
        self.assertIn("社員Bの実行が、担当または上司と同じです", j.submit("boss-1", "maker-1")[1])
        j.review("research")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)

    def test_same_keyword_does_not_create_a_second_job_and_hold_resume_work(self):
        j = Job(self)
        code, out = run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ"])
        self.assertIn("同じフロア・同じキーワードの作業票が既にあります", out)
        self.assertEqual(len([p for p in Path(j.tmp.name).iterdir() if p.is_dir()]), 1)
        run(["hold", "--job", str(j.dir), "--reason", "公式ページが開けない。次回もう一度確かめる"])
        self.assertEqual(j.submit()[0], 1)
        self.assertIn("保留", run(["status", "--job", str(j.dir)])[1])
        self.assertIn("工程1/7", run(["resume", "--job", str(j.dir)])[1])

    def test_choppy_prose_fails_and_connected_prose_passes(self):
        def page(paragraphs):
            return "".join(f"<!-- wp:paragraph -->\n<p>{t}</p>\n<!-- /wp:paragraph -->\n" for t in paragraphs)
        choppy = [f"ケノンの定期コースを{i}回目で止めたい人は、次回の発送日の前までに窓口へ連絡しましょう。" for i in range(10)]
        errors, stats = aj.prose_check(page(choppy), ["ケノン"])
        self.assertEqual((stats["single"], stats["push"], stats["name_first"], stats["same_start"]), (1.0, 1.0, 1.0, 0.9))
        for text in ("文章がぶつ切りです：1文だけの段落が100%（基準 45%以下）", "指示で終わる文が多すぎます", "段落の頭が商品名・サービス名ばかりです", "同じ書き出しの段落が続いています"):
            self.assertTrue(any(text in e for e in errors), errors)
        flowing = ["ケノンの解約の連絡先は、どこで注文したかで変わります。公式ショップなら電話かマイページ、モールなら注文履歴からの手続きです。"]
        flowing += [f"{start}、注文確認メールの差出人を見れば分かります。件名に店の名前が入っているので、迷うことはありません。"
                    for start in ("どこで買ったか思い出せないときは", "電話がつながらない時間帯でも", "家族が代わりに注文していた場合も", "引っ越しで住所が変わっていても",
                                  "メールを消してしまったときは別ですが", "クレジットカードの明細からでも", "何年も前の注文であっても")]
        # 見出しの直下の段落は、正式名称で始めてよい
        headed = "".join(f"<h2>見出し{i}</h2>" + page([f"ケノンの話題{i}は、どこで注文したかで答えが変わります。公式ショップなら電話かマイページから手続きできます。"]) for i in range(4))
        self.assertEqual(aj.prose_check(headed + page(flowing), ["ケノン"])[0], [])
        self.assertEqual(aj.prose_check(page(flowing), ["ケノン"])[0], [])
        # 段落が少ない記事は対象外。まとめ記事は、商品名で始まる段落を数えない
        self.assertEqual(aj.prose_check(page(choppy[:7]), ["ケノン"]), ([], {}))
        self.assertFalse(any("商品名" in e for e in aj.prose_check(page(choppy), ["ケノン"], "roundup")[0]))
        # 作業票の執筆の検査で止まり、直すと通る
        j = Job(self)
        j.through("write")
        j.do_write()
        j.put("article.html", DRAFT + page(choppy))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("文章がぶつ切りです", out)
        j.put("article.html", DRAFT + page(flowing))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertLessEqual(j.job["passes"][-1]["summary"]["prose"]["single"], 0.45)

    def test_voice_samples_are_shown_to_the_writer_and_the_boss(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sample = Path(tmp.name) / "sample.txt"
        sample.write_text("選び方の軸は2つです。" * 80, encoding="utf-8")
        j = Job(self, supervise="on")
        out = run(["plan", "--jobs-dir", j.tmp.name, "--voice-add", str(sample), "--voice-add", str(Path(tmp.name) / "none.txt"),
                   "--voice-url", "https://example.com/column/good-article/"])[1]
        self.assertIn("文体見本に登録できません", out)
        self.assertIn("文体見本2件", out)
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("文章の書き方（機械が書いたような、ぶつ切りの文章にしない", "1文だけの段落は45%以下", "文体見本（本人が読みやすいと選んだ文章）", "https://example.com/column/good-article/", "sample.txt"):
            self.assertIn(text, brief)
        j.do_write()
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        rev = json.loads((j.dir / "reviews" / "write.json").read_text(encoding="utf-8"))
        prose = next(q for q in rev["questions"] if q["id"] == "prose")
        self.assertIn("文体見本と読み比べる", prose["q"])
        self.assertIn("https://example.com/column/good-article/", prose["q"])

    def test_redo_can_reuse_the_previous_research_and_restart_from_writing(self):
        j = Job(self)
        j.through(None)
        args = ["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com", "--redo", "--reuse-research", "--supervise", "off"]
        code, out = run(args)
        self.assertIn("前回のリサーチを引き継ぎ、執筆からやり直します", out)
        self.assertIn("工程2/7", out)
        self.assertNotIn("リサーチからやり直し、", out)
        new = next(p for p in Path(j.tmp.name).iterdir() if p.is_dir() and (p / "job.json").is_file() and p != j.dir)
        job = json.loads((new / "job.json").read_text(encoding="utf-8"))
        self.assertEqual((job["stage"], job["passes"][0]["stage"]), ("write", "research"))
        self.assertIn("前回のリサーチを引き継ぎ", job["passes"][0]["flags"])
        self.assertEqual((new / "research.json").read_bytes(), (j.dir / "research.json").read_bytes())
        self.assertIn("前回のリサーチを引き継ぎ", run(["status", "--job", str(new)])[1] + (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8"))
        j.dir = new
        for name in ("write", "finish"):
            getattr(j, "do_" + name)()
            self.assertEqual(j.submit()[0], 0)
        self.assertIn("作り直しの記事：前回の画像", run(["next", "--job", str(new)])[1])

    def test_redo_does_not_reuse_research_that_no_longer_meets_the_bar(self):
        j = Job(self)
        j.through(None)
        data = json.loads((j.dir / "research.json").read_text(encoding="utf-8"))
        data["reader_questions"] = []
        (j.dir / "research.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        code, out = run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--redo", "--reuse-research", "--supervise", "off"])
        self.assertIn("引き継げません", out)
        self.assertIn("工程1/7", out)
        new = next(p for p in Path(j.tmp.name).iterdir() if p.is_dir() and (p / "job.json").is_file() and p != j.dir)
        self.assertTrue(json.loads((new / "research.json").read_text(encoding="utf-8")).get("is_template"))

    def test_backstage_notes_about_the_research_stay_out_of_the_article(self):
        plain = ["カヌレは凍ったままでも食べられます。中がアイスのように冷たく、噛むと外側だけがほろりと崩れる食感です。",
                 "いちごは自然解凍で食べる商品です。室温に20分置くと、真ん中に少し氷が残るくらいの食べごろになります。",
                 "休憩が15分しかないなら、チョコがけのいちごが向いています。袋を開けてすぐ口に入れられる大きさです。",
                 "家にトースターがあれば、カヌレは2分で表面が固くなります。焼いた直後より、3分ほど置いた方が香りが立ちます。"]
        notes = ["具体的な答えを確かめられないものは、比較から外しました。残した3品なら、どれも買ったその日に食べられます。",
                 "昔の4種マカロンの説明とは混ぜていません。いま売っている2種は、どちらも冷蔵庫で10分置くと食べごろです。",
                 "最新の包装裏は未確認です。買った人の記録では、500Wのトースターで6分という手順が最も多く見つかりました。",
                 "別の加熱法を推測で案内しません。電子レンジしかないときは、凍ったまま食べる方が食感を保てます。"]
        page = lambda ps: "".join(f"<!-- wp:paragraph -->\n<p>{t}</p>\n<!-- /wp:paragraph -->\n" for t in ps)
        errors, stats = aj.prose_check(page(plain * 2 + notes), ["ローソン"])
        self.assertEqual(stats["backstage"], 4)
        self.assertTrue(any("調べた側の都合" in e for e in errors), errors)
        self.assertFalse(any("調べた側の都合" in e for e in aj.prose_check(page(plain * 2 + notes[:3]), ["ローソン"])[0]))

    def test_article_gives_the_answer_instead_of_pointing_at_the_label(self):
        def page(paragraphs):
            return "".join(f"<!-- wp:paragraph -->\n<p>{t}</p>\n<!-- /wp:paragraph -->\n" for t in paragraphs)
        plain = ["カヌレは凍ったままでも食べられます。中がアイスのように冷たく、噛むと外側だけがほろりと崩れる食感です。",
                 "いちごは自然解凍で食べる商品です。室温に20分置くと、真ん中に少し氷が残るくらいの食べごろになります。",
                 "休憩が15分しかないなら、チョコがけのいちごが向いています。袋を開けてすぐ口に入れられる大きさです。",
                 "家にトースターがあれば、カヌレは2分で表面が固くなります。焼いた直後より、3分ほど置いた方が香りが立ちます。",
                 "職場に冷凍庫がない日は、食べる直前に買うのが確実です。朝に買った品は、昼には形が崩れてしまいます。",
                 "二人で分けるなら4個入りのマカロンがちょうどよい量です。味は2種類なので、1種類ずつ食べ比べられます。",
                 "甘さを控えたい人には、ダークチョコを使った品が合います。いちごの酸味が先に来るので、後味が軽くなります。",
                 "値段だけで選ぶなら275円の品がいちばん手ごろです。量は50gで、間食としては十分に満足できます。"]
        dodge = ["すぐ食べたいときは、まず包装の「お召し上がり方」を見て選びます。加熱が必要と書かれていれば、別の品に替えます。",
                 "マカロンを買うなら、包装にそのまま食べられる記載があるかを確認するのがポイントです。味の数も以前とは変わっています。",
                 "温める場合は、商品に記載された調理条件に従います。前に見た動画の分数とは違うことがあります。",
                 "チョコの品も、包装に指定された食べ方を確認してから買います。冷凍のまま食べたい人は注意が必要です。",
                 "持ち帰るときは、包装にある保存方法を守って運びます。途中で溶けることを前提にしない方が安全です。",
                 "残った分は、開封後の表示を確かめてから冷凍庫に戻します。数個入りの品では、特に気をつけたい点です。"]
        errors, stats = aj.prose_check(page(plain + dodge), ["ローソン"])
        self.assertEqual(stats["label"], 0.21)
        self.assertTrue(any("答えを、読者の手元の表示に任せています" in e and "back --to research" in e for e in errors), errors)
        # 答えを書いたうえで、表示を見るよう一言そえるのは止めない
        self.assertEqual(aj.prose_check(page(plain + dodge[:3]), ["ローソン"])[0], [])
        j = Job(self)
        r = json.loads((j.dir / "research.json").read_text(encoding="utf-8")) if (j.dir / "research.json").is_file() else {}
        self.assertIsInstance(r, dict)
        j.do_research()
        r = json.loads((j.dir / "research.json").read_text(encoding="utf-8"))
        keep = json.dumps(r, ensure_ascii=False)
        for x in r["situations"]:
            x["answer"] = "包装の「お召し上がり方」の表示を確かめて、書かれた方法で食べる"
        (j.dir / "research.json").write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        code, out = j.submit()
        self.assertNotEqual(code, 0)
        self.assertIn("その表示に何と書いてあるか", out)
        (j.dir / "research.json").write_text(keep, encoding="utf-8")
        self.assertEqual(j.submit()[0], 0)
        self.assertIn("答えを、読者の手元の表示に任せない", run(["next", "--job", str(j.dir)])[1])

    def test_article_decides_for_the_reader_instead_of_telling_them_to_ask(self):
        def page(paragraphs):
            return "".join(f"<!-- wp:paragraph -->\n<p>{t}</p>\n<!-- /wp:paragraph -->\n" for t in paragraphs)
        base = [f"{start}、注文確認メールの差出人を見れば分かります。件名に店の名前が入っているので、迷うことはありません。"
                for start in ("どこで買ったか思い出せないときは", "電話がつながらない時間帯でも", "家族が代わりに注文していた場合も", "引っ越しで住所が変わっていても",
                              "メールを消してしまったときは別ですが", "クレジットカードの明細からでも", "何年も前の注文であっても", "ギフトで受け取った場合でも")]
        ask = ["発送済みの注文があるときは、止めたい予定日を販売元に伝えます。この回は届くのかを窓口に聞きましょう。",
               "返せない商品があるときは、差額がかかります。自分の注文でいくらになるかは電話で聞いてください。",
               "受取回数の決まりがあるコースもあります。解約できる回は販売元に相談しましょう。"]
        errors, stats = aj.prose_check(page(base + ask), ["ケノン"])
        self.assertEqual(stats["defer"], 0.14)
        self.assertTrue(any("読者に任せる文が多すぎます：「聞きましょう」「相談しましょう」「問い合わせてください」が3文" in e for e in errors), errors)
        self.assertEqual(aj.prose_check(page(base + ask[:2]), ["ケノン"])[0], [])
        hedge = ["フォームを送っただけで解約が完了するかは、公式の案内では確認できません。締切が近いときは電話を先にします。",
                 "どの回から止まるかは、出荷の状況によって変わります。公式の手続き案内だけでは判断できません。"]
        errors, stats = aj.prose_check(page(base + hedge), ["ケノン"])
        self.assertEqual(stats["hedge"], 2)
        self.assertTrue(any("調べきれなかったことを本文に書いています（2か所）" in e for e in errors), errors)
        memo = ["手続きと費用は公式の案内に基づいています。購入者の直接体験は、本記事の根拠に含めていません。"]
        self.assertTrue(any("調べきれなかったこと" in e for e in aj.prose_check(page(base + memo), ["ケノン"])[0]))
        # 調べた結果としての「確認できませんでした」は使える。1か所だけの「確認できません」も通す
        found = ["ドラッグストアの店頭では、取り扱いを確認できませんでした。通販なら公式ショップで買えます。"] * 2
        self.assertEqual(aj.prose_check(page(base[:6] + found[:1] + base[6:] + hedge[:1]), ["ケノン"])[0], [])
        topics = aj.required_topics("イクダム 解約")
        for text in ("電話以外の方法（メール・問い合わせフォーム・LINE・マイページ）で解約できるか", "次の発送・更新までの間隔と、初回のあと何日以内に連絡が必要か"):
            self.assertIn("【必須】" + text, topics)
        j = Job(self)
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("公式に書いてあることは、記事で言い切る", "「確認できません」「判断できません」「本記事の根拠に含めていません」と書かない", "検索した人の疑問に答えない細かい事例は削る"):
            self.assertIn(text, brief)

    def test_images_follow_the_site_and_the_boss_tries_the_official_page_when_there_is_no_screenshot(self):
        j = Job(self, supervise="on")
        j.through("images")
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("同じサイトの公開済みの記事（直近の3本）の画像を開き、テイストと人物をそろえる", brief)
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        for refs in ([], ["https://other.example.org/article/"], ["見本1.png"]):
            j.put("images.json", dict(data, style_refs=refs))
            code, out = j.submit("boss-1", "maker-1")
            self.assertEqual(code, 1)
            self.assertIn("参考にした記事か画像のURLを style_refs に書きます", out)
        j.put("images.json", dict(data, style_refs=[], style_shortfall={"reason": "画像つきの記事がまだ1本もないサイト", "tried": ["記事一覧を開いて確かめた"]}))
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        rev = json.loads((j.dir / "reviews" / "images.json").read_text(encoding="utf-8"))
        self.assertEqual([i["kind"] for i in rev["items"] if i.get("noshot")], [])
        self.assertIn("logo", [q["id"] for q in rev["questions"]])
        self.assertIn("同じサイトの記事の画像を開いて見比べ", next(q["q"] for q in rev["questions"] if q["id"] == "taste"))
        # スクリーンショットなしで出すと、上司が公式ページを自分で撮れるか試す
        j.put("images.json", dict(data, screenshots=[], material_shortfall=NO_MATERIAL, screenshot_shortfall={"reason": "公式ページが画像の保存を拒否した", "tried": ["Dotのブラウザーで撮影", "別のページで撮影"]}))
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        rev = json.loads((j.dir / "reviews" / "images.json").read_text(encoding="utf-8"))
        item = next(i for i in rev["items"] if i.get("noshot"))
        self.assertEqual((item["kind"], item["url"]), ("スクリーンショットなしの確認", "https://example.com/official"))
        rev = j.review("images")
        code, out = j.submit("boss-1", "maker-1")
        self.assertIn("captured（上司が自分でその画面を撮れたか）", out)
        for i in rev["items"]:
            if i.get("noshot"):
                i.update(captured=True, seen="公式の解約案内ページを開いて画面を撮れた")
        j.put("reviews/images.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertIn("上司は公式ページの画面を撮れた（スクリーンショットなしでは進めない）", out)
        self.assertEqual(j.job["stage"], "images")
        for i in rev["items"]:
            if i.get("noshot"):
                i.update(captured=False, seen="撮影の操作をしたが「画面を取得できません」と表示された")
        j.put("reviews/images.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)
        self.assertEqual(j.job["stage"], "draft")

    def test_the_boss_opens_one_video_when_the_worker_could_not(self):
        """動画を開けないと申告したとき：上司も1件開いてみる。開けたら差し戻し、開けなければ確認済みとして進める。"""
        j = Job(self, supervise="on")
        data = research(youtube=6, chiebukuro=42)
        data["youtube"]["shortfall"] = {"reason": "動画のページがエラーで、1本も開けなかった", "tried": ["watch のURL", "m.youtube.com"],
                                        "searches": [{"query": "ケノン", "found": 6}, {"query": "ケノン 口コミ", "found": 2}, {"query": "ケノン レビュー", "found": 1}]}
        data["youtube"]["deep"] = [{"url": y["url"], "opened": False, "note": "Internal Error で動画ページを開けない", "tried": ["watch のURL", "m.youtube.com"]} for y in data["youtube"]["listed"][:5]]
        data["other_voices"] = [{"url": f"https://blog.example.com/{n}", "source": "個人ブログ", "finding": f"解約の電話がつながるまで{n + 1}日かかった"} for n in range(5)]
        j.put("research.json", data)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        rev = json.loads((j.dir / "reviews" / "research.json").read_text(encoding="utf-8"))
        self.assertEqual([i["kind"] for i in rev["items"] if i.get("novideo")], ["動画を開けないことの確認"])
        self.assertNotIn("YouTube", [i["kind"] for i in rev["items"]])   # 開けなかった動画を、読んだ動画として照合させない
        rev = j.review("research")   # 上司は開けた、と答えた
        for i in rev["items"]:
            if "query" in i:
                i.update(opened=False, seen="検索ページが Internal Error で開けない。ほかの検索で見えた動画は一覧と同じ", match=True)
        j.put("reviews/research.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1, out)
        self.assertIn("上司はこの動画を開けた（担当は開いて読み直す）", out)
        for i in rev["items"]:
            if i.get("novideo"):
                i.update(opened=False, seen="Internal Error と出て、動画のページを開けない")
        j.put("reviews/research.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)
        self.assertEqual(j.job["stage"], "write")

    def test_the_boss_judges_whether_a_saved_header_really_does_not_suit_the_article(self):
        """保存できたが載せなかったヘッダー：上司は「撮れるか」ではなく、「記事に合わない」という判断を確かめる。"""
        j = Job(self, supervise="on")
        j.through("images")
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        shot = noisy_png(640, 360)
        j.put("images/shot-header-pc.png", shot)
        j.put("images/shot-header.json", {"kind": "aio-header-shot", "url": "https://example.com/official", "failed": [],
                                          "shots": [{"view": "pc", "file": "shot-header-pc.png", "width": 640, "height": 360, "bytes": len(shot), "sha256": hashlib.sha256(shot).hexdigest()}]})
        skip = {"reason": "公式サイトのヘッダーは、どのページも別の商品の広告だった", "tried": ["公式サイトのヘッダーの撮影", "プレスリリース", "公式アプリのストアページ"],
                "unused": [{"file": "images/shot-header-pc.png", "why": "別の商品のキャンペーン広告と人物が大きく写り、解約の説明にならない"}]}
        j.put("images.json", dict(data, screenshots=[], material_shortfall=NO_MATERIAL, as_is_skip=skip, style_refs=[],
                                  style_shortfall={"reason": "画像つきの記事がまだ1本もないサイト", "tried": ["記事一覧を開いて確かめた"]},
                                  screenshot_shortfall={"reason": "保存できたヘッダーは、記事の説明に使えない広告だった", "tried": ["header_shot.py で2ページ", "プレスリリース"]}))
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        rev = json.loads((j.dir / "reviews" / "images.json").read_text(encoding="utf-8"))
        self.assertEqual([i["kind"] for i in rev["items"] if i.get("noshot")], [])   # 撮れるかは、道具の記録で分かっている
        item = next(i for i in rev["items"] if i["kind"] == "載せなかったヘッダーの確認")
        self.assertEqual(item["file"], "images/shot-header-pc.png")
        self.assertIn("担当の記録：別の商品のキャンペーン広告と人物が大きく写り、解約の説明にならない。上司がこの画像を開いて見る", item["claim"])
        rev = j.review("images")
        for i in rev["items"]:
            if i["kind"] == "載せなかったヘッダーの確認":
                i.update(opened=True, seen="ケノンの本体と価格が写った公式の商品画面だった", match=False)   # 記事に載せるべき画像だった
        j.put("reviews/images.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertIn("（載せなかったヘッダーの確認）が合わない", out)
        self.assertEqual(j.job["stage"], "images")
        for i in rev["items"]:
            if i["kind"] == "載せなかったヘッダーの確認":
                i.update(seen="別の商品のセール告知と、モデルの人物写真だけが写っていた", match=True)
        j.put("reviews/images.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)
        self.assertEqual(j.job["stage"], "draft")

    def test_headings_use_h2_for_big_questions_and_h3_for_their_parts(self):
        def h2(text, h3s=(), chars=60):
            title = text if text in ("まとめ", "よくある質問") else f"{text}は公式ショップの案内どおり"
            body = f"<h2>{title}</h2><p>ケノンの{text}は公式ショップの案内で確かめられます。{'あ' * chars}。</p>"
            return body + "".join(f"<h3>{x}は公式ショップの案内どおり</h3><p>ケノンの{x}は公式ショップの案内で確かめられます。条件は変わりません。</p>" for x in h3s)
        flat = "".join(h2(f"話題{i}") for i in range(6)) + h2("まとめ")
        errors, flags, stats = aj.structure_check(flat)
        self.assertEqual(stats, {"h2": 7, "h3": 0})
        self.assertTrue(any("H3が1つもなく、H2が6個（まとめ・よくある質問を除く）並んでいます" in e for e in errors), errors)
        # よくある質問の中だけにH3があっても、本文が横並びなら通らない
        faq = "".join(h2(f"話題{i}") for i in range(5)) + h2("よくある質問", ["質問1", "質問2"]) + h2("まとめ")
        self.assertTrue(any("H3が1つもなく、H2が5個" in e for e in aj.structure_check(faq)[0]))
        # 短い記事（H2が4個まで）は、H3なしでも通る
        self.assertEqual(aj.structure_check("".join(h2(f"話題{i}") for i in range(4)) + h2("まとめ"))[0], [])
        grouped = h2("解約方法", ["電話番号", "伝えること"]) + h2("確認すること", ["締切", "回数", "返送"]) + h2("解約できないとき", ["つながらない", "発送済み"]) + h2("まとめ")
        self.assertEqual(aj.structure_check(grouped)[0::2], ([], {"h2": 4, "h3": 7}))
        self.assertTrue(any("H3が1つだけのH2が1個あります（解約方法は公式ショップの案内どおり）" in e for e in aj.structure_check(h2("解約方法", ["電話番号"]) + h2("まとめ"))[0]))
        self.assertTrue(any("本文が800字を超えるのにH3で区切っていないH2が1個" in e for e in aj.structure_check(h2("解約方法", chars=820) + h2("まとめ"))[0]))
        self.assertEqual(aj.structure_check(h2("解約方法", ["電話番号", "伝えること"], chars=820) + h2("まとめ"))[0], [])
        deep = grouped + "<h4>細かい見出し</h4><p>本文</p>"
        self.assertTrue(any("H4以降の見出しが1個あります（細かい見出し）" in e for e in aj.structure_check(deep)[0]))
        errors, flags, _ = aj.structure_check(deep, {"h4_reason": "公式の規約の条番号をそのまま示すため"})
        self.assertEqual((errors, len(flags)), ([], 1))
        # 作業票の執筆の検査で止まり、H3にまとめると通る
        j = Job(self, supervise="on")
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("見出しの階層：H2は、検索した人の大きな質問だけにする", "H4以降は作らない", "H2かH3の見出しにして答える"):
            self.assertIn(text, brief)
        j.do_write()
        cut = DRAFT.rindex("<!-- wp:heading") if "<!-- wp:heading" in DRAFT else DRAFT.rindex("<h2")  # 最後のH2（まとめ）の前に足す
        j.put("article.html", DRAFT[:cut] + "".join(h2(f"話題{i}") for i in range(5)) + DRAFT[cut:])
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("H3が1つもなく、H2が", out)
        j.put("article.html", DRAFT[:cut] + h2("ケノンを解約できないとき", ["つながらない", "発送済み"]) + DRAFT[cut:])
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        rev = json.loads((j.dir / "reviews" / "write.json").read_text(encoding="utf-8"))
        self.assertIn("structure", [q["id"] for q in rev["questions"]])

    def test_research_records_reader_situations_and_what_top_results_have(self):
        j = Job(self)
        brief = j.out
        for text in ("検索する人の状況（situations）", "上位と下位の差（serp_diff）", "other_voices に5件以上書く"):
            self.assertIn(text, brief)
        data = research()
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        j.put("research.json", dict(data, situations=SITS[:2], serp_diff={"top_have": ["価格の表"], "lower_lack": [], "takeaway": ""}))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("situations に、検索する人の状況を3つ以上書いてください", out)
        self.assertIn("serp_diff に、検索結果の1〜2ページ目を見比べた結果を書いてください", out)
        j.put("research.json", data)
        self.assertEqual(j.submit()[0], 0)
        self.assertEqual(j.job["passes"][0]["summary"]["situations"], 3)

    def test_thin_voice_research_must_look_elsewhere_before_moving_on(self):
        j = Job(self)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        why = {"reason": "解約の動画は見つからなかった", "tried": ["YouTubeで検索した", "Googleの動画検索でも探した"], "searches": SEARCHES(3)}
        data = research(youtube=3)
        data["youtube"]["shortfall"] = why
        j.put("research.json", dict(data, other_voices=[]))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("YouTubeが目標に届いていません。理由を書いて終わりにせず", out)
        self.assertIn("other_voices に5件以上", out)
        # YouTube・知恵袋のURLは「ほかの場所」に数えない
        j.put("research.json", dict(data, other_voices=[{"url": f"https://www.youtube.com/watch?v=x{i:010d}", "source": "YouTube", "finding": "電話は10分ほど待った"} for i in range(5)]))
        self.assertIn("今は0件", j.submit()[1])
        j.put("research.json", dict(data, other_voices=[], other_voices_shortfall={"reason": "新しい商品で、利用者の声がまだ出ていない", "tried": ["Xで検索した", "Googleでブログを探した"],
                                                                                "searches": [{"query": "ケノン 体験談", "found": 0}, {"query": "ケノン ブログ", "found": 1}, {"query": "ケノン X", "found": 0}]}))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("ほかの場所の声 0件（目標5件。検索した語3個）", out)
        # 上位記事にない情報が足りないときも同じ
        j2 = Job(self)
        j2.put("research_db.md", DB)
        j2.put("conclusion.md", CONCLUSION)
        short = {"reason": "公式にない情報が見つからなかった", "tried": ["知恵袋を読んだ"]}
        j2.put("research.json", dict(research(), originals=[], originals_shortfall=short))
        self.assertIn("上位記事にない情報が目標に届いていません", j2.submit()[1])
        j2.put("research.json", dict(research(), originals=[], originals_shortfall=short, other_voices=VOICES))
        code, out = j2.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("上位記事にない情報の不足を、ほかの場所の声5件で補った", out)

    def test_article_answers_each_reader_situation_and_inspector_walks_through_them(self):
        self.assertEqual([q for q in aj.coverage_asks({"keyword": "ケノン 口コミ"}, Path("/nonexistent")) if q.startswith("【状況】")], [])
        j = Job(self)
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("読者の状況に答える：リサーチの situations", "状況別の早見（状況ごとに、やること・期限・費用が分かる箇条書きか表）", "検索上位が評価されている点（research.json の serp_diff）"):
            self.assertIn(text, brief)
        j.do_write()
        j.put("meta.json", dict(META, coverage=[c for c in META["coverage"] if c["q"] != SIT_Q[0]]))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn(SIT_Q[0][:20], out)
        j.put("meta.json", dict(META, coverage=[dict(c, skip_reason="この記事では扱わない", heading="", quote="") if c["q"] == SIT_Q[0] else c for c in META["coverage"]]))
        self.assertEqual(j.submit()[0], 1)  # 読者の状況は、理由を書いても省けない
        j.put("meta.json", META)
        no_table = re.sub(r"<!-- wp:table -->.*?<!-- /wp:table -->\n", "", DRAFT, flags=re.S)
        j.put("article.html", re.sub(r"<!-- wp:list.*?<!-- /wp:list -->\n", "", no_table, flags=re.S))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("状況別の早見がありません", out)
        # 表は、見やすくなるときだけ使う。箇条書きで状況ごとの答えが分かれば足りる
        k = Job(self)
        k.through("write")
        k.do_write()
        k.put("article.html", no_table)
        self.assertNotIn("状況別の早見がありません", k.submit()[1])
        j.put("article.html", DRAFT)
        self.assertEqual(j.submit()[0], 0)
        for name in ("finish", "images", "draft"):
            getattr(j, "do_" + name)()
            self.assertEqual(j.submit()[0], 0, name)
        template = json.loads((j.dir / "inspection.json").read_text(encoding="utf-8"))
        self.assertEqual([w["who"] for w in template["walkthrough"]], [s["who"] for s in SITS])
        j.do_inspect(walkthrough=[])
        code, out = j.submit("checker-1")
        self.assertEqual(code, 1)
        self.assertIn("その人になったつもりで記事を読み、次の行動が分かる一文を", out)
        walk = [{"who": s["who"], "quote": "ケノンの価格は公式ショップで69,800円です。", "unclear": ""} for s in SITS]
        j.do_inspect(walkthrough=[dict(walk[0], unclear="いつ届くかが分からない")] + walk[1:])
        code, out = j.submit("checker-1")
        self.assertEqual(code, 1)
        self.assertIn("まだ分からないこと（いつ届くかが分からない）が残っています", out)
        j.do_inspect(walkthrough=walk)
        self.assertEqual(j.submit("checker-1")[0], 0)

    def test_headings_carry_the_conclusion_and_the_text_right_below_states_it(self):
        def sec(tag, heading, under):
            return f"<{tag}>{heading}</{tag}><p>{under}</p>"
        asking = (sec("h2", "ケノンの解約はいつまで？", "ケノンの解約は、次回お届け予定日の10日前までに電話します。") + sec("h2", "ケノンの解約方法", "ケノンの解約は電話で申し込みます。受付は平日です。")
                  + sec("h3", "電話で何を伝える？ 用意するものと手続きの順番", "ケノンの電話では、注文番号と次回お届け予定日を伝えます。"))
        errors = aj.heading_answers(asking)
        self.assertEqual(len(errors), 1)
        for text in ("結論の入っていない見出しが3個あります", "ケノンの解約はいつまで？", "ケノンの解約方法", "目次だけを読んでも、検索した人が答えを得られるようにします"):
            self.assertIn(text, errors[0])
        good = (sec("h2", "ケノンの解約は電話のみ。次回お届け予定日の10日前まで", "ケノンの解約は電話だけで受け付けています。締切は次回お届け予定日の10日前です。")
                + sec("h3", "締切を過ぎるとキャンセル料3,000円", "ケノンの締切を過ぎると、キャンセル料3,000円がかかります。次回分は止まりません。")
                + sec("h3", "解約はいつまで？次回お届け予定日の10日前まで", "ケノンの解約は、次回お届け予定日の10日前までに電話します。")
                + "<h2>よくある質問</h2><dl><dt>ケノンは何年使えますか</dt><dd><p>ケノンは公式ショップの保証が3年です。</p></dd></dl>" + sec("h2", "まとめ", "ケノンの解約は10日前までに電話します。"))
        self.assertEqual(aj.heading_answers(good), [])
        cases = ((sec("h2", "ケノンの締切を過ぎるとキャンセル料3,000円", "ここではケノンの締切を過ぎたときの費用を解説します。キャンセル料がかかります。"), "直下が前置きや質問で始まっている"),
                 (sec("h2", "ケノンの締切を過ぎるとキャンセル料3,000円", "ケノンの締切を過ぎると、キャンセル料がかかります。次回分は止まりません。"), "見出しの数字（3000）が直下200字以内にない"),
                 ("<h2>ケノンの解約は電話のみ</h2><h3>電話番号は公式ショップの案内どおり</h3><p>ケノンの電話番号は公式ショップの案内に載っています。</p>", "「ケノンの解約は電話のみ」：直下に本文がない"),
                 (sec("h2", "ケノンの解約は電話のみ", "ケノンの解約について、手続きの全体を" + "あ" * 200 + "。"), "直下200字以内に、言い切った一文がない"))
        for html, message in cases:
            errors = aj.heading_answers(html)
            self.assertTrue(any(message in e for e in errors), (message, errors))
        # 作業票の執筆の検査で止まる。上司には目次だけで答えが分かるかを確かめさせる
        j = Job(self, supervise="on")
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("見出しに結論を入れる：H2とH3は、質問や話題のままにせず、答えを入れる", "見出しの直下200字以内に、その見出しの結論を書く", "タイトル・導入文・見出し・見出しの直下・画像"):
            self.assertIn(text, brief)
        j.do_write()
        j.put("article.html", DRAFT.replace("ケノンの価格は公式ショップで69,800円</h2>", "ケノンの価格はいくら？</h2>"))
        j.put("meta.json", dict(META, coverage=[dict(c, heading="ケノンの価格はいくら？") for c in META["coverage"]]))
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("結論の入っていない見出しが1個あります（ケノンの価格はいくら？）", out)
        j.do_write()
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        rev = json.loads((j.dir / "reviews" / "write.json").read_text(encoding="utf-8"))
        self.assertIn("目次（H2とH3の一覧）だけを読んで", next(q["q"] for q in rev["questions"] if q["id"] == "toc"))

    def test_long_official_name_is_not_repeated_and_not_in_official_claims_are_backed(self):
        long_name = "ケノン 家庭用光美容器〈正規品〉"
        para = "<p>ケノン家庭用光美容器〈正規品〉は公式ショップで買えます。</p>"
        official = {"https://example.com/official"}
        errors = aj.name_and_official_check(para * 5, [long_name], "ケノン 口コミ", {}, official)
        self.assertTrue(any("長い正式名称「ケノン家庭用光美容器〈正規品〉」が本文に5回あります（4回まで）" in e and "呼び名「ケノン」" in e for e in errors), errors)
        self.assertEqual(aj.name_and_official_check(para * 4, [long_name], "ケノン 口コミ", {}, official), [])
        self.assertEqual(aj.name_and_official_check(para * 9, [long_name], "kenon 口コミ", {}, official), [])  # 呼び名が正式名称に含まれないときは数えない
        claim = "<p>ケノンの保証の延長は公式に書かれていません。電話で申し込む方法は公式の案内にあります。</p>"
        errors = aj.name_and_official_check(claim, ["ケノン"], "ケノン 口コミ", {}, official)
        self.assertTrue(any("「公式に書かれていない」と書いた文のうち、確かめた記録のないものが1個あります" in e for e in errors), errors)
        note = {"not_in_official": [{"quote": "ケノンの保証の延長は公式に書かれていません。", "checked": ["https://example.com/official"]}]}
        self.assertEqual(aj.name_and_official_check(claim, ["ケノン"], "ケノン 口コミ", note, official), [])
        two = official | {"https://example.com/terms"}
        self.assertTrue(aj.name_and_official_check(claim, ["ケノン"], "ケノン 口コミ", note, two))  # 公式ページが2つ以上あれば、2つ確かめる
        self.assertTrue(aj.name_and_official_check(claim, ["ケノン"], "ケノン 口コミ", {"not_in_official": [dict(note["not_in_official"][0], checked=["https://blog.example.net/x"])]}, official))
        # 上司が同じ公式ページを開いて確かめる。書かれていたら差し戻す
        j = Job(self, supervise="on")
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("「公式に書かれていません」「案内されていません」と書く前に、公式ページ", "検索する人の呼び名（キーワードの名前）でよい", "このキーワードの目的と違う質問"):
            self.assertIn(text, brief)
        j.do_write()
        cut = DRAFT.rindex("<!-- wp:heading")
        j.put("article.html", DRAFT[:cut] + "<!-- wp:paragraph -->\n" + claim + "\n<!-- /wp:paragraph -->\n" + DRAFT[cut:])
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("確かめた記録のないものが1個あります", out)
        j.put("meta.json", dict(META, **note))
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        rev = json.loads((j.dir / "reviews" / "write.json").read_text(encoding="utf-8"))
        item = next(i for i in rev["items"] if i.get("absent"))
        self.assertEqual((item["kind"], item["url"]), ("公式にないことの確認", "https://example.com/official"))
        rev = j.review("write")
        self.assertIn("found（その内容が公式ページに書かれていたか。true／false）", j.submit("boss-1", "maker-1")[1])
        for i in rev["items"]:
            if i.get("absent"):
                i.update(opened=True, found=True, seen="保証の延長は申し込みから30日以内、と書かれていた")
        j.put("reviews/write.json", rev)
        self.assertIn("公式ページに書かれていた（本文の「書かれていません」が誤り）", j.submit("boss-1", "maker-1")[1])
        self.assertEqual(j.job["stage"], "write")
        for i in rev["items"]:
            if i.get("absent"):
                i.update(found=False, seen="保証の説明は3年の保証だけで、延長の記述はなかった")
        j.put("reviews/write.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)

    def test_boss_repeats_the_search_when_voices_from_other_places_are_missing(self):
        j = Job(self, supervise="on")
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        data = research(youtube=3)
        data["youtube"]["shortfall"] = {"reason": "解約の動画は見つからなかった", "tried": ["YouTubeで検索した", "Googleの動画検索でも探した"], "searches": SEARCHES(3)}
        j.put("research.json", dict(data, other_voices=[], other_voices_shortfall={"reason": "新しい商品で、利用者の声がまだ出ていない", "tried": ["Xで検索した", "Googleでブログを探した"],
                                                                                "searches": [{"query": "ケノン 体験談", "found": 0}, {"query": "ケノン ブログ", "found": 1}, {"query": "ケノン X", "found": 0}]}))
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        rev = json.loads((j.dir / "reviews" / "research.json").read_text(encoding="utf-8"))
        item = next(i for i in rev["items"] if i["kind"] == "不足の確認（ほかの場所の声）")
        self.assertEqual((item["query"], item["listed"]), ("ケノン 体験談", 0))
        self.assertTrue(item["url"].startswith("https://www.google.com/search?q="))

    def test_three_failures_point_to_hold_instead_of_lowering_the_bar(self):
        j = Job(self)
        for _ in range(3):
            code, out = j.submit()
        self.assertIn("基準をゆるめずに hold で保留", out)

    def test_image_size_reads_png_jpeg_and_webp_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "a.png").write_bytes(png(1200, 630, 1))
            (p / "b.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 9 + b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", 1350, 1080) + b"\x03" + b"\x00" * 9)
            (p / "c.webp").write_bytes(b"RIFF" + b"\x00" * 4 + b"WEBPVP8X" + b"\x0a\x00\x00\x00" + b"\x00" * 4 + (1199).to_bytes(3, "little") + (629).to_bytes(3, "little"))
            self.assertEqual(tuple(aj.image_size(p / "a.png")), (1200, 630))
            self.assertEqual(tuple(aj.image_size(p / "b.jpg")), (1080, 1350))
            self.assertEqual(tuple(aj.image_size(p / "c.webp")), (1200, 630))


GATE = ROOT / "templates" / "wordpress" / "ai-office-gate.php"
GATE_HARNESS = r"""<?php
// WordPressを読み込まずに、関所の「許可証を確かめる」部分だけを動かす。
define('ABSPATH', __DIR__ . '/'); define('HOUR_IN_SECONDS', 3600); define('MINUTE_IN_SECONDS', 60);
function add_filter() {} function add_action() {} function add_option() {}
function get_option($key, $default = false) { return null === $default ? '1' : $default; }
function apply_filters($tag, $value) { return $value; }
function home_url() { return getenv('GATE_HOME'); }
function wp_parse_url($url, $component = -1) { return parse_url($url, $component); }
require $argv[1];
$out = array();
foreach (json_decode(file_get_contents($argv[2]), true) as $case) {
    if (isset($case['content'])) {
        // 本文に入れた許可証：取り出した許可証と、取り除いたあとの本文を返す。
        $out[] = array('token' => aio_gate_token_in_content($case['content']), 'stripped' => aio_gate_strip_token($case['content']));
        continue;
    }
    $r = aio_gate_verify($case['token'], $case['post_id']);
    $out[] = array('ok' => $r['ok'], 'reason' => $r['reason']);
}
echo json_encode($out, JSON_UNESCAPED_UNICODE);
"""


class PublishGateTests(unittest.TestCase):
    """作業票の許可証と、サイトの関所（templates/wordpress/ai-office-gate.php）が同じ決まりで動くか。"""

    def payload(self, **over):
        p = {"v": 1, "job_id": "20261214-floor-1-abcd1234", "post_id": 123, "host": "example.com", "article_sha256": "a" * 64,
             "issued_at": aj.now(), "passes": aj.STAGES[:-1], "build": aj.BUILD}
        p.update(over)
        return p

    def verify(self, cases, home="https://example.com"):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "harness.php").write_text(GATE_HARNESS, encoding="utf-8")
            Path(tmp, "cases.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
            out = subprocess.run(["php", str(Path(tmp, "harness.php")), str(GATE), str(Path(tmp, "cases.json"))], capture_output=True, text=True,
                                 env=dict(os.environ, GATE_HOME=home))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return json.loads(out.stdout)

    def test_a_ticket_started_without_the_site_url_gets_it_from_the_same_floor(self):
        j = Job(self)
        base = str(j.dir.parent)
        # URLを書き忘れて始めても、同じサイトの登録から補う。知らないサイトは空のまま（勝手に決めない）
        self.assertEqual(run(["start", "--jobs-dir", base, "--floor", "floor-1", "--keyword", "ケノン 解約", "--supervise", "off"])[0], 0)
        self.assertEqual(run(["start", "--jobs-dir", base, "--floor", "floor-9", "--keyword", "別サイト 解約", "--supervise", "off"])[0], 0)
        urls = {json.loads(p.read_text(encoding="utf-8"))["keyword"]: json.loads(p.read_text(encoding="utf-8"))["site_url"] for p in Path(base).glob("*/job.json")}
        self.assertEqual(urls["ケノン 解約"], "https://example.com")
        self.assertEqual(urls["別サイト 解約"], "")
        # 前の版で、URLのないまま検品まで進んだ票は、許可証を出すときに補う
        j.through("inspect")
        j.do_inspect()
        self.assertEqual(j.submit("checker-1")[0], 0)
        job = dict(j.job, site_url="")
        j.put("job.json", job)
        code, out = run(["permit", "--job", str(j.dir)])
        self.assertEqual(code, 0, out)
        self.assertEqual(j.job["site_url"], "https://example.com")
        # 保留にした票も、再開すると補われ、工程は戻らない
        j.put("job.json", dict(j.job, site_url="", state="held", hold_kind="retry", hold_reason="許可証のURLがない"))
        code, out = run(["resume", "--job", str(j.dir)])
        self.assertEqual(code, 0, out)
        self.assertEqual((j.job["site_url"], j.job["stage"]), ("https://example.com", "publish"))
        self.assertEqual(run(["permit", "--job", str(j.dir)])[0], 0)

    def test_filling_the_site_url_does_not_hide_a_waiting_review(self):
        j = Job(self, supervise="on")
        run(["start", "--jobs-dir", str(j.dir.parent), "--floor", "floor-1", "--keyword", "ケノン 解約", "--supervise", "off"])
        j.do_research()
        self.assertEqual(j.submit()[0], 2)      # 上司の確認待ち
        before = run(["next", "--job", str(j.dir)])[1]
        j.put("job.json", dict(j.job, site_url=""))
        self.assertEqual(run(["next", "--job", str(j.dir)])[1], before)
        self.assertEqual(j.job["site_url"], "https://example.com")

    def test_permit_is_issued_only_after_inspection_and_only_for_the_inspected_version(self):
        j = Job(self, supervise="on")
        j.through("inspect")
        code, out = run(["permit", "--job", str(j.dir)])
        self.assertEqual(code, 1, out)
        self.assertIn("まだ合格していない工程があります（検品（別の実行））", out)
        self.assertFalse((j.dir / "permit.txt").exists())
        j.do_inspect()
        code, out = j.submit("checker-1")
        self.assertEqual(code, 0, out)
        self.assertIn("permit --job", run(["next", "--job", str(j.dir)])[1])
        self.assertIn("wp aio-gate permit <投稿ID>", run(["next", "--job", str(j.dir)])[1])
        self.assertIn('/wp-json/aio-gate/v1/permit に {"post_id": <投稿ID>, "token": "<その1行>"}', run(["next", "--job", str(j.dir)])[1])
        code, out = run(["permit", "--job", str(j.dir)])
        self.assertEqual(code, 0, out)
        token = (j.dir / "permit.txt").read_text(encoding="utf-8").strip()
        self.assertIn(token, out)
        self.assertIn("wp aio-gate permit 123 ", out)
        self.assertIn(f"<!-- aio-permit:{token} -->", out)
        self.assertEqual((j.dir / "permit_comment.txt").read_text(encoding="utf-8").strip(), f"<!-- aio-permit:{token} -->")
        self.assertIn("本文の末尾にそのまま足して保存する", run(["next", "--job", str(j.dir)])[1])
        self.assertIn('/wp-json/aio-gate/v1/permit に {"post_id": 123, "token": "<上の1行>"}', out)
        self.assertRegex(token, r"^aio1\.[A-Za-z0-9_-]+$")
        body = token[5:]
        p = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        self.assertEqual((p["v"], p["post_id"], p["host"], p["passes"], p["build"]), (1, 123, "example.com", aj.STAGES[:-1], aj.BUILD))
        self.assertEqual(p["article_sha256"], hashlib.sha256((j.dir / "article_final.html").read_bytes()).hexdigest())
        self.assertEqual(p["seal"], aj.permit_seal(p))
        self.assertEqual(j.job["events"][-1]["kind"], "permit")
        self.assertEqual(run(["board", "--jobs-dir", j.tmp.name])[0], 0)
        self.assertIn("公開の許可証を出した", (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8"))
        j.put("article_final.html", FINAL.replace("69,800円", "59,800円"))
        code, out = run(["permit", "--job", str(j.dir)])
        self.assertEqual(code, 1, out)
        self.assertIn("検品に合格した後で article_final.html が変わっています", out)
        j.put("article_final.html", FINAL)
        run(["hold", "--job", str(j.dir), "--reason", "公開の委任が未記録のため保留"])
        self.assertIn("保留中です", run(["permit", "--job", str(j.dir)])[1])

    def test_gate_zip_is_an_uploadable_plugin_made_from_the_same_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run(["gate-zip", "--out", tmp])
            self.assertEqual(code, 0, out)
            for word in ("プラグインのアップロード", "プラグインを有効化", "入れるのは本人です", "本人の代わりに管理画面へログインして入れません"):
                self.assertIn(word, out)
            with zipfile.ZipFile(Path(tmp) / "ai-office-gate.zip") as z:
                self.assertEqual(z.namelist(), ["ai-office-gate/ai-office-gate.php"])
                self.assertEqual(z.read("ai-office-gate/ai-office-gate.php"), GATE.read_bytes())
            first = (Path(tmp) / "ai-office-gate.zip").read_bytes()
            run(["gate-zip", "--out", tmp])
            self.assertEqual((Path(tmp) / "ai-office-gate.zip").read_bytes(), first)

    @unittest.skipUnless(shutil.which("php"), "php がない環境では省く")
    def test_gate_file_has_no_syntax_error(self):
        out = subprocess.run(["php", "-l", str(GATE)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    @unittest.skipUnless(shutil.which("php"), "php がない環境では省く")
    def test_gate_accepts_a_real_permit_and_names_the_reason_when_it_refuses(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=73)).isoformat(timespec="seconds")
        ahead = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec="seconds")
        good = aj.permit_encode(self.payload())
        forged = dict(self.payload(), seal=aj.permit_seal(self.payload()), post_id=999)
        forged = "aio1." + base64.urlsafe_b64encode(json.dumps(forged).encode()).decode().rstrip("=")
        cases = [
            ({"token": good, "post_id": 123}, True, ""),
            ({"token": "  " + good + "\n", "post_id": 123}, True, ""),
            ({"token": "", "post_id": 123}, False, "許可証が付いていません"),
            ({"token": good[5:], "post_id": 123}, False, "aio1. で始まる1行"),
            ({"token": good[:-40], "post_id": 123}, False, "読めません"),
            ({"token": forged, "post_id": 999}, False, "書き換えられているか"),
            ({"token": good, "post_id": 124}, False, "別の投稿（ID 123）"),
            ({"token": aj.permit_encode(self.payload(host="other.example.org")), "post_id": 123}, False, "別のサイト（other.example.org）"),
            ({"token": aj.permit_encode(self.payload(passes=aj.STAGES[:-2])), "post_id": 123}, False, "合格していない工程があります（inspect）"),
            ({"token": aj.permit_encode(self.payload(issued_at=old)), "post_id": 123}, False, "期限（72時間）が切れています"),
            ({"token": aj.permit_encode(self.payload(issued_at=ahead)), "post_id": 123}, False, "日時が正しくありません"),
        ]
        got = self.verify([c[0] for c in cases])
        for (case, ok, reason), result in zip(cases, got):
            self.assertEqual(result["ok"], ok, (case["post_id"], result))
            self.assertIn(reason, result["reason"])
        for home in ("https://www.example.com", "http://EXAMPLE.com:8443/blog/"):
            self.assertTrue(self.verify([{"token": good, "post_id": 123}], home=home)[0]["ok"], home)

    def test_permit_never_contains_a_double_dash_so_it_survives_inside_an_html_comment(self):
        # WordPressは、権限の低い利用者が保存した本文のコメントの「--」を「-」に直す。許可証に「--」があると、本文に入れた許可証が壊れる。
        import random
        rnd = random.Random(20261215)
        for n in range(400):
            token = aj.permit_encode(self.payload(
                job_id="".join(rnd.choice("abc>~-みんシム窓口0123") for _ in range(rnd.randint(8, 40))),
                host=rnd.choice(["example.com", "日本語ドメイン.jp", "a-b--c.example.org", "xn--eckwd4c7c.xn--zckzah"]),
                post_id=rnd.randint(1, 10 ** 7), article_sha256="".join(rnd.choice("0123456789abcdef") for _ in range(64))))
            self.assertRegex(token, r"^aio1\.[A-Za-z0-9_-]+$")
            self.assertNotIn("--", token, n)
            self.assertFalse(token.endswith("-"), n)
            self.assertEqual(aj.permit_comment(token), f"<!-- aio-permit:{token} -->")

    @unittest.skipUnless(shutil.which("php"), "php がない環境では省く")
    def test_gate_reads_the_permit_from_the_post_content_and_removes_it(self):
        good = aj.permit_encode(self.payload())
        japanese = aj.permit_encode(self.payload(job_id="20261215-みんシム-1-abcd1234"))
        body = "<!-- wp:heading -->\n<h2>見出し</h2>\n<!-- /wp:heading -->\n\n<!-- wp:paragraph -->\n<p>本文です。</p>\n<!-- /wp:paragraph -->"
        cases = [
            {"content": body + "\n" + aj.permit_comment(good)},
            {"content": body + f"\n\n<!--aio-permit:{good}-->\n"},
            {"content": aj.permit_comment(japanese) + "\n" + body},
            {"content": body},
            {"content": body + "\n<!-- aio-permit:ここに許可証 -->"},
            {"token": japanese, "post_id": 123},
        ]
        got = self.verify(cases)
        self.assertEqual(got[0], {"token": good, "stripped": body})
        self.assertEqual(got[1], {"token": good, "stripped": body})
        self.assertEqual(got[2], {"token": japanese, "stripped": body})
        self.assertEqual(got[3], {"token": "", "stripped": body})
        self.assertEqual(got[4]["token"], "")
        self.assertTrue(got[5]["ok"], got[5])


class ConnectionTests(unittest.TestCase):
    """どの接続で下書き・画像・公開をするかを、フロアごとに登録して照合する。"""

    def connect(self, j, *extra):
        return run(["connect", "--jobs-dir", j.tmp.name, "--floor", "floor-1", *extra])

    def test_floor_without_a_connection_list_only_gets_a_note(self):
        j = Job(self)
        j.through("draft")
        j.do_draft()
        self.assertEqual(j.submit()[0], 0)
        self.assertTrue(any("接続の一覧が未登録" in f for f in j.job["passes"][-1]["flags"]))
        self.assertIn("まだ登録されていません", run(["connect", "--jobs-dir", j.tmp.name])[1])

    def test_draft_must_name_a_connection_registered_for_saving_drafts(self):
        j = Job(self)
        j.through("draft")
        out = self.connect(j, "--name", "WordPress.com連携", "--kind", "wpcom", "--ops", "draft,media,publish", "--verified")[1]
        self.assertIn("WordPress.com連携（WordPress.comの連携（Jetpack））：下書き保存・画像のアップロード・公開・予約", out)
        self.assertIn("鍵・パスワード・トークンの値は、ここにも台帳にも書きません", out)
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("使う接続", brief)
        self.assertIn("その名前を via に書く", brief)
        j.do_draft()
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("wordpress.json の via に、下書き保存に使った接続の名前を書いてください（登録済み：WordPress.com連携）", out)
        j.put("wordpress.json", dict(WP, via="中継"))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("「中継」は、下書き保存に使う接続として登録されていません", out)
        j.put("wordpress.json", dict(WP, via="WordPress.com連携"))
        self.assertEqual(j.submit()[0], 0)

    def test_publish_must_use_a_connection_registered_for_publishing(self):
        j = Job(self)
        j.through("publish")
        self.connect(j, "--name", "中継", "--kind", "relay", "--ops", "draft,media")
        self.connect(j, "--name", "WordPress.com連携", "--kind", "wpcom", "--ops", "publish,update")
        self.assertIn("中継", run(["connect", "--jobs-dir", j.tmp.name])[1])
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("WordPress.com連携", brief.split("使う接続")[1])
        self.assertNotIn("中継（", brief.split("使う接続")[1])
        j.do_publish()
        pub = json.loads((j.dir / "publish.json").read_text(encoding="utf-8"))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("publish.json の via に、公開・予約に使った接続の名前を書いてください（登録済み：WordPress.com連携）", out)
        j.put("publish.json", dict(pub, via="中継"))
        self.assertIn("「中継」は、公開・予約に使う接続として登録されていません", j.submit()[1])
        j.put("publish.json", dict(pub, via="WordPress.com連携"))
        self.assertEqual(j.submit()[0], 0)
        self.assertTrue(any("関所の拒否テストをした記録がない" in f for f in j.job["passes"][-1]["flags"]))

    def test_gate_test_is_recorded_only_on_a_publishing_connection(self):
        j = Job(self)
        self.connect(j, "--name", "中継", "--kind", "relay", "--ops", "draft,media")
        with self.assertRaises(SystemExit):
            self.connect(j, "--name", "中継", "--gate-blocked")
        self.connect(j, "--name", "WordPress.com連携", "--kind", "wpcom", "--ops", "publish")
        out = self.connect(j, "--name", "WordPress.com連携", "--gate-blocked")[1]
        self.assertIn("関所の拒否テスト 20", out)
        saved = json.loads((Path(j.tmp.name) / "connections.json").read_text(encoding="utf-8"))["floors"]["floor-1"]
        self.assertEqual([c["name"] for c in saved], ["中継", "WordPress.com連携"])
        self.assertNotIn("gate_checked_at", saved[0])
        self.assertTrue(saved[1]["gate_checked_at"])
        self.assertFalse(any(k in json.dumps(saved) for k in ("password", "token", "secret")))

    def test_two_connections_for_one_operation_are_called_out_and_new_ones_need_kind_and_ops(self):
        j = Job(self)
        with self.assertRaises(SystemExit):
            self.connect(j, "--name", "名前だけ")
        with self.assertRaises(SystemExit):
            self.connect(j, "--name", "A", "--kind", "wpcom", "--ops", "publish,delete")
        self.connect(j, "--name", "A", "--kind", "wpcom", "--ops", "publish")
        out = self.connect(j, "--name", "B", "--kind", "app_password", "--ops", "draft,publish")[1]
        self.assertIn("公開・予約に使う接続が2つ以上あります（B、A）。使う接続を1つに決め", out)
        self.assertIn("画像のアップロードに使う接続が登録されていません", out)
        self.connect(j, "--name", "B", "--remove")
        self.assertNotIn("B（", run(["connect", "--jobs-dir", j.tmp.name])[1])


class PublicCheckTests(unittest.TestCase):
    """公開できたかを、担当の申告ではなく、公開ページそのもので確かめる。"""

    def setUp(self):
        self.addCleanup(setattr, aj, "fetch_public", aj.fetch_public)

    def ready(self):
        j = Job(self)
        j.through("publish")
        j.do_publish()
        return j

    def test_job_opens_the_public_url_itself_and_compares_it_with_the_inspected_article(self):
        j = self.ready()
        (j.dir / "published.html").unlink()
        calls = []
        aj.fetch_public = lambda url: (calls.append(url), (200, public_page(FINAL)))[1]
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertRegex(calls[0], r"^https://example\.com/kenon-kuchikomi/\?aiocheck=\d+$")
        summary = j.job["passes"][-1]["summary"]
        self.assertEqual(summary["public_check"], "作業票が公開URLを開いて照合")
        self.assertRegex(summary["public_h2"], r"^(\d+)/\1$")

    def test_missing_page_or_another_article_is_not_accepted_even_when_the_worker_says_verified(self):
        j = self.ready()
        aj.fetch_public = lambda url: (404, "")
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("公開URLを開くと 404（ページがありません）でした", out)
        aj.fetch_public = lambda url: (200, public_page("<h2>別の記事の見出し</h2><p>これは別の記事の本文です。同じURLに、検品した記事は載っていません。</p>"))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("公開ページの中身が、検品した本文（article_final.html）と合いません（見出し 0/", out)
        self.assertEqual(j.job["stage"], "publish")

    def test_when_the_job_cannot_reach_the_site_it_checks_the_saved_public_page(self):
        j = self.ready()
        (j.dir / "published.html").unlink()
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("作業票から公開URLを開けませんでした（この実行環境からは外へつなげません", out)
        self.assertIn("published.html に保存してください", out)
        j.put("published.html", public_page(FINAL, url="https://example.com/another-post/"))
        self.assertIn("published.html の中に、この記事のURLが見当たりません", j.submit()[1])
        j.put("published.html", public_page("<h2>別の記事</h2><p>別の本文です。</p>"))
        self.assertIn("合いません", j.submit()[1])
        j.put("published.html", public_page(FINAL))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertEqual(j.job["passes"][-1]["summary"]["public_check"], "保存した公開ページ（published.html）と照合")
        self.assertIn("published.html", j.job["passes"][-1]["files"])

    def test_blocked_fetch_falls_back_to_the_saved_page(self):
        j = self.ready()
        aj.fetch_public = lambda url: (403, "")
        self.assertEqual(j.submit()[0], 0)
        (j.dir / "published.html").unlink()

    def test_permit_line_left_in_the_public_page_is_refused(self):
        j = self.ready()
        aj.fetch_public = lambda url: (200, public_page(FINAL + "\n<!-- aio-permit:aio1.abc -->"))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("許可証の1行（aio-permit）が残っています", out)

    def test_url_on_another_site_is_refused_before_anything_is_fetched(self):
        j = self.ready()
        pub = json.loads((j.dir / "publish.json").read_text(encoding="utf-8"))
        j.put("publish.json", dict(pub, url="https://other.example.org/kenon-kuchikomi/"))
        aj.fetch_public = lambda url: self.fail("別のサイトは開かない")
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("url（other.example.org）が、作業票のサイト（example.com）と違います", out)

    def test_scheduled_post_is_noted_and_not_fetched(self):
        j = self.ready()
        pub = json.loads((j.dir / "publish.json").read_text(encoding="utf-8"))
        j.put("publish.json", dict(pub, status="future", scheduled_for="2026-12-20T10:00:00+09:00"))
        aj.fetch_public = lambda url: self.fail("予約投稿は開かない")
        self.assertEqual(j.submit()[0], 0)
        self.assertTrue(any("予約投稿のため、公開ページの照合は未実施" in f for f in j.job["passes"][-1]["flags"]))
        self.assertEqual(j.job["stage"], "publish")
        self.assertEqual(aj.day_counts(Path(j.tmp.name))[1]["floor-1"]["done_today"], 0)
        self.assertIn("公開操作と予約操作を繰り返しません", run(["next", "--job", str(j.dir)])[1])
        self.assertEqual(run(["permit", "--job", str(j.dir)])[0], 1)
        aj.fetch_public = lambda url: (200, public_page(FINAL))
        j.put("publish.json", pub)
        self.assertEqual(j.submit()[0], 0)
        self.assertEqual(j.job["stage"], "done")
        self.assertEqual(aj.day_counts(Path(j.tmp.name))[1]["floor-1"]["done_today"], 1)

    def test_wordpress_rewriting_quotes_and_dashes_does_not_break_the_comparison(self):
        article = '<h2>"ケノン"の価格は 69,800円 -- 公式ショップ</h2><p>ケノンは公式ショップで買うと、保証が3年付きます。価格は69,800円で、送料はかかりません。</p>'
        page = "<html><body><h2>“ケノン”の価格は 69,800円 – 公式ショップ</h2><p>ケノンは公式ショップで買うと、<strong>保証が3年</strong>付きます。価格は69,800円で、送料はかかりません。</p></body></html>"
        m = aj.public_match(article, page)
        self.assertEqual((m["h2"], m["h2_found"], m["sample"], m["sample_found"], m["permit_left"]), (1, 1, 1, 1, False))


class SupervisorRoundsTests(unittest.TestCase):
    """上司の差し戻しが増え続けないようにする。差し戻すのは間違いに当たる確認だけ・2回目は前回の指摘だけ・各工程1回まで。"""

    def waiting(self, j):
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        return out

    def test_finish_points_do_not_return_the_stage_and_are_handed_to_the_next_stage(self):
        j = Job(self, supervise="on")
        j.through("write")
        j.do_write()
        out = self.waiting(j)
        self.assertIn("質問 prose〔引き継ぎ〕：", out)
        self.assertIn("質問 official〔差し戻し〕：", out)
        self.assertIn("〔引き継ぎ〕の質問は、仕上がりの確認。満たさなくても差し戻さない", out)
        plan = json.loads((j.dir / "reviews/write.json").read_text(encoding="utf-8"))
        soft = {q["id"] for q in plan["questions"] if q.get("soft")}
        self.assertEqual(soft, {"prose", "original", "concrete", "relevance", "next_search", "title", "structure", "toc", "headings"})
        self.assertTrue(all("差し戻す" not in q["q"].replace("×でも差し戻さない", "") for q in plan["questions"] if q.get("soft")))
        # 仕上がりの質問に×：note がないと通らない
        rev = j.review("write")
        prose = next(q for q in rev["questions"] if q["id"] == "prose")
        prose.update(answer=False, note="")
        j.put("reviews/write.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("質問 prose：answer が false のときは、note に、どこをどう直すかを具体的に書いてください", out)
        # 仕上がりの×だけでは、差し戻しにできない
        prose["note"] = "2つ目のH2の下が、箇条書きを読み上げたような文の並びになっている。理由と具体例をつなげて書き直す"
        rev["verdict"], rev["return_reasons"] = "return", ["文章が説明書のよう"]
        j.put("reviews/write.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("差し戻せるのは、間違いに当たる確認（照合の項目と〔差し戻し〕の質問）に×が付いたときだけです", out)
        self.assertEqual(j.job.get("returns", []), [])
        # verdict を pass にすると合格。指摘は、次の工程（装飾）と検品へ引き継がれる
        rev["verdict"], rev["return_reasons"] = "pass", []
        j.put("reviews/write.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)
        self.assertIn("上司の指摘1件を、装飾・画像依頼と検品へ引き継ぎ（人が書いた文章として自然）", out)
        self.assertIn("【上司から引き継いだ指摘：1件】", out)
        self.assertIn("write-1［執筆｜人が書いた文章として自然］2つ目のH2の下が", out)
        retro = run(["retro", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("差し戻さずに引き継いだ上司の指摘", retro)
        self.assertIn("1. [執筆] 人が書いた文章として自然 ×1", retro)
        self.assertIn("引き継いだ指摘の分は言い回しを直してよいが、結論・数値・CTAの位置は変えない", out)
        job = j.job
        self.assertEqual([(c["id"], c["from"], c["hard"]) for c in job["carry"]], [("write-1", "write", False)])
        self.assertIn("引き継いだ指摘1", run(["status", "--job", str(j.dir)])[1])
        # 次の工程の上司は、引き継いだ指摘が直ったかを確かめる。直っていれば、指摘は片づく
        j.do_finish()
        out = self.waiting(j)
        self.assertIn("質問 carried〔差し戻し〕：前の工程から引き継いだ指摘が、この工程の成果物で直っているか", out)
        j.review("finish")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        self.assertEqual(aj.open_carry(j.job), [])
        self.assertNotIn("引き継いだ指摘", run(["status", "--job", str(j.dir)])[1])

    def test_a_stage_is_returned_once_and_the_second_review_only_checks_the_earlier_points(self):
        j = Job(self, supervise="on")
        j.do_research()
        self.waiting(j)
        first = json.loads((j.dir / "reviews/research.json").read_text(encoding="utf-8"))
        self.assertEqual(len(first["items"]), 6)
        j.review("research", verdict="return", return_reasons=["S3のYouTubeは開くと別の商品の動画だった", "事実表F2の金額が公式ページと違う"])
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("次の確認は、上の差し戻しの指摘が直ったかだけを見ます（この工程の差し戻しは1回まで", out)
        data = research()
        data["youtube"]["deep"][0]["findings"] = ["届くまで4日"]
        j.put("research.json", data)
        out = self.waiting(j)
        # 2回目：確かめる対象を選び直さない。前回の指摘ごとの質問だけ
        self.assertIn("2回目の確認。前回の差し戻しの指摘が直ったかだけを", out)
        again = json.loads((j.dir / "reviews/research.json").read_text(encoding="utf-8"))
        self.assertEqual(again["items"], [])
        self.assertEqual([q["q"] for q in again["questions"]], ["前回の指摘が直っているか：S3のYouTubeは開くと別の商品の動画だった", "前回の指摘が直っているか：事実表F2の金額が公式ページと違う"])
        # 2回目は、差し戻しにできない
        rev = j.review("research", verdict="return", return_reasons=["まだ直っていない"])
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 1)
        self.assertIn("この工程の差し戻しは1回までです", out)
        self.assertEqual(len(j.job["returns"]), 1)
        # 直っていない指摘は false と note。合格になり、次の工程と検品へ引き継がれる
        rev["verdict"], rev["return_reasons"] = "pass", []
        rev["questions"][1].update(answer=False, note="公式ページは69,800円のままで、事実表F2は68,000円のまま")
        j.put("reviews/research.json", rev)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 0, out)
        self.assertIn("上司の指摘1件を、構成・執筆と検品へ引き継ぎ（直っていない指摘）", out)
        self.assertIn("【上司から引き継いだ指摘：1件】", out)
        self.assertIn("research-1［リサーチ｜直っていない指摘］事実表F2の金額が公式ページと違う　→　上司の2回目の確認：公式ページは69,800円のまま", out)
        self.assertIn("根拠を確かめ直すか、その根拠を本文に使わない", out)
        self.assertEqual([(c["from"], c["hard"]) for c in j.job["carry"]], [("research", True)])
        self.assertEqual([e["kind"] for e in j.job["events"] if e["kind"] in ("review_return", "pass")], ["review_return", "pass"])
        # 次の工程（執筆）の上司は、引き継いだ指摘が直ったかも確かめる
        j.do_write()
        self.assertIn("質問 carried〔差し戻し〕：前の工程から引き継いだ指摘が", self.waiting(j))

    def test_points_left_open_must_be_confirmed_at_the_inspection(self):
        j = Job(self, supervise="on")
        j.through("finish")
        j.do_finish()
        self.waiting(j)
        rev = j.review("finish")
        next(q for q in rev["questions"] if q["id"] == "decoration").update(answer=False, note="黄色マーカーが1つの段落に3か所あり、どこが大事か分からない。結論の1か所だけにする")
        j.put("reviews/finish.json", rev)
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        j.do_images()
        self.waiting(j)
        j.review("images")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        self.assertIn("【上司から引き継いだ指摘：1件】", run(["next", "--job", str(j.dir)])[1])   # 下書きの担当へ
        j.do_draft()
        code, out = j.submit("maker-1")
        self.assertEqual(code, 0, out)
        self.assertIn("【上司から引き継がれた指摘：1件】", out)
        self.assertIn("finish-1［装飾｜装飾の決まり］黄色マーカーが1つの段落に3か所", out)
        seeded = json.loads((j.dir / "inspection.json").read_text(encoding="utf-8"))
        self.assertEqual([(c["id"], c["point"]) for c in seeded["carried"]], [("finish-1", "装飾の決まり")])
        j.do_inspect()
        code, out = j.submit("checker-1")
        self.assertEqual(code, 1)
        self.assertIn("上司から引き継がれた指摘 finish-1（装飾の決まり：黄色マーカーが1つの段落に3か所", out)
        j.do_inspect(carried=[{"id": "finish-1", "result": "fixed", "note": "マーカーを結論の1か所だけに直して保存し直した"}])
        self.assertEqual(j.submit("checker-1")[0], 0)

    def test_going_back_starts_a_new_round_and_clears_the_points_from_that_stage_on(self):
        j = Job(self, supervise="on")
        j.do_research()
        self.waiting(j)
        j.review("research", verdict="return", return_reasons=["S3のYouTubeは開くと別の商品の動画だった"])
        j.submit("boss-1", "maker-1")
        data = research()
        data["youtube"]["deep"][0]["findings"] = ["届くまで4日"]
        j.put("research.json", data)
        self.waiting(j)
        rev = j.review("research")
        rev["questions"][0].update(answer=False, note="S3は、まだ別の商品の動画のままだった")
        j.put("reviews/research.json", rev)
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        self.assertEqual(len(j.job["carry"]), 1)
        j.do_write()
        code, out = run(["back", "--job", str(j.dir), "--to", "research", "--run-id", "maker-2", "--reason", "事実表F2の金額が、公式ページの表示（69,800円）と違っていた"])
        self.assertEqual(code, 0, out)
        job = j.job
        self.assertEqual(job["carry"], [])                         # 戻した工程から先の指摘は消える
        self.assertIsNone(aj.round_return(job, "research"))        # 回を数え直す：やり直した成果物は、最初から確かめる
        self.assertIsNotNone(aj.round_return(dict(job, events=[e for e in job["events"] if e["kind"] != "self_return"]), "research"))

    def test_the_worker_is_told_before_submitting_which_checks_were_returned_most_often(self):
        # 差し戻しを減らすには、1回目で通る率を上げる。このオフィスの記録で×が多かった確認を、担当の提出前チェックとして出す
        j = Job(self, supervise="on")
        j.through("write")
        self.assertNotIn("提出の前に、自分で確かめること", run(["next", "--job", str(j.dir)])[1])   # 記録がなければ出さない
        j.do_write()
        self.waiting(j)
        rev = j.review("write")
        for q in rev["questions"]:
            if q["id"] in ("official", "dead_end"):
                q.update(answer=False, note="公式の締め切りを計算し直している")
        rev.update(verdict="return", return_reasons=["公式の締め切りを、記事の側で計算し直している"])
        j.put("reviews/write.json", rev)
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 1)
        self.assertNotIn("提出の前に、自分で確かめること", run(["next", "--job", str(j.dir)])[1])   # 1回だけでは、傾向とは言えない
        job = j.job
        job["returns"].append(dict(job["returns"][0]))                                           # 同じ確認で、もう1回差し戻された記録
        j.put("job.json", job)
        rev2 = json.loads((j.dir / "reviews/write-returned-1.json").read_text(encoding="utf-8"))
        next(q for q in rev2["questions"] if q["id"] == "dead_end")["answer"] = True
        j.put("reviews/write-returned-2.json", rev2)
        out = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("提出の前に、自分で確かめること（このオフィスで、上司の差し戻しが多かった順。直近14日の記録から）", out)
        self.assertIn("  1. 公式の日付・締め切り・金額・条件は、公式ページ（事実表）の文面どおりに書く。自分で計算し直した日付や、言い換えた条件を書かない（差し戻し2回）", out)
        self.assertNotIn("「公式で確認」「確認できませんでした」で終わらせない。分からない点は", out.split("提出の前に、自分で確かめること")[1])   # 1回だけの確認は出さない
        # どの質問・照合にも、担当向けの言い方がある
        for stage in ("write", "finish", "images"):
            for q in aj.review_plan(Job(self, supervise="on").job, j.dir, stage, {})[1]:
                if q["id"] not in ("mistake", "carried"):
                    self.assertIn(q["id"], aj.WORKER_HINTS, q["id"])

    def test_category_must_fit_the_article_and_can_be_new(self):
        """サイトにカテゴリーが少ないからと、合わないカテゴリーへ入れない。合うものがなければ新しい名前を決め、下書きで足す。検品でも確かめる。"""
        j = Job(self)
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for words in ("合わないカテゴリーへ入れず", "category_new を true", "category_fit に、そのカテゴリーにした理由"):
            self.assertIn(words, brief)
        tpl = json.loads((j.dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual((tpl["category_fit"], tpl["category_new"]), ("", False))
        j.do_write()
        j.put("meta.json", dict(META, category="オンラインショップ", category_new=True, category_fit="通販の配送の記事で、既存のアパレルには合わないため"))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("カテゴリーを新しく足す予定：オンラインショップ", out)
        # 下書き：決めたカテゴリーを設定する（HTMLの文字参照・空白・大文字小文字の違いは同じとみなす）
        for name in ("finish", "images"):
            getattr(j, "do_" + name)()
            code, out = j.submit()
            self.assertEqual(code, 0, out)
        self.assertIn("合わない既存のカテゴリーで代用しない", run(["next", "--job", str(j.dir)])[1])
        j.do_draft()
        j.put("meta.json", dict(META, category="Q&A  よくある質問", category_new=True, category_fit="質問に答える記事をまとめるカテゴリーのため"))
        j.put("wordpress.json", dict(WP, categories=["美容家電"]))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("執筆の工程で決めたカテゴリー「Q&A  よくある質問」がありません", out)
        self.assertIn("create_missing_categories", out)
        j.put("wordpress.json", dict(WP, categories=["q&amp;a よくある質問"], category_added={"name": "Q&A よくある質問", "slug": "qa"}))
        self.assertEqual(j.submit()[0], 0)
        # 検品：カテゴリーが主題に合っているかを、項目として確かめる
        self.assertIn("category", aj.INSPECTION_CHECKS)
        brief = run(["next", "--job", str(j.dir), "--run-id", "checker-9"])[1]
        self.assertIn("category の確かめ方", brief)
        self.assertIn("合わないものに入っていないか", brief)
        j.do_inspect(run_id="checker-9")
        data = json.loads((j.dir / "inspection.json").read_text(encoding="utf-8"))
        del data["checks"]["category"]
        j.put("inspection.json", data)
        code, out = j.submit(run_id="checker-9")
        self.assertEqual(code, 1)
        self.assertIn("カテゴリーが記事の主題に合っている", out)

    def test_category_reason_is_not_asked_of_jobs_that_already_passed_writing(self):
        """執筆に合格済みの作業票には、さかのぼって求めない（あとの工程でファイルが変わって確かめ直されても止めない）。"""
        j = Job(self)
        j.through("finish")
        old = {k: v for k, v in META.items() if k != "category_fit"}
        j.put("meta.json", old)
        job = json.loads((j.dir / "job.json").read_text(encoding="utf-8"))
        errors = aj.check_write(job, j.dir)[0]
        self.assertFalse([e for e in errors if "category_fit" in e], errors)
        # 下書きでも、理由のない古い作業票では、決めたカテゴリーとの照合をしない
        self.assertTrue(aj.same_category("Q&amp;A  よくある質問", "q&a よくある質問"))
        self.assertFalse(aj.same_category("アパレル", "オンラインショップ"))

    def test_inspection_brief_offers_a_way_to_check_the_display_when_the_browser_cannot_reach_the_internet(self):
        j = Job(self)
        j.through("inspect")
        out = run(["next", "--job", str(j.dir)])[1]
        self.assertIn(f"python3 {ROOT / 'scripts' / 'preview_offline.py'} --url '<そのURL>' --out {j.dir}/preview", out)
        self.assertIn("ERR_EMPTY_RESPONSE", out)
        self.assertNotIn("{d}", out)
        self.assertTrue((ROOT / "scripts" / "preview_offline.py").is_file())

    def test_display_may_pass_by_the_static_check_when_the_run_has_no_browser(self):
        j = Job(self)
        j.through("inspect")
        out = run(["next", "--job", str(j.dir)])[1]
        self.assertIn(f"静的確認（{j.dir}/preview/display_static.json）", out)
        self.assertIn("ブラウザがないことを理由に止めない", out)
        self.assertIn("表示確認のURLそのものが取れないとき", out)
        checks = {k: {"result": "pass", "note": "実際に開いて確かめた"} for k in aj.INSPECTION_CHECKS}
        checks["display"] = {"result": "pass", "note": "静的確認。画像6枚・表1つ・ボタン2個、エラー0件"}
        j.do_inspect(checks=checks)
        # 静的確認の結果がなければ、見たことにしない
        self.assertIn("preview/display_static.json を作ってください", j.submit("checker-1")[1])
        final_sha = hashlib.sha256((j.dir / "article_final.html").read_bytes()).hexdigest()
        (j.dir / "preview").mkdir(exist_ok=True)
        report = {"method": "static", "final_sha256": final_sha, "shots": [], "counts": {}, "errors": ["表（3列）が、スマホの幅からはみ出す見込みです"], "warnings": []}

        def save():
            (j.dir / "preview" / "display_static.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        save()
        self.assertIn("静的確認にエラーが1件あります（表（3列）が、スマホの幅からはみ出す見込みです", j.submit("checker-1")[1])
        report.update(errors=[], final_sha256="0" * 64)
        save()
        self.assertIn("静的確認のあとで article_final.html が変わっています", j.submit("checker-1")[1])
        report["final_sha256"] = final_sha
        report["source"] = "body"          # 新しい記事は、WordPressに保存した下書きの表示で確かめる（本文を入れ替えたページでは通さない）
        save()
        self.assertIn("新しい記事の静的確認は、WordPressに保存した下書きの表示（表示確認のURL）で行います", j.submit("checker-1")[1])
        report["source"] = "page"
        save()
        code, out = j.submit("checker-1")
        self.assertEqual(code, 0, out)
        self.assertEqual(j.job["stage"], "publish")
        done = [p for p in j.job["passes"] if p["stage"] == "inspect"][-1]
        self.assertIn("preview/display_static.json", done["files"])
        self.assertTrue(any("静的確認（ブラウザのない実行環境）で合格" in f for f in done["flags"]), done["flags"])

    def test_image_checks_stay_as_returns_because_no_later_stage_can_fix_an_image(self):
        j = Job(self, supervise="on")
        plan = aj.review_plan(j.job, j.dir, "images", {})[1]
        self.assertEqual([q["id"] for q in plan if q.get("soft")], [])
        self.assertEqual(aj.review_plan(j.job, j.dir, "finish", {})[1][-1]["id"], "mistake")
        self.assertEqual({q["id"] for q in aj.review_plan(j.job, j.dir, "finish", {})[1] if q.get("soft")}, {"decoration"})


class RetroTests(unittest.TestCase):
    """つまずき（不合格・差し戻し・保留）と、作業票の外の詰まり・保守を、記録から集計する。"""

    def test_retro_groups_the_same_message_and_counts_returns_and_holds(self):
        j = Job(self)
        for n in (3, 7):
            j.do_research(youtube=n)
            self.assertEqual(j.submit()[0], 1)
        run(["hold", "--job", str(j.dir), "--reason", "公式のキャンペーンページが開けず、条件を確認できない"])
        code, out = run(["retro", "--jobs-dir", j.tmp.name])
        self.assertEqual(code, 0)
        self.assertIn("動いた記事 1・完了 0・いま保留 1", out)
        self.assertIn("機械の検査で不合格 2", out)
        self.assertIn("保留にした回数 1", out)
        self.assertRegex(out, r"1\. \[リサーチ・機械の検査で不合格\] ×2（1記事）YouTubeが一覧7件")
        self.assertIn("[リサーチ・保留] ×1（1記事）最新の例：公式のキャンペーンページが開けず", out)
        data = json.loads(run(["retro", "--jobs-dir", j.tmp.name, "--json"])[1])
        self.assertEqual(data["counts"], {"fail": 2, "review_return": 0, "inspect_return": 0, "self_return": 0, "hold": 1})
        self.assertEqual(data["redo_per_article"], 2.0)
        self.assertEqual(run(["retro", "--jobs-dir", j.tmp.name, "--floor", "別のサイト"])[1].count("×"), 0)

    def test_retro_shows_which_supervisor_checks_caused_the_returns(self):
        # 「上司の差し戻しがなぜ多いのか」を、感想ではなく記録で答える。差し戻したときの確認の記録から、×が付いた確認を数える
        j = Job(self, supervise="on")
        j.through("write")
        j.do_write()
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 2)
        rev = j.review("write")
        for q in rev["questions"]:
            if q["id"] in ("prose", "official"):   # prose は引き継ぎの質問（差し戻しの理由に数えない）。official は差し戻しの質問
                q.update(answer=False, note="2つ目のH2の下の説明が、公式の案内と違う言い方になっている")
        rev["items"][0]["match"] = False
        rev.update(verdict="return", return_reasons=["公式の締め切りを、記事の側で計算し直している", "事実表と本文の金額が違う"])
        j.put("reviews/write.json", rev)
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 1)
        data = json.loads(run(["retro", "--jobs-dir", j.tmp.name, "--json"])[1])
        self.assertEqual(data["counts"]["review_return"], 1)
        got = {(m["label"], m["point"]): (m["count"], m["jobs"]) for m in data["review_misses"]}
        self.assertEqual(got, {("執筆", "質問：公式と違う内容にしていない"): (1, 1), ("執筆", "照合：本文と事実表"): (1, 1)})
        out = run(["retro", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("上司の差し戻しの内訳（どの確認で×が付いたか。差し戻し 1回のうち、その確認に×が付いた回数）", out)
        self.assertIn("[執筆] 質問：公式と違う内容にしていない ×1（1記事）", out)
        shared = run(["retro", "--jobs-dir", j.tmp.name, "--share"])[1]
        self.assertIn("[執筆] 照合：本文と事実表 ×1（1記事）", shared)
        self.assertNotIn("計算し直している", shared)
        # 以前の版の記録（引き継ぎの印がない）は、当時は差し戻しの理由だったので数える
        self.assertEqual(aj.review_misses({"questions": [{"id": "prose", "answer": False}]}), ["質問：人が書いた文章として自然"])
        self.assertEqual(aj.review_misses({"questions": [{"id": "prose", "answer": False, "soft": True}]}), ["×を付けた確認なし（自由記述の指摘だけ）"])
        # ×を付けずに、自由記述だけで差し戻したとき
        self.assertEqual(aj.review_misses({"items": [{"kind": "YouTube", "opened": True, "match": True}], "questions": [{"id": "lead", "answer": True}]}), ["×を付けた確認なし（自由記述の指摘だけ）"])
        self.assertEqual(aj.review_misses({"items": [{"kind": "YouTube", "opened": False}, {"kind": "公式にないことの確認", "absent": True, "found": True},
                                                     {"kind": "不足の確認（YouTube）", "query": "x", "opened": False, "match": None}]}), ["照合：YouTube", "照合：公式にないことの確認"])
        # どの質問にも、内訳に出す短い名前がある
        j2 = TalkJob(self)
        for stage in ("write", "finish", "images"):
            for q in aj.review_plan(j2.job, j2.dir, stage, {})[1]:
                self.assertIn(q["id"], aj.REVIEW_POINTS, stage)

    def test_status_lists_categories_that_were_added_without_waiting_for_the_owner(self):
        j = Job(self)
        j.put("wordpress.json", {"post_id": 12, "category_added": {"name": "IKEA", "slug": "ikea"}})
        out = run(["status", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("足したカテゴリー（1日のまとめに載せる。本人が違う名前を望んだら、あとから直す）：floor-1「IKEA」（ikea）", out)
        j.put("wordpress.json", {"post_id": 12, "category_added": ["無印良品"]})
        self.assertIn("floor-1「無印良品」", run(["status", "--job", str(j.dir)])[1])
        j.put("wordpress.json", {"post_id": 12})
        self.assertNotIn("足したカテゴリー", run(["status", "--jobs-dir", j.tmp.name])[1])

    def test_repeated_trouble_points_at_what_is_missing_not_at_trying_harder(self):
        j = Job(self)
        for n in (3, 4, 5):
            j.do_research(youtube=n)
            j.submit()
        out = run(["retro", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("同じつまずきが3回以上", out)
        self.assertIn("資料・道具・完成条件・役割・記録・権限のどれが足りないか", out)
        run(["board", "--jobs-dir", j.tmp.name])
        self.assertIn("同じつまずきが3回以上：2種類", (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8"))

    def test_share_version_leaves_out_keywords_urls_and_free_text(self):
        j = Job(self)
        j.do_research(youtube=3)
        j.submit()
        run(["hold", "--job", str(j.dir), "--reason", "ケノンの公式 https://example.com/campaign が開けず、条件を確認できない"])
        run(["trouble", "--jobs-dir", j.tmp.name, "--kind", "connection", "--floor", "floor-1", "--note", "example.com の画像アップロードが 403 になり、アイキャッチを設定できない"])
        out = run(["retro", "--jobs-dir", j.tmp.name, "--share"])[1]
        for secret in ("ケノン", "example.com", "floor-1", "アイキャッチを設定できない"):
            self.assertNotIn(secret, out)
        self.assertIn("（内容は記事ごとに違うため、件数だけを載せる）", out)
        self.assertIn("YouTubeが一覧N件・深読みN件です", out)
        self.assertIn("T001", out)
        self.assertIn("キーワード・URL・サイト名・自由記述の理由は載せていません", out)

    def test_trouble_outside_a_job_is_recorded_shown_and_resolved(self):
        j = Job(self)
        with self.assertRaises(SystemExit):
            run(["trouble", "--jobs-dir", j.tmp.name, "--note", "短い"])
        out = run(["trouble", "--jobs-dir", j.tmp.name, "--kind", "connection", "--floor", "floor-1", "--note", "公開に使う接続から関所の入口を呼べず、拒否テストができない"])[1]
        self.assertIn("詰まりを記録しました（T001・接続・道具）", out)
        self.assertIn("未解決の詰まり：1件", out)
        today = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("作業票の外の詰まり（未解決 1件", today)
        self.assertIn("T001｜接続・道具｜floor-1｜公開に使う接続から関所の入口を呼べず", today)
        board = (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8")
        self.assertIn("作業票の外で詰まっていることが1件あります", board)
        with self.assertRaises(SystemExit):
            run(["trouble", "--jobs-dir", j.tmp.name, "--resolve", "T009"])
        self.assertIn("未解決の詰まり：0件", run(["trouble", "--jobs-dir", j.tmp.name, "--resolve", "T001", "--note", "関所を新しい版に入れ替えた"])[1])
        self.assertNotIn("作業票の外の詰まり", run(["today", "--jobs-dir", j.tmp.name])[1])
        self.assertIn("この期間に解決したもの：1件", run(["retro", "--jobs-dir", j.tmp.name])[1])
        self.assertNotIn("作業票の外で詰まっていること", (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8"))

    def aged(self, j, days):
        job = j.job
        job["updated_at"] = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        j.put("job.json", job)

    def test_upkeep_that_is_due_is_announced_until_it_is_recorded(self):
        j = Job(self)
        j.through(None)
        self.assertNotIn("保守（期日が来ています", run(["today", "--jobs-dir", j.tmp.name])[1])
        self.aged(j, 10)
        today = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("保守（期日が来ています。記事の作業は止めず", today)
        self.assertIn("floor-1：週1本の抜き取り再確認がまだ1回も行われていません", today)
        with self.assertRaises(SystemExit):
            run(["upkeep", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--kind", "weekly_recheck", "--note", "見た"])
        out = run(["upkeep", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--kind", "weekly_recheck", "--keyword", "ケノン 口コミ", "--note", "価格と保証を公式で照合し直した。変更なし"])[1]
        self.assertIn("保守を記録しました（U001・週1本の抜き取り再確認・floor-1）", out)
        self.assertNotIn("抜き取り再確認が", run(["today", "--jobs-dir", j.tmp.name])[1])
        self.aged(j, 25)
        self.assertIn("公開から3〜4週たった記事の検索語チェックが1本あります（例：ケノン 口コミ）", run(["today", "--jobs-dir", j.tmp.name])[1])
        run(["upkeep", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--kind", "query_check", "--keyword", "ケノン 口コミ", "--note", "検索語を見て、返品の条件をよくある質問に足した"])
        self.assertNotIn("検索語チェックが", run(["today", "--jobs-dir", j.tmp.name])[1])
        retro = run(["retro", "--jobs-dir", j.tmp.name, "--days", "40"])[1]
        self.assertIn("保守の最後の実施", retro)
        self.assertIn("公開3〜4週後の検索語チェック", retro)
        self.assertIn("週1本の抜き取り再確認", (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8"))

    def test_board_shows_the_retro_and_a_floor_without_connections_is_named_on_today(self):
        j = Job(self)
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--daily", "3"])
        today = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("注意：floor-1 は接続の一覧が未登録です", today)
        run(["connect", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--name", "WordPress.com連携", "--kind", "wpcom", "--ops", "draft,media,publish"])
        self.assertNotIn("接続の一覧が未登録", run(["today", "--jobs-dir", j.tmp.name])[1])
        run(["board", "--jobs-dir", j.tmp.name])
        board = (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8")
        self.assertIn("振り返り（直近14日）：やり直しは1記事あたり平均", board)
        self.assertIn("保守の実施の記録はありません", board)
        self.assertIn("retro", json.loads((Path(j.tmp.name) / "progress.json").read_text(encoding="utf-8")))


class HoldAndDropTests(unittest.TestCase):
    """保留（本人待ち／次の起動で見直す）と、見送り（作らないと決めた）を分ける。"""

    def board(self, j):
        return (Path(j.tmp.name) / "progress.html").read_text(encoding="utf-8")

    def test_plain_hold_is_reviewed_by_dot_and_does_not_ask_the_owner(self):
        j = Job(self)
        out = run(["hold", "--job", str(j.dir), "--reason", "公式ページが一時的に開けず、価格を確認できない"])[1]
        self.assertIn("保留にしました（次の起動で見直す）。本人の指示は待ちません", out)
        self.assertEqual(j.job["hold_kind"], "retry")
        board = self.board(j)
        self.assertIn("保留1件は、運営Dotが次の起動で見直します", board)
        self.assertNotIn("Dotに指示してください", board)
        self.assertIn("保留（次の起動で見直す）", board)
        today = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("保留の見直し（1件。本人の指示を待たずに、1件ずつどれかに決める）", today)
        self.assertIn("｜ケノン 口コミ｜工程1/7｜保留から0日｜公式ページが一時的に開けず", today)
        self.assertIn("経過時間だけで見送りや本人待ちに変更しない", today)

    def test_owner_hold_is_the_only_hold_that_asks_the_owner(self):
        j = Job(self)
        out = run(["hold", "--job", str(j.dir), "--kind", "owner", "--reason", "アフィリエイトの提携申請が未承認で、本人の申請操作が要る"])[1]
        self.assertIn("保留にしました（本人待ち）", out)
        board = self.board(j)
        self.assertIn("本人の操作・判断を待っている保留が1件あります。理由を読んで、Dotに指示してください", board)
        self.assertIn("保留の理由：アフィリエイトの提携申請が未承認", board)
        today = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("本人待ちの保留：1件", today)
        self.assertNotIn("保留の見直し", today)
        self.assertIn("保留（本人待ち）", run(["status", "--job", str(j.dir)])[1])

    def test_dropped_article_leaves_the_hold_count_and_needs_a_reason_and_the_existing_url(self):
        j = Job(self)
        with self.assertRaises(SystemExit):
            run(["drop", "--job", str(j.dir), "--kind", "duplicate", "--reason", "同じ検索意図の記事がすでにある"])
        with self.assertRaises(SystemExit):
            run(["drop", "--job", str(j.dir), "--kind", "evidence", "--reason", "短い"])
        out = run(["drop", "--job", str(j.dir), "--kind", "duplicate", "--reason", "解約方法と締切に答える記事がすでにある", "--existing-url", "https://example.com/kenon-cancel/"])[1]
        self.assertIn("見送りにしました（同じ検索意図の記事がある）。この記事は作りません。保留の数には入らず、本人の指示も待ちません", out)
        self.assertIn("その記事を更新候補として台帳に載せます", out)
        job = j.job
        self.assertEqual((job["state"], job["hold_kind"], job["drop_kind"]), ("held", "dropped", "duplicate"))
        board = self.board(j)
        self.assertIn("見送りにした記事（1件。作らないと決めたもの）", board)
        self.assertIn("見送り（同じ検索意図の記事がある）", board)
        self.assertIn("https://example.com/kenon-cancel/", board)
        self.assertNotIn("Dotに指示してください", board)
        self.assertNotIn("運営Dotが次の起動で見直します", board)
        data = json.loads((Path(j.tmp.name) / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual((data["totals"]["held"], data["totals"]["dropped"], data["totals"]["articles"]), (0, 1, 1))
        today = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertNotIn("保留の見直し", today)
        self.assertIn("見送り（同じ検索意図の記事がある）", run(["status", "--job", str(j.dir)])[1])
        self.assertIn("見送り：1（同じ検索意図の記事がある 1）", run(["retro", "--jobs-dir", j.tmp.name])[1])
        # 自動再開や通常の保留へ戻す操作では、重複見送りを解除できない。
        with self.assertRaises(SystemExit):
            run(["resume", "--job", str(j.dir)])
        with self.assertRaises(SystemExit):
            run(["hold", "--job", str(j.dir), "--reason", "次の起動で改めて確認します"])
        self.assertEqual(j.job, job)

    def test_many_drops_point_at_checking_keywords_before_adding_them(self):
        j = Job(self)
        dirs = [j.dir]
        for kw in ("B 解約", "C 解約"):
            run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", kw, "--supervise", "off"])
        dirs = [p for p in Path(j.tmp.name).iterdir() if p.is_dir()]
        for d in dirs:
            run(["drop", "--job", str(d), "--kind", "evidence", "--reason", "公式ページがなく、条件を確かめられない"])
        retro = run(["retro", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("見送り：3（根拠が足りない 3）｜見送りが多い。キーワードを足す前に", retro)
        with self.assertRaises(SystemExit):
            done = Job(self)
            done.through(None)
            run(["drop", "--job", str(done.dir), "--kind", "other", "--reason", "完了した記事は見送りにできない"])

    def test_resume_does_not_relax_individual_asset_restrictions(self):
        j = Job(self)
        run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "イクダム 効果", "--supervise", "off", "--assets", "no_official"])
        d = next(p for p in Path(j.tmp.name).iterdir() if p.is_dir() and p != j.dir)
        load = lambda: json.loads((d / "job.json").read_text(encoding="utf-8"))
        self.assertEqual(load()["assets"], "no_official")
        run(["hold", "--job", str(d), "--reason", "公式素材を使わない設定と画像の確認が食い違う"])
        out = run(["resume", "--job", str(d)])[1]
        self.assertNotIn("ノルマ表の今の設定に合わせました", out)          # ノルマ表がなければ、作業票の設定のまま
        self.assertEqual(load()["assets"], "no_official")
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--daily", "3", "--assets", "official_ok"])
        run(["hold", "--job", str(d), "--reason", "公式素材を使わない設定と画像の確認が食い違う"])
        out = run(["resume", "--job", str(d)])[1]
        self.assertNotIn("ノルマ表の今の設定に合わせました", out)
        self.assertEqual(load()["assets"], "no_official")
        self.assertNotIn("settings", load()["events"][-1])

    def test_image_review_does_not_ask_for_logos_on_a_floor_that_does_not_use_official_assets(self):
        for assets, wanted, unwanted in (("no_official", "写真・ロゴがないことは差し戻しの理由にしない", "商品の写真かロゴが入っているか"),
                                         ("official_ok", "文字とアイコン（記号のイラスト）だけの画像が1枚でもあれば差し戻す（理由が書いてあっても通さない）", "差し戻しの理由にしない")):
            j = Job(self, supervise="on")
            job = j.job
            job["assets"] = assets
            j.put("job.json", job)
            j.through("images")
            brief = run(["next", "--job", str(j.dir)])[1]
            self.assertIn("公式素材：このサイトでは使わない設定" if assets == "no_official" else "公式素材：本人が使用を許可済み", brief)
            j.do_images()
            data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
            j.put("images.json", dict(data, style_refs=[], style_shortfall={"reason": "画像つきの記事がまだ1本もないサイト", "tried": ["記事一覧を開いて確かめた"]}))
            code, out = j.submit("boss-1", "maker-1")
            self.assertEqual(code, 2, out)
            asked = " ".join(q["q"] for q in json.loads((j.dir / "reviews" / "images.json").read_text(encoding="utf-8"))["questions"])
            self.assertIn(wanted, asked)
            self.assertNotIn(unwanted, asked)


class FakeSite:
    """認証なしで読めるサイトの応答をまねる（関所の状態、スラッグでの検索、公開ページ）。"""

    def __init__(self, base="https://example.com"):
        self.base, self.gate, self.posts, self.calls, self.categories = base, None, {}, [], None

    def publish(self, slug, post_id, title, body="<h2>見出し</h2><p>本文</p>"):
        link = f"{self.base}/{slug}/"
        self.posts[slug] = {"id": post_id, "slug": slug, "link": link, "modified": "2026-12-15T17:45:00", "title": {"rendered": title},
                            "html": f'<html><head><title>{title} - サイト</title><link rel="canonical" href="{link}"></head><body>{body}</body></html>'}
        return link

    def __call__(self, url):
        from urllib.parse import unquote
        self.calls.append(url)
        path = url.split("?")[0].rstrip("/")
        if path.endswith("/wp-json/aio-gate/v1/status"):
            return (200, json.dumps(self.gate)) if self.gate else (404, "")
        if path.endswith("/wp-json/wp/v2/categories"):
            return (200, json.dumps(self.categories)) if self.categories is not None else (404, "")
        if path.endswith("/wp-json/wp/v2/posts"):
            m = re.search(r"[?&]slug=([^&]+)", url)
            found = [p for s, p in self.posts.items() if not m or s == unquote(m.group(1))]
            return 200, json.dumps([{k: v for k, v in p.items() if k != "html"} for p in found])
        for p in self.posts.values():
            if path == p["link"].rstrip("/"):
                return 200, p["html"]
        return (200, "<html><head><title>サイト</title></head><body></body></html>") if path == self.base else (404, "")


class SetupAndRollbackTests(unittest.TestCase):
    """導入チェックと、作業票の保存先が巻き戻ったときの二重投稿の防止。"""

    def setUp(self):
        self.addCleanup(setattr, aj, "fetch_public", aj.fetch_public)
        self.site = FakeSite()
        aj.fetch_public = self.site

    def doctor(self, base, *extra):
        return run(["doctor", "--jobs-dir", base, "--floor", "floor-1", *extra])

    def test_doctor_lists_what_is_missing_and_passes_once_everything_was_really_checked(self):
        j = Job(self)
        base = j.tmp.name
        code, out = self.doctor(base)
        self.assertEqual(code, 1)
        for line in ("まだ始められません", "× ノルマ表にこのサイトがない", "× 接続：下書き保存：登録がない", "× 接続：公開・予約：登録がない",
                     "× 画像を1枚生成して、ファイルに保存できた：まだ確かめていない", "△ 保存先の写し（バックアップ）：消えない場所に置いた記録がない"):
            self.assertIn(line, out)
        self.assertIn("注意：導入チェックがまだです（floor-1）", run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1"]) and run(["today", "--jobs-dir", base])[1])
        run(["connect", "--jobs-dir", base, "--floor", "floor-1", "--name", "WordPress.com連携", "--kind", "wpcom", "--ops", "draft,media,publish"])
        self.assertIn("× 接続：下書き保存：WordPress.com連携 は、実際に使って確かめた記録がない", self.doctor(base)[1])
        run(["connect", "--jobs-dir", base, "--floor", "floor-1", "--name", "WordPress.com連携", "--verified"])
        with self.assertRaises(SystemExit):
            self.doctor(base, "--confirm", "image", "--note", "できるはず")
        for key, note in (("image", "テスト用の画像を1枚生成し、1200x675で保存できた"), ("subagent", "GPT-6.3 Astra・Extra High でリサーチ担当を1つ起動できた"), ("research", "YouTubeの字幕と知恵袋の回答を1件ずつ開いて読めた")):
            code, out = self.doctor(base, "--confirm", key, "--note", note)
        self.assertEqual(code, 0, out)
        for line in ("導入チェック（floor-1）：合格。記事を始められます", "○ 作業票からサイトを開ける", "△ 公開の関所：入っていない", "△ サイトの公開記事：まだ1本もない", "△ 文体の見本：登録がない"):
            self.assertIn(line, out)
        self.assertNotIn("導入チェックがまだです", run(["today", "--jobs-dir", base])[1])
        # 関所が入っているのに、公開に使う接続で拒否テストをしていないと、合格にしない
        self.site.gate = {"gate": "AIオフィスの関所", "version": "1.3.0", "enabled": True, "blocked": 0, "passed": 0, "last_passed_at": None}
        code, out = self.doctor(base)
        self.assertEqual(code, 1)
        self.assertIn("× 公開の関所：動いている（1.3.0）が、公開に使う接続「WordPress.com連携」で拒否テストをした記録がない", out)
        self.assertIn("導入チェックがまだです", run(["today", "--jobs-dir", base])[1])
        run(["connect", "--jobs-dir", base, "--floor", "floor-1", "--name", "WordPress.com連携", "--gate-blocked"])
        code, out = self.doctor(base)
        self.assertEqual(code, 0, out)
        self.assertIn("○ 公開の関所：動いている（1.3.0・止めた 0件・通した 0件）", out)

    def test_doctor_explains_what_to_do_when_the_job_cannot_reach_the_site(self):
        j = Job(self)
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1"])
        aj.fetch_public = lambda url: (None, "URLError")
        out = self.doctor(j.tmp.name)[1]
        self.assertIn("△ 作業票からサイトを開ける：開けない（この実行環境からは外へつなげない）。公開の確認は、ログインなしで開いた公開ページを published.html に保存して行う", out)
        self.assertNotIn("公開の関所", out)

    def test_draft_is_refused_when_a_published_post_already_has_the_same_slug(self):
        j = Job(self)
        j.through("draft")
        link = self.site.publish("kenon-kuchikomi", 999, "ケノンの口コミ")
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("止まってください：同じスラッグ（kenon-kuchikomi）の公開記事が、すでにサイトにあります（投稿ID 999", brief)
        self.assertIn("新しい投稿を作りません", brief)
        j.do_draft()
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn(f"同じスラッグ（kenon-kuchikomi）の公開記事が、すでにサイトにあります（投稿ID 999・{link}）。二重投稿になるので", out)
        self.site.posts.clear()
        self.assertEqual(j.submit()[0], 0)

    def other_job(self, base, keyword, slug):
        run(["start", "--jobs-dir", base, "--floor", "floor-1", "--keyword", keyword, "--site", "https://example.com", "--supervise", "off"])
        d = next(p for p in Path(base).iterdir() if p.is_dir() and json.loads((p / "job.json").read_text(encoding="utf-8"))["keyword"] == keyword)
        (d / "meta.json").write_text(json.dumps({"is_template": False, "slug": slug}), encoding="utf-8")
        return d

    def stale(self, base):
        memo = json.loads((Path(base) / "reconcile.json").read_text(encoding="utf-8"))
        for v in memo.values():
            v["checked_at"] = "2026-12-01T00:00:00+00:00"
        (Path(base) / "reconcile.json").write_text(json.dumps(memo), encoding="utf-8")

    def test_rollback_is_noticed_from_the_gate_count_and_new_articles_wait_until_reconciled(self):
        j = Job(self)
        base = j.tmp.name
        run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--site", "https://example.com", "--daily", "3", "--add", "次のキーワード 解約"])
        self.site.gate = {"gate": "AIオフィスの関所", "version": "1.3.0", "enabled": True, "blocked": 3, "passed": 0, "last_passed_at": None}
        today = run(["today", "--jobs-dir", base])[1]
        self.assertNotIn("止まってください", today)
        self.assertIn("次のキーワード 解約", today)
        self.assertEqual(json.loads((Path(base) / "reconcile.json").read_text(encoding="utf-8"))["floor-1"]["gate_passed"], 0)
        # サイトでは2本が公開されたのに、この保存先の作業票には、その記録がない（保存先が古い状態へ戻った）
        b = self.other_job(base, "B 解約", "b-cancel")
        c = self.other_job(base, "C 解約", "c-cancel")
        link_b, link_c = self.site.publish("b-cancel", 501, "Bの解約は10日前まで"), self.site.publish("c-cancel", 502, "Cの解約は電話で")
        self.site.gate.update(passed=2, last_passed_at="2026-12-15T08:45:57+00:00")
        self.stale(base)
        today = run(["today", "--jobs-dir", base])[1]
        self.assertIn("止まってください：floor-1 は、作業票の保存先が古い状態へ戻った疑いがあります。二重投稿を防ぐため、このサイトでは新しい記事を始めません", today)
        self.assertIn("記録のない公開を2通しています（関所が最後に通した時刻 12/15 17:45、作業票に残る最後の公開 なし）", today)
        self.assertNotIn("--keyword \"次のキーワード 解約\"", today)
        code, out = run(["reconcile", "--jobs-dir", base])
        self.assertEqual(code, 1)
        self.assertIn("食い違いが3件あります｜関所が通した公開 2件・作業票に残る公開 0件", out)
        self.assertIn(f"「B 解約」は、サイトでは公開済み（投稿ID 501・{link_b}）なのに、作業票は工程1/7の途中です。新しい投稿を作らず、adopt --job {b} --url {link_b}", out)
        self.assertIn("サイトで最近公開された記事（作業票に公開の記録があるか）", out)
        self.assertIn("ID 501　記録なし", out)
        # 公開済みとして記録する。別のサイトのURL、存在しないURL、別の記事のURLでは記録できない
        for url in ("https://other.example.org/b-cancel/", "https://example.com/no-such-page/", link_c):
            with self.assertRaises(SystemExit):
                run(["adopt", "--job", str(b), "--url", url, "--reason", "作業票の保存先が古い状態へ戻った"])
        out = run(["adopt", "--job", str(b), "--url", link_b, "--reason", "作業票の保存先が古い状態へ戻った"])[1]
        self.assertIn("公開済みとして記録しました（公開ページを開いて確かめました）", out)
        job = json.loads((b / "job.json").read_text(encoding="utf-8"))
        self.assertEqual((job["stage"], job["state"], job["recovered"]["url"]), ("done", "done", link_b))
        self.assertIn("完了（公開だけ確認・工程の記録は復元なし）", run(["status", "--job", str(b)])[1])
        self.assertEqual(run(["reconcile", "--jobs-dir", base])[0], 1)          # まだ1本、記録のない公開が残っている
        self.assertIn("止まってください", run(["today", "--jobs-dir", base])[1])
        run(["adopt", "--job", str(c), "--url", link_c, "--reason", "作業票の保存先が古い状態へ戻った"])
        code, out = run(["reconcile", "--jobs-dir", base])
        self.assertEqual(code, 0, out)
        self.assertIn("食い違いはありません｜関所が通した公開 2件・作業票に残る公開 2件", out)
        today = run(["today", "--jobs-dir", base])[1]
        self.assertNotIn("止まってください", today)
        self.assertIn("次のキーワード 解約", today)
        board = (Path(base) / "progress.html").read_text(encoding="utf-8")
        self.assertIn("公開済み（公開だけ確認・工程の記録は復元なし）", board)

    def test_article_being_published_right_now_is_not_mistaken_for_a_rollback(self):
        j = Job(self)
        base = j.tmp.name
        run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--site", "https://example.com", "--daily", "3"])
        self.site.gate = {"gate": "AIオフィスの関所", "version": "1.3.0", "enabled": True, "blocked": 0, "passed": 0, "last_passed_at": None}
        run(["today", "--jobs-dir", base])
        j.through("publish")                       # 公開の工程に入った。関所は通ったが、作業票の合格はまだ
        self.site.gate.update(passed=1, last_passed_at=aj.now())
        self.stale(base)
        self.assertNotIn("止まってください", run(["today", "--jobs-dir", base])[1])
        self.site.publish("kenon-kuchikomi", 123, "ケノンの口コミ", FINAL)
        j.do_publish()
        self.assertEqual(j.submit()[0], 0)
        self.stale(base)
        self.assertNotIn("止まってください", run(["today", "--jobs-dir", base])[1])
        self.assertEqual(run(["reconcile", "--jobs-dir", base])[0], 0)

    def test_reconcile_says_so_when_it_cannot_reach_the_site(self):
        j = Job(self)
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1"])
        aj.fetch_public = lambda url: (None, "URLError")
        code, out = run(["reconcile", "--jobs-dir", j.tmp.name])
        self.assertEqual(code, 0)
        self.assertIn("作業票からサイトに届かないため、突き合わせできません", out)
        self.assertNotIn("止まってください", run(["today", "--jobs-dir", j.tmp.name])[1])


class RecoverWithoutFolderTests(unittest.TestCase):
    """巻き戻った保存先に、作業票のフォルダごと残っていない公開記事の扱い。"""

    def setUp(self):
        self.addCleanup(setattr, aj, "fetch_public", aj.fetch_public)
        self.site = FakeSite()
        aj.fetch_public = self.site
        self.j = Job(self)
        self.base = self.j.tmp.name
        run(["plan", "--jobs-dir", self.base, "--floor", "floor-1", "--site", "https://example.com", "--daily", "3", "--add", "ハホニコ 解約", "--add", "次のキーワード 解約"])
        self.site.gate = {"gate": "AIオフィスの関所", "version": "1.3.0", "enabled": True, "blocked": 0, "passed": 0, "last_passed_at": None}
        run(["today", "--jobs-dir", self.base])
        self.link = self.site.publish("hahonico-cancel", 700, "ハホニコの定期便は次回発送の10日前までに解約")
        self.site.gate.update(passed=1, last_passed_at="2026-12-15T05:50:00+00:00")
        memo = json.loads((Path(self.base) / "reconcile.json").read_text(encoding="utf-8"))
        memo["floor-1"]["checked_at"] = "2026-12-01T00:00:00+00:00"
        (Path(self.base) / "reconcile.json").write_text(json.dumps(memo), encoding="utf-8")

    def test_published_article_without_a_job_folder_can_be_recorded_by_keyword(self):
        self.assertIn("止まってください", run(["today", "--jobs-dir", self.base])[1])
        code, out = run(["reconcile", "--jobs-dir", self.base])
        self.assertEqual(code, 1)
        self.assertIn("記録なし　ハホニコの定期便は次回発送の10日前までに解約", out)
        self.assertIn('adopt --jobs-dir', out)
        with self.assertRaises(SystemExit):                      # キーワードと合わない記事のURLでは記録できない
            run(["adopt", "--jobs-dir", self.base, "--floor", "floor-1", "--keyword", "次のキーワード 解約", "--url", self.link, "--reason", "作業票の保存先が古い状態へ戻った"])
        before = sorted(p.name for p in Path(self.base).iterdir() if p.is_dir())
        code, out = run(["adopt", "--jobs-dir", self.base, "--floor", "floor-1", "--keyword", "ハホニコ 解約", "--url", self.link, "--reason", "作業票の保存先が古い状態へ戻った"])
        self.assertEqual(code, 0, out)
        self.assertEqual(len([p for p in Path(self.base).iterdir() if p.is_dir()]), len(before) + 1)
        code, out = run(["reconcile", "--jobs-dir", self.base])
        self.assertEqual(code, 0, out)
        today = run(["today", "--jobs-dir", self.base])[1]
        self.assertNotIn("止まってください", today)
        self.assertNotIn('--keyword "ハホニコ 解約"', today)      # 公開済みとして記録したキーワードは、もう配らない
        self.assertIn('--keyword "次のキーワード 解約"', today)
        with self.assertRaises(SystemExit):
            run(["adopt", "--jobs-dir", self.base, "--floor", "floor-1", "--keyword", "ハホニコ 解約", "--url", self.link, "--reason", "作業票の保存先が古い状態へ戻った"])

    def test_recorded_article_can_be_remade_from_research_on_the_same_post(self):
        run(["adopt", "--jobs-dir", self.base, "--floor", "floor-1", "--keyword", "ハホニコ 解約", "--url", self.link, "--reason", "作業票の保存先が古い状態へ戻った"])
        code, out = run(["start", "--jobs-dir", self.base, "--floor", "floor-1", "--site", "https://example.com", "--keyword", "ハホニコ 解約", "--redo", "--reuse-research"])
        self.assertEqual(code, 0, out)
        self.assertIn("前回のリサーチは今の基準を満たしていないため、引き継げません", out)   # 調査の記録は戻っていない
        self.assertIn(f"前回の記事は、公開だけを確かめて記録したものです（{self.link}）", out)
        self.assertIn("投稿IDは、この公開URLの投稿を接続先で探して確かめます", out)
        self.assertIn("リサーチからやり直し、公開したまま進めます", out)
        redo = [j for j, _ in aj.all_jobs(Path(self.base)) if j.get("redo_of")]
        self.assertEqual([(j["stage"], j["assets"]) for j in redo], [("research", "official_ok")])

    def test_publish_made_outside_the_job_can_be_accepted_only_with_a_concrete_reason(self):
        with self.assertRaises(SystemExit):
            run(["reconcile", "--jobs-dir", self.base, "--floor", "floor-1", "--accept", "問題なし"])
        code, out = run(["reconcile", "--jobs-dir", self.base, "--floor", "floor-1", "--accept", "投稿ID 700 は、本人が別の作業で許可証を付けて公開した記事で、この作業票の対象ではない"])
        self.assertEqual(code, 0, out)
        self.assertIn("理由つきで受け入れました（T001 として記録に残ります）", out)
        self.assertNotIn("止まってください", run(["today", "--jobs-dir", self.base])[1])
        self.assertIn("作業票の外の詰まりのうち、この期間に解決したもの：1件", run(["retro", "--jobs-dir", self.base])[1])
        self.assertIn("理由つきで受け入れた：投稿ID 700", (Path(self.base) / "office_log.json").read_text(encoding="utf-8"))
        # 公開済みなのに途中の作業票が残っている間は、受け入れで済ませられない
        d = next(p for p in Path(self.base).iterdir() if p.is_dir())
        (d / "meta.json").write_text(json.dumps({"is_template": False, "slug": "kenon-kuchikomi"}), encoding="utf-8")
        self.site.publish("kenon-kuchikomi", 701, "ケノンの口コミ")
        with self.assertRaises(SystemExit):
            run(["reconcile", "--jobs-dir", self.base, "--floor", "floor-1", "--accept", "投稿ID 701 も本人が別の作業で公開した記事なので対象外にする"])


class OfflineTests(unittest.TestCase):
    """外へつなげない実行環境では、サイトの数だけ待たない。"""

    def test_today_stops_probing_after_two_unreachable_sites_and_does_not_retry_for_a_while(self):
        self.addCleanup(setattr, aj, "fetch_public", aj.fetch_public)
        calls = []
        aj.fetch_public = lambda url: (calls.append(url), (None, "URLError"))[1]
        j = Job(self)
        for n in range(1, 7):
            run(["plan", "--jobs-dir", j.tmp.name, "--floor", f"site-{n}", "--site", f"https://site{n}.example.com", "--daily", "1", "--add", f"キーワード{n} 解約"])
        calls.clear()
        out = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertEqual(len(calls), 2)
        self.assertNotIn("止まってください", out)
        self.assertIn("キーワード1 解約", out)
        self.assertIn("注意：導入チェックがまだです（site-1、site-2、site-3、site-4、site-5、site-6）", out)
        calls.clear()
        run(["today", "--jobs-dir", j.tmp.name])
        self.assertEqual(calls, [])


class CategoryTests(unittest.TestCase):
    """「未分類」しかないサイトでは、リサーチを始める前に止める（下書き保存の工程まで進んでから止まらない）。"""

    ONLY_DEFAULT = [{"id": 1, "name": "未分類", "slug": "uncategorized"}]

    def setUp(self):
        self.addCleanup(setattr, aj, "fetch_public", aj.fetch_public)
        self.site = FakeSite()
        aj.fetch_public = self.site
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name
        run(["plan", "--jobs-dir", self.base, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1", "--add", "セブンイレブン スイーツ 在庫 アプリ"])

    def start(self):
        return run(["start", "--jobs-dir", self.base, "--floor", "floor-1", "--keyword", "セブンイレブン スイーツ 在庫 アプリ", "--site", "https://example.com", "--supervise", "off"])

    def test_site_with_only_the_default_category_cannot_start_an_article(self):
        self.site.categories = self.ONLY_DEFAULT
        self.site.publish("hello-world", 1, "Hello world!")
        out = run(["doctor", "--jobs-dir", self.base, "--floor", "floor-1"])[1]
        self.assertIn("× 記事を入れるカテゴリー：記事を入れるカテゴリーが、サイトに「未分類」しかありません", out)
        self.assertIn("本人の許可を1回で取ってから作ります", out)
        self.assertIn("△ 初期のサンプル投稿：「Hello world!」が公開のまま", out)
        today = run(["today", "--jobs-dir", self.base])[1]
        self.assertIn("止まってください：次のサイトでは新しい記事を始めません（floor-1）", today)
        self.assertNotIn('--keyword "セブンイレブン スイーツ 在庫 アプリ"', today)
        with self.assertRaises(SystemExit) as stop:
            self.start()
        self.assertIn("作業票を作りません：floor-1", str(stop.exception))
        self.assertEqual([p for p in Path(self.base).iterdir() if p.is_dir()], [])
        # 本人の許可を取ってカテゴリーを作ると、そのまま始められる
        self.site.categories = self.ONLY_DEFAULT + [{"id": 2, "name": "セブン-イレブン", "slug": "seven-eleven"}]
        out = run(["doctor", "--jobs-dir", self.base, "--floor", "floor-1"])[1]
        self.assertIn("○ 記事を入れるカテゴリー：1個（セブン-イレブン）", out)
        today = run(["today", "--jobs-dir", self.base])[1]
        self.assertNotIn("止まってください", today)
        self.assertIn('--keyword "セブンイレブン スイーツ 在庫 アプリ"', today)
        self.assertEqual(self.start()[0], 0)

    def test_english_default_category_counts_as_none_and_unknown_does_not_block(self):
        self.site.categories = [{"id": 1, "name": "Uncategorized", "slug": "uncategorized"}]
        with self.assertRaises(SystemExit):
            self.start()
        self.site.categories = None            # 一覧を読めないサイト（確かめられない）では止めない
        out = run(["doctor", "--jobs-dir", self.base, "--floor", "floor-1"])[1]
        self.assertIn("△ 記事を入れるカテゴリー：作業票からは確かめられない", out)
        self.assertEqual(self.start()[0], 0)

    def test_site_known_to_have_categories_is_not_checked_again_for_a_day(self):
        self.site.categories = self.ONLY_DEFAULT + [{"id": 2, "name": "ローソン", "slug": "lawson"}]
        run(["today", "--jobs-dir", self.base])
        self.site.calls.clear()
        run(["today", "--jobs-dir", self.base])
        self.assertEqual([u for u in self.site.calls if "categories" in u], [])


class AssetSettingAndImageWeightTests(unittest.TestCase):
    """「公式素材を使わない」設定は本人の指示がないとできない。記事に置く画像には重さの上限がある。"""

    def test_no_official_needs_the_owners_instruction_and_is_shown_on_the_board(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = tmp.name
        run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1", "--add", "ケノン 口コミ"])
        with self.assertRaises(SystemExit) as stop:
            run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--assets", "no_official"])
        self.assertIn("利用条件を確かめられない、という理由では設定しません", str(stop.exception))
        self.assertEqual(json.loads((Path(base) / "plan.json").read_text(encoding="utf-8"))["sites"]["floor-1"]["assets"], "official_ok")
        out = run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--assets", "no_official", "--assets-reason", "本人の指示「このサイトは公式の写真とロゴを使わないで」"])[1]
        self.assertIn("公式素材を使わない（画像は図解だけ。スクリーンショット・写真・ロゴなし）", out)
        run(["today", "--jobs-dir", base])
        board = (Path(base) / "progress.html").read_text(encoding="utf-8")
        self.assertIn("このサイトは「公式素材を使わない」設定です。画像は図解だけになり", board)
        self.assertIn("設定した理由：本人の指示「このサイトは公式の写真とロゴを使わないで」", board)
        run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--assets", "official_ok"])
        run(["today", "--jobs-dir", base])
        self.assertNotIn("公式素材を使わない", (Path(base) / "progress.html").read_text(encoding="utf-8"))

    def test_image_heavier_than_the_limit_is_rejected(self):
        j = Job(self)
        j.through("images")
        j.do_images()
        heavy = noisy_png(1200, 630)
        self.assertGreater(len(heavy), aj.IMAGE_MAX_BYTES)
        j.put("images/h2-01.png", heavy)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("記事に置く画像は1枚400KBまでにします", out)
        self.assertIn("WebPかJPEGで保存し直してください", out)

    def test_auto_generated_description_on_the_public_page_is_flagged(self):
        j = Job(self)
        j.through("publish")
        j.do_publish()
        desc = json.loads((j.dir / "meta.json").read_text(encoding="utf-8"))["description"]
        page = (j.dir / "published.html").read_text(encoding="utf-8")
        (j.dir / "published.html").write_text(page.replace("<head>", '<head><meta name="description" content="本文の冒頭がそのまま入った説明文です。">', 1), encoding="utf-8")
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("検索結果に出る説明文が、書いた説明文", out)
        self.assertTrue(desc)


TALK = ('<!-- wp:loos/balloon {"balloonID":"1"} -->\n<p>ケノンって、結局どこで買うのが一番安いの？</p>\n<!-- /wp:loos/balloon -->\n'
        '<!-- wp:loos/balloon {"balloonID":"2","balloonAlign":"right"} -->\n<p>公式ショップが一番安いですよ！69,800円で、保証も3年付くので安心してくださいね。</p>\n<!-- /wp:loos/balloon -->\n')


class TalkJob(Job):
    """会話形式（読者役→案内役）を設定したサイトの作業票。"""

    def __init__(self, test):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        run(["plan", "--jobs-dir", self.tmp.name, "--floor", "floor-1", "--site", "https://example.com", "--daily", "1",
             "--talk", "ミナ,コウ先生", "--talk-note", "30代の元販売員。読者の不安を先に言葉にしてから、言い切って答える"])
        self.sup = False
        self.code, self.out = run(["start", "--jobs-dir", self.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com", "--supervise", "off"])
        self.dir = next(p for p in Path(self.tmp.name).iterdir() if (p / "job.json").is_file())

    def write(self, article, talk):
        self.do_write()
        self.put("article.html", article)
        self.put("meta.json", dict(META, talk=talk))
        return self.submit()


class TalkTests(unittest.TestCase):
    """会話形式：H2ごとに、読者役→案内役の1往復。読者役の言葉は、リサーチで分かった疑問から取る。"""

    H2 = "ケノンの価格は公式ショップで69,800円"
    ROW = {"h2": H2, "reader": "ケノンって、結局どこで買うのが一番安いの？", "guide": "公式ショップが一番安いですよ！69,800円で、保証も3年付くので安心してくださいね。", "basis": QUESTIONS[0]}

    NEXT = '<!-- wp:heading -->\n<h2 class="wp-block-heading" id="faq">ケノンのよくある質問</h2>'   # 価格の見出しの内容が終わる所
    TOP = '<h2 class="wp-block-heading" id="price">ケノンの価格は公式ショップで69,800円</h2>\n<!-- /wp:heading -->\n'

    def with_talk(self, html=DRAFT, talk=TALK):
        return html.replace(TalkTests.NEXT, talk + TalkTests.NEXT, 1)

    def test_site_with_talk_setting_requires_one_exchange_under_each_main_heading(self):
        j = TalkJob(self)
        self.assertEqual(json.loads((j.dir / "job.json").read_text(encoding="utf-8"))["talk"]["guide"], "コウ先生")
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("会話形式（このサイトは、読者役「ミナ」と案内役「コウ先生」の2人で進める）", brief)
        self.assertIn("人格：30代の元販売員。読者の不安を先に言葉にしてから、言い切って答える", brief)
        code, out = j.write(DRAFT, [])
        self.assertEqual(code, 1)
        self.assertIn("会話の吹き出しが0個です。この見出しの内容の最後に、読者役「ミナ」→案内役「コウ先生」の順で、1往復（2個）だけ置いてください", out)
        # 見出しのすぐ下には置かない。見出し→画像→本文→会話→次の見出し
        code, out = j.write(DRAFT.replace(self.TOP, self.TOP + TALK, 1), [self.ROW])
        self.assertEqual(code, 1)
        self.assertIn("見出しのすぐ下に会話があります", out)
        self.assertIn("会話のあとに本文や画像が続いています", out)
        code, out = j.write(self.with_talk(), [self.ROW])
        self.assertEqual(code, 0, out)

    def test_reader_words_must_come_from_the_research_and_match_the_article(self):
        j = TalkJob(self)
        j.through("write")
        code, out = j.write(self.with_talk(), [dict(self.ROW, basis="記事の都合で作った質問です")])
        self.assertEqual(code, 1)
        self.assertIn("読者役の言葉の根拠（basis）に、research.json にある疑問や語（reader_questions・paa・lsi・situations・conditions）を、そのまま書いてください", out)
        code, out = j.write(self.with_talk(), [dict(self.ROW, guide="本文には書いていない、別の返事をここに書いています。")])
        self.assertEqual(code, 1)
        self.assertIn("本文の吹き出しが、meta.json の talk の記録", out)
        code, out = j.write(self.with_talk(), [dict(self.ROW, reader="安い？")])
        self.assertEqual(code, 1)
        self.assertIn("読者役は8〜80字、案内役は20〜160字にしてください", out)
        # まとめ・よくある質問・導入文には置かない
        code, out = j.write(self.with_talk().replace("<!-- 画像候補：図解｜ケノンの保証 -->", "<!-- 画像候補：図解｜ケノンの保証 -->\n" + TALK), [self.ROW])
        self.assertEqual(code, 1)
        self.assertIn("導入文・まとめ・よくある質問に、会話の吹き出しが2個あります", out)
        # H3にも1往復ずつ置く。記録は見出しの文（heading）で書く
        h3 = ('<!-- wp:heading {"level":3} -->\n<h3 class="wp-block-heading" id="shop">ケノンは公式ショップなら保証が3年</h3>\n<!-- /wp:heading -->\n'
              "<!-- wp:paragraph -->\n<p>ケノンは公式ショップで買うと保証が3年付きます。</p>\n<!-- /wp:paragraph -->\n"
              '<!-- wp:heading {"level":3} -->\n<h3 class="wp-block-heading" id="price2">ケノンの価格は公式ショップが69,800円</h3>\n<!-- /wp:heading -->\n'
              "<!-- wp:paragraph -->\n<p>ケノンの価格は公式ショップが69,800円です。</p>\n<!-- /wp:paragraph -->\n")
        code, out = j.write(self.with_talk().replace(self.NEXT, h3 + self.NEXT, 1), [self.ROW])
        self.assertEqual(code, 1)
        self.assertIn("H3「ケノンは公式ショップなら保証が3年」：会話の吹き出しが0個です", out)

    def test_question_in_the_balloon_does_not_break_the_conclusion_first_check(self):
        self.assertEqual(aj.heading_answers(self.with_talk()), aj.heading_answers(DRAFT))
        self.assertEqual(aj.structure_check(self.with_talk()), aj.structure_check(DRAFT))
        asking = DRAFT.replace("<p>ケノンの価格は公式ショップで69,800円です。</p>", "<p>ケノンって、結局どこで買うのが一番安いの？</p>")
        self.assertNotEqual(aj.heading_answers(asking), aj.heading_answers(DRAFT))   # 吹き出しの外で質問から始めると、これまでどおり指摘される

    def test_balloon_sides_are_checked_in_the_text_before_anything_is_published(self):
        # 公開してから「案内役が左に出ている」と分かると、公開後の手直しになる。本文の段階で、向きの設定を確かめる
        j = TalkJob(self)
        j.through("write")
        self.assertIn('案内役のブロックにだけ "balloonAlign":"right" を付ける', run(["next", "--job", str(j.dir)])[1])
        left_guide = TALK.replace(',"balloonAlign":"right"', "")
        code, out = j.write(self.with_talk(talk=left_guide), [self.ROW])
        self.assertEqual(code, 1)
        self.assertIn("会話の吹き出しの向きの設定が、決まり（読者役は左、案内役は右）と違います（右になっていない案内役1個、右になっている読者役0個）", out)
        self.assertIn('案内役のふきだしブロックに "balloonAlign":"right" を付け', out)
        self.assertIn("WordPressへのログインは要りません", out)
        right_reader = TALK.replace('{"balloonID":"1"}', '{"balloonID":"1","balloonAlign":"right"}')
        self.assertIn("右になっている読者役1個", j.write(self.with_talk(talk=right_reader), [self.ROW])[1])
        self.assertEqual(j.write(self.with_talk(), [self.ROW])[0], 0)
        # SWELL以外のテーマ（目印で囲む書き方）は、向きの書き方がテーマごとに違うので、ここでは止めない
        other = ("<!-- talk:reader -->\n<p>ケノンって、結局どこで買うのが一番安いの？</p>\n<!-- /talk -->\n"
                 "<!-- talk:guide -->\n<p>公式ショップが一番安いですよ！69,800円で、保証も3年付くので安心してくださいね。</p>\n<!-- /talk -->\n")
        self.assertEqual(aj.talk_sides(j.job, self.with_talk(talk=other)), [])
        self.assertEqual(aj.talk_sides({}, self.with_talk(talk=left_guide)), [], "会話の設定がないサイトは対象外")
        # 公開ページで見つかったときも、直し方まで出す（ログインを頼んで止まらない）
        page = '<div class="c-balloon -bln-left"></div><div class="c-balloon -bln-left"></div>'
        msg = aj.balloon_sides(j.job, page)[0]
        self.assertIn('"balloonAlign":"right"', msg)
        self.assertIn("公開したまま、接続の記事更新で本文を直します", msg)
        self.assertEqual(aj.balloon_sides(j.job, '<div class="c-balloon -bln-left"></div><div class="c-balloon -bln-right"></div>'), [])

    def test_draft_must_keep_the_balloons_and_sites_without_the_setting_are_unaffected(self):
        j = TalkJob(self)
        j.through("write")
        self.assertEqual(j.write(self.with_talk(), [self.ROW])[0], 0)
        j.do_finish()
        j.put("article_finished.html", self.with_talk(FINISHED))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("案内役の返事1個のうち1個に、装飾がありません", out)       # 吹き出しの中の答えにも、装飾を入れる
        j.put("article_finished.html", self.with_talk(FINISHED, TALK.replace("公式ショップが一番安いですよ！", "<strong>公式ショップが一番安い</strong>ですよ！")))
        self.assertEqual(j.submit()[0], 0, "finish")
        j.do_images()
        self.assertEqual(j.submit()[0], 0, "images")
        j.do_draft()
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("会話の吹き出しが、保存した本文に0個しかありません（2個のはず）", out)
        j.put("article_final.html", self.with_talk(FINAL, TALK.replace("公式ショップが一番安いですよ！", "<strong>公式ショップが一番安い</strong>ですよ！")))
        self.assertEqual(j.submit()[0], 0)
        plain = Job(self)
        self.assertNotIn("talk", json.loads((plain.dir / "job.json").read_text(encoding="utf-8")))
        plain.through("write")
        self.assertNotIn("会話形式", run(["next", "--job", str(plain.dir)])[1])

    def test_common_design_samples_are_used_by_sites_without_their_own(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        (base / "sample.png").write_bytes(png(1080, 1350, 7))
        out = run(["plan", "--jobs-dir", str(base), "--style-add-common", str(base / "sample.png")])[1]
        self.assertIn("共通のデザイン見本に登録しました：sample.png", out)
        self.assertEqual(aj.style_samples(base, "新しいサイト"), ["sample.png"])
        (base / "own.png").write_bytes(png(1080, 1350, 8))
        run(["plan", "--jobs-dir", str(base), "--floor", "新しいサイト", "--style-add", str(base / "own.png")])
        self.assertEqual(aj.style_samples(base, "新しいサイト"), ["own.png"])
        self.assertEqual(aj.style_samples(base, "別のサイト"), ["sample.png"])


class TalkPersonaTests(unittest.TestCase):
    """案内役の返事に人格が出ているか。本人が決めた会話の見本を、指示と確認に使う。"""

    def test_flat_reply_is_rejected_and_owner_examples_are_shown_to_the_writer(self):
        j = TalkJob(self)
        base = j.tmp.name
        with self.assertRaises(SystemExit):
            run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--talk-example", "区切りのない見本"])
        run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--talk-example",
             "新作のプリン、近所のセブンにあるか先に知りたいんだけど…アプリで調べることできる？|できますよ！新作プリン早く食べてみたいですよね！食べたい商品名がもう決まっているなら、公式アプリの右下の「商品」から探せますので、試してみてくださいね！"])
        k = TalkJob.__new__(TalkJob)
        k.tmp, k.sup = j.tmp, False
        run(["start", "--jobs-dir", base, "--floor", "floor-1", "--keyword", "ケノン 保証", "--site", "https://example.com", "--supervise", "off"])
        k.dir = next(p for p in Path(base).iterdir() if (p / "job.json").is_file() and json.loads((p / "job.json").read_text(encoding="utf-8"))["keyword"] == "ケノン 保証")
        self.assertEqual(len(json.loads((k.dir / "job.json").read_text(encoding="utf-8"))["talk"]["examples"]), 1)
        self.assertNotIn("examples", json.loads((j.dir / "job.json").read_text(encoding="utf-8"))["talk"])   # 先に始めた記事は、そのときの設定のまま
        j.through("write")
        k_brief = aj.talk_line(json.loads((k.dir / "job.json").read_text(encoding="utf-8")))
        self.assertIn("会話の見本（本人が決めた人格のレベル。この温度・語尾・長さにそろえる。内容は写さない）：ミナ「新作のプリン", k_brief)
        self.assertIn("→ コウ先生「できますよ！新作プリン早く食べてみたいですよね！", k_brief)
        self.assertIn("①ひとことで答える（「できますよ！」）②読者の気持ちに一言寄り添う", run(["next", "--job", str(j.dir)])[1])
        flat = "公式ショップなら69,800円で買えます。保証は3年付きます。"
        article = TalkTests.with_talk(TalkTests).replace("公式ショップが一番安いですよ！69,800円で、保証も3年付くので安心してくださいね。", flat)
        code, out = j.write(article, [dict(TalkTests.ROW, guide=flat)])
        self.assertEqual(code, 1)
        self.assertIn("案内役「コウ先生」の返事が、説明文と同じ調子です", out)
        self.assertEqual(j.write(TalkTests.with_talk(TalkTests), [TalkTests.ROW])[0], 0)

    def test_owner_example_itself_passes_the_tone_check(self):
        said = "できますよ！新作プリン早く食べてみたいですよね！食べたい商品名がもう決まっているなら、公式アプリの右下の「商品」から、行く店が決まっているなら左上の「店舗検索」から探せますので、試してみてくださいね！"
        self.assertLessEqual(len(said), aj.TALK_MAX["guide"])
        parts = [x.strip() for x in re.split(r"(?<=[。！？!?♪])", said) if x.strip()]
        self.assertTrue(len(parts) >= 2 and any(aj.TALK_WARM.search(x.rstrip("。")) for x in parts))
        flat = [x.strip() for x in re.split(r"(?<=[。！？!?♪])", "見られます。商品名が決まっているなら右下の「商品」、行く店が決まっているなら左上の「店舗検索」から探します。") if x.strip()]
        self.assertFalse(any(aj.TALK_WARM.search(x.rstrip("。")) for x in flat))


class BackupTests(unittest.TestCase):
    """保存先が消えても戻せるように、写しを作って戻す。"""

    def test_backup_then_restore_after_the_folder_was_lost_or_rolled_back(self):
        j = Job(self)
        base = Path(j.tmp.name)
        j.through("write")                                   # リサーチに合格し、執筆の途中
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out)])
        self.assertEqual(code, 0, msg)
        self.assertIn("写しを作りました", msg)
        copy = next(out.glob("aio-jobs-*.zip"))
        self.assertIn("最後の写しを、消えない場所へ置いた記録がありません", run(["today", "--jobs-dir", str(base)])[1])
        run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / AIオフィスの写し / " + copy.name])
        doctor = run(["doctor", "--jobs-dir", str(base), "--floor", "floor-1"])[1]
        self.assertIn("○ 保存先の写し（バックアップ）：最後の写し", doctor)
        self.assertIn("置き場所：Google Drive / AIオフィスの写し", doctor)
        # 写しのあとに工程が進むと、作り直すように知らせる
        import time
        time.sleep(1.1)                                      # 記録の時刻は秒単位
        j.do_write()
        self.assertEqual(j.submit()[0], 0)
        self.assertIn("保存先の写し（バックアップ）より後に動いた作業票が1件あります", run(["today", "--jobs-dir", str(base)])[1])
        # いまのほうが新しいときは、戻さない
        with self.assertRaises(SystemExit) as stop:
            run(["restore", "--jobs-dir", str(base), "--from", str(copy)])
        self.assertIn("戻しません：いまの保存先のほうが新しいか、同じです", str(stop.exception))
        # 保存先が丸ごと消えた：写しから戻すと、リサーチに合格した状態から続けられる
        shutil.rmtree(j.dir)
        self.assertEqual(aj.all_jobs(base), [])
        code, msg = run(["restore", "--jobs-dir", str(base), "--from", str(copy)])
        self.assertEqual(code, 0, msg)
        self.assertIn("写しから戻しました：作業票1件", msg)
        self.assertIn("reconcile --jobs-dir", msg)
        job = json.loads((j.dir / "job.json").read_text(encoding="utf-8"))
        self.assertEqual((job["stage"], [p["stage"] for p in job["passes"]]), ("write", ["research"]))
        self.assertTrue((j.dir / "research.json").is_file())

    def test_a_large_backup_is_split_for_the_vault_and_comes_back_from_its_manifest(self):
        # 保管先（クラウドストレージの接続）は、1ファイル100MiBを超えると受け取らない。写し自身が分けて、検証値つきの目録を出す
        j = Job(self)
        base = Path(j.tmp.name)
        j.through("write")
        j.put("big.bin", os.urandom(9000))                     # 圧縮で縮まない中身
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)
        real = aj.BACKUP_PART
        aj.BACKUP_PART = 4000
        self.addCleanup(lambda: setattr(aj, "BACKUP_PART", real))
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out)])
        self.assertEqual(code, 0, msg)
        parts = sorted(p.name for p in out.glob("aio-jobs-*.zip.*"))
        self.assertGreaterEqual(len(parts), 3)
        self.assertEqual(list(out.glob("aio-jobs-*.zip")), [])   # 全体のZIPは残さない（作業ディスクを2倍使わない）
        manifest = next(out.glob("aio-jobs-*.manifest.json"))
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(([x["name"] for x in doc["parts"]], doc["jobs"]), (parts, 1))
        self.assertTrue(all(x["size"] <= 4000 and len(x["sha256"]) == 64 for x in doc["parts"]))
        self.assertEqual(doc["size"], sum(x["size"] for x in doc["parts"]))
        self.assertIn(f"{len(parts)}個に分けました", msg)
        self.assertIn(f"目録（全体と各ファイルの大きさ・検証値）：{manifest}", msg)
        self.assertIn("保存待ちで止めない", msg)
        shutil.rmtree(j.dir)
        # 分けたファイルが1つ欠けている・中身が違う写しでは、戻さない（保存先は変えない）
        first = out / parts[0]
        kept = first.read_bytes()
        first.write_bytes(kept[:-1] + bytes([kept[-1] ^ 1]))
        with self.assertRaises(SystemExit) as stop:
            run(["restore", "--jobs-dir", str(base), "--from", str(manifest)])
        self.assertIn("分けた写しの大きさか検証値が、目録と合いません", str(stop.exception))
        first.unlink()
        with self.assertRaises(SystemExit) as stop:
            run(["restore", "--jobs-dir", str(base), "--from", str(manifest)])
        self.assertIn("分けた写しが足りません", str(stop.exception))
        self.assertEqual(aj.all_jobs(base), [])
        first.write_bytes(kept)
        code, msg = run(["restore", "--jobs-dir", str(base), "--from", str(manifest)])
        self.assertEqual(code, 0, msg)
        self.assertIn("写しから戻しました：作業票1件", msg)
        self.assertEqual((j.dir / "big.bin").stat().st_size, 9000)
        self.assertEqual(json.loads((j.dir / "job.json").read_text(encoding="utf-8"))["stage"], "write")

    def test_between_full_backups_only_the_tickets_that_moved_are_saved(self):
        # 毎時の完全な写し（100MiB超）を保管庫へ積み続けない。完全な写しは1日1回、その間は、動いた作業票だけ
        j = Job(self)
        base = Path(j.tmp.name)
        j.through("write")
        run(["start", "--jobs-dir", str(base), "--floor", "floor-1", "--keyword", "ケノン 解約", "--site", "https://example.com", "--supervise", "off"])
        other = next(p for p in base.iterdir() if p.is_dir() and p != j.dir)
        (base / "note.txt").write_text("作業票の外に置いた、小さな記録", encoding="utf-8")
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out), "--changed"])
        self.assertIn("完全な写しがまだないので、今回は完全な写しを作ります", msg)
        full = next(out.glob("aio-jobs-2*.zip"))
        self.assertIn("backup --jobs-dir " + str(base) + " --changed", msg)
        run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / dot｜成果物・バックアップ保管庫 / " + full.name])
        import time
        time.sleep(1.1)
        j.do_write()
        self.assertEqual(j.submit()[0], 0)
        self.assertIn("backup --jobs-dir " + str(base) + " --changed で、変わった分だけの写しを作り", run(["today", "--jobs-dir", str(base)])[1])
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out), "--changed"])
        self.assertEqual(code, 0, msg)
        self.assertIn(f"変わった分だけの写し（作業票1件。元の完全な写し：{full.name}）を作りました", msg)
        delta = next(out.glob("aio-jobs-changed-*.zip"))
        import zipfile
        names = zipfile.ZipFile(delta).namelist()
        self.assertTrue(any(n.startswith(j.dir.name + "/") for n in names))
        self.assertFalse(any(n.startswith(other.name + "/") for n in names), names)     # 動いていない作業票は入れない
        self.assertIn("note.txt", names)                                                # 作業票の外の小さな記録は、毎回入れる
        self.assertEqual(json.loads(next(out.glob("aio-jobs-changed-*.manifest.json")).read_text(encoding="utf-8"))["changed_since"]["file"], full.name)
        self.assertNotIn("より後に動いた作業票", run(["today", "--jobs-dir", str(base)])[1])
        self.assertTrue(full.is_file())                                                 # 元になる完全な写しは、片づけない
        # 変わった分だけの写しは、単独では戻せない。元の完全な写しと組み合わせる
        shutil.rmtree(j.dir)
        shutil.rmtree(other)
        with self.assertRaises(SystemExit) as stop:
            run(["restore", "--jobs-dir", str(base), "--from", str(delta)])
        self.assertIn("--from に完全な写しを、--then にこの写しを指定してください", str(stop.exception))
        code, msg = run(["restore", "--jobs-dir", str(base), "--from", str(full), "--then", str(delta)])
        self.assertEqual(code, 0, msg)
        self.assertIn("写しから戻しました：作業票2件", msg)
        job = json.loads((j.dir / "job.json").read_text(encoding="utf-8"))
        self.assertEqual((job["stage"], [p["stage"] for p in job["passes"]]), ("finish", ["research", "write"]))
        self.assertTrue((other / "job.json").is_file())
        # 別の完全な写しを元にした差分は、重ねない
        time.sleep(1.1)
        run(["backup", "--jobs-dir", str(base), "--out", str(out), "--keep-old"])
        newer = max(out.glob("aio-jobs-2*.zip"))
        self.assertNotEqual(newer, full)
        shutil.rmtree(j.dir)
        with self.assertRaises(SystemExit) as stop:
            run(["restore", "--jobs-dir", str(base), "--from", str(newer), "--then", str(delta), "--force"])
        self.assertIn("この完全な写しを元にしたものではありません", str(stop.exception))

    def test_work_saved_before_submit_is_in_the_changed_backup(self):
        # 作業領域が古い状態に戻ることがある。提出の前に保存しただけの本文や画像（job.json は動いていない）も、変わった分だけの写しに入れる
        import time
        import zipfile
        j = Job(self)
        base = Path(j.tmp.name)
        j.through("write")
        run(["start", "--jobs-dir", str(base), "--floor", "floor-1", "--keyword", "ケノン 解約", "--site", "https://example.com", "--supervise", "off"])
        other = next(p for p in base.iterdir() if p.is_dir() and p != j.dir)
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out)])
        self.assertEqual(code, 0, msg)
        full = next(out.glob("aio-jobs-2*.zip"))
        self.assertNotIn("より後に動いた作業票", run(["today", "--jobs-dir", str(base)])[1])
        ticket = (j.dir / "job.json").read_bytes()
        (j.dir / "article-wip.md").write_text("# 書きかけの本文（まだ提出していない）\n", encoding="utf-8")
        self.assertEqual((j.dir / "job.json").read_bytes(), ticket)                      # 作業票そのものは動いていない
        self.assertIn("より後に動いた作業票が1件あります", run(["today", "--jobs-dir", str(base)])[1])
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out), "--changed"])
        self.assertEqual(code, 0, msg)
        self.assertIn(f"変わった分だけの写し（作業票1件。元の完全な写し：{full.name}）を作りました", msg)
        delta = max(out.glob("aio-jobs-changed-*.zip"))
        names = zipfile.ZipFile(delta).namelist()
        self.assertIn(j.dir.name + "/article-wip.md", names)
        self.assertFalse(any(n.startswith(other.name + "/") for n in names), names)     # 保存していない作業票は入れない
        self.assertNotIn("より後に動いた作業票", run(["today", "--jobs-dir", str(base)])[1])
        # 中身が同じなら、保存し直しただけ（時刻だけ新しい）では入れない
        (other / "job.json").write_bytes((other / "job.json").read_bytes())
        self.assertNotIn("より後に動いた作業票", run(["today", "--jobs-dir", str(base)])[1])
        # 印のない古い完全な写し（3.6.38まで）が元のときは、その写しより後に保存されたファイルで判断する
        record = base / "backup.json"
        bk = json.loads(record.read_text(encoding="utf-8"))
        bk.pop("job_marks", None)
        bk["full"].pop("job_marks", None)
        record.write_text(json.dumps(bk, ensure_ascii=False), encoding="utf-8")
        time.sleep(1.1)
        (other / "memo.txt").write_text("調べている途中のメモ", encoding="utf-8")
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out), "--changed", "--keep-old"])
        self.assertEqual(code, 0, msg)
        names = zipfile.ZipFile(max(out.glob("aio-jobs-changed-*.zip"))).namelist()
        self.assertIn(other.name + "/memo.txt", names)
        # 戻すと、書きかけの本文も戻る
        shutil.rmtree(j.dir)
        code, msg = run(["restore", "--jobs-dir", str(base), "--from", str(full), "--then", str(delta), "--force"])
        self.assertEqual(code, 0, msg)
        self.assertTrue((j.dir / "article-wip.md").is_file())

    def test_old_local_backups_are_tidied_once_a_newer_one_exists(self):
        # 写しは保管庫に置くもの。作業ディスクに毎時の写しを積み上げない（容量切れで全部の記事が止まった）
        j = Job(self)
        base = Path(j.tmp.name)
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)
        import time

        def make(*extra):
            time.sleep(1.1)
            code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out), *extra])
            self.assertEqual(code, 0, msg)
            return max(out.glob("aio-jobs-*.zip"), key=lambda p: p.stat().st_mtime_ns), msg
        (out / "my-notes.zip").parent.mkdir(parents=True, exist_ok=True)
        (out / "my-notes.zip").write_bytes(b"not ours")
        first, _ = make()
        second, msg = make()
        self.assertFalse(first.exists())                         # 新しい完全な写しができたら、置き場所の記録がない古い写しは残さない
        self.assertIn("作業ディスクの古い写し1世代", msg)
        run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / 保管庫 / " + second.name])
        third, _ = make()
        self.assertTrue(second.exists() and third.exists())      # 保管先に置いた最後の写しと、いま作った写しは残す
        fourth, _ = make()
        self.assertTrue(second.exists() and fourth.exists())
        self.assertFalse(third.exists())
        self.assertFalse(list(out.glob(third.stem + "*")))        # 目録も一緒に片づける
        fifth, msg = make("--keep-old")
        self.assertTrue(fourth.exists() and fifth.exists())
        self.assertEqual((out / "my-notes.zip").read_bytes(), b"not ours")   # backup が作ったファイル以外には触れない

    def test_a_nearly_full_disk_drops_only_copies_that_are_already_in_the_vault(self):
        j = Job(self)
        base = Path(j.tmp.name)
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)
        free, real = [100000], aj.disk_free
        aj.disk_free = lambda b: free[0]
        self.addCleanup(lambda: setattr(aj, "disk_free", real))
        self.assertEqual(run(["backup", "--jobs-dir", str(base), "--out", str(out)])[0], 0)
        first = next(out.glob("aio-jobs-*.zip"))
        free[0] = 61
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out), "--changed"])
        self.assertEqual(code, 0, msg)
        self.assertTrue(first.exists())                           # まだ保管先に置いていない写しは、空きが少なくても消さない
        changed = next(out.glob("aio-jobs-changed-*.zip"))
        code, msg = run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / 保管庫 / " + changed.name])
        self.assertIn("保管先に置いた写しの本体", msg)
        self.assertFalse(changed.exists())
        self.assertTrue(changed.with_name(changed.stem + ".manifest.json").exists())
        self.assertTrue(first.exists())
        code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(out), "--changed"])   # 本体がなくても、差分は作れる
        self.assertEqual(code, 0, msg)
        # 空きが足りずに書けなかったときは、書きかけを残さず、記事の作業を止めない案内で終わる
        before = sorted(p.name for p in out.iterdir())
        real_zip = aj.zipfile.ZipFile

        def full(*args, **kw):
            raise OSError(aj.errno.ENOSPC, "No space left on device")
        time.sleep(1.1)
        aj.zipfile.ZipFile = full
        try:
            with self.assertRaises(SystemExit) as stop:
                run(["backup", "--jobs-dir", str(base), "--out", str(out), "--changed"])
        finally:
            aj.zipfile.ZipFile = real_zip
        self.assertIn("記事の作業は止めず", str(stop.exception))
        self.assertEqual(sorted(p.name for p in out.iterdir()), before)

    def test_copies_written_to_a_new_folder_each_time_do_not_pile_up(self):
        j = Job(self)
        base = Path(j.tmp.name)
        root = base.parent / (base.name + "-many")
        self.addCleanup(shutil.rmtree, root, True)

        def make(name, *extra):
            time.sleep(1.1)
            code, msg = run(["backup", "--jobs-dir", str(base), "--out", str(root / name), *extra])
            self.assertEqual(code, 0, msg)
            return max((root / name).glob("aio-jobs-*.zip"), key=lambda p: p.stat().st_mtime_ns), msg
        root.mkdir()
        (root / "one").mkdir()
        (root / "one" / "memo.txt").write_text("本人のメモ", encoding="utf-8")
        old = root / "before"                      # この版より前に作られた、記録のない写しには触れない
        old.mkdir()
        (old / "aio-jobs-changed-20261227-010203.zip").write_bytes(b"old copy")
        first, _ = make("one")
        run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / " + first.name])
        second, _ = make("two", "--changed")
        self.assertTrue(first.exists() and second.exists())        # 保管先に置いた最後の写しと、いまの写しは残す
        # 保管先から取り直した写しは、目録と照合してから片づける
        back = root / "download"
        back.mkdir()
        (back / second.name).write_bytes(b"broken")
        with self.assertRaises(SystemExit) as stop:
            run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / " + second.name, "--checked", str(back)])
        self.assertIn("目録と合いません", str(stop.exception))
        self.assertFalse(json.loads((base / "backup.json").read_text(encoding="utf-8")).get("stored"))
        with self.assertRaises(SystemExit):                        # 作業ディスクの写しそのものは、照合用として渡せない
            run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / " + second.name, "--checked", str(second)])
        shutil.copy(second, back / second.name)
        (back / "other.txt").write_text("別のファイル", encoding="utf-8")
        code, msg = run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / " + second.name, "--checked", str(back)])
        self.assertEqual(code, 0, msg)
        self.assertIn("目録と一致しました", msg)
        self.assertFalse((back / second.name).exists())
        self.assertTrue((back / "other.txt").exists() and second.exists())
        third, msg = make("three", "--changed")
        self.assertFalse(first.exists())                           # 別のフォルダに書き出した古い世代も片づける
        self.assertIn("作業ディスクの古い写し1世代", msg)
        self.assertTrue((root / "one" / "memo.txt").exists())
        run(["backup", "--jobs-dir", str(base), "--stored", "Google Drive / " + third.name])
        make("four", "--changed")
        self.assertFalse((root / "two").exists())                  # 自分で作って空になったフォルダは消す
        self.assertTrue(third.exists())
        self.assertEqual((old / "aio-jobs-changed-20261227-010203.zip").read_bytes(), b"old copy")

    def test_images_of_published_articles_are_cleared_only_after_the_owner_agreed(self):
        j = Job(self)
        base = Path(j.tmp.name)
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)

        def finish(days_ago):
            at = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")
            j.put("job.json", dict(j.job, stage="done", state="done", updated_at=at))
        j.put("images/hero.png", png(1200, 630, 7))
        j.put("article.html", "<p>本文</p>")
        image = j.dir / "images" / "hero.png"
        self.assertIn("0枚", run(["trim", "--jobs-dir", str(base)])[1])     # 制作中の記事は対象外
        finish(3)
        code, msg = run(["trim", "--jobs-dir", str(base)])
        self.assertIn("1枚", msg)
        self.assertIn("まだ消していません", msg)
        self.assertIn("本人に1回だけ聞きます", msg)
        run(["backup", "--jobs-dir", str(base), "--out", str(out)])
        self.assertTrue(image.exists())                              # 許可の記録がないあいだは、backup でも消さない
        with self.assertRaises(SystemExit):
            run(["trim", "--jobs-dir", str(base), "--owner-decision", "はい"])
        self.assertTrue(image.exists())
        finish(1)
        self.assertEqual(run(["trim", "--jobs-dir", str(base), "--owner-decision", "公開から2日で片づけてよい"])[0], 0)
        self.assertTrue(image.exists())                              # 公開した直後の記事は、手直しに使うので残す
        finish(3)
        time.sleep(1.1)
        self.assertEqual(run(["backup", "--jobs-dir", str(base), "--out", str(out)])[0], 0)
        self.assertFalse(image.exists())
        self.assertTrue((j.dir / "article.html").exists())
        j.put("images/hero.png", png(1200, 630, 7))
        run(["trim", "--jobs-dir", str(base), "--stop"])
        time.sleep(1.1)
        run(["backup", "--jobs-dir", str(base), "--out", str(out)])
        self.assertTrue(image.exists())

    def test_a_workspace_that_went_back_in_time_hands_out_nothing(self):
        # 再接続のあと、作業領域が何日も前の状態に戻っていた。そのまま進めると、公開済みの記事をもう一度投稿する
        j = Job(self)
        base = Path(j.tmp.name)
        here = aj.latest_event(base)
        code, out = run(["today", "--jobs-dir", str(base), "--vault-latest", here])
        self.assertEqual(code, 0, out)
        self.assertNotIn("止まってください：この作業領域は", out)
        code, out = run(["today", "--jobs-dir", str(base), "--vault-latest", "2099-01-01T00:00:00+00:00"])
        self.assertEqual(code, 1)
        self.assertIn("止まってください：この作業領域は、保管庫のいちばん新しい写し", out)
        for word in ("公開済みの記事をもう一度投稿", "何も配らず", f"restore --jobs-dir {base} --from", f"reconcile --jobs-dir {base}"):
            self.assertIn(word, out)
        self.assertNotIn(" next --job ", out)                      # 仕事を配らない
        code, out = run(["today", "--jobs-dir", str(base), "--vault-latest", "きのう"])
        self.assertEqual(code, 0)
        self.assertIn("--vault-latest の値を日時として読めませんでした", out)

    def test_published_images_are_left_out_and_a_foreign_zip_is_refused(self):
        j = Job(self)
        base = Path(j.tmp.name)
        j.through("publish")
        j.do_publish()
        self.assertEqual(j.submit()[0], 0)
        out = base.parent / (base.name + "-copies")
        self.addCleanup(shutil.rmtree, out, True)
        msg = run(["backup", "--jobs-dir", str(base), "--out", str(out)])[1]
        self.assertIn("公開済みの記事の画像", msg)
        import zipfile
        names = zipfile.ZipFile(next(out.glob("aio-jobs-*.zip"))).namelist()
        self.assertFalse([n for n in names if n.endswith(".png")])
        self.assertTrue([n for n in names if n.endswith("research.json")])
        with self.assertRaises(SystemExit):
            run(["backup", "--jobs-dir", str(base), "--out", str(base / "inside")])
        bad = out / "other.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("../escape.txt", "x")
        with self.assertRaises(SystemExit):
            run(["restore", "--jobs-dir", str(base), "--from", str(bad)])
        evil = out / "evil.zip"
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("aio-backup.json", json.dumps({"latest_event": "2099-01-01T00:00:00+00:00"}))
            z.writestr("../escape.txt", "x")
        with self.assertRaises(SystemExit) as stop:
            run(["restore", "--jobs-dir", str(base), "--from", str(evil)])
        self.assertIn("保存先の外へ書き出す名前があります", str(stop.exception))
        self.assertFalse((base.parent / "escape.txt").exists())


class LayoutTests(unittest.TestCase):
    """本文の並び：最初の段落は結論。よくある質問は、まとめの前に自分のH2で置く。"""

    FAQ = ('<!-- wp:loos/faq --><dl class="swell-block-faq"><div class="swell-block-faq__item"><dt class="faq_q">ケノンの保証は何年ですか</dt>'
           '<dd class="faq_a"><p>ケノンの保証は公式ショップで3年です。</p></dd></div></dl><!-- /wp:loos/faq -->')

    def test_credits_go_to_the_very_end_of_the_article(self):
        credit = '<p class="has-small-font-size">アイキャッチ：出典：山崎実業公式ショッピングガイド「在庫について」</p>'
        lead = "<p>山崎実業 towerの再入荷通知は、再入荷予定がある商品の公式商品ページから利用できます。</p><h2>通知は商品ページから使える</h2><p>本文です。通知は取り置きではありません。</p>"
        errors = aj.layout_check(credit + lead)
        self.assertTrue(any("出典や画像の説明が、本文の途中に1か所あります" in e and "記事の一番最後にまとめて" in e for e in errors), errors)
        self.assertTrue(aj.layout_check("<p>出典：セブン‐イレブン公式「使い方ガイド」。写真・挿絵はイメージです。</p>" + lead))
        # 画像のすぐ下のキャプションにも置かない
        caption = '<figure class="wp-block-image"><img src="a.webp" alt="山崎実業 towerの通知ボタン"/><figcaption>出典：山崎実業公式「在庫について」</figcaption></figure>'
        self.assertTrue(aj.layout_check(lead.replace("<p>本文です。", caption + "<p>本文です。")))
        # 記事の一番最後にまとめてあれば通る
        self.assertEqual(aj.layout_check(lead + credit + "<p class=\"has-small-font-size\">出典：山崎実業公式ストア「折り畳み シリコーン アイロンマット タワー」</p>"), [])
        # 文の途中から書いても、出典は出典（公開した記事に「バス区間の出典は…です。」が本文の途中に残った）
        note = "<p>バス区間の出典は岡崎市観光協会の公式ページです。</p>"
        for mid in (note, "<p>名鉄バスで約20分です（出典：岡崎市観光協会）。</p>", "<p>この時刻の引用元は名鉄バスの時刻表です。</p>"):
            errors = aj.layout_check(lead.replace("<p>本文です。", mid + "<p>本文です。"))
            self.assertTrue(any("出典や画像の説明が、本文の途中に1か所あります" in e for e in errors), (mid, errors))
        self.assertEqual(aj.layout_check(lead + note), [])
        self.assertEqual(aj.layout_check(lead.replace("<p>本文です。", "<p>申し込みの前に、公式の出典を確かめておくと安心です。</p><p>本文です。")), [])   # 出典という言葉が出るだけの文は、出典の表記ではない

    def test_faq_sits_under_its_own_h2_before_the_summary_and_needs_no_picture(self):
        top = "<p>ケノンの解約は次回お届けの10日前までです。</p><h2>解約は10日前まで</h2><p>本文です。</p>"
        under_summary = top + "<h2>まとめ</h2><p>ケノンの解約は10日前までに電話で行います。</p><p>よくある質問</p>" + self.FAQ
        errors = aj.layout_check(under_summary)
        self.assertTrue(any("よくある質問のブロックが、H2「まとめ」の下にあります" in e and "まとめは、記事の最後のH2にします" in e for e in errors), errors)
        after_summary = top + "<h2>まとめ</h2><p>ケノンの解約は10日前までです。</p><h2>よくある質問</h2>" + self.FAQ
        self.assertTrue(aj.layout_check(after_summary))
        good = top + "<h2>よくある質問</h2>" + self.FAQ + "<h2>まとめ</h2><p>ケノンの解約は10日前までに電話で行います。</p>"
        self.assertEqual(aj.layout_check(good), [])
        self.assertEqual(aj.pictured_h2(good), ["解約は10日前まで", "まとめ"])     # よくある質問のH2には画像を作らない

    def test_writing_stage_stops_an_article_that_opens_with_a_credit_line(self):
        j = Job(self)
        j.through("write")
        j.do_write()
        j.put("article.html", '<!-- wp:paragraph -->\n<p class="has-small-font-size">出典：ケノン公式ショップ／説明用の画面例。写真・挿絵はイメージです。</p>\n<!-- /wp:paragraph -->\n' + DRAFT)
        code, out = j.submit()
        self.assertEqual(code, 1, out)
        self.assertIn("出典や画像の説明が、本文の途中に1か所あります", out)


class ReaderFirstTests(unittest.TestCase):
    """忙しい読者が、導入文と目次だけで答えを得て、読みたい所へすぐ飛べる記事か。答えられないキーワードは、記事にしない。"""

    def test_intro_shows_the_answer_at_a_glance_and_links_to_the_next_page(self):
        self.assertEqual(aj.intro_check(DRAFT, META), [])
        rest = '<h2 id="a">ケノンの価格は公式ショップで69,800円</h2><p>本文です。</p>'
        wall = "<p>" + "ケノンは公式ショップで買うのが一番お得です。" * 6 + "</p>" + rest
        errors = aj.intro_check(wall, META)
        for want in ("120字を超える段落が1個あります", "導入文に、公式サイトへのリンクがありません", "導入文が文章だけです"):
            self.assertTrue(any(want in e for e in errors), (want, errors))
        self.assertFalse(any("公式サイトへのリンク" in e for e in aj.intro_check(wall, dict(META, intro_link_skip="開くページのない用語の説明のため"))))
        # 悩みに寄り添う一言から始めてよい。字数は300〜500字が目安で、600字まで
        warm = ("<p>ケノンは高い買い物なので、どこで買うかで迷いますよね。</p><p>ケノンは公式ショップで買うのが一番お得です。</p>"
                '<ul><li>保証を重視する人：公式ショップ</li><li>安く買いたい人：公式ショップ</li></ul><p><a href="https://kenon.example.org/shop">ケノン公式ショップを見る</a></p>') + rest
        self.assertEqual(aj.intro_check(warm, META), [])
        heavy = warm.replace("<ul>", "".join("<p>ケノンを検討している人は多く、家庭用の脱毛器として長く話題になっています。買う前に確かめたい点を順番に見ていきます。</p>" for _ in range(12)) + "<ul>")
        self.assertTrue(any("300〜500字を目安に、600字までにしてください" in e for e in aj.intro_check(heavy, META)))
        # 公式サイトへのリンクは、導入文の一番最後に置く
        early = warm.replace('<p><a href="https://kenon.example.org/shop">ケノン公式ショップを見る</a></p>', "").replace("<p>ケノンは高い買い物", '<p><a href="https://kenon.example.org/shop">ケノン公式ショップを見る</a></p><p>ケノンは高い買い物')
        self.assertTrue(any("公式サイトへのリンクが、導入文の途中にあります" in e for e in aj.intro_check(early, META)))
        # 仕上げのあとは、答えが装飾で目立っていること
        self.assertTrue(any("導入文の結論に、装飾がありません" in e for e in aj.intro_check(DRAFT, META, decorated=True)))
        self.assertEqual(aj.intro_check(FINISHED, META, decorated=True), [])

    def test_jump_links_are_placed_in_the_intro_and_in_the_body(self):
        self.assertEqual(aj.jump_check(DRAFT), [])
        errors = aj.jump_check(DRAFT.replace(' id="price"', ""))
        self.assertTrue(any("ページ内リンクの行き先がありません（#price）" in e for e in errors), errors)
        self.assertTrue(any("ページ内リンクが足りません（導入文に1本、本文の途中〜最後に1本）" in e for e in errors), errors)
        j = Job(self)
        j.through("write")
        j.do_write()
        j.put("article.html", DRAFT.replace('<a href="#price">価格を見直す</a>／<a href="#faq">質問を見直す</a>', "価格と質問は上にあります。"))
        code, out = j.submit()
        self.assertEqual(code, 1, out)
        self.assertIn("ページ内リンクが足りません（導入文に2本、本文の途中〜最後に0本）", out)

    def test_answers_are_recorded_for_each_situation_and_only_unanswerable_keywords_are_dropped(self):
        j = Job(self)
        j.do_research()
        data = research()
        data["answer"] = {"text": "", "source_url": ""}
        j.put("research.json", data)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("answer.text に、検索した人への答えを1文（12〜120字）で書いてください", out)
        data["answer"] = {"text": "ケノンは公式ショップで買うのが一番お得です。", "source_url": ""}
        j.put("research.json", data)
        self.assertIn("answer.source_url に、その答えの根拠になるページのURLを書いてください", j.submit()[1])
        # 人によって答えが変わるキーワードは見送らない。状況ごとに「この場合はこう」と書く
        data = research()
        data["answer"]["text"] = "ケノンは人によって合う買い方が違います。保証を重視するなら公式ショップです。"
        j.put("research.json", data)
        self.assertEqual(j.submit()[0], 0)
        k = Job(self)
        k.do_research()
        data = research()
        data["situations"] = [dict(row, answer="公式サイトで確認してください") for row in data["situations"]]   # 共有の見本データは書き換えない
        k.put("research.json", data)
        code, out = k.submit()
        self.assertEqual(code, 1)
        self.assertIn("situations の各行に、その人への答え（answer）を書いてください（3つ以上）", out)
        self.assertIn("drop --kind evidence で見送りにします", out)
        self.assertIn("situations の各行に、その人への答え（answer）を「この場合はこう」と具体的に書く", run(["next", "--job", str(Job(self).dir)])[1])

    def test_redo_keeps_the_previous_research_when_only_the_answer_line_is_missing(self):
        j = Job(self)
        j.through(None)
        old = json.loads((j.dir / "research.json").read_text(encoding="utf-8"))
        old.pop("answer")
        (j.dir / "research.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")     # 答えの1文が決まりになる前のリサーチ
        code, out = run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com", "--redo", "--reuse-research", "--supervise", "off"])
        self.assertEqual(code, 0, out)
        self.assertIn("足りないのは、答えの記録（research.json の answer と、situations の各行の answer）だけです", out)
        new = next(p for p in Path(j.tmp.name).iterdir() if p.is_dir() and (p / "job.json").is_file() and p != j.dir)
        self.assertEqual(json.loads((new / "job.json").read_text(encoding="utf-8"))["stage"], "research")
        kept = json.loads((new / "research.json").read_text(encoding="utf-8"))
        self.assertEqual((kept["is_template"], len(kept["facts"]) >= 5), (False, True))                 # 調べ直さない
        kept["answer"] = {"text": "ケノンは公式ショップで買うのが一番お得です。", "source_url": "https://example.com/official"}
        (new / "research.json").write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        j.dir = new
        self.assertEqual(j.submit()[0], 0)


class ImageMethodTests(unittest.TestCase):
    """画像は、素材を渡して、AIに1枚まるごと作らせる。背景だけ作って、文字や素材をあとから重ねない。"""

    def images(self, j):
        j.through("images")
        j.do_images()
        return json.loads((j.dir / "images.json").read_text(encoding="utf-8"))

    def test_each_image_is_made_by_one_ai_generation_with_the_materials_passed_in(self):
        j = Job(self)
        data = self.images(j)
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("画像生成AIに1回の指示で、1枚まるごと作らせる", brief)
        self.assertIn("貼り付けは、生成で崩れたときだけの例外。最初から貼り合わせで作らない", brief)
        composed = dict(data, body=[dict(data["body"][0], made="composite")] + data["body"][1:])
        j.put("images.json", composed)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("made に、作り方を書いてください。ai_one_shot＝素材を渡して、画像生成AIに1回の指示で1枚まるごと作らせた", out)
        self.assertIn("pasted＝生成でロゴ・画面が崩れたので、本物を貼り付けた（例外）", out)
        j.put("images.json", dict(data, body=[{k: v for k, v in data["body"][0].items() if k != "prompt"}] + data["body"][1:]))
        self.assertIn("prompt に、画像生成に渡した指示を書いてください", j.submit()[1])
        # アイキャッチは、公式の画面を素材に渡して作る
        j.put("images.json", dict(data, hero=dict(data["hero"], inputs=[])))
        self.assertIn("公式の素材（screenshots か materials に書いたファイル）を inputs に入れていない画像が1枚あります（アイキャッチ）", j.submit()[1])
        j.put("images.json", dict(data, body=[dict(data["body"][0], prompt="ケノンの価格を大きく。" * 60)] + data["body"][1:]))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("画像生成の指示が400字を超える画像が1枚", out)

    def test_boss_looks_for_pasted_layers_and_changed_screen_text(self):
        j = Job(self, supervise="on")
        j.through("images")
        j.do_images()
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)
        rev = json.loads((j.dir / "reviews" / "images.json").read_text(encoding="utf-8"))
        ask = next(q["q"] for q in rev["questions"] if q["id"] == "one_shot")
        self.assertIn("文字の箱や素材を四角く切り貼りした画像は差し戻す", ask)
        self.assertIn("made が pasted の画像は、paste_reason のとおり、生成でロゴ・画面が崩れたための例外か", ask)
        self.assertIn("元の画面と違う内容に変わっていないか", ask)
        self.assertIn("形や文字が崩れたロゴ", next(q["q"] for q in rev["questions"] if q["id"] == "logo"))
        self.assertIn("つづり・色・形が同じに見えれば合格（AIが描き直すので、ピクセル単位の一致は求めない）", next(q["q"] for q in rev["questions"] if q["id"] == "logo"))
        k = Job(self)
        k.through("images")
        self.assertIn("できた画像のロゴを公式のロゴと見比べる", run(["next", "--job", str(k.dir)])[1])


class DecorationTests(unittest.TestCase):
    """装飾の決まり：強調は3つだけ、リストは線で囲う、1つのH2に強調と囲み、外部リンクは新しいタブ、段落の途中で改行しない。"""

    JOB = {"site_url": "https://example.com", "floor_id": "floor-1", "keyword": "ケノン 口コミ"}
    BOXED = '<ul class="wp-block-list has-border -border01"><li><strong>価格は69,800円</strong></li><li>保証は3年</li></ul>'

    def test_emphasis_is_bold_or_red_bold_or_yellow_marker_bold(self):
        self.assertEqual(aj.decor_check(self.JOB, FINISHED), [])
        red = '<span class="swl-inline-color" style="color:#e60033">69,800円</span>'
        thin = aj.decor_check(self.JOB, FINISHED.replace("<strong>69,800円</strong>", red))
        self.assertTrue(any("太字になっていない所が1か所あります（「69,800円…」）" in e for e in thin), thin)
        for good in ("<strong>" + red + "</strong>", red.replace("69,800円", "<strong>69,800円</strong>"),
                     '<span class="swl-marker mark_yellow"><strong>69,800円</strong></span>', '<strong><span class="swl-marker mark_yellow">69,800円</span></strong>'):
            self.assertEqual(aj.decor_check(self.JOB, FINISHED.replace("<strong>69,800円</strong>", good)), [], good)
        other = aj.decor_check(self.JOB, FINISHED.replace("<strong>69,800円</strong>", '<strong><span class="swl-marker mark_blue">69,800円</span></strong>')
                               .replace("<strong>一番お得</strong>", '<strong><span style="color:#0066cc">一番お得</span></strong>'))
        self.assertTrue(any("黄色以外のマーカー1か所、赤以外の色文字1か所" in e for e in other), other)

    def test_lists_are_boxed_and_each_h2_has_emphasis_and_a_box(self):
        self.assertIn(self.BOXED, FINISHED)
        bare = aj.decor_check(self.JOB, FINISHED.replace(self.BOXED, self.BOXED.replace(" has-border -border01", "")))
        self.assertTrue(any("線で囲っていないリストが1個あります（リストは全部で2個）" in e for e in bare), bare)
        self.assertTrue(any(e.startswith("H2「ケノンの価格は公式ショップで") and "」：囲みがありません" in e for e in bare), bare)
        wrapped = '<div class="wp-block-group has-border-color" style="border-color:#cccccc;border-width:1px">' + self.BOXED.replace(" has-border -border01", "") + "</div>"
        self.assertEqual(aj.decor_check(self.JOB, FINISHED.replace(self.BOXED, wrapped)), [])
        flat = FINISHED.replace("<strong>69,800円</strong>", "69,800円").replace("<li><strong>価格は69,800円</strong></li>", "<li>価格は69,800円</li>")
        self.assertTrue(any(e.startswith("H2「ケノンの価格は公式ショップで") and "」：文字の強調がありません" in e for e in aj.decor_check(self.JOB, flat)))

    def test_external_links_open_in_a_new_tab_and_sentences_are_not_broken(self):
        same = aj.decor_check(self.JOB, FINISHED.replace(' target="_blank" rel="noopener"', ""))
        self.assertTrue(any("外部サイトへのリンク1本が、同じタブで開く設定です" in e for e in same), same)
        self.assertIn("<p>ケノンの価格は公式ショップで69,800円です。</p>", FINISHED)
        br = aj.decor_check(self.JOB, FINISHED.replace("<p>ケノンの価格は公式ショップで69,800円です。</p>", "<p>ケノンの価格は公式ショップで<br>69,800円です。</p>"))
        self.assertTrue(any("段落の途中の改行（br）が1か所あります" in e for e in br), br)

    def test_finish_stage_stops_an_article_that_breaks_the_decoration_rules(self):
        j = Job(self)
        j.through("finish")
        j.do_finish()
        j.put("article_finished.html", FINISHED.replace(self.BOXED, self.BOXED.replace(" has-border -border01", "")))
        code, out = j.submit()
        self.assertEqual(code, 1, out)
        self.assertIn("線で囲っていないリストが1個あります", out)
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("太字、赤文字＋太字、黄色マーカー＋太字の3つだけ", "注意事項は、背景が薄い黄色の囲みに入れる", "無理には使わない", "読者役のアイコンを左、教える案内役のアイコンを右"):
            self.assertIn(text, brief)

    def test_body_pictures_use_the_same_size_as_the_eyecatch(self):
        self.assertEqual((aj.HERO_SIZE, aj.BODY_SIZE), ((1200, 630), (1200, 630)))
        j = Job(self)
        j.through("images")
        self.assertIn("すべてのH2に1枚ずつ（1200×630）", run(["next", "--job", str(j.dir)])[1])

    def test_reader_balloon_is_left_and_guide_balloon_is_right_on_the_public_page(self):
        job = {"talk": {"reader": "ミナ", "guide": "コウ先生"}}
        page = '<div class="c-balloon -bln-{}"></div><div class="c-balloon -bln-{}"></div>'
        self.assertEqual(aj.balloon_sides(job, page.format("left", "right") * 2), [])
        self.assertTrue(aj.balloon_sides(job, page.format("right", "left")))
        self.assertEqual(aj.balloon_sides({}, page.format("right", "left")), [])


class WritingManualTests(unittest.TestCase):
    """ライティングマニュアル：調べて分かったことは言い切る。具体性・断定・比較・強調・根拠を確かめる。"""

    def test_vague_endings_are_counted_and_the_writer_is_told_the_five_points(self):
        firm = "".join(f"<p>ケノンの価格は公式ショップで69,800円です。保証は3年付くので、長く使う人ほど公式ショップが向いています（{i}）。</p>" for i in range(9))
        self.assertFalse([e for e in aj.prose_check("<h2>a</h2>" + firm, ["ケノン"])[0] if "あいまいな言い方" in e])
        soft = firm.replace("69,800円です。", "69,800円だと思います。", 3)
        errors = aj.prose_check("<h2>a</h2>" + soft, ["ケノン"])[0]
        self.assertTrue(any("あいまいな言い方が3文あります" in e and "言い切れない理由を同じ段落に書きます" in e for e in errors), errors)
        j = Job(self)
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for text in ("具体性…", "断定……", "比較……", "強調……", "根拠……", "家族や親しい友人に説明するつもりで書く", "していない体験は書かない"):
            self.assertIn(text, brief)


class BackTests(unittest.TestCase):
    """いまの工程の途中で、前の工程の成果物に誤りを見つけたときの戻し方（back）。"""
    REASON = "公式ページを開き直すと、解約の締切が「次回発送の10日前」ではなく「7日前」だった"

    def back(self, j, to="research", reason=None, run_id="maker-1"):
        return run(["back", "--job", str(j.dir), "--to", to, "--reason", reason or self.REASON, "--run-id", run_id])

    def test_back_returns_to_the_earlier_stage_and_keeps_the_pass_history(self):
        j = Job(self)
        j.through("write")
        self.assertIn("back --job", run(["next", "--job", str(j.dir)])[1])
        code, out = self.back(j)
        self.assertEqual(code, 0, out)
        self.assertIn("工程を戻しました", out)
        self.assertIn("合格の記録は消していません", out)
        self.assertIn("【やり直し】", out)
        self.assertIn("7日前", out)
        job = j.job
        self.assertEqual(job["stage"], "research")
        self.assertEqual([(p["stage"], p.get("superseded")) for p in job["passes"]], [("research", True)])
        self.assertEqual((job["events"][-1]["kind"], job["events"][-1]["stage"], job["events"][-1]["back"]), ("self_return", "write", "research"))
        self.assertEqual(job["backs"][0]["reason"], self.REASON)
        self.assertTrue((j.dir.parent / "progress.html").is_file())

    def test_returned_stage_does_not_pass_until_its_output_changes(self):
        j = Job(self)
        j.through("write")
        self.back(j)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("工程を戻した理由", out)
        self.assertIn("反映されていません", out)
        j.do_research(youtube=46)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        job = j.job
        self.assertEqual(job["stage"], "write")
        self.assertTrue(job["backs"][0]["cleared"])
        self.assertEqual([p.get("superseded", False) for p in job["passes"]], [True, False])
        self.assertNotIn("【やり直し】", run(["next", "--job", str(j.dir)])[1])

    def test_back_from_a_later_stage_voids_every_pass_from_the_target_on(self):
        j = Job(self)
        j.through("images")
        self.assertEqual(self.back(j, to="write", reason="本文の価格が、事実表の公式の価格（69,800円）と違っていた")[0], 0)
        job = j.job
        self.assertEqual(job["stage"], "write")
        self.assertEqual({p["stage"]: p.get("superseded", False) for p in job["passes"]}, {"research": False, "write": True, "finish": True})
        j.put("article.html", DRAFT.replace("3年付き、", "3年付きで、"))
        self.assertEqual(j.submit()[0], 0)
        code, out = j.submit()  # finish：本文が変わったのに、仕上げが前回のまま
        self.assertEqual(code, 1)
        self.assertIn("article.html", out)

    def test_back_is_refused_when_it_does_not_go_backwards_or_has_no_concrete_reason(self):
        j = Job(self)
        for to in ("research", "write"):
            with self.assertRaises(SystemExit):
                self.back(j, to=to)
        j.through("write")
        for kw in ({"to": "write"}, {"to": "finish"}, {"reason": "根拠が違った"}, {"run_id": " "}):
            with self.assertRaises(SystemExit):
                self.back(j, **kw)
        self.assertEqual(j.job["stage"], "write")
        self.assertNotIn("backs", j.job)
        run(["hold", "--job", str(j.dir), "--reason", "公式ページが開けず、締切を確かめられない"])
        with self.assertRaises(SystemExit):
            self.back(j)
        j = Job(self)
        j.through("publish")
        j.do_publish()
        self.assertEqual(j.submit()[0], 0)
        with self.assertRaises(SystemExit):
            self.back(j, to="write")

    def test_board_shows_redo_and_retro_counts_the_return(self):
        j = Job(self)
        j.through("write")
        self.assertEqual(aj.article_view(j.job, j.dir)["status"], "working")
        self.back(j)
        view = aj.article_view(j.job, j.dir)
        self.assertEqual(view["status"], "redo")
        self.assertEqual(next(x for x in view["steps"] if x["stage"] == "research")["returns"], 1)
        html = (j.dir.parent / "progress.html").read_text(encoding="utf-8")
        self.assertIn("前の工程の誤りを見つけて戻した", html)
        self.assertIn("7日前", html)
        data = json.loads(run(["retro", "--jobs-dir", j.tmp.name, "--json"])[1])
        self.assertEqual(data["counts"]["self_return"], 1)
        self.assertIn("担当が前の工程へ戻した", run(["retro", "--jobs-dir", j.tmp.name])[1])
        j.do_research(youtube=46)
        self.assertEqual(j.submit()[0], 0)
        self.assertEqual(aj.article_view(j.job, j.dir)["status"], "working")

    def test_supervisor_checks_the_corrected_output_again(self):
        j = Job(self, supervise="on")
        j.through("write")
        self.assertEqual(self.back(j, run_id="boss-1")[0], 0)
        j.do_research(youtube=46)
        code, out = j.submit("boss-1", "maker-1")
        self.assertEqual(code, 2, out)  # 直した根拠を、上司がもう一度自分で確かめる
        j.review("research")
        self.assertEqual(j.submit("boss-1", "maker-1")[0], 0)
        self.assertEqual(j.job["stage"], "write")


def backdate(job_dir, minutes):
    """作業票のできごとを、指定した分だけ前の時刻にする（時間の目安の表示を確かめるため）。"""
    path = Path(job_dir) / "job.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    shift = lambda v: (datetime.fromisoformat(v) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    for e in job.get("events", []):
        e["at"] = shift(e["at"])
    job["created_at"] = shift(job["created_at"])
    path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")


class PoolTests(unittest.TestCase):
    """標準の進め方：サブエージェントの枠は5つ。役割は工程で分け、仕事1つごとに新しいサブエージェントを立てる。運営Dot本体は配るだけ。"""

    def plan(self, jobs, sites, *extra):
        for name, kws in sites:
            args = ["plan", "--jobs-dir", jobs, "--floor", name, "--site", "https://example.com", "--daily", "2"]
            for kw in kws:
                args += ["--add", kw]
            run(args)
        if extra:
            run(["plan", "--jobs-dir", jobs] + list(extra))

    def starts(self, out):
        return [line.split("：")[0].strip() for line in out.splitlines() if " start --jobs-dir " in line]

    def at_stage(self, jobs, floor, kw, stage):
        # 旧台帳には現行の着手上限を超えた作業票も存在する。新規の start と分けて再現する。
        d = Path(jobs) / kw
        d.mkdir()
        job = dict(job_id=kw, keyword=kw, floor_id=floor, state="working", publish_mode="auto",
                   created_at=aj.now(), updated_at=aj.now(), passes=[], events=[])
        job["stage"] = stage
        (d / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        return d

    def test_new_articles_go_to_sites_that_have_none_in_progress(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan(tmp.name, [(n, [n + "1", n + "2"]) for n in "ABCDEF"])
        out = run(["today", "--jobs-dir", tmp.name])[1]
        self.assertIn("サブエージェントの枠は5つ（空いたらすぐ次を配る）", out)
        self.assertEqual(self.starts(out), ["A", "B", "C", "D", "E"])
        self.assertIn("記事ごとに調べる係（新しいサブエージェント）を立てて、同時に渡す", out)
        tmp2 = tempfile.TemporaryDirectory()
        self.addCleanup(tmp2.cleanup)
        self.plan(tmp2.name, [("A", ["A1", "A2", "A3"]), ("B", ["B1", "B2"]), ("C", ["C1"])], "--parallel", "4")
        run(["start", "--jobs-dir", tmp2.name, "--floor", "A", "--keyword", "A1", "--supervise", "off"])
        out = run(["today", "--jobs-dir", tmp2.name])[1]
        self.assertEqual(self.starts(out), ["B", "C", "A"])  # 枠は4つ。進行中のAは、BとCに配ったあとの余りの枠で2本目
        self.assertIn("順番に1本ずつ進めない", out)

    def test_the_site_with_the_fewest_articles_done_today_goes_first(self):
        j = Job(self)
        self.plan(j.tmp.name, [("floor-1", ["ケノン 口コミ", "K2"]), ("B", ["B1"])], "--parallel", "1")
        j.through(None)
        out = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertEqual(self.starts(out), ["B"])
        self.assertIn("サブエージェントの枠は1つ", out)

    def test_each_task_names_who_does_it_and_whether_it_uses_a_slot(self):
        wants = {"research": "［枠］調べる係（新しいサブエージェント）が実行する", "write": "［枠］書く係（新しいサブエージェント）が実行する",
                 "finish": "［枠］書く係が実行する（執筆を担当したサブエージェントに続けさせる。続けられなければ、新しい書く係",
                 "images": "［枠］撮る係（新しいサブエージェント）が、公式画面のスクリーンショットを先に撮る",
                 "draft": "［枠なし］WordPressの係＝新規チャットで下書き保存する（同じサイトでは1件ずつ", "inspect": "［枠］確かめる係（検品。担当とも上司とも別の、新しいサブエージェント）が実行する",
                 "publish": "［枠なし］WordPressの係＝新規チャットで公開する（1記事ずつ）"}
        for stage, want in wants.items():
            j = Job(self)
            j.through(stage)
            out = run(["status", "--open", "--jobs-dir", j.tmp.name])[1]
            self.assertIn(want, out, stage)
            self.assertIn("まだ受け取られていない（0分）", out)
            self.assertEqual("＋ ［枠］同時に、撮る係（新しいサブエージェント）が公式画面のスクリーンショットを撮る" in out, stage in ("write", "finish"), stage)
        j.put("images/shot-01.png", noisy_png(640, 360))  # publish まで進んだ記事ではなく、画像の工程で、もう撮ってある記事
        k = Job(self)
        k.through("images")
        k.put("images/shot-01.png", noisy_png(640, 360))
        out = run(["status", "--open", "--jobs-dir", k.tmp.name])[1]
        self.assertIn("［枠］画像の係（新しいサブエージェント）が実行する（受け取りの記録になる）", out)
        self.assertIn("--run-id <担当の実行ID>", out)
        self.assertNotIn("運営Dot本体の実行ID", out)
        n = Job(self, assets="no_official")  # 公式素材を使わないサイトでは、撮る仕事を出さない
        n.through("write")
        self.assertNotIn("撮る係", run(["status", "--open", "--jobs-dir", n.tmp.name])[1].split("担当の立て方")[0])

    def test_only_sub_agent_work_counts_against_the_slots(self):
        for stage, picks in (("publish", ["B"]), ("draft", ["B"]), ("inspect", []), ("research", [])):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            self.plan(tmp.name, [("A", ["A1", "A2"]), ("B", ["B1"])], "--parallel", "1")
            self.at_stage(tmp.name, "A", "A1", stage)
            out = run(["today", "--jobs-dir", tmp.name])[1]
            self.assertEqual(self.starts(out), picks, stage)
            if not picks:
                self.assertIn("2. 同時に進める上限に達しています。サブエージェントの枠が1つ空いたら（仕事が1つ終わった・保留にした）、ほかの担当を待たずに", out)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan(tmp.name, [("A", ["A1", "A2", "A3", "A4"]), ("B", ["B1"])], "--parallel", "2")
        d = self.at_stage(tmp.name, "A", "A1", "write")   # 書く係（1枠）と、同時に撮る係（1枠）で、2枠とも使う
        self.assertEqual(self.starts(run(["today", "--jobs-dir", tmp.name])[1]), [])
        job = json.loads((d / "job.json").read_text(encoding="utf-8"))
        job["sides"] = {"shots": {"at": job["created_at"], "run_id": "cam-1", "files": []}}
        (d / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.starts(run(["today", "--jobs-dir", tmp.name])[1]), ["B"])
        for kw in ("A2", "A3", "A4"):                        # 公開の接続を待つだけの記事は、制作枠に数えない（ほかの記事を進める）
            self.at_stage(tmp.name, "A", kw, "publish")
        out = run(["today", "--jobs-dir", tmp.name])[1]
        self.assertEqual(self.starts(out), ["B"])
        self.assertIn("接続・障害の解決を待っている記事（制作枠には数えず、ほかの記事を進める。サイトごとに5本まで）", out)
        self.assertIn("A 3本", out)
        self.assertNotIn("サイト別の新規着手上限", out)
        run(["plan", "--jobs-dir", tmp.name, "--floor", "A", "--add", "A5", "--add", "A6", "--add", "A7"])
        self.assertIn("A", self.starts(run(["today", "--jobs-dir", tmp.name, "--parallel", "5"])[1]))    # 待ちが3本あっても、新しい記事は始められる
        for kw in ("A5", "A6"):                              # ためてよいのは5本まで。超えたら、解決が先
            self.at_stage(tmp.name, "A", kw, "publish")
        out = run(["today", "--jobs-dir", tmp.name, "--parallel", "5"])[1]
        self.assertIn("A 5本（上限。新しい記事は、解決してから）", out)
        self.assertNotIn("A", self.starts(out))
        with self.assertRaises(SystemExit) as stop:
            run(["start", "--jobs-dir", tmp.name, "--floor", "A", "--keyword", "A7"])
        self.assertIn("接続や障害の解決を待つ記事が5本たまっています", str(stop.exception))

    def test_articles_nearer_the_end_are_listed_first(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan(tmp.name, [("A", ["A1", "A2", "A3"])])
        for kw, stage in (("A1", "research"), ("A2", "inspect"), ("A3", "write")):
            self.at_stage(tmp.name, "A", kw, stage)
        out = run(["today", "--jobs-dir", tmp.name])[1]
        self.assertLess(out.index("｜A2｜"), out.index("｜A3｜"))
        self.assertLess(out.index("｜A3｜"), out.index("｜A1｜"))

    def test_a_camera_agent_takes_the_official_screens_while_the_writer_writes(self):
        j = Job(self)
        with self.assertRaises(SystemExit):   # リサーチが合格する前は、撮るページが決まっていない
            run(["shots", "--job", str(j.dir), "--run-id", "cam-1"])
        j.through("write")
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--model", "GPT-6.3 Astra・Extra High"])
        self.assertEqual(code, 0)
        self.assertIn("ページの拡大を250〜300%にして、画面をそのまま撮る（表示の幅＝ウィンドウ幅÷拡大率。画像はウィンドウ幅のまま）", out)   # 倍率を指定できないブラウザでの撮り方
        self.assertIn(f"次のコマンドで保存する：python3 {ROOT / 'scripts' / 'header_shot.py'} --url '<公式ページのURL>' --out {j.dir}/images/shot-header", out)
        for word in ("スクリーンショット（撮る係）", "書く係の執筆と同時に進める仕事。本文は書かない・読まない", "https://example.com/official", "アイキャッチに使う1枚",
                     "情報を渡さない側を選ぶ", "ロボット確認（CAPTCHA）が出たページは、回避しない", "1ページに10分以上かけない", f"shots --job {j.dir} --run-id cam-1 --submit"):
            self.assertIn(word, out)
        self.assertTrue(json.loads((j.dir / "shots.json").read_text(encoding="utf-8"))["is_template"])
        self.assertIn("受け取りから0分（目安25分）", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--submit"])
        self.assertEqual(code, 1)
        j.put("images/shot-01.png", png(120, 90, 5))
        j.put("shots.json", {"is_template": False, "shots": [{"file": "images/shot-01.png", "source_url": "https://example.com/official", "shows": "ケノンの価格が載っている公式ショップの画面"}]})
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--submit"])
        self.assertEqual(code, 1)
        self.assertIn("小さすぎます", out)
        j.put("images/shot-01.png", noisy_png(640, 360))
        view = aj.article_view(j.job, j.dir)
        self.assertEqual((view["status"], view["phase"]), ("working", "waiting"))  # 撮る係のファイルは、書く係の着手に数えない
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--submit"])
        self.assertEqual(code, 0, out)
        self.assertIn("スクリーンショット：1枚そろいました", out)
        job = j.job
        self.assertEqual(job["sides"]["shots"]["files"], ["images/shot-01.png"])
        self.assertEqual(job["stage"], "write")
        self.assertNotIn("撮る係（新しいサブエージェント）が公式画面", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])
        self.assertIn("スクリーンショット：そろった", (j.dir.parent / "progress.html").read_text(encoding="utf-8"))
        j.do_write()
        self.assertEqual(j.submit()[0], 0)
        j.do_finish()
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("撮る係が撮ったスクリーンショット（shots.json と images/shot-*.png）があれば、それを使う", out)
        images = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))   # 画像の工程のひな形に、撮ったものが入っている
        self.assertEqual((images["screenshots"][0]["file"], images["screenshots"][0]["source_url"], images["hero"]["inputs"]),
                         ("images/shot-01.png", "https://example.com/official", ["images/shot-01.png"]))
        self.assertIn("［枠］画像の係（新しいサブエージェント）が実行する", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])

    def test_a_camera_without_a_browser_hands_in_the_official_pictures_it_saved(self):
        """ブラウザを起動できない実行環境でも、curl で保存した公式の画像の原本を、撮ったものとして提出できる（0枚で終わらせない）。"""
        j = Job(self)
        j.through("write")
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1"])
        self.assertEqual(code, 0)
        for word in ("ブラウザを起動できない・ページを開けないとき（実行ファイルがない、ERR_EMPTY_RESPONSE、タイムアウト）", "画面のスクリーンショットでなくてよい",
                     "保存できた原本があるのに、0枚で終わらせない", "保存した原本は、.jpg・.webp のままでよい"):
            self.assertIn(word, out)
        import os, struct
        original = b"\xff\xd8\xff\xc0\x00\x11\x08" + struct.pack(">HH", 450, 800) + os.urandom(20000)   # 公式ページから保存した商品写真（JPEG）
        j.put("images/shot-01.jpg", original)
        j.put("shots.json", {"is_template": False, "shots": [{"file": "images/shot-01.jpg", "source_url": "https://example.com/official", "shows": "公式ページに載っている商品の写真（原本を保存）"}]})
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--submit"])
        self.assertEqual(code, 0, out)
        self.assertEqual(j.job["sides"]["shots"]["files"], ["images/shot-01.jpg"])

    def test_a_camera_left_for_hours_is_replaced_without_naming_it(self):
        j = Job(self)
        j.through("write")
        run(["shots", "--job", str(j.dir), "--run-id", "cam-1"])
        job = j.job
        long_ago = (datetime.now(timezone.utc) - timedelta(minutes=aj.AUTO_TAKEOVER + 30)).isoformat()
        for event in job["events"]:
            if event.get("kind") == "side_take":
                event["at"] = long_ago
        aj.write_json(j.dir / "job.json", job)
        with self.assertRaises(SystemExit):     # ひな形を置いたばかり＝保存が動いている。まだ引き継がない
            run(["shots", "--job", str(j.dir), "--run-id", "cam-2"])
        import os
        quiet = (datetime.now() - timedelta(minutes=aj.QUIET_MINUTES + 5)).timestamp()
        os.utime(j.dir / "shots.json", (quiet, quiet))
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-2"])
        self.assertEqual(code, 0, out)
        self.assertEqual(aj.current_take(j.job, "shots")["run_id"], "cam-2")

    def test_screens_that_cannot_be_taken_are_recorded_and_the_work_goes_on(self):
        j = Job(self)
        j.through("write")
        run(["shots", "--job", str(j.dir), "--run-id", "cam-1"])
        j.put("shots.json", {"is_template": False, "shots": [], "shortfall": {"reason": "公式ページがロボット確認を出し、画面を開けなかった", "tried": []}})
        self.assertEqual(run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--submit"])[0], 1)
        j.put("shots.json", {"is_template": False, "shots": [], "shortfall": {"reason": "公式ページがロボット確認を出し、画面を開けなかった", "tried": ["通常の表示で開く", "スマホ表示で開く"]}})
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--submit"])
        self.assertEqual(code, 0, out)
        self.assertIn("スクリーンショットは撮れませんでした（理由を記録）", out)
        j.do_write()
        j.submit()
        j.do_finish()
        j.submit()
        images = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        self.assertEqual((images["screenshots"], images["screenshot_shortfall"]["reason"]), ([], "公式ページがロボット確認を出し、画面を開けなかった"))
        n = Job(self, assets="no_official")
        n.through("write")
        self.assertIn("スクリーンショットは撮りません", run(["shots", "--job", str(n.dir), "--run-id", "cam-1"])[1])

    def test_a_fresh_checker_reviews_what_the_worker_passed_through_the_machine_check(self):
        j = Job(self, supervise="on")
        self.assertEqual(j.submit("maker-1")[0], 1)   # 担当が自分で実行する。不合格の文面は、担当がそのまま読む
        j.do_research()
        code, out = j.submit("maker-1")
        self.assertEqual(code, 2, out)
        self.assertIn("担当へ：ここで手を止め、運営Dot本体へ「上司の確認待ち」と返す。この先は、確かめる係（担当とは別の、新しいサブエージェント）の仕事", out)
        out = run(["status", "--open", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("［枠］確かめる係（担当とは別の、新しいサブエージェント）が確かめる：", out)
        self.assertIn(f"submit --job {j.dir} --run-id <確かめる係の実行ID> --worker-id <担当の実行ID>", out)
        self.assertIn("まだ受け取られていない（0分）", out)
        self.assertEqual(j.submit("checker-9", "maker-1")[0], 2)   # 確かめる係が実行すると、確かめる対象が出て、受け取りが記録される
        self.assertEqual((j.job["events"][-1]["kind"], j.job["events"][-1].get("role"), j.job["events"][-1]["run_id"]), ("take", "supervisor", "checker-9"))
        self.assertIn("受け取りから0分（目安20分）", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])
        self.assertEqual(j.submit("checker-9", "maker-1")[0], 2)
        self.assertEqual(sum(1 for e in j.job["events"] if e.get("role") == "supervisor"), 1)
        j.review("research", run_id="checker-9")
        code, out = j.submit("checker-9", "maker-1")
        self.assertEqual(code, 0, out)
        job = j.job
        self.assertEqual((job["stage"], job["passes"][0]["supervisor"]["mode"], job["passes"][0]["supervisor"]["worker_run_id"]), ("write", "separate", "maker-1"))

    def test_a_task_past_its_time_is_flagged_so_a_new_agent_can_pick_it_up(self):
        j = Job(self)
        backdate(j.dir, 15)
        self.assertIn("まだ受け取られていない（15分）。渡したつもりで届いていない。担当を立てて、上のコマンドを実行させる", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])
        run(["next", "--job", str(j.dir), "--run-id", "maker-1"])
        self.assertIn("受け取りから0分（目安60分）", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])
        backdate(j.dir, 70)
        out = run(["status", "--open", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("受け取りから70分。目安の60分を超えています：実行がまだ動いているかを確かめ、停止と保存物・投稿の状態を確認できた場合だけ、前担当を指定して引き継ぐ", out)

    def test_pictures_go_to_a_sub_agent_and_wordpress_is_done_in_a_new_chat_outside_the_slots(self):
        j = Job(self, supervise="on")
        j.through("images")
        out = run(["next", "--job", str(j.dir)])[1]
        for word in ("【運営Dot本体がすること】この工程は、画像の係（新しいサブエージェント）に任せる", "作業票の場所と実行IDを渡し、担当自身に next を実行させる（受け取りの記録になる）",
                     "運営Dot本体は、画像を作らない・抱えない", "渡したら待たずに、ほかの仕事を配る", "同じサイトの記事でも、枠が空いていれば、画像を同時に進めてよい",
                     "【画像の係がすること】画像1枚ごとに", "1回の指示で1枚まるごと生成し、ファイルを保存する", "文字・数字・ロゴが崩れていないかを確かめてから、自分で submit する",
                     "サブエージェントが画像を生成できない環境だけ、運営Dot本体が新規チャットで生成し、ファイルをこの作業票に保存する（待たない・止めない）",
                     "確かめる係（担当とは別の、新しいサブエージェント）を立てて実行させる"):
            self.assertIn(word, out)
        self.assertNotIn("運営Dot本体が、新規チャットで行う（サブエージェントの枠は使わない）", out)
        for word in ("担当に渡す仕事は、この工程の submit が合格するまで（時間の目安40分）", "「素材の確認まで」「保存まで」と区切って渡さない",
                     "提出の前に担当が返ってきたら、時間を待たずに続きをさせる", "--prev-ended <返ってきた理由>",
                     "【担当へ】この仕事は、下の submit が合格するまでが1つ（時間の目安40分）。途中で区切って返さない",
                     "つまずいたら、その場で決めて進む（ここで終えない・候補のまま返さない）", "まだ違えば、本物のロゴを貼る（pasted）か、その見出しを型1（公式の画像そのまま）にして提出する",
                     "参照にない人物・キャラクターが入った → その見出しは生成をやめて、型1にする", "公式の画像が400KBを超える → 不採用にしない。寸法はそのまま、WebPかJPEGで保存し直して使う",
                     "ページの拡大（Ctrl と +）を250〜300%にして、画面をそのまま撮る", "css_width には、ウィンドウ幅÷拡大率を書く。撮った画像を、あとから引き伸ばさない"):
            self.assertIn(word, out)
        r = Job(self, supervise="on")                                   # ほかの工程でも、担当の仕事は提出の合格まで
        out = run(["next", "--job", str(r.dir)])[1]
        self.assertIn("担当に渡す仕事は、この工程の submit が合格するまで（時間の目安60分）", out)
        self.assertIn("【担当へ】この仕事は、下の submit が合格するまでが1つ", out)
        k = Job(self, supervise="on")
        k.through("draft")
        out = run(["next", "--job", str(k.dir)])[1]
        for word in ("【運営Dot本体がすること】この工程は、WordPressの接続を使える新規チャットに任せる（サブエージェントの枠は使わない）", "同じサイトでは1件ずつ行う（同じ投稿を2人が同時に触らない）",
                     "担当が自分で実行する（機械の検査）", "運営Dot本体へ「下書き保存まで終わった。検品待ち」と返す", "確かめる係（検品。担当とも上司とも別の、新しいサブエージェント）を立てる"):
            self.assertIn(word, out)
        self.assertNotIn("上司の確認待ち", out)
        f = Job(self, supervise="on")
        f.through("finish")
        self.assertIn("書く係に任せる（執筆を担当したサブエージェントに続けさせる。続けられなければ、新しい書く係を立てる）", run(["next", "--job", str(f.dir)])[1])

    def test_many_agents_can_write_the_shared_files_at_the_same_time(self):
        import threading
        j = Job(self)
        base, errors = Path(j.tmp.name), []
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--daily", "1", "--add", "K2"])

        def work(n):
            try:
                for i in range(12):
                    aj.write_json(base / "shared.json", {"writer": n, "turn": i, "pad": "あ" * 4000})
                    if not aj.write_board(base).startswith("進行ボード："):
                        errors.append("board")
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))
        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(json.loads((base / "shared.json").read_text(encoding="utf-8"))["pad"]), 4000)
        self.assertIn("articles", json.loads((base / "progress.json").read_text(encoding="utf-8"))["totals"])
        self.assertEqual([p.name for p in base.rglob("*.tmp")], [])
        procs = [subprocess.Popen([sys.executable, "-B", str(Path(aj.__file__)), "board", "--jobs-dir", str(base)], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(6)]
        results = [(p.wait(), p.communicate()[0].decode("utf-8")) for p in procs]
        self.assertTrue(all(code == 0 and "更新済み" in out for code, out in results), results)
        self.assertEqual([p.name for p in base.rglob("*.tmp")], [])


class PoolSetupTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, aj, "fetch_public", aj.fetch_public)
        aj.fetch_public = FakeSite()

    def test_new_chats_and_the_pool_size_are_checked_once_but_do_not_block_the_start(self):
        j = Job(self)
        base = j.tmp.name
        doctor = lambda *extra: run(["doctor", "--jobs-dir", base, "--floor", "floor-1", *extra])
        out = doctor()[1]
        for line in ("△ サブエージェントを、枠の数だけ同時に起動できた", "△ 新規チャットで画像を1枚生成し、ファイルとして受け取れた", "△ 新規チャットから、WordPressの接続で下書きを保存できた",
                     "まだ確かめていない（始められる）", "できなければ、その作業は空いた枠のサブエージェントに任せる"):
            self.assertIn(line, out)
        out = doctor("--confirm", "newchat_image", "--note", "新規チャットで1枚生成し、作業票のフォルダに保存できた")[1]
        self.assertIn("○ 新規チャットで画像を1枚生成し、ファイルとして受け取れた", out)


class OwnerFeedbackTests(unittest.TestCase):
    """本人の指摘：すべてのH2にメインの商標ワードを入れる。吹き出しの中に、名前やコロンを入れない。決まりで答えが出ていることを、本人待ちにしない。"""

    def test_every_h2_carries_the_main_trademark_word(self):
        j = Job(self)
        out = j.out
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("すべてのH2に、メインの商標ワード（research.json の main_term）を入れる。まとめ・よくある質問のH2も同じ", brief)
        self.assertIn("よくある質問だけのH2（「〇〇のよくある質問」。〇〇はメインの商標ワード）", brief)
        j.do_write()
        j.put("article.html", DRAFT.replace(">ケノンのよくある質問<", ">よくある質問<").replace(">ケノンの価格まとめ<", ">まとめ<"))
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("メインの商標ワード「ケノン」が入っていないH2が2本あります（よくある質問／まとめ）", out)
        self.assertIn("「よくある質問」→「ケノンのよくある質問」", out)
        j.put("article.html", DRAFT)
        self.assertEqual(j.submit()[0], 0)
        # 表記のゆれ（全角・空白・大文字小文字）と、リサーチで決めた正式名称・通称は、同じ語として読む
        job = {"keyword": "H2 ONEST 解約"}
        j.put("research.json", {"main_term": "H2 ONEST", "official_names": ["H2 ONEST", "エイチツーオネスト"]})
        self.assertEqual(aj.main_terms(job, j.dir), ["H2 ONEST", "エイチツーオネスト"])
        ok = "<h2>Ｈ２ＯＮＥＳＴの解約は電話かLINE</h2><h2>エイチツーオネストのよくある質問</h2><h2>h2 onestの解約まとめ</h2>"
        self.assertEqual(aj.brand_h2_check(job, j.dir, ok), [])
        self.assertIn("入っていないH2が1本", aj.brand_h2_check(job, j.dir, ok + "<h2>公式通販の解約は10日前まで</h2>")[0])
        # 記録のない古い作業票は、キーワードに入っている正式名称を使う。商標のないキーワードは、理由を書けば対象外
        j.put("research.json", {"official_names": ["薬用ドクターデオドラント〈医薬部外品〉", "ドクターデオドラント"]})
        self.assertEqual(aj.main_terms({"keyword": "ドクターデオドラント 解約"}, j.dir)[0], "ドクターデオドラント")
        j.put("research.json", {"main_term": "", "main_term_none": "商標のない一般的な疑問のキーワードのため", "official_names": ["コンビニ"]})
        self.assertEqual(aj.brand_h2_check({"keyword": "コンビニ スイーツ 入荷 時間"}, j.dir, "<h2>入荷は深夜と昼前</h2>"), [])

    def test_research_decides_the_main_trademark_word_from_the_keyword(self):
        j = Job(self)
        self.assertIn('"main_term": ""', (j.dir / "research.json").read_text(encoding="utf-8"))
        j.do_research()
        data = research()
        data.pop("main_term")
        j.put("research.json", data)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("main_term に、この記事のメインの商標ワード", out)
        j.put("research.json", dict(data, main_term="脱毛器"))
        self.assertIn("main_term「脱毛器」が、キーワード「ケノン 口コミ」に入っていません", j.submit()[1])
        j.put("research.json", dict(data, main_term="ケノン"))
        self.assertEqual(j.submit()[0], 0)

    def test_the_boss_checks_that_the_trademark_reads_naturally_in_the_headings(self):
        j = Job(self, supervise="on")
        j.through("write")
        j.do_write()
        j.submit("maker-1")
        rev = json.loads((j.dir / "reviews" / "write.json").read_text(encoding="utf-8"))
        q = next(x["q"] for x in rev["questions"] if x["id"] == "headings")
        self.assertIn("すべてのH2（まとめ・よくある質問も）にメインの商標ワードが入り", q)
        self.assertNotIn("無理に頭へ付けた", q)

    def test_balloons_hold_only_the_spoken_words_without_a_name_or_colon(self):
        for bad in ("ミナ：アプリで調べることできる？", "【ミナ】アプリで調べることできる？", "ミナ: アプリで調べることできる？"):
            self.assertTrue(aj.SPEAKER_LEAD.match(bad), bad)
        for good in ("アプリで調べることできる？", "できますよ！受付は10:30からなので、朝のうちに見ておくと安心ですよ。", "「定期便」って書いてあるけど、これって解約できる？"):
            self.assertFalse(aj.SPEAKER_LEAD.match(good), good)
        j = TalkJob(self)
        j.through("write")
        self.assertIn("吹き出しの中には、話す言葉だけを書く。「ミナ：」「コウ先生：」のような名前・コロン・【名前】を入れない", run(["next", "--job", str(j.dir)])[1])
        named = TALK.replace("<p>ケノンって", "<p>ミナ：ケノンって").replace("<p>公式ショップが一番", "<p>コウ先生：公式ショップが一番")
        code, out = j.write(TalkTests().with_talk(talk=named), [TalkTests.ROW])
        self.assertEqual(code, 1)
        self.assertIn("吹き出しの中に、話す人の名前やコロンが入っています（ミナ：ケノンって", out)
        self.assertIn("「ミナ：」「コウ先生：」のような名前・コロン・【名前】は入れません", out)
        code, out = j.write(TalkTests().with_talk(), [dict(TalkTests.ROW, reader="ミナ：" + TalkTests.ROW["reader"])])   # 記録のほうに名前を書いても同じ
        self.assertEqual(code, 1)
        self.assertIn("話す人の名前やコロンが入っています", out)
        self.assertEqual(j.write(TalkTests().with_talk(), [TalkTests.ROW])[0], 0)

    def test_matters_already_settled_by_the_rules_are_not_left_waiting_for_the_owner(self):
        j = Job(self)
        j.through("images")
        for reason in ("使える公式素材の指定か、記事ごとのオリジナル図解の許可が必要", "掲載・加工できる公式素材の指定か、この1本だけ図解にする判断待ち", "縦画像で案内が欠けた。横長1200×630で作り直す判断待ち"):
            with self.assertRaises(SystemExit) as stop:
                run(["hold", "--job", str(j.dir), "--kind", "owner", "--reason", reason])
            self.assertIn("この理由では、本人待ちにできません（決まりで答えが出ています）", str(stop.exception))
            self.assertIn("公式の画像をそのまま載せるか、本物のロゴを貼り付けて進めます", str(stop.exception))
        self.assertNotEqual(j.job["state"], "held")
        # 本人にしかできないことは、これまでどおり本人待ちにできる
        self.assertEqual(run(["hold", "--job", str(j.dir), "--kind", "owner", "--reason", "WordPressの接続が切れていて、本人の再ログインが必要"])[0], 0)
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--daily", "1", "--add", "K2"])
        out = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("本人待ちの保留：1件", out)
        self.assertNotIn("決まりで答えが出ています", out)
        # 既存の本人待ちを理由の文字列だけで解除しない
        job = j.job
        job["hold_reason"] = "使える公式素材の指定か、記事ごとのオリジナル図解の許可が必要"
        (j.dir / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        out = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertNotIn("いま resume して進めます", out)
        self.assertNotIn(f"resume --job {j.dir}", out)
        self.assertIn("本人待ちの保留：1件", out)

    def test_pictures_that_cannot_match_the_official_material_never_fall_back_to_text_only(self):
        """ロゴ・画面が生成で崩れても、文字とアイコンだけの画像には逃げない。公式の画像をそのまま載せるか、本物を貼り付けて進む（本人の指示）。"""
        j = Job(self, supervise="on")
        j.through("images")
        brief = run(["next", "--job", str(j.dir)])[1]
        for word in ("【オーナー最優先ルール】", "文字とアイコンだけの画像は作らない", "つづり・色・形が同じに見えれば合格（AIが描き直すので、ピクセル単位では一致しない。一致は求めない）",
                     "崩れの作り直しは1回まで。まだ崩れるとき（作り直さずに、すぐでもよい）は、文字だけの画像にせず、次のどちらかに切り替えて提出する",
                     "「切り替えの候補」のまま止めない・保留にしない", "上司・検品の差し戻し（文字が小さい・構図・内容の誤り）を直すための作り直しは、別に行う",
                     "made を pasted、paste_reason に崩れた内容", "plain（公式の素材を外した形）は使えない",
                     "キャラクター・実在の人物が写った公式の画像も、加工せず、そのまま載せてよい", "people を true と書き、画像生成の素材には渡さない",
                     "プレスリリース（PR TIMESなど）／公式アプリのストアページ"):
            self.assertIn(word, brief)
        # 素材が合わないことを理由にした保留は、種類を問わず受け付けない。道具が使えないときは保留にできる
        for reason in ("公式素材を実参照した6点で各2回生成したが、独自の表示が公式と一致しない", "新規チャットで見本2点・元フルショットを添付し各2回、計10候補。公式のロゴが再現できない"):
            with self.assertRaises(SystemExit) as stop:
                run(["hold", "--job", str(j.dir), "--reason", reason])
            self.assertIn("この理由では、保留にできません。画像の工程は、素材が合わないことを理由に保留にしません", str(stop.exception))
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        # 公式の素材を外した形（plain）は、理由があっても通らない
        data["hero"]["inputs"] = []
        data["hero"]["plain"] = "2回生成しても、公式の画面の文字が別の内容に変わったため"
        j.put("images.json", data)
        code, out = j.submit("maker-1")
        self.assertEqual(code, 1)
        self.assertIn("アイキャッチ：plain（公式の写真・ロゴ・画面を外した形）は、使えなくなりました", out)
        self.assertIn("公式の素材（screenshots か materials に書いたファイル）を inputs に入れていない画像が1枚あります（アイキャッチ）", out)
        # 崩れたときは、本物を貼り付ける（理由つきの例外）か、その見出しを公式の画像そのままにする
        del data["hero"]["plain"]
        data["hero"].update(made="pasted", inputs=["images/shot-01.png"])
        j.put("images.json", data)
        self.assertIn("paste_reason に、生成で何がどう崩れたかを15字以上で書いてください", j.submit("maker-1")[1])
        data["hero"]["paste_reason"] = "2回生成しても、公式の画面の料金の数字が別の数字に変わったため"
        j.put("images/official-kv.png", noisy_png(700, 400))
        data["body"][0] = {"h2": data["body"][0]["h2"], "file": "images/official-kv.png", "made": "official", "source_url": "https://prtimes.jp/main/html/rd/p/000000001.000012345.html",
                           "kind": "visual", "people": True, "alt": "ケノン公式のプレスリリースのキービジュアル。価格は69,800円"}
        j.put("images.json", data)
        code, out = j.submit("maker-1")
        self.assertEqual(code, 2, out)
        self.assertIn("公式の絵2枚を、本文にそのまま掲載", " ".join(aj.check_images(j.job, j.dir)[1]))
        rev = json.loads((j.dir / "reviews" / "images.json").read_text(encoding="utf-8"))
        logo = next(q["q"] for q in rev["questions"] if q["id"] == "logo")
        self.assertIn("崩れの作り直しは1枚につき1回まで。まだ崩れるなら、その見出しを公式の画像そのまま（made を official）にするか、本物のロゴを貼り付けさせる", logo)
        self.assertIn("キャラクターや実在の人物を、AIが描いた画像は差し戻す（公式の画像を、そのまま載せるのはよい）", next(q["q"] for q in rev["questions"] if q["id"] == "one_shot"))
        self.assertEqual(run(["hold", "--job", str(j.dir), "--reason", "画像生成の道具がエラーで、ファイルを保存できない。別の方法も試した"])[0], 0)
        # 3.6.0までに画像の工程で保留にしてあった分は、today が「いま再開する」と出す
        job = j.job
        job["hold_reason"] = "公式素材を実参照した6点で各2回生成、独自の表示が一致しない"
        (j.dir / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        run(["plan", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--daily", "1", "--add", "K2"])
        out = run(["today", "--jobs-dir", j.tmp.name])[1]
        self.assertIn("保留のうち1件は、決まりで答えが出ています", out)
        self.assertIn("その見出しを公式の画像そのまま（made を official）にするか", out)
        self.assertIn(f"resume --job {j.dir}", out)

    def test_official_pictures_with_characters_are_shown_as_they_are_and_never_redrawn(self):
        """キャラクター・人物が写った公式の画像は、そのまま載せる。画像生成に渡すと描き直されるので、渡した画像は通さない。"""
        j = Job(self)
        j.through("images")
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        j.put("images.json", dict(data, screenshots=[dict(SHOTS[0], people=True)]))
        out = j.submit()[1]
        self.assertIn("キャラクター・実在の人物が写った素材（people が true）を、画像生成に渡した画像が3枚あります", out)
        self.assertIn("AIに描き直させず、その公式の画像を、そのまま載せてください", out)
        # 写真・キービジュアルは、スマホ幅の撮り方（css_width）を求めない。中継が公式のURLから直接取り込んだ画像は、ファイルがなくてよい
        j.put("images/kv.png", noisy_png(1000, 560))
        j.put("images/logo.png", noisy_png(300, 90))
        made = dict(AI_MADE, inputs=["images/logo.png"])
        shots = [{"file": "images/kv.png", "source_url": "https://kenon.example.org/news/", "show": "as_is", "kind": "visual", "people": True, "h2": "ケノンの価格は公式ショップで69,800円", "alt": "ケノン公式のキャンペーンのキービジュアル"},
                 {"file": "", "relay": {"media_id": 812, "width": 1280, "height": 720}, "source_url": "https://prtimes.jp/i/12345/1/resize/d12345-1-abc.jpg", "show": "as_is", "kind": "photo",
                  "h2": "ケノンの価格まとめ", "alt": "ケノン公式のプレスリリースの商品写真"}]
        ok = dict(data, screenshots=shots, materials=[{"file": "images/logo.png", "kind": "logo", "source_url": "https://kenon.example.org/", "via": "screenshot"}],
                  hero=dict(made, file="images/hero.png", alt="ケノンの口コミ"), body=[dict(b, inputs=["images/logo.png"]) for b in data["body"]])
        ok.pop("as_is_skip")
        j.put("images.json", ok)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("公式の絵2枚を、本文にそのまま掲載", out)
        # 文章の切り抜きは1枚まで。通販サイトの画像は、そのまま載せる画像にも使えない
        k = Job(self)
        k.through("images")
        k.do_images()
        k.put("images/shot-02.png", noisy_png(780, 520))
        crops = [dict(SHOTS[0], kind="text"), dict(SHOTS[0], file="images/shot-02.png", kind="text", h2="ケノンの価格まとめ")]
        k.put("images.json", dict(data, screenshots=crops))
        self.assertIn("文章を切り抜いたスクリーンショット（kind が text）を、本文に2枚載せる指定になっています", k.submit()[1])
        k.put("images.json", dict(data, body=[dict(h2=data["body"][0]["h2"], file="images/shot-02.png", made="official", source_url="https://www.amazon.co.jp/dp/B000000000", kind="photo", alt="ケノンの商品写真。価格は69,800円")] + data["body"][1:]))
        self.assertIn("Amazonのページから取った画像は使えません", k.submit()[1])

    def test_the_draft_is_saved_by_whoever_can_carry_the_pictures_without_waiting(self):
        j = Job(self, supervise="on")
        j.through("draft")
        out = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("下書き保存は、画像ファイルを渡せる実行で行う。新規チャットに画像を渡せない・接続を使えないときは、待たずに", out)
        self.assertIn("「画像つきで入稿できる接続を待つ」という理由で止めない", out)
        # 本人がいない実行で、サブエージェントのWordPress操作に承認の確認が出て、期限切れまで待っていた。待たずに、通る経路へ切り替える
        for word in ("承認の確認が出たとき：本人がいない実行で、WordPressの操作にツールの承認", "承認を待たない", "中継の接続が登録されていればそれ",
                     "この作業票だけ hold --kind owner で保留にし", "結果を確かめる前にやり直さない"):
            self.assertIn(word, out)
        self.assertIn("新規チャットに画像を渡せないときは、待たずに運営Dot本体が行う", run(["status", "--open", "--jobs-dir", j.tmp.name])[1])

    def test_listed_voices_and_search_results_must_actually_be_opened_even_when_the_target_is_missed(self):
        j = Job(self)
        j.do_research()
        data = research(youtube=8, chiebukuro=42)
        data["youtube"]["deep"] = []
        data["youtube"]["shortfall"] = {"reason": "商品名の動画が少なく、関係する動画が8本しかなかった", "tried": ["商品名で検索", "商品名＋解約で検索"],
                                        "searches": [{"query": "ケノン", "found": 8}, {"query": "ケノン 口コミ", "found": 5}, {"query": "ケノン レビュー", "found": 3}]}
        j.put("research.json", data)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("一覧が8件あるのに、深く読んだものが0件です。目標に届かないときでも、一覧にあるものは少なくとも3件、中身を開いて読んでください", out)
        self.assertIn("概要欄・字幕・コメントのどれも読めない動画（ログインを求められて見られない場合も）は、deep に url・opened を true・note（何が読めなかったか）を書きます", out)
        self.assertIn("開いた動画が3件あれば、それで進めます", out)
        # 動画が4本あり、読める中身があったのは2本だけ。開いたが読めなかった動画も「開いた」に数える（ないものは読めない）
        four = research(youtube=4, chiebukuro=42)
        four["youtube"]["shortfall"] = dict(data["youtube"]["shortfall"], searches=[{"query": "ケノン", "found": 4}, {"query": "ケノン 口コミ", "found": 2}, {"query": "ケノン レビュー", "found": 1}])
        listed = four["youtube"]["listed"]
        read = four["youtube"]["deep"][:2]
        nothing = [{"url": y["url"], "opened": True, "transcript": False, "comments": 0, "note": "概要欄・字幕なし。コメントは取得できなかった"} for y in listed[2:]]
        four["youtube"]["deep"] = read
        j.put("research.json", four)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("一覧が4件あるのに、深く読んだものが2件です", out)
        four["youtube"]["deep"] = read + [dict(nothing[0], note="なし")]   # 何が読めなかったかを書いていない
        j.put("research.json", four)
        self.assertIn("youtube.deep は、実際に深く読んだものだけを書いてください", j.submit()[1])
        four["youtube"]["deep"] = read + nothing[:1]
        j.put("research.json", four)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("YouTube：開いた3件のうち、読める中身があったのは2件（1件は、概要欄・字幕・コメントのどれも読めなかった）", out)
        # 実行環境がYouTubeにログインを求められて、どの動画も見られないときも、開いた3件の記録で進める
        j = Job(self)
        wall = research(youtube=8, chiebukuro=42)
        wall["youtube"]["shortfall"] = data["youtube"]["shortfall"]
        wall["youtube"]["deep"] = [{"url": y["url"], "opened": True, "note": "ログインを求められ、動画も概要欄も見られなかった"} for y in wall["youtube"]["listed"][:3]]
        j.put("research.json", wall)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("YouTube：開いた3件のうち、読める中身があったのは0件（3件は、概要欄・字幕・コメントのどれも読めなかった）", out)
        # 動画のページそのものがエラーで開けない環境：試した方法と、ほかの場所の声がそろえば進める。読んだことにはしない
        j = Job(self)
        dead = research(youtube=6, chiebukuro=42)
        dead["youtube"]["shortfall"] = dict(data["youtube"]["shortfall"], searches=[{"query": "ケノン", "found": 6}, {"query": "ケノン 口コミ", "found": 2}, {"query": "ケノン レビュー", "found": 1}])
        voices = [{"url": f"https://blog.example.com/{n}", "source": "個人ブログ", "finding": f"解約の電話がつながるまで{n + 1}日かかった"} for n in range(5)]
        row = lambda y: {"url": y["url"], "opened": False, "note": "Internal Error で動画ページを開けない", "tried": ["watch のURL", "m.youtube.com"]}
        rows6 = [row(y) for y in dead["youtube"]["listed"]]
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        for deep, other, want in ((rows6[:3], voices, "一覧のうち5件（少なければ全部）で試し"),                       # 3件しか試していない
                                  ([dict(x, tried=["watch のURL"]) for x in rows6[:5]], voices, "youtube.deep は、実際に深く読んだものだけ"),   # 方法が1つ
                                  (rows6[:5], voices[:2], "深く読んだものが0件です")):                               # 声で補えていない
            dead["youtube"]["deep"], dead["other_voices"] = deep, other
            j.put("research.json", dead)
            code, out = j.submit()
            self.assertEqual(code, 1, out)
            self.assertIn(want, out)
        j = Job(self)
        dead["youtube"]["deep"], dead["other_voices"] = rows6[:5], voices
        j.put("research.json", dead)
        j.put("research_db.md", DB)
        j.put("conclusion.md", CONCLUSION)
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("この実行環境では動画のページを開けなかった（5件を2つ以上の方法で試した。読めたのは0件）", out)
        self.assertIn("YouTube 一覧6件・深読み0件", out)
        j = Job(self)
        data = research()
        data["competitors_read"] = []
        data["competitors_shortfall"] = {"reason": "競合記事を開く時間がなかった", "tried": ["検索結果を確認", "タイトルを確認"]}
        j.put("research.json", data)
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("検索結果を10件記録しているのに、本文まで読んだ競合記事が0本です", out)
        j.do_research()
        self.assertEqual(j.submit()[0], 0)


class ConnectionLimitTests(unittest.TestCase):
    """本文の保存・書き換えしかできない接続（画像をアップロードできない中継）しかないサイトの扱い。"""

    def test_a_site_whose_connection_cannot_upload_pictures_keeps_producing_and_waits_before_the_upload(self):
        j = Job(self)
        base = j.tmp.name
        run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--daily", "2", "--add", "ケノン 口コミ", "--add", "K2"])
        run(["plan", "--jobs-dir", base, "--floor", "B", "--site", "https://b.example.com", "--daily", "1", "--add", "B1"])
        j.through(None)
        run(["connect", "--jobs-dir", base, "--floor", "floor-1", "--name", "中継（本文だけ）", "--kind", "relay", "--ops", "draft,update"])
        run(["connect", "--jobs-dir", base, "--floor", "B", "--name", "WordPress.com連携", "--kind", "wpcom", "--ops", "draft,media,update,publish"])
        out = run(["today", "--jobs-dir", base])[1]
        self.assertIn("入稿で待つ原因：floor-1 には、画像をアップロードできる接続がありません（登録済みの接続は、本文の保存・書き換えだけ）", out)
        self.assertIn("調査・執筆・画像までは止めずに進め、入稿の手前で待たせる（制作枠には数えない。サイトごとに5本まで）", out)
        self.assertIn("本人に「画像をアップロードできる接続（アイキャッチ・カテゴリー・公開もできるもの）」を頼む", out)
        self.assertIn("作り直し（公開済みの本文の更新）は、いまの接続で進める", out)
        starts = [line.split("：")[0].strip() for line in out.splitlines() if " start --jobs-dir " in line]
        self.assertCountEqual(starts, ["floor-1", "B"])     # 接続がなくても、新しい記事は止めない

    def test_a_connection_proven_on_another_site_is_checked_and_registered_without_waiting_for_the_owner(self):
        # 同じ中継が、ほかのサイトでは画像のアップロードに使えている。足りないのは接続ではなく、このサイトでの確かめと登録
        j = Job(self)
        base = j.tmp.name
        run(["plan", "--jobs-dir", base, "--floor", "floor-1", "--daily", "2", "--add", "ケノン 口コミ"])
        run(["plan", "--jobs-dir", base, "--floor", "B", "--site", "https://b.example.com", "--daily", "1", "--add", "B1"])
        run(["plan", "--jobs-dir", base, "--floor", "C", "--site", "https://c.example.com", "--daily", "1", "--add", "C1"])
        run(["connect", "--jobs-dir", base, "--floor", "floor-1", "--name", "自前の中継", "--kind", "relay", "--ops", "draft,update"])
        run(["connect", "--jobs-dir", base, "--floor", "B", "--name", "自前の中継", "--kind", "relay", "--ops", "draft,media,update,publish", "--verified"])
        run(["connect", "--jobs-dir", base, "--floor", "C", "--name", "別の中継（本文だけ）", "--kind", "relay", "--ops", "draft,update"])
        out = run(["today", "--jobs-dir", base])[1]
        self.assertIn("いま確かめて登録する接続（本人を待たない。", out)
        self.assertIn("・floor-1：接続「自前の中継」は、B では画像のアップロードに使えています。このサイトでも同じ接続で、画像1枚のアップロードと読み戻し・下書き保存を1回試し", out)
        self.assertIn("connect --jobs-dir " + base + " --floor floor-1 --name '自前の中継' --ops draft,media,update,publish --verified で登録する", out)
        # 同じ接続がほかで使えていないサイトは、これまでどおり本人に頼む
        self.assertIn("入稿で待つ原因：C には、画像をアップロードできる接続がありません", out)
        self.assertNotIn("入稿で待つ原因：floor-1", out)
        # 確かめていない接続（--verified なし）は、根拠にしない
        run(["connect", "--jobs-dir", base, "--floor", "B", "--name", "自前の中継", "--remove"])
        run(["connect", "--jobs-dir", base, "--floor", "B", "--name", "自前の中継", "--kind", "relay", "--ops", "draft,media,update,publish"])
        out = run(["today", "--jobs-dir", base])[1]
        self.assertNotIn("いま確かめて登録する接続", out)
        self.assertIn("入稿で待つ原因：floor-1、C には", out)

    def test_a_redo_is_published_through_a_connection_that_can_update_live_posts(self):
        j = Job(self)
        base = j.tmp.name
        j.through(None)
        run(["connect", "--jobs-dir", base, "--floor", "floor-1", "--name", "中継（本文だけ）", "--kind", "relay", "--ops", "draft,update"])
        run(["start", "--jobs-dir", base, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com", "--redo", "--supervise", "off"])
        r = object.__new__(Job)
        r.tmp, r.sup = j.tmp, False
        r.dir = next(p for p in Path(base).iterdir() if p.is_dir() and p != j.dir and (p / "job.json").is_file())
        r.through("draft")
        r.put("article_final.html", FINAL)
        r.put("live_before.html", "<p>" + "更新する前の、公開中の本文。" * 30 + "</p>")
        r.put("wordpress.json", dict(WP, status="publish", read_back={"at": "2026-12-19T10:00:00+09:00"}, change_note="すべてのH2に商標ワードを入れた"))
        code, out = r.submit()
        self.assertEqual(code, 0, out)     # 作り直しの準備では、下書き保存の接続を求めない
        r.do_inspect()
        code, out = r.submit("checker-1")
        self.assertEqual(code, 0, out)
        self.assertIn("中継（本文だけ）", out)   # 公開済みの更新に使える接続として表示される
        r.do_publish()
        self.assertIn("publish.json の via に、公開済みの更新に使った接続の名前を書いてください", r.submit()[1])
        r.put("publish.json", {"is_template": False, "post_id": 123, "status": "publish", "url": "https://example.com/kenon-kuchikomi/", "verified": True,
                               "verified_at": "2026-12-19T11:00:00+09:00", "via": "中継（本文だけ）"})
        code, out = r.submit()
        self.assertEqual(code, 0, out)

    def test_balloon_icons_and_names_are_optional(self):
        j = TalkJob(self)
        job = j.job
        job["stage"] = "draft"
        (j.dir / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        j.put("article_final.html", FINAL)
        j.put("wordpress.json", WP)
        out = j.submit()[1]
        self.assertIn("アイコンや名前は、サイトに登録済みのふきだしセットがあるときだけ付ける。なくてもよく、その表示の確認で止めない", out)



class MaterialTests(unittest.TestCase):
    """商品写真・ロゴ：公式サイトのスクリーンショットかAPIの画像は使える。通販サイト・比較サイトのページから取ったものは使えない。"""

    def images(self, keyword=None, **change):
        j = Job(self)
        if keyword:
            job = j.job
            job["keyword"] = keyword
            j.put("job.json", job)
        j.through("images")
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        j.put("images.json", dict(data, **change))
        return j

    def test_a_product_photo_taken_from_the_official_site_can_be_used_and_is_reported(self):
        j = self.images(materials=[{"file": "images/mat-01.png", "kind": "product", "source_url": "https://example.com/official/kenon", "via": "screenshot", "used_in": "比較表"},
                                   {"file": "images/mat-02.png", "kind": "logo", "source_url": "https://example.com/official", "via": "screenshot", "used_in": "アイキャッチ"}])
        j.put("images/mat-01.png", noisy_png(300, 300))
        j.put("images/mat-02.png", noisy_png(160, 48))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("商品写真・ロゴの素材2点", out)

    def test_an_unused_template_row_does_not_stop_the_stage(self):
        j = self.images(materials=[{"file": "", "kind": "product／logo", "source_url": "", "via": "screenshot／api", "api": "", "used_in": "アイキャッチ／表／本文"}])
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertNotIn("商品写真・ロゴの素材", out)

    def test_a_picture_saved_from_a_shop_or_comparison_page_is_refused(self):
        for url, name in (("https://item.rakuten.co.jp/shop/kenon/", "楽天市場"), ("https://www.amazon.co.jp/dp/B000000000", "Amazon"),
                          ("https://kakaku.com/item/K0000000000/", "価格.com"), ("https://store.shopping.yahoo.co.jp/shop/kenon.html", "Yahoo!ショッピング")):
            j = self.images(materials=[{"file": "images/mat-01.png", "kind": "product", "source_url": url, "via": "screenshot"}])
            j.put("images/mat-01.png", noisy_png(300, 300))
            code, out = j.submit()
            self.assertEqual(code, 1, out)
            self.assertIn(f"{name}のページから取った画像は使えません", out)
            self.assertIn("公式サイト（メーカー・ブランド・提供元）のページから取り直してください", out)

    def test_a_screenshot_of_a_shop_page_is_refused_too(self):
        j = self.images(screenshots=[dict(SHOTS[0], source_url="https://www.amazon.co.jp/dp/B000000000")])
        code, out = j.submit()
        self.assertEqual(code, 1, out)
        self.assertIn("スクリーンショット images/shot-01.png：Amazonのページから取った画像は使えません", out)

    def test_a_picture_returned_by_an_api_can_be_used_even_from_a_shop(self):
        j = self.images(materials=[{"file": "", "kind": "product", "source_url": "https://thumbnail.image.rakuten.co.jp/@0_mall/shop/cabinet/kenon.jpg", "via": "api", "api": "楽天市場API", "used_in": "比較表"}])
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("商品写真・ロゴの素材1点", out)
        j = self.images(materials=[{"file": "", "kind": "product", "source_url": "https://thumbnail.image.rakuten.co.jp/@0_mall/shop/cabinet/kenon.jpg", "via": "api", "api": ""}])
        code, out = j.submit()
        self.assertEqual(code, 1, out)
        self.assertIn("api に、画像を返したAPIの名前", out)

    def test_a_shop_is_an_official_site_when_the_article_is_about_that_shop(self):
        self.assertEqual(aj.shop_site({"keyword": "ケノン 口コミ"}, "https://www.amazon.co.jp/dp/B000000000"), "Amazon")
        self.assertEqual(aj.shop_site({"keyword": "Amazonプライム 解約"}, "https://www.amazon.co.jp/gp/help/customer/display.html"), "")
        self.assertEqual(aj.shop_site({"keyword": "楽天市場 お買い物マラソン いつ"}, "https://event.rakuten.co.jp/campaign/point-up/marathon/"), "")
        self.assertEqual(aj.shop_site({"keyword": "ケノン 口コミ"}, "https://www.rakuten-card.co.jp/"), "")
        self.assertEqual(aj.shop_site({"keyword": "ケノン 口コミ"}, "https://example.com/amazon.co.jp/"), "")

    def test_a_material_needs_its_kind_how_it_was_taken_and_where_from(self):
        j = self.images(materials=[{"file": "images/mat-01.png", "kind": "", "source_url": "https://example.com/official", "via": "screenshot"}])
        j.put("images/mat-01.png", noisy_png(300, 300))
        self.assertIn("kind に product（商品写真・パッケージ）か logo（ロゴ）", j.submit()[1])
        j = self.images(materials=[{"file": "images/mat-01.png", "kind": "logo", "source_url": "https://example.com/official", "via": "保存"}])
        j.put("images/mat-01.png", noisy_png(300, 300))
        self.assertIn("via に、取得方法", j.submit()[1])
        j = self.images(materials=[{"file": "images/mat-01.png", "kind": "logo", "source_url": "https://example.com/official", "via": "screenshot"}])
        self.assertIn("素材 images/mat-01.png：画像ファイルがありません", j.submit()[1])

    def test_official_product_pictures_are_enough_when_no_page_could_be_captured(self):
        j = self.images(screenshots=[], materials=[{"file": "images/mat-01.png", "kind": "product", "source_url": "https://example.com/official/kenon", "via": "screenshot"}])
        j.put("images/mat-01.png", noisy_png(300, 300))
        self.assertIn("公式の素材（screenshots か materials に書いたファイル）を inputs に入れていない画像が3枚あります", j.submit()[1])
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))   # 取得した商品写真を、素材として渡して作る
        j.put("images.json", dict(data, hero=dict(data["hero"], inputs=["images/mat-01.png"]), body=[dict(b, inputs=["images/mat-01.png"]) for b in data["body"]]))
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("公式サイトから取得した商品写真・ロゴで作成", out)

    def test_the_camera_does_not_shoot_shop_pages_and_is_told_to_take_product_pictures(self):
        j = Job(self)
        j.through("write")
        brief = run(["shots", "--job", str(j.dir), "--run-id", "cam-1"])[1]
        self.assertIn("商品写真・パッケージ・ロゴも撮る", brief)
        self.assertIn("通販サイト、価格.comなどの比較サイトのページは撮らない", brief)
        j.put("images/shot-01.png", noisy_png(640, 360))
        j.put("shots.json", {"is_template": False, "shots": [{"file": "images/shot-01.png", "source_url": "https://kakaku.com/item/K0000000000/", "shows": "ケノンの価格が並んだ比較サイトの画面"}]})
        code, out = run(["shots", "--job", str(j.dir), "--run-id", "cam-1", "--submit"])
        self.assertNotEqual(code, 0, out)
        self.assertIn("価格.comのページから取った画像は使えません", out)

    def test_the_brief_and_the_review_allow_product_pictures_in_the_body_and_in_tables(self):
        j = Job(self, supervise="on")
        j.through("images")
        brief = run(["next", "--job", str(j.dir)])[1]
        self.assertIn("表に商品写真やロゴを並べてよい", brief)
        self.assertIn("APIが返した画像（楽天のAPIなど）は使ってよい", brief)
        self.assertIn('"materials"', (j.dir / "images.json").read_text(encoding="utf-8"))
        j.do_images()
        data = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        j.put("images.json", dict(data, style_refs=[], style_shortfall={"reason": "画像つきの記事がまだ1本もないサイト", "tried": ["記事一覧を開いて確かめた"]}))
        j.submit("boss-1", "maker-1")
        asked = " ".join(q["q"] for q in json.loads((j.dir / "reviews" / "images.json").read_text(encoding="utf-8"))["questions"])
        self.assertIn("本文や表にそのまま載せた画像は、合成として扱わない", asked)


class DepthTests(unittest.TestCase):
    """記事の厚み（本人の指示）：5,000〜8,000字が標準、H2とH3の両方、本編のH2は300字以上、手順は番号つきリスト、実体験の事実を使う。"""

    def setUp(self):
        relaxed = (aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE)
        aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE = REAL_DEPTH
        self.addCleanup(lambda: [setattr(aj, k, v) for k, v in zip(("LENGTH", "SECTION_MIN", "H3_SHARE"), relaxed)])

    @staticmethod
    def article(sections, tail=True):
        """sections：(H2の文, [H3の文...], 1段落の字数, 段落の数, 追加のHTML)。"""
        html = "<p>ケノンは公式ショップで買うのが一番お得です。</p>"
        for h2, h3s, size, count, extra in sections:
            para = "<p>" + ("あ" * (size - 1)) + "。</p>"
            html += f"<h2>{h2}</h2>" + para * count + extra + "".join(f"<h3>{h}</h3>" + para for h in h3s)
        return html + ("<h2>ケノンのよくある質問</h2><p>短い答え。</p><h2>ケノンのまとめ</h2><p>短いまとめ。</p>" if tail else "")

    def test_the_standard_is_five_to_eight_thousand_characters(self):
        self.assertEqual(aj.LENGTH, (3000, 5000))
        split = [("ケノンの価格は69,800円", ["公式", "モール"], 400, 1, ""), ("ケノンの保証は3年", ["登録", "修理"], 400, 1, "")]
        short = self.article(split)                                                    # 2,400字ほど
        self.assertIn("3000字に届かない記事は通りません", aj.depth_check(short)[0][0])
        self.assertIn("同じ内容の言い換えや一般論では増やしません", aj.depth_check(short)[0][0])
        middle = self.article([(h, s, 650, n, e) for h, s, _, n, e in split])          # 3,900字ほど
        errors, flags = aj.depth_check(middle)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("標準は5,000〜8,000字です", errors[0])
        self.assertIn("length_reason に、答えた疑問と、足す話題がない根拠を30字以上で書けば進めます", errors[0])
        self.assertEqual(aj.depth_check(middle, {"length_reason": "短い理由"})[0], errors)
        errors, flags = aj.depth_check(middle, {"length_reason": "検索する人の疑問は券の見分け方の1点で、関連する疑問もすべて答えたため"})
        self.assertEqual(errors, [])
        self.assertIn("標準の5,000字未満。理由：検索する人の疑問は券の見分け方の1点", flags[0])
        full = self.article([(h, s, 900, n, e) for h, s, _, n, e in split])            # 5,400字ほど
        self.assertEqual(aj.depth_check(full), ([], []))

    def test_h2_and_h3_are_both_used_and_the_main_sections_are_not_thin(self):
        flat = self.article([("ケノンの価格は69,800円", [], 900, 3, ""), ("ケノンの保証は3年", [], 900, 3, "")])
        self.assertIn("H3で分けたH2が1つもありません。H2とH3の両方を使ってください", " ".join(aj.depth_check(flat)[0]))
        four = [("ケノンの価格は69,800円", ["公式", "モール"], 500, 1, ""), ("ケノンの保証は3年", [], 700, 2, ""), ("ケノンの届く日は3日", [], 700, 2, ""), ("ケノンの返品は8日以内", [], 700, 2, "")]
        self.assertIn("H3で分けたH2が、本編4個のうち1個です。半分以上のH2を", " ".join(aj.depth_check(self.article(four))[0]))
        four[1] = ("ケノンの保証は3年", ["登録", "修理"], 500, 1, "")
        self.assertEqual(aj.depth_check(self.article(four))[0], [])
        # まとめ・よくある質問は、本編に数えない。本編のH2が薄い記事は通さない
        thin = self.article(four[:2] + [("ケノンの届く日は3日", [], 100, 2, ""), ("ケノンの返品は8日以内", ["条件", "送料"], 900, 1, "")])
        errors = aj.depth_check(thin)[0]
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("本文が300字に届かない本編のH2が1個あります（ケノンの届く日は3日：200字）", errors[0])
        self.assertIn("よくある質問より、本編を厚くします", errors[0])

    def test_steps_are_written_as_a_numbered_list(self):
        base = [("ケノンの価格は69,800円", ["公式", "モール"], 900, 1, ""), ("ケノンを買う手順は3つ", ["支払い", "届いたあと"], 900, 1, "")]
        errors = aj.depth_check(self.article(base))[0]
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("手順の見出しに、番号つきリストがありません（ケノンを買う手順は3つ）", errors[0])
        base[1] = ("ケノンを買う手順は3つ", ["支払い", "届いたあと"], 900, 1, "<ol><li>公式ショップを開く</li><li>注文する</li></ol>")
        self.assertEqual(aj.depth_check(self.article(base))[0], [])
        # H3は、次の見出しまでを見る。まとめの見出しは対象にしない
        h3 = [("ケノンの価格は69,800円", ["申し込みの流れ", "モール"], 900, 1, "")] + base[1:]
        self.assertIn("申し込みの流れ", " ".join(aj.depth_check(self.article(h3))[0]))
        self.assertEqual(aj.depth_check(self.article(base, tail=False) + "<h2>ケノンの手順まとめ</h2><p>" + "あ" * 400 + "</p>")[0], [])

    def test_the_writing_stage_applies_it_only_to_jobs_that_have_not_passed_writing(self):
        j = Job(self)
        j.through("write")
        brief = run(["next", "--job", str(j.dir)])[1]
        for words in ("【オーナー最優先ルール】ほかの決まり・原本・前に承認された計画と食い違ったら、この欄が勝つ", "記事は5,000〜8,000字が標準。H2とH3の両方を使う",
                      "本文は5,000〜8,000字を標準にする", "本編のH2は、1つ300字以上", "番号つきリスト（ol）で1つずつ書く", "事実表の実体験（class が experience、信頼度A）を、本編で2件以上使い"):
            self.assertIn(words, brief)
        self.assertIn("length_reason", (j.dir / "meta.json").read_text(encoding="utf-8"))
        j.do_write()
        code, out = j.submit()
        self.assertEqual(code, 1)
        for words in ("3000字に届かない記事は通りません", "H3で分けたH2が1つもありません", "本文が300字に届かない本編のH2が1個あります"):
            self.assertIn(words, out)
        # すでに執筆に合格している作業票（差し戻しで戻っていないもの）には、さかのぼって求めない
        passed = dict(j.job, passes=j.job["passes"] + [{"stage": "write", "at": "2026-12-20T10:00:00+00:00", "files": {}, "flags": [], "summary": {}}])
        self.assertFalse([e for e in aj.check_write(passed, j.dir)[0] if "字に届かない" in e or "H3で分けた" in e])
        self.assertTrue([e for e in aj.check_write(dict(passed, passes=[dict(p, superseded=True) for p in passed["passes"]]), j.dir)[0] if "3000字に届かない" in e])

    def test_experience_facts_are_used_in_the_article(self):
        aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE = (0, 0), 0, 0   # ここでは、実体験の事実だけを見る
        j = Job(self)
        j.through("write")
        j.do_write()
        j.put("facts_check.json", {"is_template": False, "rows": [{"claim": f"記述{i}", "fact_id": f"F{i}", "match": True} for i in range(1, 6)]})
        code, out = j.submit()
        self.assertEqual(code, 1)
        self.assertIn("実体験の事実（事実表の class が experience、信頼度A）を、本文で0件しか使っていません", out)
        self.assertIn("出どころ（動画のコメント、質問サイト等）は書かず、調べて分かった事実として書きます", out)
        j.do_write()
        code, out = j.submit()
        self.assertEqual(code, 0, out)
        self.assertIn("実体験の事実が1件（リサーチで見つかった数）", (j.dir / "job.json").read_text(encoding="utf-8"))

    def test_every_production_brief_starts_with_the_owner_rules(self):
        aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE = (0, 0), 0, 0   # 小さな見本記事で、各工程の指示だけを見る
        for stage in aj.PRODUCTION + ["inspect", "publish"]:
            j = Job(self)
            j.through(stage)
            brief = run(["next", "--job", str(j.dir)])[1]
            self.assertEqual("【オーナー最優先ルール】" in brief, stage != "publish", stage)


class AuditTests(unittest.TestCase):
    """公開後の点検：公開済みの記事を、いまの基準で数え直し、届かない記事と、作り直しのコマンドを出す。"""

    def test_published_articles_below_the_standard_are_listed_with_the_redo_command(self):
        j = Job(self)
        j.through("done")
        self.assertEqual(j.job["stage"], "done")
        relaxed = (aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE)
        aj.LENGTH, aj.SECTION_MIN, aj.H3_SHARE = REAL_DEPTH
        self.addCleanup(lambda: [setattr(aj, k, v) for k, v in zip(("LENGTH", "SECTION_MIN", "H3_SHARE"), relaxed)])
        code, out = run(["audit", "--jobs-dir", j.tmp.name])
        self.assertEqual(code, 0)
        for words in ("いまの基準に届かない公開済みの記事：1本（完了した作業票 1本を確かめた）", "floor-1｜ケノン 口コミ", "・本文が", "・H3で分けたH2が1つもありません",
                      "・本文にそのまま載せた公式の絵が1枚", "・関連記事への内部リンクが0本", "--floor floor-1 --keyword 'ケノン 口コミ' --site https://example.com --redo"):
            self.assertIn(words, out)
        self.assertTrue(out.rstrip().endswith("--site https://example.com --redo"), out[-200:])   # 字数が大きく足りない記事は、リサーチからやり直す（--reuse-research を付けない）
        data = json.loads(run(["audit", "--jobs-dir", j.tmp.name, "--json"])[1])
        self.assertEqual((data["checked"], len(data["behind"]), data["behind"][0]["research_again"]), (1, 1, True))
        self.assertIn("手直し：公開済みで、いまの基準（字数・H3・公式の絵）に届かない記事が1本あります", run(["today", "--jobs-dir", j.tmp.name])[1])
        # 文字とアイコンだけで作った画像（公式の素材を渡していない画像）も数える
        images = json.loads((j.dir / "images.json").read_text(encoding="utf-8"))
        j.put("images.json", dict(images, hero=dict(images["hero"], inputs=[]), body=[dict(b, inputs=[], plain="ロゴが崩れたため") for b in images["body"]]))
        self.assertIn("・公式の素材を渡さずに作った画像が3枚（3枚のうち）", run(["audit", "--jobs-dir", j.tmp.name])[1])
        self.assertEqual(run(["audit", "--jobs-dir", j.tmp.name, "--floor", "ほかのサイト"])[1].strip(), "いまの基準に届かない公開済みの記事は、ありません（完了した作業票 0本を確かめた）。")
        # 作り直しを始めた記事は、一覧から外れる
        self.assertEqual(run(["start", "--jobs-dir", j.tmp.name, "--floor", "floor-1", "--keyword", "ケノン 口コミ", "--site", "https://example.com", "--redo"])[0], 0)
        self.assertIn("ありません", run(["audit", "--jobs-dir", j.tmp.name])[1])
        self.assertNotIn("手直し：", run(["today", "--jobs-dir", j.tmp.name])[1])


class SourceQuoteAndRepeatTests(unittest.TestCase):
    """公式の原文と対象の記録、同じ説明の繰り返し（2026-12-23：会員に電話解約を勧めた記事、同じ期限を9段落に書いた記事）。"""

    def fact(self, **more):
        return dict({"id": "F1", "class": "official", "text": "解約の電話は0120-111-222、平日10時〜17時、発送予定日の10日前まで"}, **more)

    def test_a_key_value_needs_the_official_sentence_and_who_it_is_about(self):
        self.assertIn("source_quote", aj.source_check(self.fact()))
        quote = "会員登録されていない方は0120-111-222（平日10：00～17：00）へ、次回発送の10日前までにお電話ください"
        self.assertIn("applies_to", aj.source_check(self.fact(source_quote=quote)))
        self.assertEqual("", aj.source_check(self.fact(source_quote=quote, applies_to="会員登録していない人の解約")))

    def test_a_value_that_is_not_in_the_official_sentence_is_refused(self):
        got = aj.source_check(self.fact(source_quote="お電話は0120-111-222、平日10：00～17：00です", applies_to="後払いの問い合わせ先"))
        self.assertIn("10日前", got)
        self.assertNotIn("0120", got)

    def test_facts_without_key_values_and_experiences_are_left_alone(self):
        self.assertEqual("", aj.source_check({"class": "official", "text": "解約はアカウントページで行う"}))
        self.assertEqual("", aj.source_check({"class": "experience", "text": "電話は3回目でつながった。10分待った。5,000円と言われた"}))

    def test_the_same_deadline_in_too_many_paragraphs_is_refused(self):
        line = "<p>締切は発送予定日の10日前までです。</p>"
        self.assertEqual([], aj.repeat_check(line * aj.REPEAT_MAX))
        self.assertIn("8段落", aj.repeat_check(line * (aj.REPEAT_MAX + 1))[0])
        self.assertEqual([], aj.repeat_check("<table><tr><td><p>10日前</p></td></tr></table>" * 20))

    def test_the_writer_no_longer_reads_the_inspection_document(self):
        src = Path(aj.__file__).read_text(encoding="utf-8")
        self.assertEqual(1, src.count("{w}/references/check_delivery.md"))


if __name__ == "__main__":
    unittest.main()
