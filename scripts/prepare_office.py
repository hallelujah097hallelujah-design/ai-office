#!/usr/bin/env python3
"""Copy or verify the finished AI Office UI from an already retrieved local bundle.

This command performs local file verification only. It does not fetch rules,
execute bundle code, deploy a site, or connect an operational backend.
"""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath


TEMPLATE_DIRECTORY = "templates/pixel-office"
TEMPLATE_MANIFEST = TEMPLATE_DIRECTORY + "/template-manifest.json"
TEMPLATE_ID = "ai-office-pixel"
UI_FILES = (
    "index.html",
    "styles.css",
    "app.js",
    "state.js",
    "demo-data.js",
    "assets/office-floor.webp",
    "assets/employee-sprite.webp",
)
RECEIPT_NAME = "office-installation.json"
MAX_JSON_BYTES = 1024 * 1024
MAX_UI_FILE_BYTES = 16 * 1024 * 1024
UPDATE_GUIDANCE = (
    "Existing office data is preserved. For an update, use a different, empty "
    "staging destination and migrate existing data only after review."
)


class PreparationError(ValueError):
    """An input or local verification check failed."""


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise PreparationError(message)


class TemplateHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.html_elements = []

    def handle_starttag(self, tag, attrs):
        if tag == "html":
            self.html_elements.append(attrs)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PreparationError("Duplicate JSON key: " + key)
        result[key] = value
    return result


