#!/usr/bin/env python3
"""Build an immutable release inventory and a small student bootstrap ZIP."""
import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path

REPOSITORY = "hallelujah097hallelujah-design/ai-office"
ROOTS = ("rules", "sources", "templates", "scripts")


def build(repo, version):
    repo = Path(repo).resolve()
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
            info = zipfile.ZipInfo("ai-office/" + path.relative_to(skill).as_posix(), date_time=(2026, 12, 9, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, path.read_bytes())
    return {"version": version, "files": len(entries), "manifest": str(output), "manifest_sha256": hashlib.sha256(encoded).hexdigest(), "zip": str(archive), "zip_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(), "zip_bytes": archive.stat().st_size}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", default=".")
    p.add_argument("--version", required=True)
    args = p.parse_args()
    print(json.dumps(build(args.repo, args.version), ensure_ascii=False, indent=2))
