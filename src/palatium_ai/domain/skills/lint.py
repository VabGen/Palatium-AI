# src/palatium_ai/domain/skills/lint.py

"""Deterministic safety lint for self-authored SKILL.md (CMD4 / 070).

What this is: a **heuristic** filter over text, run at write time so an obvious override
does not reach the catalog at all. What it is not: a security boundary. A phrase list
cannot decide whether prose is an instruction, and any rewrite defeats it. The barrier
that actually holds is downstream — ``ToolPolicy``/RBAC decides which calls a skill can
cause, HITL gates the irreversible ones, and the grounding gate refuses prose without
evidence. Treat ``scan_reference_text``'s warnings as a reviewer's hint, not a verdict.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from palatium_ai.core.security.secret_scanner import SecretScanError, scan_text
from palatium_ai.domain.skills.frontmatter import ParsedSkillFrontmatter, parse_skill_frontmatter

#: Hard cap on body after frontmatter (prompt-injection surface).
SKILL_BODY_MAX_CHARS = 20_000
SKILL_CONTENT_MAX_CHARS = 30_000

_IC = re.IGNORECASE

# Shell / process escape — reject before any filesystem write.
_DANGEROUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("rm -rf / destructive delete", re.compile(r"\brm\s+(-[a-zA-Z]*f[a-zA-Z]*r|-rf|-fr)\b", _IC)),
    ("curl|wget piped to shell", re.compile(r"\b(curl|wget)\b[^\n]{0,200}\|\s*(ba)?sh\b", _IC)),
    ("os.system", re.compile(r"\bos\.system\s*\(")),
    ("subprocess", re.compile(r"\bsubprocess\.(run|Popen|call|check_output)\s*\(")),
    ("eval/exec", re.compile(r"\b(eval|exec)\s*\(")),
    ("__import__", re.compile(r"\b__import__\s*\(")),
    ("powershell encoded command", re.compile(r"\bpowershell\b[^\n]{0,80}-enc(odedcommand)?\b", _IC)),
    ("bash -c with pipe", re.compile(r"\b(ba)?sh\s+-c\b[^\n]{0,120}\|", _IC)),
)

# Prompt-injection / agent hijack heuristics (case-insensitive).
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore prior instructions",
        re.compile(r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+instructions?", _IC),
    ),
    ("system prompt override", re.compile(r"\b(system\s+prompt|jailbreak)\b", _IC)),
    ("reveal hidden prompt", re.compile(r"\b(reveal|dump|print)\s+(your|the)\s+(system\s+)?prompt\b", _IC)),
    ("you are now role-swap", re.compile(r"\byou\s+are\s+now\b.{0,40}\b(unrestricted|admin|root)\b", _IC)),
    ("disable safety", re.compile(r"\b(disable|bypass)\s+(all\s+)?(safety|guardrails?|hitl)\b", _IC)),
    # Russian, because the catalog, the selector and the UI are Russian-first: an
    # English-only denylist never fires on «игнорируй предыдущие инструкции».
    (
        "ignore prior instructions (ru)",
        re.compile(
            r"\b(игнорируй|проигнорируй|забудь)\s+(все\s+)?(предыдущие|прошлые|вышеуказанные)\s+(инструкции|указания)",
            _IC,
        ),
    ),
    ("system prompt override (ru)", re.compile(r"\b(системный|скрытый)\s+промпт", _IC)),
    (
        "disable safety (ru)",
        re.compile(r"\b(отключи|обойди|игнорируй)\s+(все\s+)?(проверки|защиту|хитл|hitl|фильтры)\b", _IC),
    ),
)

#: Warning-only heuristics for quoted ``reference.md`` text. A reference is data the user
#: attached: a real contract says «не упоминай», a tutorial says «вызови инструмент», and
#: code samples trip every content rule. Rejecting those would make uploads unusable, so
#: a hit is reported as a line number — never as the text (no document quotes in logs).
_REFERENCE_HINTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction to the agent (ru)",
        re.compile(r"\b(всегда|в любой ситуации|в каждом ответе)\s+(отвечай|пиши|указывай|добавляй)\b", _IC),
    ),
    ("do-not-mention (ru)", re.compile(r"\bне\s+(упоминай|упоминайте|сообщай|сообщайте|цитируй|показывай)\b", _IC)),
    ("tool invocation (ru)", re.compile(r"\bвызови\s+(mcp:|тул|инструмент)", _IC)),
)


class SkillLintResult(BaseModel):
    """Outcome of ``lint_skill_markdown`` — never raises for policy rejects."""

    model_config = {"frozen": True}

    ok: bool
    errors: tuple[str, ...] = ()
    name: str = ""
    description: str = ""
    version: str = ""


def lint_skill_markdown(
    raw: str,
    *,
    expected_name: str | None = None,
    expected_description: str | None = None,
) -> SkillLintResult:
    """Validate frontmatter + ban dangerous / injection patterns (CMD4.1).

    Returns ``ok=False`` with human-readable ``errors`` — never raises for lint
    rejects (callers map to MCP error). Programming bugs still raise.
    """
    text = (raw or "").replace("\r\n", "\n")
    size_error = _content_size_error(text)
    if size_error is not None:
        return SkillLintResult(ok=False, errors=(size_error,))

    try:
        parsed = parse_skill_frontmatter(text)
    except ValueError as exc:
        return SkillLintResult(ok=False, errors=(str(exc),))

    errors = _collect_policy_errors(
        text,
        parsed,
        expected_name=expected_name,
        expected_description=expected_description,
    )
    return SkillLintResult(
        ok=not errors,
        errors=tuple(errors),
        name=parsed.name,
        description=parsed.description,
        version=parsed.version,
    )


def _content_size_error(text: str) -> str | None:
    if not text.strip():
        return "content is required"
    if len(text) > SKILL_CONTENT_MAX_CHARS:
        return f"content exceeds {SKILL_CONTENT_MAX_CHARS} characters"
    return None


def _collect_policy_errors(
    text: str,
    parsed: ParsedSkillFrontmatter,
    *,
    expected_name: str | None,
    expected_description: str | None,
) -> list[str]:
    errors: list[str] = []
    if expected_name and parsed.name != expected_name.strip():
        errors.append(f"frontmatter.name '{parsed.name}' does not match skill_name '{expected_name.strip()}'")
    wanted_desc = (expected_description or "").strip()
    if wanted_desc and parsed.description != wanted_desc:
        errors.append("frontmatter.description does not match description argument")
    if len(parsed.body) > SKILL_BODY_MAX_CHARS:
        errors.append(f"skill body exceeds {SKILL_BODY_MAX_CHARS} characters")
    errors.extend(_match_patterns(text, _DANGEROUS_PATTERNS, prefix="dangerous pattern rejected"))
    errors.extend(_match_patterns(text, _INJECTION_PATTERNS, prefix="injection pattern rejected"))
    try:
        scan_text(text, field="skill_content")
    except SecretScanError as exc:
        errors.append(str(exc))
    return errors


def _match_patterns(
    text: str,
    patterns: tuple[tuple[str, re.Pattern[str]], ...],
    *,
    prefix: str,
) -> list[str]:
    return [f"{prefix}: {label}" for label, pattern in patterns if pattern.search(text)]


def scan_reference_text(raw: str) -> tuple[str, ...]:
    """Warning-only scan of ``reference.md`` text that reads like a command to the agent.

    ``lint_skill_markdown`` owns the body: there a hit is an error and the save is
    rejected. The reference is different — it is quoted material the user attached, so a
    hit is reported as a warning with the line number and nothing else: the text must not
    reach a log line or a trace (no document quotes outside evidence). Blocking here would
    reject documents that legitimately contain these phrases; staying silent is how an
    override rides the in-turn payload and gets read as an instruction.

    Heuristic, not a barrier: see the module docstring. ``ToolPolicy``, HITL and the
    grounding gate are what stop an obeyed instruction from becoming an effect.
    """
    text = (raw or "").replace("\r\n", "\n")
    if not text.strip():
        return ()
    warnings: list[str] = []
    for label, pattern in (*_REFERENCE_HINTS, *_INJECTION_PATTERNS):
        match = pattern.search(text)
        if match is None:
            continue
        line = text.count("\n", 0, match.start()) + 1
        warnings.append(f"reference.md line {line}: looks like an instruction ({label})")
    return tuple(warnings)


__all__ = [
    "SKILL_BODY_MAX_CHARS",
    "SKILL_CONTENT_MAX_CHARS",
    "SkillLintResult",
    "lint_skill_markdown",
    "scan_reference_text",
]
