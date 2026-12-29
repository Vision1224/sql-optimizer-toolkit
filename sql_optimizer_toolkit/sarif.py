"""SARIF 2.1.0 rendering, the format GitHub code scanning reads."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import quote

SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
_LEVELS = {"critical": "error", "high": "error", "medium": "warning"}


def render_sarif(report: dict[str, Any], plan_path: str) -> str:
    """Render one analysis report. Plans are XML, so every result points at line 1."""
    path = os.path.relpath(plan_path) if os.path.isabs(plan_path) else os.path.normpath(plan_path)
    location = {
        "physicalLocation": {
            "artifactLocation": {"uri": quote(path.replace(os.sep, "/"), errors="surrogateescape")},
            "region": {"startLine": 1},
        }
    }
    rules: dict[str, dict[str, Any]] = {}
    results = []
    for finding in report["findings"]:
        code = finding["code"]
        rules.setdefault(code, {"id": code, "shortDescription": {"text": code}})
        # The title names the table or operator; the rule is shared between findings.
        text = f"{finding['title']}: {finding['detail']}"
        if finding.get("recommendation"):
            text += f" {finding['recommendation']}"
        results.append(
            {
                "ruleId": code,
                "level": _LEVELS.get(finding["severity"], "note"),
                "message": {"text": text},
                "locations": [location],
            }
        )
    driver = {
        "name": "sql-optimizer-toolkit",
        "version": report["tool"]["version"],
        "rules": [rules[code] for code in sorted(rules)],
    }
    payload = {
        "$schema": SCHEMA,
        "version": "2.1.0",
        "runs": [{"tool": {"driver": driver}, "results": results}],
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"
