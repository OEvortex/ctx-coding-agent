"""Session consolidation behind ``/dream``.

``/dream`` reads this folder's recent session transcripts, asks the model for
a JSON plan, validates that plan against two budgeted harness surfaces, and
writes the result only after the user confirms:

- project: ``<cwd>/AGENTS.md`` and ``<cwd>/.agents/skills/<name>/SKILL.md``
- global:  ``<config dir>/AGENTS.md`` and ``<config dir>/skills/<name>/SKILL.md``

Those are the exact places ctx's loaders read (``agent_mds.load_agent_mds``
and ``agent/context/skills``), so a written file is live in the next session
with no extra registration.

Validation is local on purpose. Always-on ``AGENTS.md`` prose is paid for on
every turn, so the character cap, the "skill must be named in AGENTS.md"
rule and the path checks are the feature's contract, not advice to the model.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ctx.core import store
from ctx.core.paths import get_config_dir

#: Hard cap on either AGENTS.md — it is in the system prompt of every turn.
ALWAYS_ON_MAX_CHARS = 8000
DREAM_MAX_SESSIONS = 10
DREAM_MIN_MESSAGES = 4
DREAM_PER_SESSION_CAP = 5000
DREAM_TOTAL_DIGEST_CAP = 40000
#: A write-only JSON task: reasoning tokens are latency, not quality.
DREAM_MAX_TOKENS = 6000

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SCRIPT_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+\.(?:py|sh|ts|js)$")

#: Values that must never reach the model in a digest.
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
)
_TOKEN_RE = re.compile(
    r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}\b"
    r"|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"
)
_ASSIGN_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|access[_-]?key)(\s*[:=]\s*)"
    r"(['\"]?)([^\s'\"]{8,})\3"
)


def redact_secrets(text: str) -> str:
    """Strip credential-shaped values before session text leaves the machine."""
    if not text:
        return ""
    out = _PRIVATE_KEY_RE.sub("[redacted private key]", text)
    out = _TOKEN_RE.sub("[redacted credential]", out)
    return _ASSIGN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[redacted]{m.group(3)}", out)


# -- surfaces -------------------------------------------------------------


@dataclass(frozen=True)
class Surface:
    """One editable harness: an AGENTS.md plus a directory of skills."""

    scope: str
    root: Path
    always_on: str
    skill_dir: str

    def trigger_line(self, name: str, description: str) -> str:
        if self.scope == "project":
            return f"- When {description}, read `{self.skill_dir}/{name}/SKILL.md` and follow it."
        return f"- When {description}, load the `{name}` skill."


def project_surface(cwd: str | Path) -> Surface:
    return Surface(
        scope="project",
        root=Path(cwd),
        always_on="AGENTS.md",
        skill_dir=".agents/skills",
    )


def global_surface() -> Surface:
    return Surface(
        scope="global",
        root=get_config_dir(),
        always_on="AGENTS.md",
        skill_dir="skills",
    )


def normalize_rel(rel: str) -> str:
    """A surface-relative path, or ``ValueError`` when it escapes."""
    cleaned = rel.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
        raise ValueError(f"path escapes harness: {rel!r}")
    out = cleaned
    while out.startswith("./"):
        out = out[2:]
    return out.rstrip("/")


def is_allowed_on_surface(surface: Surface, rel: str) -> bool:
    try:
        norm = normalize_rel(rel)
    except ValueError:
        return False
    if norm == surface.always_on:
        return True
    prefix = f"{surface.skill_dir}/"
    if not norm.startswith(prefix):
        return False
    rest = norm[len(prefix) :].split("/")
    if len(rest) == 2 and SLUG_RE.match(rest[0]) and rest[1] == "SKILL.md":
        return True
    return (
        len(rest) == 3
        and bool(SLUG_RE.match(rest[0]))
        and rest[1] == "scripts"
        and bool(SCRIPT_NAME_RE.match(rest[2]))
    )


def list_skill_names(surface: Surface, tree: dict[str, str]) -> list[str]:
    prefix = f"{surface.skill_dir}/"
    names: set[str] = set()
    for rel in tree:
        if not rel.startswith(prefix):
            continue
        parts = rel[len(prefix) :].split("/")
        if len(parts) == 2 and SLUG_RE.match(parts[0]) and parts[1] == "SKILL.md":
            names.add(parts[0])
    return sorted(names)


def skill_metadata(content: str) -> tuple[str | None, str]:
    """``(name, description)`` from a SKILL.md's YAML frontmatter."""
    frontmatter: dict[str, Any] = {}
    if content.startswith("---"):
        end = re.search(r"\n---\s*\n", content[3:])
        if end:
            block = content[3 : end.start() + 3]
            try:
                import yaml

                parsed = yaml.safe_load(block)
                if isinstance(parsed, dict):
                    frontmatter = {str(k): v for k, v in parsed.items()}
            except Exception:  # noqa: BLE001 - a malformed header is a validation error, not a crash
                frontmatter = {}
    name = frontmatter.get("name")
    description = frontmatter.get("description")
    return (
        str(name).strip() if name is not None else None,
        str(description).strip() if description is not None else "",
    )


