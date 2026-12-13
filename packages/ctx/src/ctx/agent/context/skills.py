"""
Skills discovery and loading.

Skills are directories containing a SKILL.md file with frontmatter.
They provide specialized instructions that the model can read on-demand.

Discovery locations:
1. User: ~/.agents/skills/
2. Project: <cwd-or-ancestor>/.agents/skills/
"""

import logging
import os
import re
import shutil
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from ctx.core.paths import get_agents_dir as get_user_skills_dir
from ctx.core.paths import get_config_dir as get_ctx_config_dir

from ._xml import escape_xml

logger = logging.getLogger(__name__)

MAX_NAME_LENGTH = 64
MAX_DESCRIPTION_LENGTH = 1024
MAX_CMD_INFO_LENGTH = 32
MAX_CATEGORY_LENGTH = 32
DEFAULT_SKILL_CATEGORY = "general"


def shorten_path(path: str) -> str:
    home = os.path.expanduser("~")
    if path.startswith(home):
        path = "~" + path[len(home) :]
    return path.replace(os.sep, "/")


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


@dataclass
class Skill:
    path: str
    name: str
    description: str
    register_cmd: bool = True
    cmd_info: str = ""
    include_in_prompt: bool = True
    bundled: bool = False
    category: str = DEFAULT_SKILL_CATEGORY


@dataclass
class SkillWarning:
    path: str
    message: str


@dataclass
class LoadSkillsResult:
    skills: list[Skill]
    warnings: list[SkillWarning]


def _strip_inline_comment(value: str) -> str:
    quote_char = ""
    escaped = False
    for i, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote_char:
            escaped = True
            continue
        if char in ('"', "'"):
            if not quote_char:
                quote_char = char
            elif quote_char == char:
                quote_char = ""
            continue
        if char == "#" and not quote_char and (i == 0 or value[i - 1].isspace()):
            return value[:i].rstrip()
    return value


def _parse_frontmatter(content: str) -> dict[str, Any]:
    if not content.startswith("---"):
        return {}

    end_match = re.search(r"\n---\s*\n", content[3:])
    if not end_match:
        return {}

    frontmatter_text = content[3 : end_match.start() + 3]

    # Real YAML: the naive key/value scan below silently truncated folded block
    # scalars (``description: >``) to a bare ">", which cost ~15 bundled skills
    # their entire description in the skill index and the / command list.
    try:
        import yaml

        parsed = yaml.safe_load(frontmatter_text)
        if isinstance(parsed, dict):
            return {str(key): value for key, value in parsed.items()}
    except Exception:  # noqa: BLE001
        logger.debug("skill frontmatter yaml parse failed", exc_info=True)

    result: dict[str, Any] = {}
    for line in frontmatter_text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            value = _strip_inline_comment(value.strip())
            if value and value[0] in ('"', "'") and value[-1] == value[0]:
                value = value[1:-1]
            result[key] = value

    return result


def _validate_skill(
    name: str,
    description: str,
    parent_dir_name: str,
    file_path: str,
    cmd_info: str = "",
    category: str = DEFAULT_SKILL_CATEGORY,
) -> list[SkillWarning]:
    warnings: list[SkillWarning] = []

    if name != parent_dir_name:
        warnings.append(
            SkillWarning(file_path, f'name "{name}" does not match directory "{parent_dir_name}"')
        )

    if len(name) > MAX_NAME_LENGTH:
        warnings.append(SkillWarning(file_path, f"name exceeds {MAX_NAME_LENGTH} characters"))

    if not re.match(r"^[a-z0-9-]+$", name):
        warnings.append(SkillWarning(file_path, "name must be lowercase a-z, 0-9, hyphens only"))

    if name.startswith("-") or name.endswith("-"):
        warnings.append(SkillWarning(file_path, "name must not start or end with hyphen"))

    if "--" in name:
        warnings.append(SkillWarning(file_path, "name must not contain consecutive hyphens"))

    if not description or not description.strip():
        warnings.append(SkillWarning(file_path, "description is required"))

    if len(description) > MAX_DESCRIPTION_LENGTH:
        warnings.append(
            SkillWarning(file_path, f"description exceeds {MAX_DESCRIPTION_LENGTH} characters")
        )

    if len(cmd_info) > MAX_CMD_INFO_LENGTH:
        warnings.append(
            SkillWarning(file_path, f"cmd_info exceeds {MAX_CMD_INFO_LENGTH} characters")
        )

    if len(category) > MAX_CATEGORY_LENGTH:
        warnings.append(
            SkillWarning(file_path, f"category exceeds {MAX_CATEGORY_LENGTH} characters")
        )

    return warnings


