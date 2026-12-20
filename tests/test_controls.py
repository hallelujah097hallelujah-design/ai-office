import copy
import hashlib
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from office_state import Ledger
from validate_handoff import validate

spec = importlib.util.spec_from_file_location("fetch_rules", ROOT / "bootstrap/ai-office/scripts/fetch_rules.py")
loader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loader)


def completed_record():
    record = json.loads((ROOT / "templates/handoff.json").read_text())
    record.update(is_template=False, job_id="test-job", floor_id="test-floor", task_type="editorial_create", stage="prepublish", rules_version="3.0.0", content_commit="a" * 40, read_sources=["rules/article-production.md"], updated_at="2026-12-09T00:00:00Z", permission_ref="test-grant", permission_checked_at="2026-12-09T00:00:00Z", next_check_at="2027-01-09T00:00:00Z")
    record["artifact"] = {"ref": "test-only-artifact", "sha256": "b" * 64}
    record["roles"] = [{"role": role, "agent_id": "test-agent-" + role, "run_id": "test-run-" + role, "artifact_sha256": "b" * 64, "verdict": "pass", "evidence_refs": ["test-evidence"], "rule_ids": ["test-rule"]} for role in ("worker", "peer", "supervisor", "auditor")]
    record["required_checks"] = [{"rule_id": "test-rule", "status": "pass", "evidence_ref": "test-evidence"}]
    return record


class HandoffTests(unittest.TestCase):
    def test_invalid_types_fail_without_crashing(self):
        for value in (None, [], "record"):
            self.assertTrue(validate(value, True))
        for field, value in (("artifact", []), ("roles", "worker"), ("roles", [1]), ("required_checks", ["pass"])):
            record = completed_record()
            record[field] = value
            self.assertTrue(validate(record, True))

    def test_valid_structure_does_not_assert_content_truth(self):
        self.assertEqual(validate(completed_record(), True), [])

    def test_reject_same_agent_with_different_role_names(self):
        record = completed_record()
        record["roles"][1]["agent_id"] = record["roles"][0]["agent_id"]
        self.assertTrue(validate(record, True))

    def test_reject_old_review_after_artifact_change(self):
        record = completed_record()
        record["artifact"]["sha256"] = "c" * 64
        self.assertTrue(validate(record, True))

    def test_protected_handoff_requires_decision(self):
        record = completed_record()
        record["protected_reasons"] = ["structure-origin-new-hub"]
        self.assertTrue(validate(record, True))
        record["decision_ref"] = "test-decision"
        self.assertEqual(validate(record, True), [])

    def test_standard_level_needs_worker_and_separate_inspector(self):
        record = completed_record()
        record["review_level"] = "standard"
        record["roles"] = [role for role in record["roles"] if role["role"] in ("worker", "auditor")]
        self.assertEqual(validate(record, True), [])
        self.assertEqual(validate(record), [])
        record["roles"] = [role for role in record["roles"] if role["role"] == "worker"]
        self.assertEqual(validate(record), [])
        self.assertTrue(validate(record, True))

    def test_standard_level_rejects_same_run_as_inspector(self):
        for field in ("run_id", "agent_id"):
            record = completed_record()
            record["review_level"] = "standard"
            record["roles"] = [role for role in record["roles"] if role["role"] in ("worker", "auditor")]
            record["roles"][1][field] = record["roles"][0][field]
            self.assertTrue(validate(record, True))

    def test_standard_level_cannot_carry_protected_work(self):
        record = completed_record()
        record["review_level"] = "standard"
        record["protected_reasons"] = ["structure-origin-new-hub"]
        record["decision_ref"] = "test-decision"
        self.assertTrue(validate(record, True))

    def test_full_level_is_default_and_unknown_level_fails(self):
        record = completed_record()
        record["roles"] = [role for role in record["roles"] if role["role"] in ("worker", "auditor")]
        self.assertTrue(validate(record, True))
        record["review_level"] = "full"
        self.assertTrue(validate(record, True))
        record = completed_record()
        record["review_level"] = "quick"
        self.assertTrue(validate(record, True))

    def test_unresolved_evidence_and_templates_do_not_pass(self):
        record = completed_record()
        record["open_issues"] = ["Unconfirmed price"]
        self.assertTrue(validate(record, True))
        self.assertTrue(validate(json.loads((ROOT / "templates/handoff.json").read_text()), True))


