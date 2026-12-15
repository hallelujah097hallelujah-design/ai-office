"""決まりの健康診断。

決まりは、問題が起きるたびに書き足されて育つ。育つうちに、参照が切れる、どこからも読まれない決まりができる、
同じ基準を2か所に書いて食い違う、起動時に読む量が増え続ける、といった傷みが出る。公開の前に毎回ここで調べる。
"""
import re
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import article_job as aj
import build_release

RULES = sorted((ROOT / "rules").glob("*.md"))
# 運営Dotが、だれにも案内されずに最初に手にするもの：起動スキル、定期実行の指示文、作業票（工程ごとに「読むもの」を出す）
ENTRY = ["bootstrap/ai-office/SKILL.md", "bootstrap/ai-office/references/bootstrap.md", "templates/schedule-prompts.md", "scripts/article_job.py"]
# 起動時に読ませるもの（SKILL.md と rules/operating-model.md の「最初に読む」）
STARTUP = ["bootstrap/ai-office/SKILL.md", "bootstrap/ai-office/references/bootstrap.md", "rules/autonomy.md", "rules/scope-and-priority.md", "rules/operating-model.md",
           "rules/knowledge-priority.md", "rules/permissions.md", "rules/orchestration.md", "rules/onboarding.md"]
BUDGET = {"startup": 33_000, "one_rule": 21_000, "all_rules": 104_000}
REF = re.compile(r"(?<![\w/.\-])((?:rules|templates|scripts|sources|docs)/[A-Za-z0-9_\-./]*[A-Za-z0-9_\-/])")


def text(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def refs(rel):
    return {r.rstrip("/") for r in REF.findall(text(rel))}


def documents():
    return [str(p.relative_to(ROOT)) for p in RULES] + ENTRY + [str(p.relative_to(ROOT)) for p in sorted((ROOT / "templates").glob("*.md"))]


class RulesHealthTests(unittest.TestCase):
    def test_every_file_a_rule_points_to_exists(self):
        # 起動スキルの中の文書は、スキルのフォルダを起点に案内する（scripts/fetch_rules.py は bootstrap/ai-office/scripts/ にある）
        missing = sorted({f"{doc} → {r}" for doc in set(documents()) for r in refs(doc)
                          if not (ROOT / r).exists() and not (doc.startswith("bootstrap/") and (ROOT / "bootstrap/ai-office" / r).exists())})
        self.assertEqual(missing, [], "決まりが案内している先のファイルがありません")

    def test_every_rule_can_be_reached_from_where_dot_starts(self):
        seen, queue = set(), list(ENTRY)
        while queue:
            doc = queue.pop()
            if doc in seen or not (ROOT / doc).is_file():
                continue
            seen.add(doc)
            queue += [r for r in refs(doc) if r.endswith((".md", ".py"))]
        unread = sorted(str(p.relative_to(ROOT)) for p in RULES if str(p.relative_to(ROOT)) not in seen)
        self.assertEqual(unread, [], "どこからも案内されていない決まりがあります。運営Dotは読みません。案内を足すか、決まりを消してください")

    def test_every_command_a_rule_mentions_exists(self):
        commands = {name[4:].replace("_", "-") for name in dir(aj) if name.startswith("cmd_")}
        wrong = sorted({f"{doc}：{m}" for doc in set(documents()) for m in re.findall(r"article_job\.py`?\s+([a-z][a-z\-]+)", text(doc)) if m not in commands})
        self.assertEqual(wrong, [], "決まりが、作業票にないコマンドを案内しています")
        # 作業票の説明（冒頭）にも、全部のコマンドが載っている
        self.assertEqual(sorted(c for c in commands if not re.search(rf"^\s+{c}\s", aj.__doc__, re.M)), [])

    def test_reading_load_stays_within_budget(self):
        startup = sum(len(text(rel)) for rel in STARTUP)
        self.assertLessEqual(startup, BUDGET["startup"], f"起動時に読ませる量が {startup} 字です。足す前に削るか、起動時に読まない決まりへ移してください")
        sizes = {str(p.relative_to(ROOT)): len(p.read_text(encoding="utf-8")) for p in RULES}
        big = {k: v for k, v in sizes.items() if v > BUDGET["one_rule"]}
        self.assertEqual(big, {}, "1つの決まりが大きくなりすぎています。分けるか、作業票の指示へ移してください")
        self.assertLessEqual(sum(sizes.values()), BUDGET["all_rules"], f"決まり全体が {sum(sizes.values())} 字です。足す前に、読まれていない記述を削ってください")

    def test_numbers_written_in_the_rules_match_what_the_job_script_enforces(self):
        gate = text("templates/wordpress/ai-office-gate.php")
        hours = int(re.search(r"define\( 'AIO_GATE_MAX_AGE', (\d+) \* HOUR_IN_SECONDS \)", gate).group(1))
        m, article, model, effort = aj.MIN, text("rules/article-production.md"), *aj.AGENT_DEFAULT
        checks = [
            ("検索結果の件数", f"検索結果{m['serp']}件以上", article),
            ("競合を読む本数", f"ピンポイント型{m['competitors']['pinpoint']}本・まとめ型{m['competitors']['roundup']}本", article),
            ("競合を読む本数（手順）", f"ピンポイント型は競合メディア本文{m['competitors']['pinpoint']}本以上、まとめ型は{m['competitors']['roundup']}本以上", article),
            ("YouTube・知恵袋の一覧", f"各一覧{m['listed']}件", article),
            ("1文だけの段落の上限", f"1文だけの段落は{round(aj.PROSE['single'] * 100)}%以下", article),
            ("許可証の有効時間（決まり）", f"{hours}時間有効", text("rules/publish-gate.md")),
            ("許可証の有効時間（作業票）", f"{hours}時間有効", text("scripts/article_job.py")),
            ("サブエージェントの標準", f"{model}・推論レベル {effort}", text("rules/orchestration.md")),
        ]
        wrong = [f"{label}：「{phrase}」が見当たりません" for label, phrase, where in checks if phrase not in where]
        self.assertEqual(wrong, [], "決まりの文章と、作業票が実際に検査している数値が食い違っています")

    def test_no_sentence_is_written_twice_in_different_rules(self):
        seen = Counter()
        for p in RULES:
            body = re.sub(r"`[^`]*`", "", p.read_text(encoding="utf-8"))
            for s in {re.sub(r"\s+", "", s) for line in body.splitlines() for s in re.split(r"(?<=。)", re.sub(r"^[\s\-*\d.|#>]+", "", line))}:
                if len(s) >= 40:
                    seen[s] += 1
        twice = sorted(s[:60] for s, n in seen.items() if n > 1)
        self.assertEqual(twice, [], "同じ文が、別々の決まりに書かれています。片方を直すと食い違います。1か所に寄せて、もう片方は案内だけにしてください")

    def test_publisher_only_documents_are_not_handed_to_users(self):
        self.assertNotIn("docs", build_release.ROOTS)
        self.assertTrue((ROOT / "docs/release-management.md").is_file())
        self.assertFalse((ROOT / "rules/release-management.md").exists())
        named = sorted(str(p.relative_to(ROOT)) for p in RULES if re.search(r"auto_release|manual_release|build_release", p.read_text(encoding="utf-8")))
        self.assertEqual(named, [], "配布元だけが使う公開の手順が、利用者に配る決まりに入っています")


if __name__ == "__main__":
    unittest.main()
