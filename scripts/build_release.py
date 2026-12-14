#!/usr/bin/env python3
"""Build an immutable release inventory and a self-contained student ZIP (the skill plus the rules it needs)."""
import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path

ROOTS = ("rules", "sources", "templates", "scripts")
BUNDLE_MIN_LOADER = "3.1.0"
BUNDLE_LABEL = "ai-office/bundled"  # the copy inside the ZIP carries no publisher account name


def add(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(2026, 12, 9, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def repository_of(repo):
    """The repository this copy is published from. It is read from manifest.json, so a copy in another account needs no code change."""
    value = json.loads((Path(repo) / "manifest.json").read_text(encoding="utf-8")).get("repository")
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]{1,100}/[A-Za-z0-9_.\-]{1,100}", value):
        raise ValueError("manifest.json needs repository as owner/name")
    return value


def build(repo, version, repository=None):
    repo = Path(repo).resolve()
    REPOSITORY = repository or repository_of(repo)  # the first release of a new copy names its repository; later ones read manifest.json
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Version must be X.Y.Z")
    entries = []
    for root in ROOTS:
        for path in sorted((repo / root).rglob("*")):
            if path.is_symlink():
                raise ValueError("Symlinks are not permitted")
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            data = path.read_bytes()
            entries.append({"path": path.relative_to(repo).as_posix(), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    release = {"schema_version": 1, "repository": REPOSITORY, "version": version, "entrypoint": "rules/operating-model.md", "files": entries}
    output = repo / "releases" / f"{version}.json"
    encoded = (json.dumps(release, ensure_ascii=False, indent=2) + "\n").encode()
    if output.exists() and output.read_bytes() != encoded:
        raise ValueError("Release already exists with different content; choose a new version")
    output.parent.mkdir(exist_ok=True)
    output.write_bytes(encoded)
    skill = repo / "bootstrap" / "ai-office"
    if not (skill / "SKILL.md").is_file():
        raise ValueError("Missing bootstrap skill")
    archive = repo / "dist" / f"ai-office-v{version}-students.zip"
    archive.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for path in sorted(skill.rglob("*")):
            if path.is_symlink():
                raise ValueError("Skill contains a symlink")
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            if path.relative_to(skill).parts[0] == "bundle":
                raise ValueError("bootstrap/ai-office/bundle is generated; do not keep files there")
            add(z, "ai-office/" + path.relative_to(skill).as_posix(), path.read_bytes())
        # The rules travel inside the ZIP, so a student's Dot needs no connection to the publisher's repository.
        bundled = (json.dumps(dict(release, repository=BUNDLE_LABEL), ensure_ascii=False, indent=2) + "\n").encode()
        bundle_pointer = {"schema_version": 1, "source": "bundle", "repository": BUNDLE_LABEL, "version": version, "min_loader_version": BUNDLE_MIN_LOADER,
                          "content_commit": hashlib.sha256(bundled).hexdigest()[:40], "release_manifest_path": f"releases/{version}.json",
                          "release_manifest_sha256": hashlib.sha256(bundled).hexdigest()}
        add(z, "ai-office/bundle/manifest.json", (json.dumps(bundle_pointer, ensure_ascii=False, indent=2) + "\n").encode())
        add(z, f"ai-office/bundle/releases/{version}.json", bundled)
        for entry in entries:
            add(z, "ai-office/bundle/" + entry["path"], (repo / entry["path"]).read_bytes())
    return {"version": version, "files": len(entries), "manifest": str(output), "manifest_sha256": hashlib.sha256(encoded).hexdigest(), "zip": str(archive), "zip_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(), "zip_bytes": archive.stat().st_size}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", default=".")
    p.add_argument("--version", required=True)
    p.add_argument("--repository", help="owner/name; needed only for the first release, before manifest.json exists")
    args = p.parse_args()
    print(json.dumps(build(args.repo, args.version, args.repository), ensure_ascii=False, indent=2))