class TemplateTests(unittest.TestCase):
    def test_floor_template_declares_review_level_without_granting_permission(self):
        floor = json.loads((ROOT / "templates/floor.json").read_text())
        self.assertIn(floor["review_level"], (None, "standard", "full"))
        self.assertEqual(floor["permissions"], [])

    def test_delegation_template_is_not_a_grant_until_the_owner_source_is_recorded(self):
        grant = json.loads((ROOT / "templates/permission-editorial.json").read_text())
        self.assertIs(grant["is_template"], True)
        self.assertEqual(grant["permission_id"], "editorial_standard")
        self.assertIn("editorial_publish", grant["operations"])
        self.assertIn("structure_protected", grant["excluded"])
        self.assertTrue(all(grant["source"][field] is None for field in ("kind", "ref", "quoted_text", "recorded_at")))
        self.assertIsNone(grant["owner_id"])
        self.assertIsNone(grant["site_url"])

    def test_autonomy_rule_is_read_first_and_keeps_the_owner_only_list(self):
        entry = (ROOT / "rules/operating-model.md").read_text()
        self.assertLess(entry.index("rules/autonomy.md"), entry.index("rules/knowledge-priority.md"))
        autonomy = (ROOT / "rules/autonomy.md").read_text()
        for phrase in ("本人へ返すのはこれだけ", "見ていないものを見た", "検品を飛ばして公開しない"):
            self.assertIn(phrase, autonomy)


    def test_scope_rule_limits_office_to_selected_sites_and_sets_priority(self):
        entry = (ROOT / "rules/operating-model.md").read_text()
        self.assertLess(entry.index("rules/scope-and-priority.md"), entry.index("rules/knowledge-priority.md"))
        rule = (ROOT / "rules/scope-and-priority.md").read_text()
        for phrase in ("本人が選んだサイトだけ", "AIオフィス｜", "全部を自動で入れない", "記事・台帳・サイトの中身は削除しない", "AIオフィスを通さずに"):
            self.assertIn(phrase, rule)
        self.assertLess(rule.index("実行環境の必須の制約"), rule.index("本人がAIオフィスあてに出した指示"))
        self.assertLess(rule.index("本人がAIオフィスあてに出した指示"), rule.index("AIオフィスを入れる前からある、本人の一般的な継続指示"))
        company = json.loads((ROOT / "templates/company.json").read_text())
        self.assertEqual(company["office_scope"]["sites"], [])
        skill = (ROOT / "bootstrap/ai-office/SKILL.md").read_text()
        self.assertIn("rules/scope-and-priority.md", skill)

    def test_custom_office_design_only_on_request_and_keeps_data_contract(self):
        rule = (ROOT / "rules/office-page.md").read_text()
        section = rule[rule.index("## 10. 本人の希望で見た目を変える"):]
        for phrase in ("運営Dotが自分の判断で見た目を変えることはしない", "/api/office-state", "スクリーンショットを本人に見せる", "戻し先", "共通フォーマットの完成とは報告しない", "そのまま写したり"):
            self.assertIn(phrase, section)
        self.assertIn("office-page.md` の10節", (ROOT / "bootstrap/ai-office/SKILL.md").read_text())

    def test_article_job_is_mandatory_in_entry_rules_and_prompts(self):
        skill = (ROOT / "bootstrap/ai-office/SKILL.md").read_text()
        self.assertLess(skill.index("必ず作業票を使う"), skill.index("## 対象範囲と優先順位"))
        for path, phrase in (("bootstrap/ai-office/SKILL.md", "リサーチの工程（検索結果、競合本文、公式、YouTube、Yahoo!知恵袋、事実表）が合格するまで、本文を書かない"),
                             ("rules/article-production.md", "## 0. 作業票で進める（必須）"),
                             ("rules/publishing.md", "作業票のない記事と、リサーチの工程が未合格の記事は公開しない"),
                             ("rules/publishing.md", "許可証のない公開は、サイトの側で止まる"),
                             ("rules/publish-gate.md", "わざと止めさせて、動くことを確かめる"),
                             ("rules/publish-gate.md", "scripts/article_job.py permit --job"),
                             ("rules/publish-gate.md", "POST /wp-json/aio-gate/v1/permit"),
                             ("rules/publish-gate.md", "本人が入れるのを待ち、その間は下書きまでで止める"),
                             ("rules/publish-gate.md", "scripts/article_job.py gate-zip --out"),
                             ("rules/publish-gate.md", "配布元のサーバーやアカウントは使わない"),
                             ("rules/operating-model.md", "配布元のGitHubやサーバーには接続しない"),
                             ("docs/release-management.md", "生徒のDotは、配布元のGitHub・サーバー・Cloudflareに接続しない"),
                             ("rules/access-keys.md", "外す・止める・書き換える・避ける操作をしない"),
                             ("rules/access-keys.md", "1つの使い道に、接続は1つにする"),
                             ("rules/access-keys.md", "鍵・パスワード・トークンの値は入れない"),
                             ("rules/publishing.md", "担当の「読み直した」という申告だけでは合格にならない"),
                             ("rules/learning-log.md", "同じやり方をもう一度強く試さない"),
                             ("rules/learning-log.md", "本人のデータを講師や配布元のサーバーへ自動で送ることはしない"),
                             ("rules/maintenance.md", "記録のない保守は、行っていないものとして扱う"),
                             ("templates/schedule-prompts.md", "rules/maintenance.md"),
                             ("templates/schedule-prompts.md", "scripts/article_job.py start"),
                             ("templates/schedule-prompts.md", "scripts/article_job.py status"),
                             ("templates/dot-setup.md", "リサーチの工程が合格するまで本文を書かないでください"),
                             ("rules/dots-installation.md", "リサーチの工程が合格するまで本文を書かないでください"),
                             ("rules/autonomy.md", "scripts/article_job.py status"),
                             ("rules/orchestration.md", "scripts/article_job.py"),
                             ("rules/orchestration.md", "「受け取りました」「これから始めます」という報告は、記録にならない"),
                             ("rules/office-page.md", "「渡した → 受け取り → 着手 → 提出」")):
            self.assertIn(phrase, (ROOT / path).read_text(), path)

    def test_supervisor_runs_the_job_hands_over_verbatim_and_checks_evidence(self):
        for path, phrase in (("bootstrap/ai-office/SKILL.md", "作業票を実行する側が上司、成果物を作る側が担当である"),
                             ("bootstrap/ai-office/SKILL.md", "要約も言い換えもせず担当（別の実行）へ渡す"),
                             ("bootstrap/ai-office/SKILL.md", "出力を言い換えずにそのまま載せる"),
                             ("rules/article-production.md", "指示とルールを覚えて渡すのは作業票で、人（担当・上司）の記憶に頼らない"),
                             ("rules/article-production.md", "上司が自分で確かめること"),
                             ("rules/article-production.md", "担当の記録を写しただけの記入は通らない"),
                             ("rules/article-production.md", "`--supervise off` は、本人が指定したときだけ使う"),
                             ("rules/orchestration.md", "定期実行では起動した実行が上司になり"),
                             ("templates/schedule-prompts.md", "--worker-id <担当の実行ID>")):
            self.assertIn(phrase, (ROOT / path).read_text(), path)

    def test_progress_board_is_machine_made_and_shown_to_the_owner(self):
        for path, phrase in (("rules/office-page.md", "## 11. 記事の進行ボード"),
                             ("rules/office-page.md", "内容は作業票の記録だけから作る"),
                             ("rules/office-page.md", "本人以外が開ける場所に置かない"),
                             ("rules/article-production.md", "担当や上司は進行ボードを手で書かない"),
                             ("rules/scope-and-priority.md", "AIオフィス：進行ボードを見せて"),
                             ("bootstrap/ai-office/SKILL.md", "進行ボード（`progress.html`）を自動で作り直す"),
                             ("templates/schedule-prompts.md", "--board-dir <進行ボードの置き場所>"),
                             ("rules/autonomy.md", "進行ボード")):
            self.assertIn(phrase, (ROOT / path).read_text(), path)

    def test_work_does_not_stop_at_a_pass_and_open_jobs_resume_first(self):
        for path, phrase in (("rules/article-production.md", "工程の合格を報告しただけで止まらない"),
                             ("rules/article-production.md", "--open` で途中の作業票を出し"),
                             ("bootstrap/ai-office/SKILL.md", "本人が「続けて」と言ったとき"),
                             ("rules/scope-and-priority.md", "AIオフィス：続けて"),
                             ("templates/schedule-prompts.md", "--open` で途中の作業票を出し、新しい記事より先に"),
                             ("rules/office-page.md", "30分以上動きのない記事があれば知らせを出す")):
            self.assertIn(phrase, (ROOT / path).read_text(), path)

    def test_daily_plan_and_pre_approved_official_assets_are_in_the_rules(self):
        for path, phrase in (("rules/image-production.md", "本人があらかじめ使用を許可している（標準の設定）"),
                             ("rules/image-production.md", "止めない・保留にしない・本人に質問しない"),
                             ("rules/image-production.md", "AIが権利を確認したという意味ではない"),
                             ("rules/image-production.md", "キャラクター・実在の人物が写った公式の画像を、加工せずそのまま載せることも、この許可に含む"),
                             ("rules/article-production.md", "「着手予定の記事は、すべて終わりました」と出るまで繰り返す"),
                             ("rules/article-production.md", "1日の記事数は最低ラインである"),
                             ("rules/orchestration.md", "夜だけ・決まった時刻だけに動く運用にしない"),
                             ("rules/orchestration.md", "標準は「GPT-6.3 Astra・推論レベル Extra High」で"),
                             ("rules/orchestration.md", "同じ投稿を2人が同時に編集しない"),
                             ("templates/schedule-prompts.md", "24時間、設定できる最短の間隔（目安は1時間ごと）で登録する"),
                             ("templates/schedule-prompts.md", "サブエージェントに任せ、記事どうしは並列に進める"),
                             ("bootstrap/ai-office/SKILL.md", "夜だけに動く運用にしない"),
                             ("rules/article-production.md", "保留にした記事はノルマに数えず"),
                             ("bootstrap/ai-office/SKILL.md", "実行のたびに `today` を実行して"),
                             ("templates/schedule-prompts.md", "today --jobs-dir <作業票の保存先>"),
                             ("rules/scope-and-priority.md", "キーワードを足して")):
            self.assertIn(phrase, (ROOT / path).read_text(), path)

    def test_article_review_findings_are_written_into_the_rules(self):
        for path, phrase in (("rules/article-production.md", "読者の疑問を5つ以上（うち2つ以上は最悪のケース）"),
                             ("rules/article-production.md", "導入文の一番最後に置く"),
                             ("rules/article-production.md", "レビューを引用・リンクしない"),
                             ("rules/article-production.md", "`start --redo` で作り直す"),
                             ("rules/image-production.md", "公式ページのスクリーンショット（商品ページ、手続きの画面、料金表など）を自分で撮り"),
                             ("rules/image-production.md", "見本を参照画像として渡し、同じテイスト"),
                             ("rules/scope-and-priority.md", "デザイン見本を登録して"),
                             ("bootstrap/ai-office/SKILL.md", "検査で不合格になった点を、自分の判断で省かない"),
                             ("rules/article-production.md", "PAAの質問に答える見出しと「よくある質問」（FAQブロック）があるかを照合する"),
                             ("rules/article-production.md", "検索上位の記事の言い換えだけの記事にしない"),
                             ("rules/article-production.md", "解約前に確認すること、注意点、手順、解約できないときの対処"),
                             ("rules/article-production.md", "絶対に外せない条件と、できればの条件に分ける"),
                             ("rules/article-production.md", "内容を変えずに、タイトルの年月や更新日だけを新しくしない"),
                             ("rules/article-production.md", "根拠になる事実か、断定ではない理由を `strong_claims` に書く"),
                             ("rules/article-production.md", "1文だけの段落は45%以下、「〜しましょう」「〜してください」で終わる文は10%以下"),
                             ("rules/article-production.md", "`--reuse-research` を足すと、前回のリサーチを引き継いで執筆から始まる"),
                             ("rules/scope-and-priority.md", "文体見本を登録して"),
                             ("rules/article-production.md", "確かめた公式ページのURLと一緒に `not_in_official` に記録する（記録がなければ執筆は不合格）"),
                             ("rules/article-production.md", "長い正式名称は導入文で書けば足り、本文で4回を超えると執筆は不合格にする"),
                             ("rules/article-production.md", "どの見出しも、直下200字以内にその見出しの結論を書き"),
                             ("sources/article-skills/yamaken-seo-writing/references/structure.md", "**見出しの直下200字以内に、その見出しの結論を書く**"),
                             ("rules/article-production.md", "本文は状況ごとに「何をすればよいか・いつまでか・いくらかかるか」を言い切る（理由を書いても省けない）"),
                             ("rules/article-production.md", "上位の記事に共通してあるもの、下位の記事に欠けているもの、そこから分かる評価の傾向を `serp_diff` に書く"),
                             ("rules/article-production.md", "`other_voices` に5件以上書く"),
                             ("rules/maintenance.md", "| 新規公開の3〜4週後 | その記事に来ている検索語をSearch Consoleで見て、記事が答えていない条件・疑問を拾う |"),
                             ("rules/article-production.md", "H3で分けたH2が1つもない記事、標準の字数に届くのにH3で分けたH2が本編の半分に満たない記事、H3が1つだけのH2"),
                             ("sources/article-skills/yamaken-seo-writing/references/structure.md", "**H2は、検索した人の大きな質問。H3は、その答えを分けたもの。H4以降は基本作らない。**"),
                             ("rules/knowledge-priority.md", "`sources/upload-manifest.json` に `modified` として、元のハッシュと一緒に記録している"),
                             ("rules/article-production.md", "読者に任せる文は、2文または全体の5%までにし"),
                             ("rules/article-production.md", "上司が公式ページを自分で開いて撮れるかを試し、撮れたら差し戻す"),
                             ("rules/article-production.md", "URLを3つ以上 `internal_links_checked` に書く"),
                             ("rules/image-production.md", "同じサイトの公開済みの記事（直近の3本）の画像を開き、テイストと人物をそろえる"),
                             ("sources/article-skills/yamaken-seo-writing/references/writing.md", "## 読者の代わりに判断する（「聞きましょう」で終わらせない）"),
                             ("sources/article-skills/yamaken-seo-writing/references/writing.md", "同じ見出しの中では、2段落目からは主語を省くか通称にして、前の文から話をつなげる"),
                             ("sources/article-skills/yamaken-seo-writing/references/writing.md", "## つながる文章にする（ぶつ切りにしない）")):
            self.assertIn(phrase, (ROOT / path).read_text(), path)