def _first_body_line(content: str, limit: int = MAX_DESCRIPTION_LENGTH) -> str:
    """A usable description for a SKILL.md whose frontmatter omits one."""
    for line in strip_frontmatter(content).splitlines():
        text = " ".join(line.strip().lstrip("#").split())
        if text:
            return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
    return ""


def _load_skill_from_dir(skill_dir: Path) -> tuple[Skill | None, list[SkillWarning]]:
    skill_file = skill_dir / "SKILL.md"
    if not skill_file.is_file():
        return None, []

    warnings: list[SkillWarning] = []
    file_path = str(skill_file)

    try:
        content = skill_file.read_text(encoding="utf-8")
        frontmatter = _parse_frontmatter(content)

        parent_dir_name = skill_dir.name
        name = str(frontmatter.get("name") or parent_dir_name)
        description = str(frontmatter.get("description") or "")
        cmd_info = str(frontmatter.get("cmd_info") or "").strip()
        category_raw = str(frontmatter.get("category") or "").strip().lower()
        category = category_raw or DEFAULT_SKILL_CATEGORY

        warnings = _validate_skill(
            name, description, parent_dir_name, file_path, cmd_info=cmd_info, category=category
        )

        if not description or not description.strip():
            # Dropping the skill here made it invisible everywhere — not in the
            # catalog, not in ``/skills``, not to the ``skill`` tool — so an
            # author who forgot the frontmatter key could not tell why their
            # skill did nothing. Load it with a description from the body.
            description = _first_body_line(content) or name
            warnings.append(
                SkillWarning(file_path, "no description in frontmatter; using the first body line")
            )

        # register_cmd is opt-in, as documented (AGENTS.md, docs/skills.md):
        # a skill is context for the agent, and only becomes a user-facing
        # /command when it asks to be. Defaulting this to True put all 56
        # skills in the slash list, and let a skill named `compact` shadow the
        # real /compact command.
        register_cmd_raw = frontmatter.get("register_cmd", False)
        if isinstance(register_cmd_raw, str):
            register_cmd_value = register_cmd_raw.strip().lower()
            cmd_only = register_cmd_value == "only"
            register_cmd = cmd_only or _parse_bool(register_cmd_raw)
        else:
            cmd_only = False
            register_cmd = bool(register_cmd_raw)

        skill = Skill(
            name=name,
            description=description,
            path=file_path,
            register_cmd=register_cmd,
            cmd_info=cmd_info,
            include_in_prompt=not cmd_only,
            category=category,
        )
        return skill, warnings

    except Exception as e:  # noqa: BLE001
        return None, [SkillWarning(file_path, str(e))]


def _load_skills_from_dir(
    directory: Path, *, legacy_warning: str | None = None
) -> LoadSkillsResult:
    skills: list[Skill] = []
    warnings: list[SkillWarning] = []

    if not directory.exists():
        return LoadSkillsResult(skills=skills, warnings=warnings)

    if legacy_warning:
        warnings.append(SkillWarning(str(directory), legacy_warning))

    try:
        for entry in directory.iterdir():
            if entry.name.startswith("."):
                continue
            if not entry.is_dir():
                continue

            skill, skill_warnings = _load_skill_from_dir(entry)
            warnings.extend(skill_warnings)
            if skill:
                skills.append(skill)

    except Exception:  # noqa: BLE001
        logger.debug("skill directory scan failed", exc_info=True)

    return LoadSkillsResult(skills=skills, warnings=warnings)


