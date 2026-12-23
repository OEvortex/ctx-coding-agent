"""Load a skill's instructions: the tool the ``<available_skills>`` catalog names.

ctx assembles that catalog into the system prompt and tells the model to load a
matching entry with ``skill(action="load", name=...)``. vx has to ship that
shape, or the prompt advertises something the model cannot call — and because
the catalog carries no paths, ``read`` cannot stand in for it.

Choosing, not managing: load one skill by name, or list what is loadable.
Creating or editing a skill is a file edit, which is what apply_patch is for.
"""

from __future__ import annotations

import asyncio
import difflib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ctx.agent.context.skills import (
    Skill,
    load_builtin_cmd_skills,
    load_skills,
    merge_registered_skills,
    strip_frontmatter,
)
from ctx.agent.tools.base import BaseTool, ToolResult
from ctx.code.tools.grammars import constrained

#: Files beside SKILL.md worth naming back to the model, and no more.
MAX_SIBLINGS = 10

#: Characters of each description in a ``list`` reply, so a big install stays small.
LIST_DESCRIPTION_CHARS = 110

#: Characters of a SKILL.md body returned in one call. `read` caps a page at
#: 2000 lines and bash at 50 KB; a skill had no cap at all, so one oversized
#: SKILL.md could put tens of thousands of tokens into a single tool result.
MAX_CONTENT_CHARS = 12000


class SkillParams(BaseModel):
    action: Literal["load", "list"] = Field(
        default="load", description="load (default) reads `name`; list names every skill"
    )
    name: str = Field(
        default="", description="Skill to load, as <available_skills> spells it (case-insensitive)"
    )
    file: str | None = Field(
        default=None, description="A file inside the skill instead of its SKILL.md"
    )


def loadable_skills(cwd: str) -> list[Skill]:
    """Every skill the tool can load: project and global first, then bundled."""
    project = load_skills(cwd).skills
    bundled = load_builtin_cmd_skills().skills
    return merge_registered_skills(project, bundled)


def _normalize_name(name: str) -> str:
    """``meta/swarm``, ``swarm/SKILL.md`` and ``Swarm `` all mean ``swarm``."""
    text = name.strip().strip("/\\").replace("\\", "/")
    if text.lower().endswith("skill.md"):
        text = text[: -len("skill.md")].rstrip("/") or text
    return text.rsplit("/", 1)[-1].strip().casefold()


def find_skill(name: str, cwd: str, skills: list[Skill] | None = None) -> Skill | None:
    """The loadable skill by that name, matched loosely enough for real calls."""
    wanted = _normalize_name(name)
    if not wanted:
        return None
    if skills is None:
        skills = loadable_skills(cwd)
    for skill in skills:
        if skill.name.casefold() == wanted:
            return skill
    for skill in skills:
        if Path(skill.path).parent.name.casefold() == wanted:
            return skill
    return None


def _unknown_skill(name: str, cwd: str, skills: list[Skill] | None = None) -> str:
    """Say what can be loaded instead of leaving the model to guess again."""
    if skills is None:
        skills = loadable_skills(cwd)
    names = sorted({skill.name for skill in skills})
    hint = difflib.get_close_matches(name.strip(), names, n=3, cutoff=0.5)
    if not names:
        return f"No skill named {name!r}: no skills are installed here."
    if hint:
        return (
            f"No skill named {name!r}. Did you mean {', '.join(hint)}? "
            f"Loadable: {', '.join(names)}"
        )
    return f"No skill named {name!r}. Loadable: {', '.join(names)}"


def _siblings(skill_path: Path) -> list[str]:
    """Files in the skill's directory, so a skill's scripts are discoverable."""
    try:
        found = sorted(
            path.relative_to(skill_path.parent).as_posix()
            for path in skill_path.parent.rglob("*")
            if path.is_file() and path != skill_path and "__pycache__" not in path.parts
        )
    except OSError:
        return []
    return found[:MAX_SIBLINGS]


def _one_line(description: str, limit: int = LIST_DESCRIPTION_CHARS) -> str:
    text = " ".join(description.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class SkillTool(BaseTool):
    name = "skill"
    constrained_sampling = constrained("skill")
    tool_icon = "⚙"
    params = SkillParams
    #: Reading a skill mutates nothing; saying otherwise costs it the parallel
    #: read batch and an approval prompt it does not need.
    mutating = False
    parallel_safe = True
    description = (
        "Load a skill's instructions by name from <available_skills>, or name them all "
        'with action="list". `file` reads one file inside the skill instead of its '
        "SKILL.md."
    )

    def format_call(self, params: SkillParams) -> str:
        return "list" if params.action == "list" else params.name or "load"

    async def execute(
        self, params: SkillParams, cancel_event: asyncio.Event | None = None
    ) -> ToolResult:
        cwd = str(Path.cwd())
        if params.action == "list":
            return self._list(cwd)
        if not params.name.strip():
            return ToolResult(
                success=False,
                result='skill needs a name, or action="list" to see the loadable skills.',
            )
        skills = loadable_skills(cwd)
        skill = find_skill(params.name, cwd, skills)
        if skill is None:
            return ToolResult(success=False, result=_unknown_skill(params.name, cwd, skills))

        skill_path = Path(skill.path)
        skill_file = skill_path
        if params.file:
            skill_file = (skill_path.parent / params.file).resolve()
            if not skill_file.is_relative_to(skill_path.parent.resolve()):
                return ToolResult(
                    success=False,
                    result=(
                        f"{params.file!r} is outside the {skill.name} directory "
                        f"({skill_path.parent}); pass a path inside it."
                    ),
                )
        try:
            body = strip_frontmatter(skill_file.read_text(encoding="utf-8"))
        except OSError as exc:
            return ToolResult(success=False, result=f"Could not read {skill_file.name}: {exc}")

        body = body.strip()
        truncated = ""
        if len(body) > MAX_CONTENT_CHARS:
            dropped = len(body) - MAX_CONTENT_CHARS
            body = body[:MAX_CONTENT_CHARS].rstrip()
            next_line = body.count("\n") + 1
            truncated = (
                f"\n\n[truncated: {dropped} characters left out — continue with "
                f'read(path="{skill_file}", start_line={next_line})]'
            )
        lines = [
            f'<skill_content name="{skill.name}">',
            "",
            body + truncated,
            "",
            f"Base directory for this skill: {skill_path.parent}",
            "Relative paths in this skill are relative to that directory, not the working one.",
        ]
        siblings = _siblings(skill_path)
        if siblings:
            lines += ["", "Files in this skill directory:"]
            lines += [f"- {name}" for name in siblings]
        lines.append("</skill_content>")
        return ToolResult(success=True, result="\n".join(lines))

    def _list(self, cwd: str) -> ToolResult:
        skills = sorted(loadable_skills(cwd), key=lambda skill: skill.name)
        if not skills:
            return ToolResult(success=True, result="No skills are installed here.")
        lines = [f'Skills ({len(skills)}) — load one with skill(action="load", name=…):', ""]
        for skill in skills:
            lines.append(f"- {skill.name} — {_one_line(skill.description)}")
        return ToolResult(
            success=True, result="\n".join(lines), ui_summary=f"{len(skills)} skills"
        )
