#!/usr/bin/env python3
"""Prepare two release commits; push once only when --push is explicitly set.

Run in a clean, disposable main checkout. A failed run is never rebased,
force-pushed, reset, or cleaned automatically. Start again from current main.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

from build_release import REPOSITORY, ROOTS, build


class AutoReleaseError(RuntimeError):
    pass


def git(repo, *args):
    """Use argv, never a shell; do not print remote URLs or credential errors."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, timeout=120
        )
    except subprocess.TimeoutExpired as exc:
        raise AutoReleaseError(f"git {args[0]} timed out") from exc
    if result.returncode:
        raise AutoReleaseError(f"git {args[0]} failed (exit {result.returncode})")
    return result.stdout


def text_git(repo, *args):
    return git(repo, *args).decode("utf-8").strip()


def require_clean_head(repo, expected=None):
    if Path(text_git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise AutoReleaseError("--repo must be the repository root")
    head = text_git(repo, "rev-parse", "--verify", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise AutoReleaseError("A 40-character Git commit is required")
    if expected is not None and (not re.fullmatch(r"[0-9a-f]{40}", expected) or head != expected):
        raise AutoReleaseError("HEAD changed or does not match --expected-head; use a fresh main checkout")
    if text_git(repo, "symbolic-ref", "--quiet", "--short", "HEAD") != "main":
        raise AutoReleaseError("Automatic releases run only from a main checkout")
    if git(repo, "status", "--porcelain=v1", "--untracked-files=all", "-z"):
        raise AutoReleaseError("Working tree or index is not clean; no files were cleaned automatically")
    return head


def require_remote_head(repo, expected):
    output = text_git(repo, "ls-remote", "--exit-code", "origin", "refs/heads/main")
    rows = [line.split() for line in output.splitlines()]
    if rows != [[expected, "refs/heads/main"]]:
        raise AutoReleaseError("Remote main changed; rerun from a fresh main checkout (no force-push or rebase)")


def load_validator(repo):
    path = repo / "bootstrap/ai-office/scripts/fetch_rules.py"
    if path.is_symlink() or not path.is_file():
        raise AutoReleaseError("Missing regular bootstrap loader")
    spec = importlib.util.spec_from_file_location("ai_office_release_validator", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def committed_inventory(repo, commit, validator):
    """Hash only committed blobs; ignored runtime/private files are not inputs."""
    entries = []
    raw = git(repo, "ls-tree", "-r", "-z", "--full-tree", commit, "--", *ROOTS)
    for record in raw.split(b"\0"):
        if not record:
            continue
        metadata, encoded_path = record.split(b"\t", 1)
        mode, kind, _ = metadata.decode("ascii").split()
        path = encoded_path.decode("utf-8")
        if mode not in {"100644", "100755"} or kind != "blob":
            raise AutoReleaseError("Release sources must be regular committed files")
        if "__pycache__" in Path(path).parts or path.endswith(".pyc"):
            continue
        validator.safe_path(path)
        data = git(repo, "show", f"{commit}:{path}")
        entries.append({"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return entries


def inventory_key(entries):
    return sorted((item["path"], item["sha256"], item["bytes"]) for item in entries)


def next_patch(repo, current):
    major, minor, patch = (int(part) for part in current.split("."))
    # Do not reuse a version after rolling the pointer back or leaving an orphan ZIP.
    candidates = [p.stem for p in (repo / "releases").glob("*.json")]
    candidates += [p.name.removeprefix("ai-office-v").removesuffix("-students.zip")
                   for p in (repo / "dist").glob("ai-office-v*-students.zip")]
    for value in candidates:
        if re.fullmatch(r"\d+\.\d+\.\d+", value):
            previous_major, previous_minor, previous_patch = (int(part) for part in value.split("."))
            if (previous_major, previous_minor) == (major, minor):
                patch = max(patch, previous_patch)
    return f"{major}.{minor}.{patch + 1}"


def commit_files(repo, paths, message, parent):
    if text_git(repo, "rev-parse", "HEAD") != parent:
        raise AutoReleaseError("HEAD changed before commit; use a fresh checkout")
    git(repo, "add", "--", *paths)
    staged = set(git(repo, "diff", "--cached", "--name-only", "-z").decode("utf-8").split("\0")) - {""}
    if staged != set(paths):
        raise AutoReleaseError("Unexpected staged files; release was not committed")
    git(repo, "commit", "-m", message)
    head = text_git(repo, "rev-parse", "HEAD")
    if text_git(repo, "rev-parse", "HEAD^") != parent:
        raise AutoReleaseError("Unexpected commit parent; release was not pushed")
    require_clean_head(repo, head)
    return head


def release(repo, expected_head=None, push=False):
    repo = Path(repo).resolve()
    base = require_clean_head(repo, expected_head)
    if push:
        require_remote_head(repo, base)
    manifest = repo / "manifest.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise AutoReleaseError("Create and verify the initial manifest manually before enabling automatic releases")
    validator = load_validator(repo)
    pointer = json.loads(manifest.read_bytes())
    validator.validate_pointer(pointer)
    if pointer["repository"] != REPOSITORY:
        raise AutoReleaseError("Unexpected repository")
    git(repo, "merge-base", "--is-ancestor", pointer["content_commit"], base)
    release_path = pointer["release_manifest_path"]
    previous_bytes = git(repo, "show", f"{pointer['content_commit']}:{release_path}")
    if hashlib.sha256(previous_bytes).hexdigest() != pointer["release_manifest_sha256"]:
        raise AutoReleaseError("The current pinned release checksum does not match")
    if git(repo, "show", f"{base}:{release_path}") != previous_bytes:
        raise AutoReleaseError("An immutable release inventory was modified")
    previous = json.loads(previous_bytes)
    old_entries = validator.validate_release(previous, pointer)
    entries = committed_inventory(repo, base, validator)
    candidate = {"schema_version": 1, "repository": REPOSITORY,
                 "version": pointer["version"], "files": entries}
    validator.validate_release(candidate, pointer)
    if git(repo, "diff", "--name-only", pointer["content_commit"], base, "--", "bootstrap/ai-office"):
        raise AutoReleaseError("Bootstrap changed; review loader compatibility and publish that change manually")
    if inventory_key(entries) == inventory_key(old_entries):
        return {"status": "unchanged", "version": pointer["version"], "head": base, "pushed": False}

    version = next_patch(repo, pointer["version"])
    require_clean_head(repo, base)
    result = build(repo, version)
    new_release_path = f"releases/{version}.json"
    archive_path = f"dist/ai-office-v{version}-students.zip"
    new_release = json.loads((repo / new_release_path).read_bytes())
    if inventory_key(new_release["files"]) != inventory_key(entries):
        raise AutoReleaseError("Build included uncommitted/ignored files or sources changed during the build")
    content_commit = commit_files(
        repo, [new_release_path, archive_path], f"chore: prepare AI Office rules {version}", base
    )
    updated = dict(pointer)
    updated.update(version=version, content_commit=content_commit,
                   release_manifest_path=new_release_path,
                   release_manifest_sha256=result["manifest_sha256"])
    # Keep min_loader_version and other operator-provided pointer metadata unchanged.
    validator.validate_pointer(updated)
    validator.validate_release(new_release, updated)
    committed_release = git(repo, "show", f"{content_commit}:{new_release_path}")
    if hashlib.sha256(committed_release).hexdigest() != updated["release_manifest_sha256"]:
        raise AutoReleaseError("Committed release inventory failed checksum verification")
    manifest.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_commit = commit_files(
        repo, ["manifest.json"], f"chore: activate AI Office rules {version}", content_commit
    )
    if push:
        require_remote_head(repo, base)
        try:
            # One ordinary ref update publishes both commits together. Never force or rebase.
            git(repo, "push", "--porcelain", "origin", "HEAD:refs/heads/main")
        except AutoReleaseError as exc:
            raise AutoReleaseError(
                "Normal push failed or was rejected. No force-push/rebase was attempted. "
                "Check the Actions log and permissions, then rerun from a fresh main checkout; "
                "a concurrent main update is not overwritten."
            ) from exc
    return {"status": "published" if push else "prepared", "version": version,
            "previous_head": base, "content_commit": content_commit,
            "manifest_commit": manifest_commit, "pushed": push,
            "min_loader_version": updated["min_loader_version"],
            "student_reinstall_required": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--expected-head", help="Expected clean checkout SHA before creating either commit")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--push", action="store_true", help="Publish both prepared commits with one ordinary push")
    group.add_argument("--no-push", action="store_true", help="Create local commits only (the default); no remote access")
    args = parser.parse_args()
    try:
        print(json.dumps(release(args.repo, args.expected_head, args.push), ensure_ascii=False, indent=2))
        return 0
    except (AutoReleaseError, ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "release_failed", "error": str(exc),
                          "next_action": "Use a fresh checkout of current main; do not force-push or rebase these generated commits"},
                         ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
