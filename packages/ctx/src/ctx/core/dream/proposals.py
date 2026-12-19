"""Parsing, validating and formatting the model's consolidation plan."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .digests import SessionDigest, combine_digests
from .redaction import DREAM_MAX_TOKENS, redact_secrets
from .state import DREAM_SYSTEM_PROMPT
from .surfaces import Surface, is_allowed_on_surface, normalize_rel, validate_tree
from .trees import save_harness_changes  # noqa: F401  (re-exported for callers of the plan API)


class DreamError(RuntimeError):
    """The consolidation call could not produce text."""


async def generate_dream(user_message: str, provider: Any) -> str:
    """One non-streaming-shape call: the plan as text, or ``DreamError``."""
    from ctx.protocol.types import StreamError, TextPart, UserMessage

    stream = await provider.stream(
        [UserMessage(content=user_message)],
        system_prompt=DREAM_SYSTEM_PROMPT,
        tools=None,
        thinking_level="off",
        max_tokens=DREAM_MAX_TOKENS,
    )
    parts: list[str] = []
    failure = ""
    async for part in stream:
        if isinstance(part, StreamError):
            failure = part.error or "provider stream failed"
        elif isinstance(part, TextPart):
            parts.append(part.text)
    text = "".join(parts).strip()
    if not text:
        raise DreamError(failure or "the consolidator returned no text")
    return text


# -- the proposal ---------------------------------------------------------


@dataclass
class Proposal:
    keep_base: bool
    summary: str
    changes: list[dict[str, Any]]
    edits: list[dict[str, Any]]


@dataclass
class Validation:
    ok: bool
    errors: list[str]
    after_project: dict[str, str]
    after_global: dict[str, str]
    autotriggered: dict[str, list[str]]


def parse_proposal(raw: str) -> Proposal | None:
    """The model's JSON plan, or ``None`` when it does not match the schema."""
    trimmed = raw.strip()
    if not trimmed:
        return None
    fenced = re.search(r"```(?:json)?\s*\n?(.*?)```", trimmed, re.DOTALL | re.IGNORECASE)
    candidates = [fenced.group(1).strip()] if fenced else []
    first, last = trimmed.find("{"), trimmed.rfind("}")
    if first >= 0 and last > first:
        candidates.append(trimmed[first : last + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if not isinstance(parsed, dict) or not isinstance(parsed.get("keepBase"), bool):
            continue
        changes = parsed.get("changes", [])
        edits = parsed.get("edits", [])
        if not isinstance(changes, list) or not isinstance(edits, list):
            continue
        if parsed["keepBase"] != (len(edits) == 0) or len(changes) != len(edits):
            continue
        if not all(
            isinstance(edit, dict)
            and edit.get("scope") in ("project", "global")
            and isinstance(edit.get("path"), str)
            and edit["path"].strip()
            and (
                edit.get("action") == "delete"
                or (edit.get("action") == "write" and isinstance(edit.get("content"), str))
            )
            for edit in edits
        ):
            continue
        if not all(
            isinstance(change, dict)
            and isinstance(change.get("path"), str)
            and isinstance(change.get("summary"), str)
            and change["summary"].strip()
            and isinstance(change.get("reason"), str)
            and change["reason"].strip()
            for change in changes
        ):
            continue
        summary = parsed.get("summary")
        return Proposal(
            keep_base=parsed["keepBase"],
            summary=summary.strip() if isinstance(summary, str) else "",
            changes=changes,
            edits=edits,
        )
    return None


def apply_and_validate(
    project: Surface,
    glob: Surface,
    before_project: dict[str, str],
    before_global: dict[str, str],
    proposal: Proposal,
) -> Validation:
    """Apply the edits in memory and check both resulting trees."""
    after_project = dict(before_project)
    after_global = dict(before_global)
    errors: list[str] = []
    seen: set[str] = set()
    for edit in proposal.edits:
        surface, target = (
            (glob, after_global) if edit["scope"] == "global" else (project, after_project)
        )
        try:
            rel = normalize_rel(edit["path"])
        except ValueError as err:
            errors.append(f"{edit['scope']}: {err}")
            continue
        if not is_allowed_on_surface(surface, rel):
            errors.append(f'{edit["scope"]}: "{rel}" is outside the editable surface')
            continue
        key = f"{edit['scope']}:{rel}"
        action = "remove" if edit["action"] == "delete" else ("update" if rel in target else "add")
        matching = any(
            change.get("scope") == edit["scope"]
            and change.get("path") == rel
            and change.get("action") == action
            for change in proposal.changes
        )
        if key in seen or not matching:
            errors.append(f"{key} needs exactly one matching {action} explanation and edit")
            continue
        seen.add(key)
        if edit["action"] == "delete":
            target.pop(rel, None)
        else:
            target[rel] = edit.get("content") or ""
    proj_errors, proj_triggered = validate_tree(project, before_project, after_project)
    glob_errors, glob_triggered = validate_tree(glob, before_global, after_global)
    errors.extend(proj_errors)
    errors.extend(glob_errors)
    return Validation(
        ok=not errors,
        errors=errors,
        after_project=after_project,
        after_global=after_global,
        autotriggered={"project": proj_triggered, "global": glob_triggered},
    )


def format_plan(
    proposal: Proposal, sessions_count: int, autotriggered: dict[str, list[str]]
) -> str:
    plural = "" if sessions_count == 1 else "s"
    lines = [f"Reviewed {sessions_count} recent session{plural}."]
    if proposal.summary:
        lines.append(proposal.summary)
    for scope, title in (("project", "Project (this repo):"), ("global", "Global (~/.ctx/):")):
        items = [c for c in proposal.changes if c.get("scope") == scope]
        if not items:
            continue
        lines.append("")
        lines.append(title)
        for item in items:
            verb = {"add": "Add", "remove": "Remove"}.get(str(item.get("action")), "Update")
            lines.append(f"  • {verb} {item.get('path')}: {item.get('summary')}")
            if item.get("reason"):
                lines.append(f"    Why: {item.get('reason')}")
    notes: list[str] = []
    if autotriggered.get("project"):
        notes.append("Project AGENTS.md now points to " + ", ".join(autotriggered["project"]))
    if autotriggered.get("global"):
        notes.append("Global AGENTS.md now points to " + ", ".join(autotriggered["global"]))
    if notes:
        lines.extend(("", ". ".join(notes) + "."))
    return "\n".join(lines)


def _tree_for_prompt(label: str, tree: dict[str, str]) -> str:
    keys = sorted(tree)
    if not keys:
        return f"## Current {label} harness\n(empty — no files yet)"
    parts = [f"## Current {label} harness"]
    for key in keys:
        body = redact_secrets(tree[key])
        parts.append(f"### {key} ({len(body)} chars)\n```\n{body}\n```")
    return "\n\n".join(parts)


def build_user_message(
    cwd: str | Path,
    project_tree: dict[str, str],
    global_tree: dict[str, str],
    digests: Sequence[SessionDigest],
    validation_feedback: str = "",
) -> str:
    parts = [
        f"Repository folder: {Path(cwd).resolve().name}",
        _tree_for_prompt("project", project_tree),
        _tree_for_prompt("global", global_tree),
        f"## Recent session digests ({len(digests)} sessions)\n"
        f"<sessions>\n{combine_digests(digests)}\n</sessions>",
    ]
    if validation_feedback:
        parts.append(
            "## PREVIOUS PROPOSAL FAILED VALIDATION — FIX THESE ISSUES\n"
            f"{validation_feedback}\nReturn a corrected JSON object."
        )
    return "\n\n".join(parts)
