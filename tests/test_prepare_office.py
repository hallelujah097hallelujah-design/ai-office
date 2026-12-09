import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import prepare_office


class PrepareOfficeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.bundle = self.base / "bundle"
        self.template = self.bundle / "templates/pixel-office"
        self.destination = self.base / "office"
        self.manifest = {
            "schema_version": 1,
            "template_id": "ai-office-pixel",
            "ui_version": "1.0.0",
            "default_mode": "live",
            "files": [],
        }
        self.original = {}
        for relative in prepare_office.UI_FILES:
            # Include binary bytes and CRLF to catch accidental text regeneration.
            data = ("fixture: " + relative + "\r\n日本語\n").encode("utf-8") + b"\x00\xff"
            if relative == "index.html":
                data = (
                    '<!doctype html>\r\n<html lang="ja" data-office-mode="live" '
                    'data-office-template="ai-office-pixel" data-office-template-version="1.0.0">'
                    '<head><meta charset="utf-8"></head><body>日本語\r\n</body></html>\r\n'
                ).encode("utf-8")
            self.original[relative] = data
            path = self.template / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            self.manifest["files"].append({
                "path": relative,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        self.write_manifest()
        self.pointer = {"version": "3.1.0", "content_commit": "a" * 40}
        (self.bundle / "manifest.json").write_text(json.dumps(self.pointer), encoding="utf-8")

    def write_manifest(self):
        (self.template / "template-manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def replace_html_and_refresh_manifest(self, data):
        (self.template / "index.html").write_bytes(data)
        item = next(item for item in self.manifest["files"] if item["path"] == "index.html")
        item.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        self.write_manifest()

    def cli(self, *arguments):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/prepare_office.py"), *arguments],
            cwd=self.base,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_exact_copy_and_provenance_with_relative_paths(self):
        result = self.cli("install", "--bundle", "bundle", "--destination", "office", "--purpose", "new-office")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        for relative, expected in self.original.items():
            self.assertEqual((self.destination / relative).read_bytes(), expected)
        self.assertEqual(
            {str(path.relative_to(self.destination)) for path in self.destination.rglob("*") if path.is_file()},
            set(prepare_office.UI_FILES) | {"office-installation.json"},
        )
        receipt = json.loads((self.destination / "office-installation.json").read_text())
        self.assertEqual(receipt["source_rules_version"], "3.1.0")
        self.assertEqual(receipt["source_commit"], "a" * 40)
        self.assertEqual(receipt["template_id"], "ai-office-pixel")
        self.assertEqual(receipt["ui_version"], "1.0.0")
        self.assertEqual(receipt["mode"], "live")
        self.assertEqual(receipt["files"], self.manifest["files"])
        self.assertEqual(output["checks"], {"source_match": True, "deployed": False, "backend_connected": False})

    def test_empty_destination_is_supported(self):
        self.destination.mkdir()
        prepare_office.install(self.bundle, self.destination)
        self.assertEqual((self.destination / "index.html").read_bytes(), self.original["index.html"])

    def test_changed_ui_rejected_even_with_forged_receipt(self):
        prepare_office.install(self.bundle, self.destination)
        target = self.destination / "app.js"
        target.write_bytes(target.read_bytes() + b"changed")
        receipt_path = self.destination / "office-installation.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["checks"] = {"source_match": True, "deployed": True, "backend_connected": True}
        for item in receipt["files"]:
            if item["path"] == "app.js":
                item.update(bytes=target.stat().st_size, sha256=hashlib.sha256(target.read_bytes()).hexdigest())
        receipt_path.write_text(json.dumps(receipt))
        result = self.cli("verify", "--bundle", str(self.bundle), "--destination", str(self.destination))
        self.assertEqual(result.returncode, 1)
        self.assertIn("app.js", json.loads(result.stderr)["error"])

    def test_missing_ui_file_is_rejected(self):
        prepare_office.install(self.bundle, self.destination)
        (self.destination / "state.js").unlink()
        result = self.cli("verify", "--bundle", str(self.bundle), "--destination", str(self.destination))
        self.assertEqual(result.returncode, 1)
        self.assertIn("state.js", json.loads(result.stderr)["error"])

    def test_source_mismatch_is_rejected_before_destination_creation(self):
        # Change the last file so earlier, valid entries must not be copied first.
        (self.template / prepare_office.UI_FILES[-1]).write_bytes(b"changed source")
        with self.assertRaisesRegex(ValueError, "Source file does not match"):
            prepare_office.install(self.bundle, self.destination)
        self.assertFalse(self.destination.exists())

    def test_same_size_source_hash_mismatch_is_rejected(self):
        path = self.template / "index.html"
        data = path.read_bytes()
        path.write_bytes(b"X" + data[1:])
        with self.assertRaisesRegex(ValueError, "Source file does not match"):
            prepare_office.install(self.bundle, self.destination)
        self.assertFalse(self.destination.exists())

    def test_nonempty_destination_and_existing_data_are_preserved(self):
        self.destination.mkdir()
        (self.destination / "office.db").write_bytes(b"private runtime state")
        (self.destination / "index.html").write_bytes(b"existing UI")
        before = {path.name: path.read_bytes() for path in self.destination.iterdir()}
        result = self.cli("install", "--bundle", str(self.bundle), "--destination", str(self.destination))
        self.assertEqual(result.returncode, 1)
        self.assertIn("staging", json.loads(result.stderr)["error"])
        self.assertEqual({path.name: path.read_bytes() for path in self.destination.iterdir()}, before)

    def test_path_traversal_and_unexpected_inventory_paths_are_rejected(self):
        original = copy.deepcopy(self.manifest)
        for relative in ("../outside.js", "/absolute.js", "assets/../index.html", "assets//office-floor.webp", "assets\\office-floor.webp", "extra.js"):
            with self.subTest(path=relative):
                self.manifest = copy.deepcopy(original)
                self.manifest["files"][0]["path"] = relative
                self.write_manifest()
                with self.assertRaises(ValueError):
                    prepare_office.install(self.bundle, self.destination)
                self.assertFalse(self.destination.exists())

    def test_duplicate_or_missing_inventory_is_rejected(self):
        original = copy.deepcopy(self.manifest)
        self.manifest["files"].append(copy.deepcopy(self.manifest["files"][0]))
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            prepare_office.install(self.bundle, self.destination)
        self.manifest = original
        self.manifest["files"].pop()
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "exactly the seven"):
            prepare_office.install(self.bundle, self.destination)
        self.assertFalse(self.destination.exists())

    def test_source_file_symlink_is_rejected(self):
        target = self.template / "index.html"
        outside = self.base / "outside.html"
        outside.write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            prepare_office.install(self.bundle, self.destination)
        self.assertFalse(self.destination.exists())

    def test_source_parent_symlink_is_rejected_even_when_contents_match(self):
        assets = self.template / "assets"
        real_assets = self.base / "real-assets"
        assets.rename(real_assets)
        assets.symlink_to(real_assets, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            prepare_office.install(self.bundle, self.destination)
        self.assertFalse(self.destination.exists())

    def test_bundle_and_destination_symlinks_are_rejected(self):
        alias = self.base / "alias"
        alias.symlink_to(self.bundle, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            prepare_office.install(alias, self.destination)
        outside = self.base / "outside"
        outside.mkdir()
        self.destination.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            prepare_office.install(self.bundle, self.destination)
        self.assertEqual(list(outside.iterdir()), [])

    def test_destination_parent_symlink_is_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        alias = self.base / "alias"
        alias.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            prepare_office.install(self.bundle, alias / "office")
        self.assertEqual(list(outside.iterdir()), [])

    def test_destination_ui_symlink_is_rejected_by_verify(self):
        prepare_office.install(self.bundle, self.destination)
        path = self.destination / "styles.css"
        path.unlink()
        path.symlink_to(self.template / "styles.css")
        with self.assertRaisesRegex(ValueError, "Symbolic links"):
            prepare_office.verify(self.bundle, self.destination)

    def test_overlapping_directories_are_rejected(self):
        for destination in (self.bundle, self.bundle / "new-office", self.base):
            with self.subTest(destination=destination):
                with self.assertRaisesRegex(ValueError, "overlap"):
                    prepare_office.install(self.bundle, destination)
        self.assertFalse((self.bundle / "new-office").exists())

    def test_verify_checks_files_and_never_claims_backend_or_deployment(self):
        prepare_office.install(self.bundle, self.destination)
        receipt = self.destination / "office-installation.json"
        receipt.write_text(json.dumps({"checks": {"deployed": True, "backend_connected": True}}))
        runtime = self.destination / "runtime"
        runtime.mkdir()
        (runtime / "private.db").write_bytes(b"retain this data")
        (self.destination / "hosting.json").write_text('{"test": true}')
        result = prepare_office.verify(self.bundle, self.destination)
        self.assertEqual(result["checks"], {"source_match": True, "deployed": False, "backend_connected": False})
        self.assertEqual((runtime / "private.db").read_bytes(), b"retain this data")
        self.assertEqual(json.loads(receipt.read_text())["checks"]["deployed"], True)
        receipt.unlink()
        self.assertTrue(prepare_office.verify(self.bundle, self.destination)["checks"]["source_match"])

    def test_verify_also_rejects_changed_source(self):
        prepare_office.install(self.bundle, self.destination)
        (self.template / "demo-data.js").write_bytes(b"source changed later")
        with self.assertRaisesRegex(ValueError, "Source file does not match"):
            prepare_office.verify(self.bundle, self.destination)

    def test_lockfile_provenance_and_unknown_provenance(self):
        (self.bundle / "manifest.json").rename(self.bundle / ".manifest.lock.json")
        result = prepare_office.install(self.bundle, self.destination)
        self.assertEqual(result["source_rules_version"], "3.1.0")
        self.assertEqual(result["source_commit"], "a" * 40)
        (self.bundle / ".manifest.lock.json").unlink()
        result = prepare_office.verify(self.bundle, self.destination)
        self.assertIsNone(result["source_rules_version"])
        self.assertIsNone(result["source_commit"])

    def test_missing_arguments_are_json_errors_with_exit_one(self):
        result = self.cli("install", "--bundle", str(self.bundle))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stderr)["status"], "blocked_office_preparation")

    def test_non_live_manifest_is_rejected(self):
        self.manifest["default_mode"] = "demo"
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "default_mode must be live"):
            prepare_office.install(self.bundle, self.destination)

    def test_html_contract_mismatch_is_rejected_even_with_matching_hash(self):
        for name, expected, changed in (
            ("data-office-mode", "live", "demo"),
            ("data-office-template", "ai-office-pixel", "another-template"),
            ("data-office-template-version", "1.0.0", "2.0.0"),
        ):
            original_attribute = f'{name}="{expected}"'.encode()
            for replacement in (f'{name}="{changed}"'.encode(), b""):
                with self.subTest(attribute=name, replacement=replacement):
                    data = self.original["index.html"].replace(original_attribute, replacement)
                    self.replace_html_and_refresh_manifest(data)
                    with self.assertRaisesRegex(ValueError, name + " does not match"):
                        prepare_office.install(self.bundle, self.destination)
                    self.assertFalse(self.destination.exists())

    def test_duplicate_html_attributes_are_rejected(self):
        for name, value in (
            ("data-office-mode", "live"),
            ("data-office-template", "ai-office-pixel"),
            ("data-office-template-version", "1.0.0"),
        ):
            with self.subTest(attribute=name):
                attribute = f'{name}="{value}"'.encode()
                data = self.original["index.html"].replace(attribute, attribute + b" " + attribute)
                self.replace_html_and_refresh_manifest(data)
                with self.assertRaisesRegex(ValueError, "Duplicate html attribute"):
                    prepare_office.install(self.bundle, self.destination)
                self.assertFalse(self.destination.exists())

    def test_missing_or_duplicate_html_elements_are_rejected(self):
        for data in (b"<!doctype html><div>missing html element</div>", self.original["index.html"] * 2):
            with self.subTest(data=data):
                self.replace_html_and_refresh_manifest(data)
                with self.assertRaisesRegex(ValueError, "exactly one html element"):
                    prepare_office.install(self.bundle, self.destination)
                self.assertFalse(self.destination.exists())

    def test_verify_rejects_demo_html_even_when_source_and_destination_hashes_match(self):
        prepare_office.install(self.bundle, self.destination)
        data = self.original["index.html"].replace(b'data-office-mode="live"', b'data-office-mode="demo"')
        self.replace_html_and_refresh_manifest(data)
        (self.destination / "index.html").write_bytes(data)
        with self.assertRaisesRegex(ValueError, "data-office-mode does not match"):
            prepare_office.verify(self.bundle, self.destination)


if __name__ == "__main__":
    unittest.main()