def mentions_skill(body: str, name: str) -> bool:
    return re.search(rf"(^|[^a-zA-Z0-9_-]){re.escape(name)}($|[^a-zA-Z0-9_-])", body) is not None


def autotrigger_skills(
    surface: Surface, tree: dict[str, str], cap: int = ALWAYS_ON_MAX_CHARS
) -> list[str]:
    """Add the trigger line a new skill needs when the model forgot to."""
    repaired: list[str] = []
    for name in list_skill_names(surface, tree):
        body = tree.get(surface.always_on, "")
        if mentions_skill(body, name):
            continue
        _, description = skill_metadata(tree.get(f"{surface.skill_dir}/{name}/SKILL.md", ""))
        if not description:
            continue
        line = surface.trigger_line(
            name, re.sub(r"\s+", " ", description).rstrip(".")
        )
        current = body.strip()
        nxt = f"{current.rstrip()}\n{line}\n" if current else f"{line}\n"
        if len(nxt) > cap:
            continue
        tree[surface.always_on] = nxt
        repaired.append(name)
    return repaired


def validate_tree(
    surface: Surface, before: dict[str, str], after: dict[str, str], cap: int = ALWAYS_ON_MAX_CHARS
) -> tuple[list[str], list[str]]:
    """``(errors, autotriggered)`` for one surface's proposed tree."""
    errors: list[str] = []
    for rel in after:
        if not is_allowed_on_surface(surface, rel):
            errors.append(f'{surface.scope}: "{rel}" is outside the editable surface')
    emptied = bool(before.get(surface.always_on, "").strip()) and not after.get(
        surface.always_on, ""
    ).strip()
    triggered = [] if emptied else autotrigger_skills(surface, after, cap)
    always_on = after.get(surface.always_on, "")
    if len(always_on) > cap:
        errors.append(
            f"{surface.scope}: {surface.always_on} is {len(always_on)} chars, over the "
            f"{cap}-char cap — trim or move detail into an on-demand skill"
        )
    if emptied:
        errors.append(
            f"{surface.scope}: {surface.always_on} cannot be emptied — trim outdated "
            "lines instead of wiping it"
        )
    for name in list_skill_names(surface, after):
        skill_rel = f"{surface.skill_dir}/{name}/SKILL.md"
        content = after.get(skill_rel, "")
        meta_name, description = skill_metadata(content)
        if not description:
            errors.append(f"{surface.scope}: {skill_rel} needs a YAML frontmatter `description:`")
        if meta_name is not None and meta_name != name:
            errors.append(
                f"{surface.scope}: {skill_rel} frontmatter `name: {meta_name}` does not "
                f"match directory `{name}`"
            )
        if not mentions_skill(always_on, name):
            errors.append(
                f'{surface.scope}: skill "{name}" is not mentioned in {surface.always_on} '
                "— add a short trigger line naming it"
            )
        ref = re.compile(
            rf"(?:{re.escape(surface.skill_dir)}/{re.escape(name)}/)?scripts/"
            r"([A-Za-z0-9_.-]+\.(?:py|sh|ts|js))"
        )
        for match in ref.finditer(content):
            script_rel = f"{surface.skill_dir}/{name}/scripts/{match.group(1)}"
            if script_rel not in after:
                errors.append(
                    f'{surface.scope}: {skill_rel} references "{script_rel}" which is '
                    "missing from the proposal"
                )
    return errors, triggered


