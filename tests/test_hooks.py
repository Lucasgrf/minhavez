"""Subprocess tests for Antigravity lifecycle hooks in .agents/hooks/."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = REPO_ROOT / ".agents" / "hooks"


def _run_hook(script_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(HOOKS_DIR / script_name)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=REPO_ROOT / ".agents",
        timeout=5,
        check=True,
    )
    parsed = json.loads(proc.stdout.strip())
    assert isinstance(parsed, dict)
    return parsed


def test_pre_tool_guard_allows_safe_commands() -> None:
    for cmd in ("make check", "rm -rf /tmp/cct-skills-download", "git status"):
        res = _run_hook(
            "pre_tool_guard.py",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
        )
        assert res["decision"] == "allow"


def test_pre_tool_guard_blocks_dangerous_commands() -> None:
    for cmd in (
        "rm -rf /",
        "git push --force origin feature",
        "git push origin main",
        "cat .env",
    ):
        res = _run_hook(
            "pre_tool_guard.py",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
        )
        assert res["decision"] == "deny"
        assert res.get("reason")


def test_pre_tool_guard_asks_on_destructive_reset() -> None:
    res = _run_hook(
        "pre_tool_guard.py",
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "git reset --hard HEAD~1"}}},
    )
    assert res["decision"] == "ask"


def test_pre_write_guard_protects_secrets_but_allows_templates() -> None:
    for blocked in (".env", ".env.production", "secrets/id_rsa", "cert.pem"):
        res = _run_hook(
            "pre_write_guard.py",
            {"toolCall": {"name": "write_file", "args": {"Path": blocked}}},
        )
        assert res["decision"] == "deny"

    for allowed in (".env.example", ".env.template", "evals/schema.py"):
        res = _run_hook(
            "pre_write_guard.py",
            {"toolCall": {"name": "write_file", "args": {"Path": allowed}}},
        )
        assert res["decision"] == "allow"


def test_post_edit_feedback_returns_empty_json_on_valid_files() -> None:
    for rel in (
        ".agents/hooks.json",
        ".agents/rules/domain-and-privacy.md",
        ".agents/agents/qa-review.md",
    ):
        res = _run_hook(
            "post_edit_feedback.py",
            {
                "cwd": str(REPO_ROOT),
                "toolCall": {"name": "write_file", "args": {"Path": rel}},
            },
        )
        assert res == {}


def test_post_edit_feedback_reports_invalid_rule_frontmatter(tmp_path: Path) -> None:
    fake_agents_rule = tmp_path / ".agents" / "rules" / "broken.md"
    fake_agents_rule.parent.mkdir(parents=True)
    fake_agents_rule.write_text("---\ntrigger: alwaysOn\n---\n# Bad trigger\n", encoding="utf-8")

    res = _run_hook(
        "post_edit_feedback.py",
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "write_file", "args": {"Path": str(fake_agents_rule)}},
        },
    )
    assert "overwriteResult" in res
    assert "alwaysOn" in res["overwriteResult"]


def test_post_edit_feedback_detects_invalid_hooks_json_via_relative_path(tmp_path: Path) -> None:
    hooks_file = tmp_path / ".agents" / "hooks.json"
    hooks_file.parent.mkdir(parents=True)
    hooks_file.write_text("{bad json", encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(HOOKS_DIR / "post_edit_feedback.py")],
        input=json.dumps(
            {
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": ".agents/hooks.json"},
                }
            }
        ),
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=5,
        check=True,
    )
    res = json.loads(proc.stdout.strip())
    assert "overwriteResult" in res
    assert "Invalid JSON" in res["overwriteResult"]