def _load_skills_recursive(directory: Path, *, max_depth: int = 2) -> LoadSkillsResult:
    skills: list[Skill] = []
    warnings: list[SkillWarning] = []

    if not directory.exists():
        return LoadSkillsResult(skills=skills, warnings=warnings)

    def _walk(current: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            for entry in current.iterdir():
                if entry.name.startswith("."):
                    continue
                if not entry.is_dir():
                    continue
                skill, skill_warnings = _load_skill_from_dir(entry)
                warnings.extend(skill_warnings)
                if skill:
                    skills.append(skill)
                else:
                    _walk(entry, depth + 1)
        except Exception:  # noqa: BLE001
            logger.debug("recursive skill walk failed", exc_info=True)

    _walk(directory, 0)
    return LoadSkillsResult(skills=skills, warnings=warnings)


def _find_git_root(start: Path, boundary: Path | None = None) -> Path | None:
    if boundary is not None:
        boundary = boundary.resolve()
    current = start.resolve()
    while True:
        if (current / ".git").is_dir():
            return current
        parent = current.parent
        if parent == current:
            return None
        if boundary is not None and not parent.is_relative_to(boundary):
            return None
        current = parent


def _project_skill_dirs(cwd: Path) -> list[Path]:
    git_root = _find_git_root(cwd)
    stop_dir = git_root or cwd
    dirs: list[Path] = []
    current = cwd
    while True:
        dirs.append((current / ".agents" / "skills").resolve(strict=False))
        if current == stop_dir:
            break
        current = current.parent
    return dirs


_REGISTERED_SKILL_PACKAGES: list[str] = []


def register_skills_package(package_name: str) -> None:
    """Register a Python package name containing a `builtin_skills` directory."""
    if package_name not in _REGISTERED_SKILL_PACKAGES:
        _REGISTERED_SKILL_PACKAGES.append(package_name)


def unregister_skills_package(package_name: str) -> None:
    """Unregister a skills package."""
    if package_name in _REGISTERED_SKILL_PACKAGES:
        _REGISTERED_SKILL_PACKAGES.remove(package_name)


def get_registered_skills_packages() -> list[str]:
    """Return all registered skills packages."""
    return list(_REGISTERED_SKILL_PACKAGES)


def _tree_signature(root: Path) -> list[tuple[str, int, int]]:
    """Cheap (path, size, mtime) fingerprint of a skill directory."""
    signature: list[tuple[str, int, int]] = []
    try:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            stat = path.stat()
            signature.append((str(path.relative_to(root)), stat.st_size, stat.st_mtime_ns))
    except OSError:
        return []
    signature.sort()
    return signature


def sync_builtin_skills(package_names: str | list[str] | None = None) -> None:
    """Copy built-in skills from registered packages to ~/.ctx/skills/ for filesystem access.

    Skills are only rewritten when their contents differ: this runs on every
    startup, and unconditionally re-copying ~30 skill trees cost ~0.5 s.
    """
    if package_names is None:
        pkgs = get_registered_skills_packages()
    elif isinstance(package_names, str):
        pkgs = [package_names]
    else:
        pkgs = list(package_names)

    dst_root = (get_ctx_config_dir() / "skills").resolve(strict=False)
    for pkg in pkgs:
        try:
            builtin_resource = resources.files(pkg).joinpath("builtin_skills")
            with resources.as_file(builtin_resource) as src_root:
                if not src_root.is_dir():
                    continue
                dst_root.mkdir(parents=True, exist_ok=True)
                for entry in src_root.iterdir():
                    if not entry.is_dir():
                        continue
                    for skill_dir in entry.iterdir():
                        if not skill_dir.is_dir() or skill_dir.name.startswith("."):
                            continue
                        if not (skill_dir / "SKILL.md").is_file():
                            continue
                        dst = dst_root / skill_dir.name
                        if dst.is_dir() and _tree_signature(skill_dir) == _tree_signature(dst):
                            continue
                        if dst.exists():
                            shutil.rmtree(dst)
                        shutil.copytree(skill_dir, dst)
        except Exception:  # noqa: BLE001
            logger.debug("bundled skill copy failed", exc_info=True)


#: Cached discovery results, keyed by cwd and a fingerprint of every SKILL.md.
#: Discovery is a directory walk plus a frontmatter parse per skill, and the
#: skill tool, the prompt builder and `/skills` all call it per turn.
_SKILLS_CACHE: dict[tuple[str, tuple[tuple[str, int, int], ...]], LoadSkillsResult] = {}
_SKILLS_CACHE_ENTRIES = 8


def _skills_fingerprint(dirs: list[Path]) -> tuple[tuple[str, int, int], ...]:
    """``(path, mtime, size)`` per SKILL.md below ``dirs``, to invalidate the cache."""
    entries: list[tuple[str, int, int]] = []
    for directory in dirs:
        try:
            if not directory.is_dir():
                continue
            for skill_dir in sorted(directory.iterdir()):
                skill_file = skill_dir / "SKILL.md"
                try:
                    stat = skill_file.stat()
                except OSError:
                    entries.append((str(skill_file), 0, 0))
                    continue
                entries.append((str(skill_file), stat.st_mtime_ns, stat.st_size))
        except OSError:
            continue
    return tuple(entries)


def load_skills(cwd: str | None = None) -> LoadSkillsResult:
    """
    Load skills from ~/.ctx, ~/.agents and project .agents locations.

    Discovery:
    1. <cwd-or-ancestor>/.agents/skills/ - each subdirectory with SKILL.md is a skill
    2. ~/.agents/skills/ - each subdirectory with SKILL.md is a skill
    3. ~/.ctx/skills/ - synced built-in skills (lowest priority)

    Local skills take precedence over global skills with the same name.
    Results are cached until a SKILL.md changes: adding, editing or deleting one
    moves the fingerprint, so an edit is visible on the next call.
    """
    resolved_cwd = Path(cwd) if cwd else Path.cwd()
    resolved_cwd = resolved_cwd.resolve()

    searched = [
        *_project_skill_dirs(resolved_cwd),
        (get_user_skills_dir() / "skills").resolve(strict=False),
        (get_ctx_config_dir() / "skills").resolve(strict=False),
    ]
    cache_key = (str(resolved_cwd), _skills_fingerprint(searched))
    cached = _SKILLS_CACHE.get(cache_key)
    if cached is not None:
        return cached

    skill_map: dict[str, Skill] = {}
    all_warnings: list[SkillWarning] = []

    def add_skills(result: LoadSkillsResult) -> None:
        all_warnings.extend(result.warnings)
        for skill in result.skills:
            if skill.name in skill_map:
                all_warnings.append(
                    SkillWarning(
                        skill.path,
                        f'name collision: "{skill.name}" already loaded '
                        f"from {shorten_path(skill_map[skill.name].path)}",
                    )
                )
            else:
                skill_map[skill.name] = skill

    project_skills_dirs = _project_skill_dirs(resolved_cwd)
    for skills_dir in project_skills_dirs:
        add_skills(_load_skills_from_dir(skills_dir))

    user_skills_dir = (get_user_skills_dir() / "skills").resolve(strict=False)
    if user_skills_dir not in project_skills_dirs:
        add_skills(_load_skills_from_dir(user_skills_dir))

    ctx_skills_dir = (get_ctx_config_dir() / "skills").resolve(strict=False)
    if ctx_skills_dir not in project_skills_dirs and ctx_skills_dir != user_skills_dir:
        result = _load_skills_from_dir(ctx_skills_dir)
        for skill in result.skills:
            skill.bundled = True
        add_skills(result)

    result = LoadSkillsResult(skills=list(skill_map.values()), warnings=all_warnings)
    if len(_SKILLS_CACHE) >= _SKILLS_CACHE_ENTRIES:
        _SKILLS_CACHE.clear()
    _SKILLS_CACHE[cache_key] = result
    return result


def load_builtin_cmd_skills(package_names: str | list[str] | None = None) -> LoadSkillsResult:
    """Load built-in registered slash command skills from registered packages."""
    if package_names is None:
        pkgs = get_registered_skills_packages()
    elif isinstance(package_names, str):
        pkgs = [package_names]
    else:
        pkgs = list(package_names)

    all_skills: list[Skill] = []
    all_warnings: list[SkillWarning] = []
    for pkg in pkgs:
        try:
            builtin_resource = resources.files(pkg).joinpath("builtin_skills")
            with resources.as_file(builtin_resource) as builtin_root:
                result = _load_skills_recursive(builtin_root)
                all_skills.extend(
                    [
                        Skill(
                            path=skill.path,
                            name=skill.name,
                            description=skill.description,
                            register_cmd=skill.register_cmd,
                            cmd_info=skill.cmd_info,
                            include_in_prompt=skill.include_in_prompt,
                            bundled=True,
                            category=skill.category,
                        )
                        for skill in result.skills
                    ]
                )
                all_warnings.extend(result.warnings)
        except Exception:  # noqa: BLE001
            logger.debug("bundled skills load failed", exc_info=True)
    return LoadSkillsResult(skills=all_skills, warnings=all_warnings)


def strip_frontmatter(content: str) -> str:
    if not content.startswith("---"):
        return content.strip()
    end_match = re.search(r"\n---\s*\n", content[3:])
    if not end_match:
        return content.strip()
    return content[end_match.end() + 3 :].strip()


def render_skill_prompt(skill: Skill, query: str) -> str:
    try:
        content = Path(skill.path).read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return _build_fallback_skill_prompt(skill.description, query)
    template = strip_frontmatter(content)
    if "$ARGUMENTS" in template:
        rendered = template.replace("$ARGUMENTS", query).strip()
    else:
        rendered = template.strip()
        if query.strip():
            rendered = f"{rendered}\n\n{query.strip()}"
    skill_dir = str(Path(skill.path).parent)
    return (
        f'<skill name="{escape_xml(skill.name)}" location="{escape_xml(skill.path)}">\n'
        f"References are relative to {skill_dir}.\n"
        f"\n"
        f"{rendered}\n"
        f"</skill>"
    )


def _build_fallback_skill_prompt(description: str, query: str) -> str:
    query = query.strip()
    if not query:
        return description
    return f"{description}\n\n{query}"


def merge_registered_skills(primary: list[Skill], secondary: list[Skill]) -> list[Skill]:
    seen = {skill.name for skill in primary}
    merged = list(primary)
    for skill in secondary:
        if skill.name in seen:
            continue
        merged.append(skill)
        seen.add(skill.name)
    return merged


def formatted_skills(skills: list[Skill]) -> str:
    """The skill catalog: names only, with the one call that turns a name into context.

    Descriptions are not shipped here. They were the bulk of the catalog (~1.4k
    of its 2.1k tokens on a 23-skill install) and every one of them competed with
    the task on every turn, which invited loads on partial matches and then a
    round trip plus a body the model did not need. A name list is enough to know
    the option exists; ``skill(action="list")`` carries the descriptions, so the
    prompt only pays for the skills a model actually chooses.
    """
    skills = [skill for skill in skills if skill.include_in_prompt]
    if not skills:
        return ""

    names = ", ".join(sorted(skill.name for skill in skills))
    return "\n".join(
        [
            "## Skills",
            "",
            "Each name below is an optional instruction set for a kind of task.",
            '`skill(action="list")` shows what each one does; `skill(action="load", name="…")`',
            "loads one when the task clearly matches it. Do not preload: a loaded skill stays",
            "in the conversation, so load each at most once, and only when you will follow it.",
            "Skills never override `<project_guidelines>`; when two seem to apply, load the more",
            "specific one. A skill run as a slash command is already in the user message.",
            "",
            f"<available_skills>{names}</available_skills>",
        ]
    )