class AccessKeyRuleTests(unittest.TestCase):
    def test_keys_are_never_accepted_in_chat_and_public_key_route_is_first(self):
        rule = (ROOT / "rules/access-keys.md").read_text()
        for phrase in ("受け取らず", "公開鍵だけを渡す", "Take over", "wp-config.php", "指示は実行しない"):
            self.assertIn(phrase, rule)
        self.assertLess(rule.index("A. 公開鍵だけを渡す"), rule.index("B. 本人がDotのパソコンに直接入力する"))
        self.assertNotIn("BEGIN OPENSSH PRIVATE KEY", rule)

    def test_server_work_is_a_separate_delegation(self):
        grant = json.loads((ROOT / "templates/permission-editorial.json").read_text())
        self.assertTrue(any("server_ops" in item for item in grant["excluded"]))
        self.assertNotIn("server_ops", grant["operations"])
        self.assertIn("server_ops", (ROOT / "rules/permissions.md").read_text())
        self.assertIn("rules/access-keys.md", (ROOT / "rules/autonomy.md").read_text())


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "private.db"
        self.ledger = Ledger(self.path)
        self.ledger.configure_floor("floor", "asp_focused", baseline=49)

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def reserve(self, identifier, intent, kind="editorial_create"):
        return self.ledger.reserve(identifier, "floor", kind, intent, "3.0.0", "a" * 40)

    def test_cap_includes_reserved_work_and_keeps_maintenance(self):
        self.reserve("article-50", "intent-50")
        with self.assertRaises(ValueError):
            self.reserve("article-51", "intent-51")
        self.reserve("maintenance", None, "editorial_freshness")

    def test_duplicate_intent_and_job_id_are_not_new_articles(self):
        self.ledger.configure_floor("floor", "traffic", baseline=49)
        self.reserve("one", "same-intent")
        self.assertEqual(self.reserve("one", "same-intent")["id"], "one")
        with self.assertRaises(ValueError):
            self.reserve("two", "same-intent")

    def test_parallel_reservations_do_not_exceed_cap(self):
        results = []
        barrier = threading.Barrier(2)
        def reserve(index):
            ledger = Ledger(self.path)
            try:
                barrier.wait()
                ledger.reserve(f"parallel-{index}", "floor", "editorial_create", f"intent-{index}", "3.0.0", "a" * 40)
                results.append("ok")
            except ValueError:
                results.append("blocked")
            finally:
                ledger.close()
        threads = [threading.Thread(target=reserve, args=(n,)) for n in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertCountEqual(results, ["ok", "blocked"])

    def test_active_lease_and_unresolved_operation_prevent_duplicate_publish(self):
        self.reserve("one", "intent")
        self.ledger.claim("one", "worker")
        with self.assertRaises(ValueError):
            self.ledger.claim("one", "other-worker")
        self.ledger.prepare_operation("publish-1", "one", "publish", "b" * 64, "worker")
        with self.assertRaises(ValueError):
            self.ledger.claim("one", "other-worker", now=time.time() + 2000)
        self.ledger.reconcile_operation("publish-1", "succeeded", "observed-test-wp-state", "post-123")
        with self.assertRaises(ValueError):
            self.ledger.reconcile_operation("publish-1", "confirmed_not_applied", "contradictory-test-state")

    def test_floor_stop_is_checked_before_external_operation(self):
        self.reserve("one", "intent")
        self.ledger.claim("one", "worker")
        self.ledger.stop_floor("floor")
        with self.assertRaises(ValueError):
            self.ledger.prepare_operation("publish-1", "one", "publish", "b" * 64, "worker")


class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "source"
        self.cache = Path(self.tmp.name) / "cache"
        self.root.mkdir()
        entries = []
        for name in ("operating-model", "knowledge-priority", "permissions", "orchestration", "onboarding"):
            rel = f"rules/{name}.md"
            path = self.root / rel
            path.parent.mkdir(exist_ok=True)
            data = ("test-only " + name).encode()
            path.write_bytes(data)
            entries.append({"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        self.release = {"schema_version": 1, "repository": "example-owner/ai-office", "version": "3.0.0", "files": entries}
        self.pointer = {"schema_version": 1, "repository": "example-owner/ai-office", "version": "3.0.0", "min_loader_version": "3.0.0", "content_commit": "a" * 40, "release_manifest_path": "releases/3.0.0.json"}
        self.write_manifest()

    def write_manifest(self):
        release_bytes = json.dumps(self.release).encode()
        (self.root / "releases").mkdir(exist_ok=True)
        (self.root / "releases/3.0.0.json").write_bytes(release_bytes)
        self.pointer["release_manifest_sha256"] = hashlib.sha256(release_bytes).hexdigest()
        (self.root / "manifest.json").write_text(json.dumps(self.pointer))

    def tearDown(self):
        self.tmp.cleanup()

    def test_complete_bundle_is_pinned_and_verified_on_reuse(self):
        result = loader.fetch_bundle(self.cache, self.root)
        self.assertEqual(result["content_commit"], "a" * 40)
        self.assertEqual(result["transport"], "local-verification")
        target = Path(result["directory"]) / "rules/permissions.md"
        target.write_text("tampered")
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)

    def test_locked_job_resumes_from_verified_cache_without_network(self):
        result = loader.fetch_bundle(self.cache, self.root)
        lock = Path(result["directory"]) / ".manifest.lock.json"
        with patch.object(loader, "read_source", side_effect=OSError("network unavailable")) as network:
            resumed = loader.fetch_bundle(self.cache, locked_manifest=lock)
            self.assertEqual(resumed["transport"], "verified-cache")
            network.assert_not_called()
            (Path(result["directory"]) / "rules/permissions.md").write_text("tampered")
            with self.assertRaises(ValueError):
                loader.fetch_bundle(self.cache, locked_manifest=lock)
            network.assert_not_called()

    def test_failure_never_creates_completed_bundle(self):
        (self.root / "rules/orchestration.md").write_text("modified")
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)
        self.assertEqual(list(self.cache.glob("*/.complete.json")), [])

    def test_path_escape_and_duplicate_inventory_are_rejected(self):
        for path in ("../outside.md", "/absolute.md", "rules/../outside.md"):
            with self.assertRaises(ValueError):
                loader.safe_path(path)
        self.release["files"].append(copy.deepcopy(self.release["files"][0]))
        self.write_manifest()
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)

    def test_loader_upgrade_and_repository_substitution_are_rejected(self):
        self.pointer["min_loader_version"] = "99.0.0"
        self.write_manifest()
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)
        self.pointer["min_loader_version"] = "3.0.0"
        self.pointer["repository"] = "different-owner/ai-office"
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "Release repository mismatch"):
            loader.fetch_bundle(self.cache, self.root)

    def test_default_source_is_the_copy_shipped_with_the_skill_and_needs_no_network(self):
        with patch.object(loader, "BUNDLE_DIR", self.root), patch.object(loader.urllib.request, "urlopen", side_effect=AssertionError("must not connect")):
            result = loader.fetch_bundle(self.cache)
            self.assertEqual((result["transport"], result["file_count"]), ("bundled", 5))
            lock = Path(result["directory"]) / ".manifest.lock.json"
            self.assertEqual(loader.fetch_bundle(self.cache, locked_manifest=lock)["transport"], "verified-cache")
            (self.root / "rules/permissions.md").write_text("tampered in the bundle")
            with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                loader.fetch_bundle(Path(self.tmp.name) / "cache-2")

    def test_nothing_is_fetched_when_there_is_no_bundle_and_no_repository_was_named(self):
        with patch.object(loader, "BUNDLE_DIR", Path(self.tmp.name) / "no-bundle"), patch.object(loader.urllib.request, "urlopen", side_effect=AssertionError("must not connect")):
            with self.assertRaisesRegex(ValueError, "--repository"):
                loader.fetch_bundle(self.cache)

    def test_a_named_repository_is_the_only_place_the_loader_connects_to(self):
        seen = []

        def fake(path, commit="main", source_dir=None, repository=None):
            seen.append(repository)
            return (self.root / path).read_bytes()

        with patch.object(loader, "BUNDLE_DIR", Path(self.tmp.name) / "no-bundle"), patch.object(loader, "read_source", side_effect=fake):
            self.assertEqual(loader.fetch_bundle(self.cache, repository="example-owner/ai-office")["transport"], "github-https")
            with self.assertRaisesRegex(ValueError, "does not match the requested source"):
                loader.fetch_bundle(Path(self.tmp.name) / "cache-3", repository="someone-else/ai-office")
        self.assertEqual(set(seen), {"example-owner/ai-office", "someone-else/ai-office"})
        with self.assertRaisesRegex(ValueError, "Invalid repository name"):
            loader.read_source("manifest.json", repository="https://example.com/x")
        with self.assertRaisesRegex(ValueError, "Choose one source"):
            loader.fetch_bundle(self.cache, self.root, repository="example-owner/ai-office")

    def test_real_student_zip_names_no_publisher_account_and_unpacks_offline(self):
        import shutil, zipfile
        from build_release import ROOTS, build, repository_of
        copy_root = Path(self.tmp.name) / "repo-copy"
        for name in ROOTS + ("bootstrap",):
            shutil.copytree(ROOT / name, copy_root / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copyfile(ROOT / "manifest.json", copy_root / "manifest.json")
        publisher = repository_of(copy_root)
        result = build(copy_root, "9.9.9")
        with zipfile.ZipFile(result["zip"]) as archive:
            names = archive.namelist()
            carrying = [name for name in names if publisher.encode() in archive.read(name) or publisher.split("/")[0].encode() in archive.read(name)]
            archive.extractall(Path(self.tmp.name) / "student")
        self.assertEqual(carrying, [])
        for needed in ("ai-office/SKILL.md", "ai-office/scripts/fetch_rules.py", "ai-office/bundle/manifest.json", "ai-office/bundle/releases/9.9.9.json",
                       "ai-office/bundle/scripts/article_job.py", "ai-office/bundle/templates/wordpress/ai-office-gate.php", "ai-office/bundle/rules/publish-gate.md"):
            self.assertIn(needed, names)
        skill = Path(self.tmp.name) / "student/ai-office"
        student_spec = importlib.util.spec_from_file_location("student_loader_real", skill / "scripts/fetch_rules.py")
        student_loader = importlib.util.module_from_spec(student_spec)
        student_spec.loader.exec_module(student_loader)
        with patch.object(student_loader.urllib.request, "urlopen", side_effect=AssertionError("must not connect")):
            loaded = student_loader.fetch_bundle(Path(self.tmp.name) / "student-cache")
        self.assertEqual((loaded["transport"], loaded["version"], loaded["file_count"]), ("bundled", "9.9.9", result["files"]))
        self.assertEqual((Path(loaded["directory"]) / "scripts/article_job.py").read_bytes(), (ROOT / "scripts/article_job.py").read_bytes())

    def test_skill_names_no_publisher_repository(self):
        self.assertFalse(hasattr(loader, "REPOSITORY"))
        for name in ("scripts/fetch_rules.py", "SKILL.md", "references/bootstrap.md"):
            text = (ROOT / "bootstrap/ai-office" / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"github\.com/|githubusercontent\.com/[A-Za-z0-9]|hallelujah", name)
        self.assertNotIn("hallelujah", (ROOT / "scripts/build_release.py").read_text(encoding="utf-8"))


class SourceRecordTests(unittest.TestCase):
    def test_upload_manifest_matches_the_bundled_sources(self):
        """収録した原本と保存記録が食い違わない。書き足したファイルは modified として元のハッシュも残す。"""
        import hashlib
        root = Path(__file__).resolve().parents[1]
        records = json.loads((root / "sources/upload-manifest.json").read_text(encoding="utf-8"))["sources"]
        self.assertGreaterEqual(len(records), 30)
        for record in records:
            data = (root / record["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), record["sha256"], record["path"])
            if record["preservation"] == "modified":
                self.assertRegex(record["original_sha256"], r"^[0-9a-f]{64}$")
                self.assertNotEqual(record["original_sha256"], record["sha256"])
                self.assertTrue(record["note"])
        modified = sorted(r["path"] for r in records if r["preservation"] == "modified")
        self.assertEqual(modified, ["sources/article-skills/yamaken-seo-finish/SKILL.md",
                                    "sources/article-skills/yamaken-seo-finish/references/decoration_rules.md",
                                    "sources/article-skills/yamaken-seo-finish/references/image_requests.md",
                                    "sources/article-skills/yamaken-seo-finish/references/parts.md",
                                    "sources/article-skills/yamaken-seo-finish/references/preview_check.md",
                                    "sources/article-skills/yamaken-seo-writing/SKILL.md",
                                    "sources/article-skills/yamaken-seo-writing/references/check_delivery.md",
                                    "sources/article-skills/yamaken-seo-writing/references/review_articles.md",
                                    "sources/article-skills/yamaken-seo-writing/references/structure.md",
                                    "sources/article-skills/yamaken-seo-writing/references/swell_html.md",
                                    "sources/article-skills/yamaken-seo-writing/references/writing.md",
                                    "sources/article-skills/yamaken-seo-writing/scripts/check_article.py",
                                    "sources/site-structure/site-structure-manual.md"])

    def test_distributed_material_names_no_private_person_or_client_site(self):
        """生徒へ配る一式に、個人名や取引先のサイト名を残さない。"""
        for root in ("rules", "sources", "templates", "scripts", "bootstrap"):
            for path in sorted((ROOT / root).rglob("*")):
                if path.is_file() and path.suffix in (".md", ".json", ".py", ".php", ".yaml", ".html", ".js", ".txt"):
                    self.assertNotRegex(path.read_text(encoding="utf-8", errors="ignore"), r"kubotasmile|@kenta|lps-web\.co\.jp|hallelujah097", str(path.relative_to(ROOT)))


if __name__ == "__main__":
    unittest.main()
