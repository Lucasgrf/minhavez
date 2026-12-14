"""Antigravity PreToolUse guard for file write/edit operations.

Blocks accidental writes to real secret/key files while explicitly allowing
.env.example, .env.template, and test fixtures.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

ALLOWED_ENV_NAMES = {".env.example", ".env.template", ".env.sample"}
BLOCKED_EXTENSIONS = (".pem", ".key", ".p12", ".pfx")
BLOCKED_FILENAMES = {"id_rsa", "id_ed25519", "credentials.json"}


def evaluate_path(path: str) -> dict[str, str]:
    """Return an Antigravity PreToolUse decision payload for a target file path."""
    if not path:
        return {"decision": "allow"}

    basename = os.path.basename(path)
    normalized = path.replace("\\", "/")

    if basename in ALLOWED_ENV_NAMES:
        return {"decision": "allow"}

    if "/tests/" in normalized or normalized.startswith("tests/"):
        return {"decision": "allow"}

    if basename == ".env" or basename.startswith(".env."):
        return {
            "decision": "deny",
            "reason": f"Refusing write/edit to sensitive environment file {basename!r}; use .env.example for templates.",
        }

    if basename in BLOCKED_FILENAMES or basename.endswith(BLOCKED_EXTENSIONS):
        return {
            "decision": "deny",
            "reason": f"Refusing write/edit to potential secret/key file {basename!r}.",
        }

    return {"decision": "allow"}


def main() -> int:
    try:
        payload: dict[str, Any] = json.load(sys.stdin)
    except Exception:
        print(json.dumps({"decision": "allow"}))
        return 0

    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    path = str(args.get("Path") or "")
    print(json.dumps(evaluate_path(path)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
