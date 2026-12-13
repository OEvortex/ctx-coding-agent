"""System prompt assembly for Ctx.

The composer joins the base identity with registered prompt sections in
order. ``ctx.agent.prompts`` owns only the mechanism: the persona and any
product-specific sections are contributed through
:mod:`ctx.agent.prompts.registry` — the coding agent registers its identity,
ponytail mode, and friends from ``ctx.code.prompts``.

Built-in sections (model overlay, tooling, project files, skills, git, env) are
registered below at import time; products may ``replace=True`` any of them or
add their own via :func:`register_prompt_section`.
"""

from __future__ import annotations

from typing import Any

from ctx.agent.context import Context, formatted_agent_mds, formatted_git_context, formatted_skills
from ctx.agent.context.skills import load_builtin_cmd_skills, merge_registered_skills
from ctx.agent.tools import BaseTool
from ctx.core.config import config as ctx_config

from .env import build_env_section
from .model import build_model_overlay_section
from .registry import PromptEnv, base_prompt, prompt_sections, register_prompt_section
from .tooling import build_tool_guidelines_section


def _resolve_base(override: str | None, env: PromptEnv) -> str:
    """Caller override > registered provider (which may vary by model)."""
    if override is not None:
        return override
    return base_prompt(env)


def _resolve_git_flag(include_git: bool | None) -> bool:
    if include_git is not None:
        return include_git
    return ctx_config.llm.system_prompt.git_context


def _resolve_ponytail_flag(include_ponytail: bool | None) -> bool:
    if include_ponytail is not None:
        return include_ponytail
    return getattr(ctx_config.llm.system_prompt, "ponytail", False)


def _section_project(env: PromptEnv) -> str | None:
    if env.context is not None and env.context.agents_files:
        return formatted_agent_mds(env.context.agents_files)
    return None


def _section_skills(env: PromptEnv) -> str | None:
    if env.skills is not None:
        return formatted_skills(env.skills) or None
    discovered = list(env.context.skills) if env.context else []
    # The skill tool resolves through ``load_skills`` *and* the skills bundled in
    # registered packages; the catalog has to advertise the same set, or a name
    # can be loadable and unlisted (or the reverse) whenever the on-disk copy is
    # missing or stale.
    effective = merge_registered_skills(discovered, load_builtin_cmd_skills().skills)
    return formatted_skills(effective) or None


def _section_git(env: PromptEnv) -> str | None:
    if not env.include_git_context:
        return None
    return formatted_git_context(env.cwd) or None


def _section_env(env: PromptEnv) -> str:
    return build_env_section(env.cwd)


def _resolve_context_window(
    model: str | None, provider: str | None, explicit: int | None
) -> int | None:
    """The model's context window, from the catalog unless the caller knows it.

    A lookup failure is not a prompt failure: an unknown model keeps the
    neutral full prompt.
    """
    if explicit is not None:
        return explicit
    if not model:
        return None
    try:
        from ctx.ai.models import get_model

        info = get_model(model, provider)
    except Exception:  # noqa: BLE001
        return None
    return info.context_window if info is not None else None


#: Sections whose content churns on its own (live git status, wall-clock
#: time). When the caller passes a shared ``section_snapshot`` dict, these
#: render once and are replayed verbatim on later rebuilds of the same
#: session — refreshing them would bust the provider prompt-cache prefix
#: for the whole history. The caller clears the snapshot at session
#: boundaries (new/load session, explicit context reload).
_VOLATILE_SECTIONS = frozenset({"git", "env"})


# Built-in sections, in prompt order. Products slot in via ``order``.
register_prompt_section("model_overlay", build_model_overlay_section, order=15)
register_prompt_section(
    "tooling", lambda env: build_tool_guidelines_section(env.tools) or None, order=20
)
register_prompt_section("project", _section_project, order=30)
register_prompt_section("skills", _section_skills, order=40)
register_prompt_section("git", _section_git, order=50)
register_prompt_section("env", _section_env, order=90)


def build_system_prompt(
    cwd: str,
    context: Context | None = None,
    tools: list[BaseTool] | None = None,
    *,
    base_content: str | None = None,
    include_git_context: bool | None = None,
    include_ponytail: bool | None = None,
    extra_instructions: str | None = None,
    extra_instructions_mode: str = "append",
    skills: list[Any] | None = None,
    section_snapshot: dict[str, str] | None = None,
    model: str | None = None,
    model_provider: str | None = None,
    model_context_window: int | None = None,
) -> str:
    """Compose the final system prompt for the agent.

    Args:
        cwd: Working directory used for context discovery and the env line.
        context: Pre-loaded :class:`Context`. Loaded from ``cwd`` when omitted.
        tools: Active tool set; contributes the ``# Tool usage`` section.
        base_content: Override for the base identity/rules string. When
            ``None`` the registered base-prompt provider is used.
        include_git_context: Force the git section on/off. When ``None``
            the value is read from config.
        include_ponytail: Forwarded to registered sections via ``PromptEnv``.
        extra_instructions: Optional extra instructions appended to (or
            replacing) the base identity block.
        extra_instructions_mode: ``"append"`` (default) inserts the extra
            block after the base identity; ``"replace"`` swaps the base
            identity out entirely.
        skills: Explicit skill list; defaults to ``context.skills``.
        section_snapshot: Shared dict freezing the volatile (git/env)
            sections at first render; pass the same dict on every rebuild
            of a session and clear it at session boundaries. ``None``
            renders every section fresh, as before.
        model: Id of the model the prompt is for. Selects the LITE tier and
            the per-family overlay; ``None`` keeps the neutral full prompt.
        model_provider: Provider label, used only as a family fallback.
        model_context_window: The model's window when the caller already knows
            it; otherwise resolved from the catalog for ``model``.
    """
    if context is None:
        context = Context.load(cwd)

    env = PromptEnv(
        cwd=cwd,
        context=context,
        tools=tools,
        skills=skills,
        include_git_context=_resolve_git_flag(include_git_context),
        include_ponytail=_resolve_ponytail_flag(include_ponytail),
        section_snapshot=section_snapshot if section_snapshot is not None else {},
        model=model,
        model_provider=model_provider,
        model_context_window=_resolve_context_window(model, model_provider, model_context_window),
    )

    base = _resolve_base(base_content, env)
    if extra_instructions and extra_instructions_mode == "replace":
        base = extra_instructions
    sections: list[str] = [base] if base else []

    if extra_instructions and extra_instructions_mode == "append":
        sections.append(extra_instructions)

    for section in prompt_sections():
        if section.name in _VOLATILE_SECTIONS and section.name in env.section_snapshot:
            text = env.section_snapshot[section.name] or None
        else:
            try:
                text = section.render(env)
            except Exception:  # noqa: BLE001
                text = None
            if section.name in _VOLATILE_SECTIONS:
                env.section_snapshot[section.name] = text or ""
        if text:
            sections.append(text)

    return "\n\n".join(sections)


__all__ = ["build_system_prompt"]
