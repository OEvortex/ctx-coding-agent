"""Model and thinking-level selection for the conversation runtime."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ctx.agent.agents import LoadedAgent
from ctx.agent.loop import Agent
from ctx.agent.session import Session
from ctx.ai import ApiType, BaseProvider, Model, ProviderConfig, get_max_tokens, get_model
from ctx.ai.thinking import clamp_thinking_level
from ctx.core.config import add_recent_model, set_last_selected
from ctx.plugins.event_contract import MODEL_SELECT, THINKING_LEVEL_SELECT
from ctx.protocol.types import UserMessage

log = logging.getLogger("agent.runtime")


class _ModelSelection:
    """Model/thinking selection, mixed into :class:`ConversationRuntime`."""

    # Attributes and methods the host class (runtime.py) provides.
    model: str
    session: Session | None
    agent: Agent | None
    extensions: Any

    @property
    def active_agent(self) -> LoadedAgent | None: ...

    def _current_provider_api_type(self) -> ApiType | None: ...
    def _provider_config(
        self,
        *,
        model: str,
        provider: str | None,
        base_url: str | None,
        thinking_level: str | None = None,
        session_id: str | None = None,
    ) -> ProviderConfig:
        raise NotImplementedError

    def _retire_provider(self, provider: BaseProvider) -> None: ...
    def _apply_model_info(self, agent: Agent) -> None: ...
    def _refresh_dispatcher_context(self) -> None: ...

    def switch_model(self, model: Model) -> None:
        previous_model = self.model
        old_provider = self.provider
        current_api_type = self._current_provider_api_type()
        current_provider = (
            self.provider.config.provider or self.model_provider
            if self.provider
            else self.model_provider
        )
        current_base_url = self.provider.config.base_url if self.provider else None
        base_url_changed = (current_base_url or "").rstrip("/") != (model.base_url or "").rstrip(
            "/"
        )
        provider_changed = current_provider != model.provider
        replacement_provider: BaseProvider | None = None

        if model.api != current_api_type or provider_changed or base_url_changed:
            provider_config = self._provider_config(
                model=model.id,
                provider=model.provider,
                base_url=model.base_url,
                session_id=self.session.id if self.session else None,
            )
            from .runtime import create_provider

            replacement_provider = create_provider(model.api, provider_config)

        if replacement_provider is not None:
            self.provider = replacement_provider
            # The replaced provider may hold an open aiohttp session; dropping
            # it without aclose() surfaces as aiohttp's "Unclosed connector"
            # ResourceWarning. Close it without blocking this sync call.
            if old_provider is not None and old_provider is not replacement_provider:
                self._retire_provider(old_provider)
        elif self.provider:
            self.provider.config.model = model.effective_id
            self.provider.config.base_url = model.base_url
            self.provider.config.max_tokens = get_max_tokens(model.id)
            self.provider.config.provider = model.provider
            self.provider.config.thinking_level_map = getattr(model, "thinking_level_map", None)

        self.model = model.id
        self.model_provider = model.provider

        # Reconcile the carried-over level with what the new model can express.
        # initialize() does this, but a model switch did not: the level from the
        # previous model survived, so a model that offers only low..max kept
        # showing "none" — a level it cannot send — and the info bar and the
        # provider disagreed about what was in effect.
        if self.provider is not None:
            levels = self.effective_thinking_levels
            if levels and self.thinking_level not in levels:
                clamped = clamp_thinking_level(self.thinking_level, levels)
                self.thinking_level = clamped
                self.provider.set_thinking_level(clamped)
                if self.session:
                    self.session.set_thinking_level(clamped)

        if self.session:
            self.session.set_model(model.provider, model.id, model.base_url)
        if self.agent and self.provider:
            self.agent.provider = self.provider
            # Keep the engine's limits in sync immediately (not just on the
            # next prepare_for_run) so overflow compaction never runs with
            # the previous model's context window.
            self._apply_model_info(self.agent)

        if self.extensions is not None:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    self._pending_agent_event_tasks = [
                        loop.create_task(
                            self.extensions.emit(
                                MODEL_SELECT,
                                model=model.id,
                                previous_model=previous_model,
                                source="set",
                            )
                        )
                    ]
            except RuntimeError:
                pass

        # The delegate_subagent tool's parent context needs a fresh snapshot whenever
        # the model changes.
        self._refresh_dispatcher_context()

        set_last_selected(
            self.model,
            self.model_provider,
            self.thinking_level,
            agent=self.active_agent.definition.name if self.active_agent else None,
        )
        add_recent_model(model.provider, model.id)

    def set_thinking_level(self, level: str) -> None:
        previous_level = self.thinking_level
        if self.provider is None:
            return
        # Clamp into the offered set: a restored session or a model switch can
        # hand us a level this model doesn't support, and the picker/cycle are
        # the only places allowed to change it. Anything else is a no-op rather
        # than an error escaping into the TUI.
        levels = self.effective_thinking_levels
        if levels and level not in levels:
            level = clamp_thinking_level(level, levels)
        self.thinking_level = level
        self.provider.set_thinking_level(level)
        if self.session:
            self.session.set_thinking_level(level)

        if self.extensions is not None:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    self._pending_agent_event_tasks = [
                        loop.create_task(
                            self.extensions.emit(
                                THINKING_LEVEL_SELECT, level=level, previous_level=previous_level
                            )
                        )
                    ]
            except RuntimeError:
                pass

        # Refresh the delegate_subagent tool's parent context so sub-agents inherit
        # the new thinking level on the next dispatch.
        self._refresh_dispatcher_context()

        set_last_selected(
            self.model,
            self.model_provider,
            self.thinking_level,
            agent=self.active_agent.definition.name if self.active_agent else None,
        )

    def set_session_name(self, name: str) -> None:
        if self.session is not None:
            self.session.set_name(name)

    # ---- agent inbox passthroughs -----------------------------------------
    #
    # The live engine owns the inbox lanes (see ctx.agent.loop.Agent); the
    # runtime forwards so hosts holding only the runtime can still steer a
    # running conversation. With no agent yet there is nothing to queue into,
    # so the calls are a logged no-op rather than an error.

    def followup(self, message: str | UserMessage) -> None:
        """Queue ``message`` for delivery at the agent's next turn boundary."""
        self._agent_inbox("followup", message)

    def steer(self, message: str | UserMessage) -> None:
        """Queue ``message`` for delivery mid-turn, before the next model call."""
        self._agent_inbox("steer", message)

    def inject(self, message: str | UserMessage) -> None:
        """Queue ``message`` for the next turn boundary without waking anything."""
        self._agent_inbox("inject", message)

    def interject(self, text: str) -> None:
        """Backward-compat alias for :meth:`steer`."""
        self.steer(text)

    def _agent_inbox(self, method: str, message: Any) -> None:
        agent = self.agent
        if agent is None:
            log.debug("agent %s() dropped: no live agent", method)
            return
        getattr(agent, method)(message)

    def get_session_name(self) -> str | None:
        if self.session is not None:
            return self.session.name
        return None

    def set_model(self, model: str) -> None:
        self.model = model

    @property
    def model_supports_thinking(self) -> bool:
        """Whether the currently selected model advertises reasoning/thinking
        support. Models without it should not show a multi-level picker; the
        only meaningful level is ``"none"`` (i.e. just don't think).
        """
        info = get_model(self.model, self.model_provider)
        if info is None:
            # Unknown model: assume it might support thinking so the user
            # can still attempt to set a level. Providers that don't
            # accept the param will 400 and the user sees the error.
            return True
        return bool(info.supports_thinking)

    @property
    def effective_thinking_levels(self) -> list[str]:
        """The levels the picker, the ``ctrl+t`` cycle and every other selector
        offer for the current model + provider.

        Delegates to :func:`ctx.ai.thinking.resolve_thinking_levels` so every
        caller sees the same list, derived from the models.dev-verified
        ``thinking_level_map`` and intersected with what the provider can
        express. An unknown model (custom endpoint, not in the catalog) keeps
        the provider's full effort enum so it stays adjustable.
        """
        if self.provider is None:
            return []

        from ctx.ai.thinking import resolve_thinking_levels

        info = get_model(self.model, self.model_provider)
        if info is None:
            return list(self.provider.thinking_levels)
        return resolve_thinking_levels(
            reasoning=info.supports_thinking,
            thinking_level_map=info.thinking_level_map,
            provider_levels=self.provider.thinking_levels,
            style=getattr(self.provider, "reasoning_style", None),
        )

    def _clamp_to_supported(
        self, level: str, *, model: str, model_provider: str | None, provider: BaseProvider
    ) -> str:
        """Clamp a restored/configured level to what this model can express.

        Startup and session restore used to validate only against
        ``provider.thinking_levels`` (the transport's full enum), so a level
        like ``"max"`` survived a switch to a model whose catalog advertises
        no ``max`` tier. The wire layer then dropped the unsupported level and
        the request fell back to the model's own default, leaving the UI
        showing a level that was not in effect. Clamp against the same set the
        picker offers so the displayed level is always the one that is sent.
        """
        from ctx.ai.thinking import resolve_thinking_levels

        info = get_model(model, model_provider)
        if info is None:
            levels = list(provider.thinking_levels)
        else:
            levels = resolve_thinking_levels(
                reasoning=info.supports_thinking,
                thinking_level_map=info.thinking_level_map,
                provider_levels=provider.thinking_levels,
                style=getattr(provider, "reasoning_style", None),
            )
        if not levels or level in levels:
            return level
        return clamp_thinking_level(level, levels)
