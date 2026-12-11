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
        self.release = {"schema_version": 1, "repository": loader.REPOSITORY, "version": "3.0.0", "files": entries}
        self.pointer = {"schema_version": 1, "repository": loader.REPOSITORY, "version": "3.0.0", "min_loader_version": "3.0.0", "content_commit": "a" * 40, "release_manifest_path": "releases/3.0.0.json"}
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
        with self.assertRaises(ValueError):
            loader.fetch_bundle(self.cache, self.root)


if __name__ == "__main__":
    unittest.main()