def resolve_without_symlinks(value):
    """Resolve a user path, checking components before normalizing '..'."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current.parent if part == ".." else current / part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise PreparationError("Symbolic links are not allowed: " + str(current))
    return path.resolve()


def read_regular_file(path, maximum):
    path = resolve_without_symlinks(path)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise PreparationError("Expected a regular file: " + str(path))
    if info.st_size > maximum:
        raise PreparationError("File is too large: " + str(path))
    # O_NOFOLLOW also rejects a last-component link swapped in before opening.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise PreparationError("Expected a regular file: " + str(path))
        data = handle.read(maximum + 1)
    if len(data) > maximum:
        raise PreparationError("File is too large: " + str(path))
    return data


def read_json(path):
    data = read_regular_file(path, MAX_JSON_BYTES)
    try:
        value = json.loads(data, object_pairs_hook=reject_duplicate_keys)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PreparationError("Invalid JSON in " + str(path) + ": " + str(exc)) from exc
    return value, data


def validate_manifest(manifest):
    if not isinstance(manifest, dict):
        raise PreparationError("Template manifest must be a JSON object")
    if type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        raise PreparationError("Unsupported template manifest schema")
    if manifest.get("template_id") != TEMPLATE_ID:
        raise PreparationError("Unsupported template_id")
    if not isinstance(manifest.get("ui_version"), str) or not re.fullmatch(
        r"\d+\.\d+\.\d+", manifest["ui_version"]
    ):
        raise PreparationError("Invalid ui_version in template manifest")
    if manifest.get("default_mode") != "live":
        raise PreparationError("The template default_mode must be live")
    inventory = manifest.get("files")
    if not isinstance(inventory, list):
        raise PreparationError("Template files must be an explicit inventory")
    by_path = {}
    for item in inventory:
        if not isinstance(item, dict):
            raise PreparationError("Invalid template inventory item")
        relative = item.get("path")
        if (
            not isinstance(relative, str)
            or not relative
            or "\\" in relative
            or PurePosixPath(relative).is_absolute()
            or any(part in {"", ".", ".."} for part in relative.split("/"))
        ):
            raise PreparationError("Unsafe template path: " + repr(relative))
        if relative in by_path:
            raise PreparationError("Duplicate template inventory path: " + relative)
        if relative not in UI_FILES:
            raise PreparationError("Unsupported template path: " + relative)
        size = item.get("bytes")
        if type(size) is not int or not 0 <= size <= MAX_UI_FILE_BYTES:
            raise PreparationError("Invalid template file size: " + relative)
        digest = item.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PreparationError("Invalid template SHA-256: " + relative)
        by_path[relative] = {"path": relative, "bytes": size, "sha256": digest}
    if set(by_path) != set(UI_FILES):
        missing = sorted(set(UI_FILES) - set(by_path))
        raise PreparationError("Template inventory must contain exactly the seven UI files; missing: " + ", ".join(missing))
    return [by_path[relative] for relative in UI_FILES]


def validate_html_contract(data, manifest):
    parser = TemplateHTMLParser()
    try:
        parser.feed(data.decode("utf-8"))
        parser.close()
    except (UnicodeError, AssertionError) as exc:
        raise PreparationError("Cannot parse index.html as UTF-8 HTML: " + str(exc)) from exc
    if len(parser.html_elements) != 1:
        raise PreparationError("index.html must contain exactly one html element")
    attributes = {}
    for name, value in parser.html_elements[0]:
        if name in attributes:
            raise PreparationError("Duplicate html attribute in index.html: " + name)
        attributes[name] = value
    expected = {
        "data-office-mode": manifest["default_mode"],
        "data-office-template": manifest["template_id"],
        "data-office-template-version": manifest["ui_version"],
    }
    for name, value in expected.items():
        if attributes.get(name) != value:
            raise PreparationError("index.html " + name + " does not match template manifest")


def source_provenance(bundle):
    """Read declared provenance from local metadata, never CLI assertions.

    The immutable commit named by the rules pointer is provenance, not proof
    that a working tree is that commit. Only the supplied UI manifest is checked
    here; no remote authenticity, deployment or runtime success is inferred.
    """
    found = []
    for name in (".manifest.lock.json", "manifest.json"):
        path = bundle / name
        if not path.exists() and not path.is_symlink():
            continue
        pointer, _ = read_json(path)
        if not isinstance(pointer, dict):
            raise PreparationError("Rules metadata must be a JSON object: " + name)
        version = pointer.get("version")
        commit = pointer.get("content_commit")
        if version is not None and (
            not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version)
        ):
            raise PreparationError("Invalid rules version in " + name)
        if commit is not None and (
            not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit)
        ):
            raise PreparationError("Invalid content_commit in " + name)
        found.append((version, commit))
    if len(found) == 2 and found[0] != found[1]:
        raise PreparationError("Conflicting rules provenance in manifest.json and .manifest.lock.json")
    return found[0] if found else (None, None)


def checked_files(directory, inventory, label):
    content = {}
    for item in inventory:
        relative = item["path"]
        data = read_regular_file(directory / relative, MAX_UI_FILE_BYTES)
        if len(data) != item["bytes"] or sha256(data) != item["sha256"]:
            raise PreparationError(label + " file does not match template manifest: " + relative)
        content[relative] = data
    return content


def load_template(bundle):
    bundle = resolve_without_symlinks(bundle)
    if not bundle.is_dir():
        raise PreparationError("Bundle must be an existing local directory: " + str(bundle))
    manifest, manifest_bytes = read_json(bundle / TEMPLATE_MANIFEST)
    inventory = validate_manifest(manifest)
    content = checked_files(bundle / TEMPLATE_DIRECTORY, inventory, "Source")
    validate_html_contract(content["index.html"], manifest)
    version, commit = source_provenance(bundle)
    return bundle, manifest, manifest_bytes, inventory, content, version, commit


def validate_destination(bundle, destination, installing):
    destination = resolve_without_symlinks(destination)
    if destination.is_relative_to(bundle) or bundle.is_relative_to(destination):
        raise PreparationError("Bundle and destination must not overlap")
    if destination.exists():
        if not destination.is_dir():
            raise PreparationError("Destination must be a directory. " + UPDATE_GUIDANCE)
        if installing and next(destination.iterdir(), None) is not None:
            raise PreparationError("Destination is not empty; no files were overwritten. " + UPDATE_GUIDANCE)
    elif not installing:
        raise PreparationError("Destination does not exist: " + str(destination))
    return destination


def make_receipt(manifest, manifest_bytes, inventory, version, commit, purpose):
    return {
        "schema_version": 1,
        "template_id": manifest["template_id"],
        "ui_version": manifest["ui_version"],
        "source_rules_version": version,
        "source_commit": commit,
        "template_manifest_sha256": sha256(manifest_bytes),
        "files": inventory,
        "mode": manifest["default_mode"],
        "checks": {
            "source_match": True,
            "deployed": False,
            "backend_connected": False,
        },
        "purpose": purpose,
    }


def install(bundle, destination, purpose="new-office"):
    if not isinstance(purpose, str) or not purpose.strip():
        raise PreparationError("Installation purpose must be nonempty")
    bundle, manifest, manifest_bytes, inventory, content, version, commit = load_template(bundle)
    destination = validate_destination(bundle, destination, installing=True)
    # No destination is created before every source file has passed verification.
    # Keep the verified bytes in memory so source edits cannot change what is copied.
    destination.mkdir(parents=True, exist_ok=True)
    destination = validate_destination(bundle, destination, installing=True)
    for item in inventory:
        target = destination / item["path"]
        resolve_without_symlinks(target.parent)
        target.parent.mkdir(parents=True, exist_ok=True)
        resolve_without_symlinks(target)
        with target.open("xb") as handle:
            handle.write(content[item["path"]])
    checked_files(destination, inventory, "Destination")
    receipt = make_receipt(manifest, manifest_bytes, inventory, version, commit, purpose)
    receipt_path = destination / RECEIPT_NAME
    resolve_without_symlinks(receipt_path)
    with receipt_path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    return {"status": "prepared", "destination": str(destination), **receipt}


def verify(bundle, destination):
    bundle, manifest, manifest_bytes, inventory, _, version, commit = load_template(bundle)
    destination = validate_destination(bundle, destination, installing=False)
    # Never trust the installation receipt, even if it claims successful checks.
    # Hosting configuration and private runtime data outside the UI inventory are
    # allowed and are neither read nor modified by this verification.
    checked_files(destination, inventory, "Destination")
    receipt = make_receipt(manifest, manifest_bytes, inventory, version, commit, "verify-ui-source-match")
    return {"status": "ui_verified", "destination": str(destination), **receipt}


def main(argv=None):
    parser = JsonArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("install", "Copy the finished UI into a new or empty local destination"),
        ("verify", "Compare the seven UI files with the original template manifest"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--bundle", required=True, help="Already retrieved local rules bundle or repository")
        command.add_argument("--destination", required=True, help="Local office directory; install requires an empty directory")
        if name == "install":
            command.add_argument("--purpose", default="new-office", help="Record why this local copy is prepared (default: new-office)")
    try:
        args = parser.parse_args(argv)
        result = install(args.bundle, args.destination, args.purpose) if args.command == "install" else verify(args.bundle, args.destination)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "blocked_office_preparation", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
