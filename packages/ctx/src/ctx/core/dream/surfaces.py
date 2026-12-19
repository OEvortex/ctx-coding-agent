"""The editable harness surfaces: AGENTS.md plus its skill directory."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .redaction import ALWAYS_ON_MAX_CHARS, SCRIPT_NAME_RE, SLUG_RE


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
        scope="project", root=Path(cwd), always_on="AGENTS.md", skill_dir=".agents/skills"
    )


def global_surface() -> Surface:
    from ctx.core.paths import get_config_dir

    return Surface(
        scope="global", root=get_config_dir(), always_on="AGENTS.md", skill_dir="skills"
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
    surface: Surface, tree: dict[str, str], touched: Iterable[str], cap: int = ALWAYS_ON_MAX_CHARS
) -> list[str]:
    """Add the trigger line a new skill needs when the model forgot to.

    Only skills this proposal added or rewrote are considered: a skill that
    was already on disk (a synced bundled skill, or one the user authored) is
    the user's business and must not be rewritten into AGENTS.md behind
    their back.
    """
    repaired: list[str] = []
    for name in touched:
        body = tree.get(surface.always_on, "")
        if mentions_skill(body, name):
            continue
        _, description = skill_metadata(tree.get(f"{surface.skill_dir}/{name}/SKILL.md", ""))
        if not description:
            continue
        line = surface.trigger_line(name, re.sub(r"\s+", " ", description).rstrip("."))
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
    emptied = (
        bool(before.get(surface.always_on, "").strip())
        and not after.get(surface.always_on, "").strip()
    )
    skill_names = list_skill_names(surface, after)
    touched = [
        name
        for name in skill_names
        if before.get(f"{surface.skill_dir}/{name}/SKILL.md")
        != after.get(f"{surface.skill_dir}/{name}/SKILL.md")
    ]
    triggered = [] if emptied else autotrigger_skills(surface, after, touched, cap)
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
    for name in touched:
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
