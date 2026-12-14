"""Antigravity PreToolUse guard for shell commands.

Blocks destructive filesystem wipes, force-pushes, direct pushes to main/develop,
and reading real .env secrets, while allowing safe local and temporary operations.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

DENY_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?:^|[;&|]\s*)rm\s+-(?:[a-zA-Z]*r[a-zA-Z]*f|[a-zA-Z]*f[a-zA-Z]*r)\s+"
            r"(?:/(?:\s|$|\*)|~(?:/|\s|$)|\.{1,2}(?:/|\s|$)|\*)"
        ),
        "Refusing destructive recursive deletion targeting root, home, or workspace root.",
    ),
    (
        re.compile(r"\bgit\s+push\b[^\n]*(?:\s--force\b|\s-f\b|\s--force-with-lease\b)"),
        "Force-pushing is prohibited by repository workflow rules.",
    ),
    (
        re.compile(r"\bgit\s+push\b[^\n]*\sorigin\s+(?:main|develop|HEAD:main|HEAD:develop)\b"),
        "Direct push to main or develop is prohibited; open a pull request instead.",
    ),
    (
        re.compile(
            r"(?:^|[;&|]\s*)(?:cat|less|more|head|tail|sed|awk|grep)\s+[^\n]*\.env(?:\.(?!example\b|template\b)[a-zA-Z0-9_-]+)?(?:\s|$)"
        ),
        "Refusing direct shell inspection of real .env files; inspect .env.example instead.",
    ),
]

ASK_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\bgit\s+reset\s+--hard\b"),
        "Confirm hard git reset: uncommitted changes may be lost.",
    ),
    (
        re.compile(r"\bDROP\s+(?:TABLE|DATABASE|SCHEMA)\b", re.IGNORECASE),
        "Confirm destructive SQL DROP statement.",
    ),
]


def evaluate_command(command: str) -> dict[str, str]:
    """Return an Antigravity PreToolUse decision payload for a shell command."""
    for pattern, reason in DENY_RULES:
        if pattern.search(command):
            return {"decision": "deny", "reason": reason}
    for pattern, reason in ASK_RULES:
        if pattern.search(command):
            return {"decision": "ask", "reason": reason}
    return {"decision": "allow"}


def main() -> int:
    try:
        payload: dict[str, Any] = json.load(sys.stdin)
    except Exception:
        print(json.dumps({"decision": "allow"}))
        return 0

    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    command = str(args.get("CommandLine") or "")
    print(json.dumps(evaluate_command(command)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