# -- tree reading and writing ---------------------------------------------


def _checked_path(root: Path, rel: str) -> Path:
    path = root
    for part in normalize_rel(rel).split("/"):
        path = path / part
        if path.is_symlink():
            raise ValueError(f"refusing to follow a link at {path}")
    return path


def _read_text(root: Path, rel: str) -> str | None:
    path = _checked_path(root, rel)
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError(f"expected a regular file at {path}")
    return path.read_text(encoding="utf-8")


def read_harness_tree(root: Path, surface: Surface) -> dict[str, str]:
    """Every editable file on one surface, as ``{relative path: content}``."""
    tree: dict[str, str] = {}
    entries = root / surface.always_on
    if entries.exists() and not entries.is_symlink():
        content = _read_text(root, surface.always_on)
        if content is not None:
            tree[surface.always_on] = content
    skill_root = root / surface.skill_dir
    if not skill_root.is_dir() or skill_root.is_symlink():
        return tree
    for base in sorted(p for p in skill_root.iterdir() if p.is_dir() and not p.is_symlink()):
        skill_rel = f"{surface.skill_dir}/{base.name}/SKILL.md"
        if is_allowed_on_surface(surface, skill_rel):
            content = _read_text(root, skill_rel)
            if content is not None:
                tree[skill_rel] = content
        scripts = base / "scripts"
        if not scripts.is_dir() or scripts.is_symlink():
            continue
        for script in sorted(p for p in scripts.iterdir() if p.is_file() and not p.is_symlink()):
            rel = f"{surface.skill_dir}/{base.name}/scripts/{script.name}"
            if is_allowed_on_surface(surface, rel):
                content = _read_text(root, rel)
                if content is not None:
                    tree[rel] = content
    return tree


@dataclass
class FileChange:
    root: Path
    rel: str
    before: str | None
    after: str | None


def tree_changes(root: Path, before: dict[str, str], after: dict[str, str]) -> list[FileChange]:
    paths = sorted(set(before) | set(after))
    return [
        FileChange(root=root, rel=rel, before=before.get(rel), after=after.get(rel))
        for rel in paths
        if before.get(rel) != after.get(rel)
    ]


def _write_atomic(path: Path, content: str | None) -> None:
    if content is None:
        if path.exists():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{hashlib.sha1(content.encode()).hexdigest()[:8]}.tmp")
    mode = path.stat().st_mode if path.exists() else 0o600
    try:
        with open(tmp, "x", encoding="utf-8") as handle:
            handle.write(content)
        tmp.chmod(mode & 0o777)
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink()


def save_harness_changes(
    backup_root: Path,
    groups: Sequence[tuple[list[FileChange], str | None]],
    now: datetime | None = None,
) -> None:
    """Back up then write every change; restore applied edits on any failure.

    ``groups`` is ``(changes, backup name)`` pairs; a ``None`` backup name
    skips backing up that group (a git repo's project files are covered by
    its own history).
    """
    stamp = (now or datetime.now(UTC)).isoformat().replace(":", "-").replace(".", "-")
    for changes, backup in groups:
        if not backup:
            continue
        for change in changes:
            if change.before is None:
                continue
            path = _checked_path(backup_root, f"{backup}/{stamp}/{change.rel}")
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(change.before)
            path.chmod(0o600)
    applied: list[FileChange] = []
    try:
        for changes, _ in groups:
            for change in changes:
                if _read_text(change.root, change.rel) != change.before:
                    raise RuntimeError(f"{change.rel} changed during review. Run /dream again.")
                _write_atomic(_checked_path(change.root, change.rel), change.after)
                applied.append(change)
    except Exception:
        failed: list[str] = []
        for change in reversed(applied):
            try:
                _write_atomic(_checked_path(change.root, change.rel), change.before)
            except Exception:  # noqa: BLE001 - report what could not be restored
                failed.append(change.rel)
        if failed:
            raise RuntimeError(
                "Could not restore " + ", ".join(failed) + ". Check these files."
            ) from None
        raise
