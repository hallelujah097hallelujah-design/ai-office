#!/usr/bin/env python3
"""Validate evidence record structure. This cannot establish that facts or reviews are true."""
import argparse
import json
import re
from pathlib import Path


def validate(record, for_publication=False):
    errors = []
    if not isinstance(record, dict):
        return ["Handoff must be a JSON object"]
    if record.get("is_template") is not False:
        errors.append("A template is not a completed handoff")
    for field in ("job_id", "floor_id", "task_type", "stage", "rules_version", "updated_at"):
        if not isinstance(record.get(field), str) or not record[field].strip():
            errors.append("Missing " + field)
    if not re.fullmatch(r"[0-9a-f]{40}", str(record.get("content_commit", ""))):
        errors.append("Missing immutable content commit")
    if not isinstance(record.get("read_sources"), list) or not record["read_sources"]:
        errors.append("No source-read records")
    artifact = record.get("artifact")
    if not isinstance(artifact, dict):
        errors.append("Artifact must be an object")
        artifact = {}
    digest = artifact.get("sha256")
    if not artifact.get("ref") or not re.fullmatch(r"[0-9a-f]{64}", str(digest or "")):
        errors.append("Missing artifact reference/hash")
    roles = record.get("roles", [])
    if not isinstance(roles, list):
        errors.append("Roles must be a list")
        roles = []
    level = record.get("review_level") or "full"
    if level not in ("full", "standard"):
        errors.append("Unknown review_level")
        level = "full"
    if level == "standard" and record.get("protected_reasons"):
        errors.append("Protected work requires full review")
    # standard: one production run, then a separate inspection run before publication.
    required = {"worker"} if level == "standard" else {"worker", "peer", "supervisor"}
    if for_publication:
        required.add("auditor")
    by_role = {}
    for role in roles:
        if not isinstance(role, dict) or not isinstance(role.get("role"), str):
            errors.append("Invalid role record")
            continue
        name = role.get("role")
        if name in by_role:
            errors.append("Duplicate role " + str(name))
        by_role[name] = role
    if not required.issubset(by_role):
        errors.append("Required independent roles are missing")
    run_ids, agent_ids = [], []
    for name in sorted(required & by_role.keys()):
        role = by_role[name]
        if role.get("verdict") != "pass":
            errors.append(name + " has not passed")
        if role.get("artifact_sha256") != digest:
            errors.append(name + " checked a different artifact version")
        if not all(isinstance(role.get(field), list) and role[field] and all(isinstance(x, str) and x.strip() for x in role[field]) for field in ("evidence_refs", "rule_ids")):
            errors.append(name + " lacks evidence or criteria")
        if not all(isinstance(role.get(field), str) and role[field].strip() for field in ("run_id", "agent_id")):
            errors.append(name + " lacks an actual run/agent ID")
        else:
            run_ids.append(role["run_id"])
            agent_ids.append(role["agent_id"])
    if len(set(run_ids)) != len(run_ids) or len(set(agent_ids)) != len(agent_ids):
        errors.append("Independent roles must use distinct run and agent IDs")
    checks = record.get("required_checks")
    if not isinstance(checks, list) or not checks:
        errors.append("No required checks")
    else:
        for check in checks:
            if not isinstance(check, dict) or check.get("status") != "pass" or not check.get("evidence_ref") or not check.get("rule_id"):
                errors.append("A required check is incomplete")
    for field in ("open_issues", "protected_reasons"):
        if not isinstance(record.get(field), list):
            errors.append(field + " must be an explicit list")
    if record.get("open_issues"):
        errors.append("Open issues remain")
    if record.get("protected_reasons") and not record.get("decision_ref"):
        errors.append("Protected operation lacks the required decision")
    if for_publication:
        for field in ("permission_ref", "permission_checked_at", "next_check_at"):
            if not record.get(field):
                errors.append("Publication lacks " + field)
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("--for-publication", action="store_true")
    args = parser.parse_args()
    try:
        record = json.loads(Path(args.file).read_text())
        errors = validate(record, args.for_publication)
    except (OSError, ValueError) as exc:
        errors = ["Cannot read handoff: " + str(exc)]
    print(json.dumps({"structural_check": "fail" if errors else "pass", "errors": errors, "content_audit_still_required": True}, ensure_ascii=False, indent=2))
    raise SystemExit(1 if errors else 0)
