import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import draft_preview as dp

REQUEST = "test-" + "a" * 32
PIXELS = ["UklGRhoAAABXRUJQVlA4TA4AAAAvAAAAAAcQEf0PRET/Aw==",
          "UklGRhoAAABXRUJQVlA4TA4AAAAvAAAAAAeQmf0PRET/Aw=="]
MARKER = "<!-- 画像：GPT依頼 No.2｜挿絵 -->"


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.jobs = root / "jobs"
        self.folder = self.jobs / "task-1"
        self.out = root / "private"
        self.result = self.out / self.folder.name
        (self.folder / "images").mkdir(parents=True)
        self.job = {
            "job_id": self.folder.name, "state": "working", "stage": "draft",
            "site_url": "https://example.org", "attempts": dict.fromkeys(dp.DOWNSTREAM, 0),
            "events": [{"stage": "images", "kind": "pass"}], "passes": [],
        }
        for stage, names in dp.REQUIRED.items():
            self.job["passes"].append({"stage": stage, "files": {}})
            for name in names:
                self.artifact(name, b"{}", stage)
        self.wp = {"is_template": True, "site": self.job["site_url"], "status": "draft",
                   "post_id": None, "featured_media": None, "edit_url": "", "categories": [],
                   "slug": "", "internal_links_shortfall": "", "internal_links_checked": [],
                   "verified_on": "", "change_note": "", "read_back": {"at": "", "h2": None}}
        self.save("wordpress.json", self.wp)
        self.artifact("meta.json", b'{"title":"<script>"}', "write")
        self.artifact("article_finished.html",
                      ('<p onclick="x">Text</p><img src="https://example.org"><script>x</script>'
                       + MARKER).encode(), "finish")
        spec = {}
        for i, value in enumerate(PIXELS, 1):
            name = f"images/{i}.webp"
            self.artifact(name, base64.b64decode(value), "images")
            row = {"file": name, "no": i, "alt": '"><svg>'}
            spec["hero" if i == 1 else "body"] = row if i == 1 else [row]
        self.artifact("images.json", json.dumps(spec).encode(), "images")

    def save(self, name, data):
        (self.folder / name).write_text(json.dumps(data), encoding="utf-8")

    def artifact(self, name, data, stage):
        (self.folder / name).write_bytes(data)
        record = next(p for p in self.job["passes"] if p["stage"] == stage)
        record["files"][name] = dp.sha(data)
        self.save("job.json", self.job)

    def create(self, request=REQUEST):
        return dp.preview(self.jobs, self.folder.name, request, self.out)

    def test_private_render_and_replay(self):
        before = dp.snapshot(self.folder)[1]
        first = self.create()
        self.assertEqual(first["status"], "created")
        page = (self.result / "preview.html").read_text(encoding="utf-8")
        for unsafe in ("<script", "<svg", "onclick", "https://", "<!--"):
            self.assertNotIn(unsafe, page)
        self.assertIn("<p>Text</p>", page)
        self.assertEqual(page.count("<img "), 2)
        self.assertLess(page.index(PIXELS[0]), page.index(PIXELS[1]))
        for req in (REQUEST, "test-" + "1" * 32):
            again = self.create(req)
            self.assertEqual(again["status"], "already_processed")
            self.assertEqual(again["original_request_id"], REQUEST)
            self.assertEqual(first["preview_sha256"], again["preview_sha256"])
        self.assertEqual(before, dp.snapshot(self.folder)[1])
        self.assertEqual(self.result.stat().st_mode & 0o077, 0)

    def test_recorded_screenshots_and_materials_are_not_counted_as_article_images(self):
        spec = json.loads((self.folder / "images.json").read_text(encoding="utf-8"))
        self.artifact("images/shot-01.png", b"official page screenshot", "images")
        self.artifact("images/mat-01.png", b"official product photo", "images")
        self.artifact("images.json", json.dumps(spec).encode(), "images")
        with self.assertRaisesRegex(ValueError, "画像台帳と合格画像の対応"):
            self.create()                       # 記録のないファイルが images/ にあるときは、これまでどおり止める
        spec["screenshots"] = [{"file": "images/shot-01.png", "source_url": "https://example.org/official"}]
        spec["materials"] = [{"file": "images/mat-01.png", "kind": "product", "source_url": "https://example.org/item", "via": "screenshot"},
                             {"file": "", "kind": "product", "source_url": "https://example.org/api.jpg", "via": "api", "api": "example API"}]
        self.artifact("images.json", json.dumps(spec).encode(), "images")
        first = self.create()
        self.assertEqual((first["status"], first["hero"], first["body"]), ("created", 1, 1))
        page = (self.result / "preview.html").read_text(encoding="utf-8")
        self.assertEqual(page.count("<img "), 2)
        self.assertNotIn("official", page)

    def test_concurrent_cli(self):
        cmd = [sys.executable, str(SCRIPTS / "draft_preview.py"), "--jobs-dir", str(self.jobs),
               "--job-id", self.folder.name, "--out", str(self.out), "--request-id"]
        children = [subprocess.Popen(cmd + ["test-" + key * 32], stdout=subprocess.PIPE)
                    for key in "aabcde"]
        results = [json.loads(child.communicate(timeout=15)[0]) for child in children]
        self.assertEqual(sum(r["status"] == "created" for r in results), 1)
        self.assertEqual(sum(r["status"] == "already_processed" for r in results), 5)
        self.assertEqual(len({r["preview_sha256"] for r in results}), 1)

    def test_block_held_assigned_rewrite_and_external_history(self):
        for patch in ({"state": "held"}, {"stage": "publish"}, {"redo_of": "old"},
                      {"events": [{"kind": "take", "stage": "draft"}] + self.job["events"]},
                      {"pending_publish": True}, {"attempts": dict(self.job["attempts"], draft=1)}):
            with self.subTest(fields=patch), self.assertRaises(ValueError):
                self.save("job.json", {**self.job, **patch})
                self.create()
        self.save("job.json", self.job)
        self.save("wordpress.json", dict(self.wp, post_id=123))
        with self.assertRaises(ValueError):
            self.create()
        self.assertFalse(self.result.exists())

    def test_changed_evidence_or_missing_marker(self):
        for path in ("facts_check.json", "article_finished.html", "images/2.webp"):
            target = self.folder / path
            original = target.read_bytes()
            target.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                self.create()
            target.write_bytes(original)
        for text in ("", MARKER * 2, MARKER.replace("2", "3")):
            self.artifact("article_finished.html", text.encode(), "finish")
            with self.assertRaises(ValueError):
                self.create()
        self.assertFalse(self.result.exists())

    def test_change_while_rendering(self):
        original = dp.render

        def change(files):
            self.save("job.json", dict(self.job, state="held"))
            return original(files)

        with mock.patch.object(dp, "render", change), self.assertRaises(ValueError):
            self.create()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_paths_and_request(self):
        for job, request, out in (("../x", REQUEST, self.out), ("task-1", "live", self.out),
                                  ("task-1", REQUEST, self.folder / "out")):
            with self.assertRaises(ValueError):
                dp.preview(self.jobs, job, request, out)
        private = self.out.parent / "private.json"
        private.write_bytes(b"{}")
        target = self.folder / "research.json"
        target.unlink()
        target.symlink_to(private)
        with self.assertRaises(ValueError):
            self.create()

    def test_never_overwrite_damaged_output(self):
        self.create()
        page = self.result / "preview.html"
        page.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(page.read_bytes(), b"changed")


if __name__ == "__main__":
    unittest.main()
