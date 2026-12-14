#!/usr/bin/env python3
"""Verify and unpack a pinned AI Office rules bundle; never execute its code.

The rules ship inside this skill (the bundle folder next to scripts/), so nothing is downloaded by default.
Only a person who keeps the rules in a repository of their own passes --repository to read from that repository.
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

LOADER_VERSION = "3.1.0"
BUNDLE_DIR = Path(__file__).resolve().parent.parent / "bundle"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
ALLOWED_ROOTS = {"rules", "sources", "templates", "scripts"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ValueError("Invalid version")
    return tuple(int(x) for x in value.split("."))


def safe_path(value):
    if not isinstance(value, str) or not value or not re.fullmatch(r"[A-Za-z0-9_.\-/]+", value):
        raise ValueError("Invalid relative path")
    p = PurePosixPath(value)
    if p.is_absolute() or any(x in {".", ".."} for x in value.split("/")) or "//" in value:
        raise ValueError("Unsafe relative path")
    return value


def check_hash(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Invalid SHA-256")
    return value


def repository_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]{1,100}/[A-Za-z0-9_.\-]{1,100}", value):
        raise ValueError("Invalid repository name; expected owner/name")
    return value


def validate_pointer(pointer, repository=None):
    if not isinstance(pointer, dict) or pointer.get("schema_version") != 1:
        raise ValueError("Unsupported manifest schema")
    repository_name(pointer.get("repository"))
    if repository is not None and pointer["repository"] != repository:
        raise ValueError("Repository does not match the requested source")
    version_tuple(pointer.get("version"))
    if version_tuple(pointer.get("min_loader_version")) > version_tuple(LOADER_VERSION):
        raise ValueError("Update the installed loader before using this release")
    if not re.fullmatch(r"[0-9a-f]{40}", str(pointer.get("content_commit", ""))):
        raise ValueError("A full immutable GitHub commit is required")
    if safe_path(pointer.get("release_manifest_path")) != f"releases/{pointer['version']}.json":
        raise ValueError("Release manifest path/version mismatch")
    check_hash(pointer.get("release_manifest_sha256"))


def read_source(path, commit="main", source_dir=None, repository=None):
    safe_path(path)
    if source_dir is not None:
        root = Path(source_dir).resolve()
        file = root / path
        if file.is_symlink() or not file.resolve().is_relative_to(root):
            raise ValueError("Local source path escapes its root")
        if file.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("Source file is too large")
        data = file.read_bytes()
    else:
        if commit != "main" and not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("Invalid GitHub ref")
        repository_name(repository)
        url = f"https://raw.githubusercontent.com/{repository}/{commit}/{path}"
        request = urllib.request.Request(url, headers={"User-Agent": "ai-office-loader/" + LOADER_VERSION})
        with urllib.request.urlopen(request, timeout=30) as response:
            if not response.geturl().startswith(f"https://raw.githubusercontent.com/{repository}/"):
                raise ValueError("Unexpected download host or repository")
            data = response.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("Source file is too large")
    return data


def validate_release(release, pointer):
    if not isinstance(release, dict) or release.get("schema_version") != 1 or release.get("version") != pointer["version"]:
        raise ValueError("Release schema/version mismatch")
    if release.get("repository") != pointer["repository"]:
        raise ValueError("Release repository mismatch")
    files = release.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= 500:
        raise ValueError("Invalid file inventory")
    seen, total = set(), 0
    for item in files:
        if not isinstance(item, dict):
            raise ValueError("Invalid inventory item")
        path = safe_path(item.get("path"))
        if path.split("/")[0] not in ALLOWED_ROOTS or path in seen:
            raise ValueError("Duplicate or unsupported file path")
        seen.add(path)
        check_hash(item.get("sha256"))
        size = item.get("bytes")
        if type(size) is not int or size < 0 or size > MAX_FILE_BYTES:
            raise ValueError("Invalid file size")
        total += size
    if total > MAX_TOTAL_BYTES:
        raise ValueError("Bundle is too large")
    required = {"rules/operating-model.md", "rules/knowledge-priority.md", "rules/permissions.md", "rules/orchestration.md", "rules/onboarding.md"}
    if not required.issubset(seen):
        raise ValueError("Missing required operating rules")
    return files


def verify_directory(destination, files):
    base = destination.resolve()
    for item in files:
        path = destination / item["path"]
        if path.is_symlink() or not path.resolve().is_relative_to(base):
            raise ValueError("Cache path escapes bundle")
        data = path.read_bytes()
        if len(data) != item["bytes"] or sha256(data) != item["sha256"]:
            raise ValueError("Bundle verification failed: " + item["path"])


def verified_cache(destination, pointer):
    if destination.is_symlink() or not destination.is_dir():
        raise ValueError("Existing cache is unsafe")
    metadata = {}
    for name in (".complete.json", ".release.json", ".manifest.lock.json"):
        path = destination / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("Existing cache metadata is incomplete or unsafe")
        metadata[name] = path.read_bytes()
    marker = json.loads(metadata[".complete.json"])
    saved_pointer = json.loads(metadata[".manifest.lock.json"])
    validate_pointer(saved_pointer)
    for field in ("version", "content_commit", "release_manifest_sha256"):
        if not isinstance(marker, dict) or marker.get(field) != pointer[field] or saved_pointer.get(field) != pointer[field]:
            raise ValueError("A pinned release was changed; use a new version")
    release_bytes = metadata[".release.json"]
    if sha256(release_bytes) != pointer["release_manifest_sha256"]:
        raise ValueError("Cached release manifest checksum mismatch")
    files = validate_release(json.loads(release_bytes), pointer)
    verify_directory(destination, files)
    return files, marker.get("transport", "unknown")


def fetch_bundle(cache_dir, source_dir=None, locked_manifest=None, repository=None):
    """Sources, in order: an explicit local copy, a repository the caller named, otherwise the copy shipped with this skill."""
    if source_dir is not None and repository is not None:
        raise ValueError("Choose one source: --source-dir or --repository")
    transport = "local-verification" if source_dir is not None else "github-https"
    if source_dir is None and repository is None:
        if (BUNDLE_DIR / "manifest.json").is_file():
            source_dir, transport = BUNDLE_DIR, "bundled"
        elif not (locked_manifest and Path(locked_manifest).is_file()):
            raise ValueError("No rules are bundled with this skill and no source was given. Use the full ZIP, or pass --repository <owner/name> for a repository of your own")
    pointer_bytes = Path(locked_manifest).read_bytes() if locked_manifest else read_source("manifest.json", source_dir=source_dir, repository=repository)
    pointer = json.loads(pointer_bytes)
    validate_pointer(pointer, repository)
    cache = Path(cache_dir).expanduser().resolve()
    cache.mkdir(parents=True, exist_ok=True)
    destination = cache / f"{pointer['version']}-{pointer['content_commit']}"
    if locked_manifest and destination.exists():
        files, origin = verified_cache(destination, pointer)
        return {"version": pointer["version"], "content_commit": pointer["content_commit"], "directory": str(destination), "file_count": len(files), "transport": "verified-cache", "cache_origin": origin, "entrypoint": str(destination / "rules/operating-model.md")}
    if source_dir is None and repository is None:
        raise ValueError("The saved version is not in the cache and no source was given to restore it")
    release_bytes = read_source(pointer["release_manifest_path"], pointer["content_commit"], source_dir, repository)
    if sha256(release_bytes) != pointer["release_manifest_sha256"]:
        raise ValueError("Release manifest checksum mismatch")
    release = json.loads(release_bytes)
    files = validate_release(release, pointer)
    if destination.exists():
        verified_cache(destination, pointer)
    else:
        temporary = Path(tempfile.mkdtemp(prefix=".ai-office-download-", dir=cache))
        try:
            for item in files:
                data = read_source(item["path"], pointer["content_commit"], source_dir, repository)
                if len(data) != item["bytes"] or sha256(data) != item["sha256"]:
                    raise ValueError("Checksum mismatch: " + item["path"])
                target = temporary / item["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            (temporary / ".manifest.lock.json").write_bytes(pointer_bytes)
            (temporary / ".release.json").write_bytes(release_bytes)
            (temporary / ".complete.json").write_text(json.dumps({"version": pointer["version"], "content_commit": pointer["content_commit"], "release_manifest_sha256": pointer["release_manifest_sha256"], "file_count": len(files), "transport": transport}, ensure_ascii=False) + "\n")
            try:
                temporary.rename(destination)
            except OSError:
                if not destination.exists():
                    raise
                verified_cache(destination, pointer)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
    return {"version": pointer["version"], "content_commit": pointer["content_commit"], "directory": str(destination), "file_count": len(files), "transport": transport, "entrypoint": str(destination / "rules/operating-model.md")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--source-dir", help="Verify an already retrieved local copy instead of the copy shipped with this skill")
    parser.add_argument("--repository", help="owner/name of a GitHub repository of your own that holds the rules; omit to use the copy shipped with this skill")
    parser.add_argument("--locked-manifest", help="Resume an existing job using its saved manifest")
    args = parser.parse_args()
    try:
        result = fetch_bundle(args.cache_dir, args.source_dir, args.locked_manifest, args.repository)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({"status": "blocked_rules_fetch", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
