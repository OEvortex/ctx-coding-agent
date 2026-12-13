"""Model-shaped prompt selection: family, tier, and the overlay section.

The prompt is one neutral body for every model, plus two narrow adaptations:
a per-family overlay for a correction only that family needs, and a LITE body
for small/fast models. These tests hold both to their contract — an overlay
reaches its family and no other, the tier rule depends on facts about the
model rather than a table of magic ids, and an unknown model gets the neutral
full prompt instead of a guess.
"""

from __future__ import annotations

import pytest
from ctx.agent.prompts import builder
from ctx.agent.prompts.model import (
    FAMILY_ANTHROPIC,
    FAMILY_GOOGLE,
    FAMILY_OPENAI,
    FAMILY_OTHER,
    LITE_CONTEXT_CEILING,
    TIER_FULL,
    TIER_LITE,
    build_model_overlay_section,
    model_family,
    register_model_overlay,
    select_prompt_tier,
    set_lite_models,
    unregister_model_overlay,
)
from ctx.agent.prompts.registry import PromptEnv


@pytest.fixture(autouse=True)
def _restore_lite_models():
    yield
    set_lite_models(())


class TestModelFamily:
    @pytest.mark.parametrize(
        ("model_id", "expected"),
        [
            ("claude-sonnet-4-5", FAMILY_ANTHROPIC),
            ("anthropic/claude-haiku-4-5", FAMILY_ANTHROPIC),
            ("gpt-5.1-codex", FAMILY_OPENAI),
            ("o3-mini", FAMILY_OPENAI),
            ("openrouter/openai/gpt-5", FAMILY_OPENAI),
            ("gemini-2.5-flash", FAMILY_GOOGLE),
            ("google/gemma-3-27b", FAMILY_GOOGLE),
            ("qwen3-32b", FAMILY_OTHER),
            ("deepseek-v3.2", FAMILY_OTHER),
            ("", FAMILY_OTHER),
            (None, FAMILY_OTHER),
        ],
    )
    def test_family_comes_from_the_id(self, model_id, expected):
        assert model_family(model_id) == expected

    def test_the_provider_is_only_a_fallback(self):
        # A gateway serves another vendor's model: the id has to win.
        assert model_family("claude-sonnet-4-5", "openrouter") == FAMILY_ANTHROPIC
        assert model_family("acme-9000", "anthropic") == FAMILY_ANTHROPIC

    def test_a_substring_is_not_a_family(self):
        assert model_family("gemini-2.5-pro") == FAMILY_GOOGLE
        assert model_family("minimax-m2") == FAMILY_OTHER


class TestTierSelection:
    def test_a_small_model_gets_lite_by_name(self):
        assert select_prompt_tier("gpt-5-nano") == TIER_LITE
        assert select_prompt_tier("claude-haiku-4-5") == TIER_LITE
        assert select_prompt_tier("gemini-2.5-flash-lite") == TIER_LITE

    def test_a_large_model_keeps_the_full_prompt(self):
        assert select_prompt_tier("claude-opus-4-1", context_window=200_000) == TIER_FULL
        assert select_prompt_tier("gpt-5.1", context_window=400_000) == TIER_FULL

    def test_a_small_window_gets_lite_even_without_a_small_name(self):
        assert select_prompt_tier("acme-9000", context_window=32_000) == TIER_LITE
        assert (
            select_prompt_tier("acme-9000", context_window=LITE_CONTEXT_CEILING + 1) == TIER_FULL
        )

    def test_an_unknown_model_gets_the_full_prompt(self):
        assert select_prompt_tier(None) == TIER_FULL
        assert select_prompt_tier("mystery-model") == TIER_FULL

    def test_a_configured_id_prefix_wins_without_a_name_or_window(self):
        set_lite_models(["acme-fast"])
        assert select_prompt_tier("acme-fast-2") == TIER_LITE
        assert select_prompt_tier("acme-slow-2") == TIER_FULL


class TestOverlaySection:
    def _env(self, model: str | None, provider: str | None = None) -> PromptEnv:
        return PromptEnv(
            cwd="/tmp",
            context=None,
            tools=None,
            skills=None,
            include_git_context=False,
            include_ponytail=False,
            model=model,
            model_provider=provider,
        )

    def test_an_overlay_reaches_only_its_family(self):
        register_model_overlay(FAMILY_ANTHROPIC, "CLAIM RULE", replace=True)
        try:
            assert "CLAIM RULE" in (
                build_model_overlay_section(self._env("claude-sonnet-4-5")) or ""
            )
            assert build_model_overlay_section(self._env("gpt-5.1")) is None
            assert build_model_overlay_section(self._env("gemini-2.5-pro")) is None
        finally:
            unregister_model_overlay(FAMILY_ANTHROPIC)

    def test_a_family_without_an_overlay_renders_nothing(self):
        assert build_model_overlay_section(self._env("gemini-2.5-pro")) is None

    def test_the_overlay_is_a_section_of_the_assembled_prompt(self, tmp_path):
        register_model_overlay(FAMILY_ANTHROPIC, "CLAIM RULE", replace=True)
        try:
            with_overlay = builder.build_system_prompt(
                str(tmp_path), include_git_context=False, model="claude-sonnet-4-5"
            )
            without = builder.build_system_prompt(
                str(tmp_path), include_git_context=False, model="gpt-5.1"
            )
        finally:
            unregister_model_overlay(FAMILY_ANTHROPIC)
        assert with_overlay.count("CLAIM RULE") == 1
        assert "CLAIM RULE" not in without
        assert with_overlay.count("# Model notes") == 1
