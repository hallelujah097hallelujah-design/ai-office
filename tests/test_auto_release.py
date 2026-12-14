"""Release integration tests using disposable local Git repositories only."""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import auto_release
from build_release import build

REPOSITORY = "example-owner/ai-office"


def local_git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, timeout=30)
    return result.stdout.decode("utf-8").strip()


class AutoReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ai-office-auto-release-test-")
        self.addCleanup(self.temp.cleanup)
        self.parent = Path(self.temp.name)
        self.repo = self.parent / "checkout"
        self.repo.mkdir()
        local_git(self.repo, "init", "--initial-branch=main")
        self.configure(self.repo)
        self.write(".gitignore", "__pycache__/\n*.pyc\n")
        for name in ("operating-model", "knowledge-priority", "permissions", "orchestration", "onboarding"):
            self.write(f"rules/{name}.md", f"Test fixture: {name}\n")
        self.write("bootstrap/ai-office/SKILL.md", "Test fixture bootstrap\n")
        for name in ("scripts/build_release.py", "scripts/auto_release.py", "bootstrap/ai-office/scripts/fetch_rules.py"):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)
        self.commit_all("test fixture sources")
        initial = build(self.repo, "3.0.0", REPOSITORY)
        content_commit = self.commit_all("test fixture release")
        self.initial_pointer = {
            "schema_version": 1, "repository": REPOSITORY, "version": "3.0.0",
            "min_loader_version": "3.0.0", "content_commit": content_commit,
            "release_manifest_path": "releases/3.0.0.json",
            "release_manifest_sha256": initial["manifest_sha256"],
            "operator_note": "preserve this test-only field"
        }
        self.write("manifest.json", json.dumps(self.initial_pointer, indent=2) + "\n")
        self.base = self.commit_all("test fixture pointer")

    def configure(self, repo):
        local_git(repo, "config", "user.name", "AI Office local test")
        local_git(repo, "config", "user.email", "local-test@invalid")
        local_git(repo, "config", "commit.gpgsign", "false")

    def write(self, relative, text):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit_all(self, message):
        local_git(self.repo, "add", "--all")
        local_git(self.repo, "commit", "-m", message)
        return local_git(self.repo, "rev-parse", "HEAD")

    def change_source(self):
        self.write("rules/permissions.md", "Changed test fixture rules\n")
        self.base = self.commit_all("test source change")

    def add_local_remote(self):
        self.remote = self.parent / "local-only.git"
        self.remote.mkdir()
        local_git(self.remote, "init", "--bare", "--initial-branch=main")
        local_git(self.repo, "remote", "add", "origin", str(self.remote))
        local_git(self.repo, "push", "origin", "HEAD:refs/heads/main")

    def test_unchanged_sources_create_nothing(self):
        before = sorted(str(p.relative_to(self.repo)) for p in (self.repo / "releases").glob("*.json"))
        with patch.object(auto_release, "build", side_effect=AssertionError("build must not run")):
            result = auto_release.release(self.repo, expected_head=self.base)
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(local_git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(sorted(str(p.relative_to(self.repo)) for p in (self.repo / "releases").glob("*.json")), before)

    def test_no_push_makes_two_commits_and_loader_reads_one_pinned_commit(self):
        self.change_source()
        result = auto_release.release(self.repo, expected_head=self.base)
        self.assertEqual(result["status"], "prepared")
        self.assertFalse(result["pushed"])
        self.assertEqual(result["version"], "3.0.1")
        self.assertEqual(local_git(self.repo, "rev-list", "--count", f"{self.base}..HEAD"), "2")
        pointer = json.loads((self.repo / "manifest.json").read_text())
        self.assertEqual(pointer["min_loader_version"], self.initial_pointer["min_loader_version"])
        self.assertEqual(pointer["operator_note"], self.initial_pointer["operator_note"])
        self.assertEqual(pointer["content_commit"], result["content_commit"])
        self.assertEqual(local_git(self.repo, "rev-parse", "HEAD^"), result["content_commit"])
        self.assertEqual(json.loads(local_git(self.repo, "show", f"{result['content_commit']}:manifest.json"))["version"], "3.0.0")
        self.assertEqual(local_git(self.repo, "status", "--porcelain"), "")
        loader = auto_release.load_validator(self.repo)
        observed = []
        def read_git(path, commit="main", source_dir=None, repository=None):
            self.assertEqual(repository, REPOSITORY)
            observed.append((path, commit))
            ref = "HEAD" if commit == "main" else commit
            return auto_release.git(self.repo, "show", f"{ref}:{path}")
        with patch.object(loader, "read_source", side_effect=read_git):
            loaded = loader.fetch_bundle(self.parent / "cache", repository=REPOSITORY)
        self.assertEqual(loaded["content_commit"], result["content_commit"])
        self.assertTrue(all(ref == result["content_commit"] for path, ref in observed if path != "manifest.json"))
        self.assertTrue((self.repo / "dist/ai-office-v3.0.1-students.zip").is_file())

    def test_student_zip_carries_the_rules_and_works_with_no_connection(self):
        self.change_source()
        auto_release.release(self.repo, expected_head=self.base)
        unpacked = self.parent / "attached-to-a-students-dot"
        with zipfile.ZipFile(self.repo / "dist/ai-office-v3.0.1-students.zip") as archive:
            archive.extractall(unpacked)
        skill = unpacked / "ai-office"
        pointer = json.loads((skill / "bundle/manifest.json").read_text())
        self.assertEqual((pointer["source"], pointer["version"], pointer["repository"]), ("bundle", "3.0.1", "ai-office/bundled"))
        with zipfile.ZipFile(self.repo / "dist/ai-office-v3.0.1-students.zip") as archive:
            carrying = [name for name in archive.namelist() if REPOSITORY.encode() in archive.read(name)]
        self.assertEqual(carrying, [], "the ZIP given to students must not name the publisher's repository")
        spec = importlib.util.spec_from_file_location("student_loader", skill / "scripts/fetch_rules.py")
        student_loader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(student_loader)
        with patch.object(student_loader.urllib.request, "urlopen", side_effect=AssertionError("a student's Dot must not connect to the publisher")):
            loaded = student_loader.fetch_bundle(self.parent / "student-cache")
        self.assertEqual((loaded["transport"], loaded["version"]), ("bundled", "3.0.1"))
        release = json.loads((self.repo / "releases/3.0.1.json").read_text())
        self.assertEqual(loaded["file_count"], len(release["files"]))
        self.assertEqual((Path(loaded["directory"]) / "rules/permissions.md").read_text(), "Changed test fixture rules\n")
        second = build(self.repo, "3.0.1")
        self.assertEqual(second["zip_sha256"], hashlib.sha256((self.repo / "dist/ai-office-v3.0.1-students.zip").read_bytes()).hexdigest())

    def test_dirty_tree_and_wrong_head_are_rejected_before_generation(self):
        self.write("notes.txt", "uncommitted fixture\n")
        with self.assertRaisesRegex(auto_release.AutoReleaseError, "not clean"):
            auto_release.release(self.repo, expected_head=self.base)
        (self.repo / "notes.txt").unlink()
        self.write("rules/permissions.md", "uncommitted edit\n")
        with self.assertRaisesRegex(auto_release.AutoReleaseError, "not clean"):
            auto_release.release(self.repo, expected_head=self.base)
        local_git(self.repo, "restore", "rules/permissions.md")
        with self.assertRaisesRegex(auto_release.AutoReleaseError, "HEAD changed"):
            auto_release.release(self.repo, expected_head="a" * 40)
        self.assertEqual(local_git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertFalse((self.repo / "releases/3.0.1.json").exists())

    def test_existing_release_tampering_is_rejected(self):
        self.change_source()
        path = self.repo / "releases/3.0.0.json"
        path.write_text(path.read_text() + "\n")
        self.base = self.commit_all("test tampered historical inventory")
        with self.assertRaisesRegex(auto_release.AutoReleaseError, "immutable release"):
            auto_release.release(self.repo, expected_head=self.base)
        self.assertFalse((self.repo / "releases/3.0.1.json").exists())

    def test_rollback_never_reuses_an_existing_patch_version(self):
        self.change_source()
        self.write("releases/3.0.4.json", "{}\n")
        self.base = self.commit_all("test previously occupied patch version")
        result = auto_release.release(self.repo, expected_head=self.base)
        self.assertEqual(result["version"], "3.0.5")
        self.assertEqual((self.repo / "releases/3.0.4.json").read_text(), "{}\n")

    def test_bootstrap_change_requires_compatibility_review(self):
        self.change_source()
        self.write("bootstrap/ai-office/SKILL.md", "Changed bootstrap fixture\n")
        self.base = self.commit_all("test bootstrap change")
        with self.assertRaisesRegex(auto_release.AutoReleaseError, "Bootstrap changed"):
            auto_release.release(self.repo, expected_head=self.base)

    def test_successful_local_remote_publish_uses_one_non_force_push(self):
        self.change_source()
        self.add_local_remote()
        original_git = auto_release.git
        pushes = []
        def observe(repo, *args):
            if args[0] == "push":
                pushes.append(args)
            return original_git(repo, *args)
        with patch.object(auto_release, "git", side_effect=observe):
            result = auto_release.release(self.repo, expected_head=self.base, push=True)
        self.assertEqual(result["status"], "published")
        self.assertEqual(pushes, [("push", "--porcelain", "origin", "HEAD:refs/heads/main")])
        self.assertEqual(local_git(self.remote, "rev-parse", "refs/heads/main"), result["manifest_commit"])
        remote_pointer = json.loads(local_git(self.remote, "show", "refs/heads/main:manifest.json"))
        self.assertEqual(remote_pointer["content_commit"], result["content_commit"])

    def test_competing_push_is_rejected_without_overwriting_remote(self):
        self.change_source()
        self.add_local_remote()
        rival = self.parent / "rival-checkout"
        subprocess.run(["git", "clone", str(self.remote), str(rival)], capture_output=True, check=True, timeout=30)
        self.configure(rival)
        (rival / "rival.txt").write_text("Concurrent local fixture change\n")
        local_git(rival, "add", "rival.txt")
        local_git(rival, "commit", "-m", "test concurrent update")
        rival_head = local_git(rival, "rev-parse", "HEAD")
        original_git = auto_release.git
        pushes = []
        def race(repo, *args):
            if args[0] == "push":
                pushes.append(args)
                # Advance the local bare repository after the script's last HEAD check.
                local_git(rival, "push", "origin", "HEAD:refs/heads/main")
            return original_git(repo, *args)
        with patch.object(auto_release, "git", side_effect=race):
            with self.assertRaisesRegex(auto_release.AutoReleaseError, "Normal push failed"):
                auto_release.release(self.repo, expected_head=self.base, push=True)
        self.assertEqual(pushes, [("push", "--porcelain", "origin", "HEAD:refs/heads/main")])
        self.assertEqual(local_git(self.remote, "rev-parse", "refs/heads/main"), rival_head)
        self.assertEqual(json.loads(local_git(self.remote, "show", "refs/heads/main:manifest.json"))["version"], "3.0.0")


if __name__ == "__main__":
    unittest.main()
