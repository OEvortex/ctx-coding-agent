"""Prompt-content registry: who provides the persona and extra sections.

``ctx.agent.prompts`` owns the *mechanism* — assembling the final system
prompt. The *content* is contributed by whoever owns the product: a package
registers a base-prompt provider and/or ordered sections, and the builder
joins whatever is registered. Nothing here imports a product.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import signature
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ctx.agent.context import Context
    from ctx.agent.tools import BaseTool


@dataclass(frozen=True)
class PromptEnv:
    """Everything a registered section may need, resolved once per build."""

    cwd: str
    context: Context | None
    tools: list[BaseTool] | None
    skills: list[Any] | None
    include_git_context: bool
    include_ponytail: bool
    #: Frozen volatile sections (git/env), populated by the builder on first
    #: render and reused verbatim on rebuilds within the same session, so a
    #: rebuild triggered by a tool/model change does not also churn the
    #: prompt prefix. Owned by the caller (the runtime); cleared at session
    #: boundaries.
    section_snapshot: dict[str, str] = field(default_factory=dict)
    #: Model the prompt is being built for. The runtime knows it; sections use
    #: it to pick a family overlay or the LITE tier. ``None`` means "unknown",
    #: which must render the neutral full prompt rather than guess.
    model: str | None = None
    model_provider: str | None = None
    #: Resolved by the builder from the model catalog when the caller did not
    #: pass it. ``None`` when the catalog has no entry.
    model_context_window: int | None = None

    def tool_names(self) -> set[str] | None:
        """Names of the active tools, or ``None`` when the set is unknown.

        Sections that describe an optional tool read this so they can stay out
        of the prompt when the tool is not there.
        """
        if self.tools is None:
            return None
        return {tool.name for tool in self.tools}


@dataclass(frozen=True)
class PromptSection:
    """A named, ordered system-prompt section contributed by a package."""

    name: str
    order: int
    render: Callable[[PromptEnv], str | None]


_base_provider: Callable[[PromptEnv | None], str] | None = None
_sections: dict[str, PromptSection] = {}


def _call_provider(provider: Callable[..., str], env: PromptEnv | None) -> str:
    """Call a base provider that may or may not want the ``PromptEnv``.

    Providers written before ``PromptEnv`` existed take no arguments; keeping
    them working costs one ``signature`` read per prompt build, and a product
    that wants the model id or tier does not have to be registered differently.
    """
    try:
        params = [
            p
            for p in signature(provider).parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
        ]
    except (TypeError, ValueError):
        return provider(env)
    if not params:
        return provider()
    return provider(env)


def register_base_prompt(
    provider: Callable[[PromptEnv | None], str], *, replace: bool = False
) -> None:
    """Set the default base-identity provider.

    ``provider(env)`` returns the persona/rules string used when the caller
    does not pass ``base_content``; the ``env`` lets it vary by model tier. A
    zero-argument callable is accepted for compatibility. ``replace=True``
    overwrites an existing provider; otherwise the first registration wins.
    """
    global _base_provider
    if replace or _base_provider is None:
        _base_provider = provider


def base_prompt(env: PromptEnv | None = None) -> str:
    """The registered base prompt, or ``""`` when no product provides one."""
    if _base_provider is None:
        return ""
    return _call_provider(_base_provider, env)


def register_prompt_section(
    name: str, render: Callable[[PromptEnv], str | None], *, order: int = 50, replace: bool = False
) -> None:
    """Register (or replace) a system-prompt section.

    Sections render in ascending ``order`` after the base identity and
    ``extra_instructions``. Return ``None``/``""`` to contribute nothing.
    """
    if name in _sections and not replace:
        raise ValueError(f"prompt section {name!r} already registered")
    _sections[name] = PromptSection(name=name, order=order, render=render)


def unregister_prompt_section(name: str) -> None:
    _sections.pop(name, None)


def prompt_sections() -> list[PromptSection]:
    """Registered sections sorted by ``(order, name)``."""
    return sorted(_sections.values(), key=lambda s: (s.order, s.name))
