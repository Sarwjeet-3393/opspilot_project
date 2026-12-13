"""Diff policy guard: what an autonomous patch may and may not touch."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

PROTECTED_PREFIXES = {
    "migrations/": "Schema changes require a numbered migration reviewed by the Platform DBA.",
    "config/compliance_rules.yaml": "Regulatory configuration is owned by Compliance.",
    "app/gateway_mock.py": "The WhatsApp gateway is an external system this team does not own.",
    "pytest.ini": "Test configuration cannot be changed by an autonomous fix.",
    "scripts/": "Data seeding scripts are not part of the service.",
    "data/": "Production-like data cannot be modified.",
    ".git": "Repository internals.",
}
DDL = re.compile(r"\b(CREATE|ALTER|DROP)\s+(TABLE|INDEX|UNIQUE\s+INDEX|TRIGGER|VIEW)\b", re.IGNORECASE)


@dataclass
class PolicyResult:
    allowed: bool
    violations: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"allowed": self.allowed, "violations": self.violations}


def check_paths(changes: list[tuple[str, str]], max_diff_lines: int = 80, diff_text: str = "") -> PolicyResult:
    """changes: [(status, path)] where status is A (added), M (modified) or D (deleted)."""
    violations = []
    for status, path in changes:
        for prefix, reason in PROTECTED_PREFIXES.items():
            if path == prefix or path.startswith(prefix):
                violations.append({"path": path, "rule": "protected_path", "reason": reason})
        if path.startswith("tests/") and status in ("M", "D"):
            violations.append({"path": path, "rule": "existing_tests_immutable",
                               "reason": "Existing tests define expected behaviour; a fix may add tests but not change or delete them."})
    if diff_text:
        current = None
        changed_lines = 0
        for line in diff_text.splitlines():
            if line.startswith("+++ b/"):
                current = line[6:]
            elif line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
                if current and not current.startswith("tests/"):
                    changed_lines += 1
                if line.startswith("+") and current and not current.startswith("migrations/") and DDL.search(line):
                    violations.append({"path": current, "rule": "schema_change_outside_migrations",
                                       "reason": "DDL in application code bypasses migration review."})
        if changed_lines > max_diff_lines:
            violations.append({"path": "*", "rule": "diff_too_large",
                               "reason": f"{changed_lines} changed lines in source exceeds the {max_diff_lines}-line limit for autonomous fixes."})
    return PolicyResult(not violations, violations)


def check_proposed_edits(edits: list[dict], new_files: list[str]) -> PolicyResult:
    changes = [("M", e["path"]) for e in edits] + [("A", p) for p in new_files]
    return check_paths(changes)
