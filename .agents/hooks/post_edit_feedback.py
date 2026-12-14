"""Antigravity PostToolUse feedback hook for edited files.

Runs fast syntax/frontmatter/lint checks on harness files and Python modules.
Outputs {} when clean, or overwriteResult only when issues are detected.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ALLOWED_TRIGGERS = {"always_on", "model_decision", "glob", "manual"}
ALLOWED_MODELS = {"inherit", "flash", "pro"}
ALLOWED_AGENT_TOOLS = {
    "read_file",
    "edit_file",
    "write_file",
    "run_command",
    "send_message",
    "search_web",
    "ask_question",
    "list_resources",
    "read_resource",
    "call_mcp_tool",
}


def _find_repo_root(start: Path) -> Path | None:
    cur = start if start.is_dir() else start.parent
    for candidate in (cur, *cur.parents):
        if (candidate / ".agents").is_dir() or (candidate / ".git").exists():
            return candidate
    return None


def _parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str | None]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not match:
        return None, "Missing YAML frontmatter delimited by ---."
    try:
        import yaml

        parsed = yaml.safe_load(match.group(1))
    except ImportError:
        return {}, None
    except Exception as exc:  # pragma: no cover - defensive YAML parse guard
        return None, f"Invalid YAML frontmatter: {exc}"
    if not isinstance(parsed, dict):
        return None, "YAML frontmatter must be a mapping."
    return parsed, None


def check_file(path_str: str) -> list[str]:
    """Validate an edited file and return a list of human-readable issues."""
    if not path_str:
        return []
    path = Path(path_str)
    if not path.is_file():
        return []

    normalized = path.resolve().as_posix()
    issues: list[str] = []

    if normalized.endswith("/.agents/hooks.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                issues.append("hooks.json root must be a JSON object.")
        except Exception as exc:
            issues.append(f"Invalid JSON in hooks.json: {exc}")
        return issues

    if "/.agents/rules/" in normalized and normalized.endswith(".md"):
        meta, err = _parse_frontmatter(path.read_text(encoding="utf-8"))
        if err:
            issues.append(err)
        elif meta:
            trigger = meta.get("trigger")
            if trigger not in ALLOWED_TRIGGERS:
                issues.append(
                    f"Rule trigger {trigger!r} invalid; expected one of {sorted(ALLOWED_TRIGGERS)}."
                )
            if trigger == "model_decision" and not str(meta.get("description") or "").strip():
                issues.append("model_decision rule requires non-empty description.")
            if trigger == "glob" and not str(meta.get("globs") or meta.get("glob") or "").strip():
                issues.append("glob rule requires non-empty globs.")
        return issues

    if "/.agents/agents/" in normalized and normalized.endswith(".md"):
        meta, err = _parse_frontmatter(path.read_text(encoding="utf-8"))
        if err:
            issues.append(err)
        elif meta:
            for req in ("name", "description"):
                if not str(meta.get(req) or "").strip():
                    issues.append(f"Agent frontmatter missing non-empty {req!r}.")
            model = meta.get("model", "inherit")
            if model not in ALLOWED_MODELS:
                issues.append(f"Agent model {model!r} must be one of {sorted(ALLOWED_MODELS)}.")
            tools = meta.get("tools") or []
            if isinstance(tools, list):
                unknown = [t for t in tools if t not in ALLOWED_AGENT_TOOLS]
                if unknown:
                    issues.append(f"Unknown agent tool(s): {unknown}")
        return issues

    if "/.agents/skills/" in normalized and path.name == "SKILL.md":
        meta, err = _parse_frontmatter(path.read_text(encoding="utf-8"))
        if err:
            issues.append(err)
        elif meta:
            for req in ("name", "description"):
                if not str(meta.get(req) or "").strip():
                    issues.append(f"SKILL.md missing non-empty {req!r}.")
        return issues

    if path.suffix == ".py":
        repo_root = _find_repo_root(path)
        if repo_root is not None:
            ruff_bin = repo_root / ".venv" / "bin" / "ruff"
            if ruff_bin.is_file():
                proc = subprocess.run(
                    [str(ruff_bin), "check", "--quiet", str(path)],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    check=False,
                )
                if proc.returncode != 0:
                    output = (proc.stdout or proc.stderr).strip()
                    issues.append(f"Ruff reported issues in {path.name}:\n{output}")
        return issues

    return issues


def main() -> int:
    try:
        payload: dict[str, Any] = json.load(sys.stdin)
    except Exception:
        print("{}")
        return 0

    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    path = str(args.get("Path") or "")

    # Resolve relative paths against agent cwd when available
    cwd = payload.get("cwd")
    if path and not os.path.isabs(path) and isinstance(cwd, str) and cwd:
        path = os.path.join(cwd, path)

    issues = check_file(path)
    if issues:
        msg = "Post-edit harness check detected issues:\n- " + "\n- ".join(issues)
        print(json.dumps({"overwriteResult": msg}))
    else:
        print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
