"""Deterministic validator for the MinhaVez Antigravity agent harness.

Verifies AGENTS.md, .agents/rules/, .agents/skills/, .agents/agents/,
.agents/hooks.json, and .env.example without network calls or credentials.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

EXPECTED_SKILL_COUNT = 27
EXPECTED_AGENT_NAMES = {
    "architect",
    "backend-data",
    "ai-evals",
    "frontend-seo",
    "security",
    "qa-review",
}
ALLOWED_RULE_TRIGGERS = {"always_on", "model_decision", "glob", "manual"}
ALLOWED_AGENT_MODELS = {"inherit", "flash", "pro"}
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
ALLOWED_HOOK_EVENTS = {
    "SessionStart",
    "PreToolUse",
    "PostToolUse",
    "PreInvocation",
    "PostInvocation",
    "Stop",
}
HTML_DOC_MARKERS = ("<!doctype", "<html", "<head>", "404 not found", "page not found")
PLACEHOLDER_PATTERNS = (
    re.compile(r"\bTODO\b:"),
    re.compile(r"\bTBD\b"),
    re.compile(r"Lorem ipsum", re.IGNORECASE),
    re.compile(r"\[INSERT "),
    re.compile(r"<PLACEHOLDER>", re.IGNORECASE),
)
SUSPICIOUS_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bpk_lf_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bsk_lf_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bre_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----"),
)


def _extract_frontmatter(text: str) -> dict[str, Any]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not match:
        raise ValueError("Missing YAML frontmatter delimited by ---")
    loaded = yaml.safe_load(match.group(1))
    if not isinstance(loaded, dict):
        raise ValueError("YAML frontmatter must parse as a mapping")
    return loaded


def validate_repo(root: Path) -> list[str]:
    """Validate all harness invariants under `root`, returning error messages."""
    errors: list[str] = []

    if (root / ".agent").exists():
        errors.append("Legacy .agent/ directory still exists; consolidate into .agents/.")

    agents_md = root / "AGENTS.md"
    if not agents_md.is_file():
        errors.append("Missing root AGENTS.md.")
    else:
        agents_text = agents_md.read_text(encoding="utf-8")
        if agents_text.startswith("---"):
            errors.append("AGENTS.md must not include YAML frontmatter.")
        if agents_md.stat().st_size > 24_000:
            errors.append("AGENTS.md exceeds Antigravity 24,000-byte per-file rule limit.")

    skills_dir = root / ".agents" / "skills"
    if not skills_dir.is_dir():
        errors.append("Missing .agents/skills/ directory.")
        return errors

    skills_index = skills_dir / "SKILLS_INDEX.md"
    if not skills_index.is_file():
        errors.append("Missing .agents/skills/SKILLS_INDEX.md.")

    skill_dirs = sorted(p for p in skills_dir.iterdir() if p.is_dir())
    if len(skill_dirs) != EXPECTED_SKILL_COUNT:
        errors.append(
            f"Expected {EXPECTED_SKILL_COUNT} skill directories, found {len(skill_dirs)}."
        )

    skill_names = {p.name for p in skill_dirs}
    if skills_index.is_file():
        index_text = skills_index.read_text(encoding="utf-8")
        indexed_skills = set(re.findall(r"\(\./([a-z0-9-]+)/SKILL\.md\)", index_text))
        missing_in_index = skill_names - indexed_skills
        extra_in_index = indexed_skills - skill_names
        if missing_in_index:
            errors.append(f"SKILLS_INDEX.md is missing skill links: {sorted(missing_in_index)}.")
        if extra_in_index:
            errors.append(
                f"SKILLS_INDEX.md references non-existent skills: {sorted(extra_in_index)}."
            )
    for skill_path in skill_dirs:
        skill_md = skill_path / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"Skill {skill_path.name} is missing SKILL.md.")
            continue
        content = skill_md.read_text(encoding="utf-8")
        try:
            meta = _extract_frontmatter(content)
        except Exception as exc:
            errors.append(f"Skill {skill_path.name}: {exc}")
            continue
        name = meta.get("name")
        desc = meta.get("description")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"Skill {skill_path.name}: missing non-empty 'name'.")
        if not isinstance(desc, str) or not desc.strip():
            errors.append(f"Skill {skill_path.name}: missing non-empty 'description'.")
        low = content.lower()
        for marker in HTML_DOC_MARKERS:
            if marker in low:
                errors.append(f"Skill {skill_path.name}: contains broken HTML marker {marker!r}.")
        for pattern in PLACEHOLDER_PATTERNS:
            if pattern.search(content):
                errors.append(
                    f"Skill {skill_path.name}: contains placeholder matching {pattern.pattern!r}."
                )

    rules_dir = root / ".agents" / "rules"
    if not rules_dir.is_dir():
        errors.append("Missing .agents/rules/ directory.")
    else:
        rule_files = sorted(rules_dir.glob("*.md"))
        if not rule_files:
            errors.append("No rule files found in .agents/rules/.")
        for rule_file in rule_files:
            content = rule_file.read_text(encoding="utf-8")
            if rule_file.stat().st_size > 24_000:
                errors.append(f"Rule {rule_file.name} exceeds 24,000-byte limit.")
            try:
                meta = _extract_frontmatter(content)
            except Exception as exc:
                errors.append(f"Rule {rule_file.name}: {exc}")
                continue
            trigger = meta.get("trigger")
            if trigger not in ALLOWED_RULE_TRIGGERS:
                errors.append(f"Rule {rule_file.name}: invalid trigger {trigger!r}.")
            if trigger == "model_decision" and not str(meta.get("description") or "").strip():
                errors.append(f"Rule {rule_file.name}: model_decision requires description.")
            if trigger == "glob" and not str(meta.get("globs") or meta.get("glob") or "").strip():
                errors.append(f"Rule {rule_file.name}: glob trigger requires globs.")

    agents_dir = root / ".agents" / "agents"
    if not agents_dir.is_dir():
        errors.append("Missing .agents/agents/ directory.")
    else:
        found_agents: set[str] = set()
        for agent_file in sorted(agents_dir.glob("*.md")):
            found_agents.add(agent_file.stem)
            content = agent_file.read_text(encoding="utf-8")
            try:
                meta = _extract_frontmatter(content)
            except Exception as exc:
                errors.append(f"Agent {agent_file.name}: {exc}")
                continue
            if meta.get("name") != agent_file.stem:
                errors.append(
                    f"Agent {agent_file.name}: frontmatter name {meta.get('name')!r} "
                    f"must match filename stem {agent_file.stem!r}."
                )
            if not str(meta.get("description") or "").strip():
                errors.append(f"Agent {agent_file.name}: missing non-empty description.")
            model = meta.get("model")
            if model not in ALLOWED_AGENT_MODELS:
                errors.append(
                    f"Agent {agent_file.name}: model {model!r} must be one of "
                    f"{sorted(ALLOWED_AGENT_MODELS)}."
                )
            tools = meta.get("tools")
            if not isinstance(tools, list) or not tools:
                errors.append(f"Agent {agent_file.name}: tools must be a non-empty list.")
            else:
                bad_tools = [t for t in tools if t not in ALLOWED_AGENT_TOOLS]
                if bad_tools:
                    errors.append(f"Agent {agent_file.name}: unsupported tools {bad_tools}.")
            agent_skills = meta.get("skills") or []
            if not isinstance(agent_skills, list):
                errors.append(f"Agent {agent_file.name}: skills must be a list.")
            else:
                for ref in agent_skills:
                    if not isinstance(ref, str) or not ref.startswith("//.agents/skills/"):
                        errors.append(
                            f"Agent {agent_file.name}: skill ref {ref!r} must start with '//.agents/skills/'."
                        )
                    else:
                        target_name = ref.removeprefix("//.agents/skills/").strip("/")
                        if target_name not in skill_names:
                            errors.append(
                                f"Agent {agent_file.name}: references missing skill {target_name!r}."
                            )
        missing_agents = EXPECTED_AGENT_NAMES - found_agents
        if missing_agents:
            errors.append(f"Missing expected custom agents: {sorted(missing_agents)}.")

    hooks_json = root / ".agents" / "hooks.json"
    if not hooks_json.is_file():
        errors.append("Missing .agents/hooks.json.")
    else:
        try:
            hooks_data = json.loads(hooks_json.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"Invalid .agents/hooks.json: {exc}")
        else:
            if not isinstance(hooks_data, dict) or not hooks_data:
                errors.append(".agents/hooks.json must be a non-empty JSON object.")
            else:
                agents_root = root / ".agents"
                for hook_name, cfg in hooks_data.items():
                    if not isinstance(cfg, dict):
                        errors.append(f"Hook {hook_name!r} config must be an object.")
                        continue
                    for key, entries in cfg.items():
                        if key == "enabled":
                            continue
                        if key not in ALLOWED_HOOK_EVENTS:
                            errors.append(f"Hook {hook_name!r} uses unknown event {key!r}.")
                            continue
                        if not isinstance(entries, list):
                            errors.append(f"Hook {hook_name!r}.{key} must be a list.")
                            continue
                        for group in entries:
                            if not isinstance(group, dict):
                                errors.append(f"Hook {hook_name!r}.{key} group must be an object.")
                                continue
                            if key in {"PreToolUse", "PostToolUse"}:
                                if "matcher" not in group or not isinstance(
                                    group.get("hooks"), list
                                ):
                                    errors.append(
                                        f"Hook {hook_name!r}.{key} group requires 'matcher' and 'hooks'."
                                    )
                                handler_list = group.get("hooks") or []
                            else:
                                handler_list = [group]
                            for handler in handler_list:
                                if not isinstance(handler, dict):
                                    continue
                                cmd = str(handler.get("command") or "")
                                for token in cmd.split():
                                    if token.startswith("./"):
                                        target = agents_root / token.removeprefix("./")
                                        if not target.is_file():
                                            errors.append(
                                                f"Hook {hook_name!r} references missing script {target}."
                                            )

    env_example = root / ".env.example"
    if not env_example.is_file():
        errors.append("Missing .env.example.")
    else:
        env_text = env_example.read_text(encoding="utf-8")
        for secret_pat in SUSPICIOUS_SECRET_PATTERNS:
            if secret_pat.search(env_text):
                errors.append(f".env.example matches secret pattern {secret_pat.pattern!r}.")

    return errors


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    errors = validate_repo(repo_root)
    if errors:
        print("HARNESS VALIDATION FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(
        f"HARNESS VALIDATION PASSED: AGENTS.md, rules, {EXPECTED_SKILL_COUNT} skills, "
        f"{len(EXPECTED_AGENT_NAMES)} agents, hooks.json, and .env.example verified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
