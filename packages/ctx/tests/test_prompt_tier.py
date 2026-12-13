"""Prompt tier: one prompt for every model, LITE only when a user opts in.

The prompt is identical text for every model. ``prompt_tier`` is the one switch
that changes the body, it defaults to ``full``, and nothing about the choice
reads the model id — so a new model cannot silently get a different prompt.
"""

from __future__ import annotations

import pytest
from ctx.agent.prompts import builder
from ctx.agent.prompts.registry import TIER_FULL, TIER_LITE


@pytest.fixture
def tier_config(monkeypatch):
    def set_tier(value: str) -> None:
        monkeypatch.setattr(builder.ctx_config.llm.system_prompt, "prompt_tier", value)

    return set_tier


class TestTier:
    def test_full_is_the_default_for_an_unknown_model(self):
        assert builder._resolve_tier(None) == TIER_FULL

    def test_config_selects_lite(self, tier_config):
        tier_config("lite")
        assert builder._resolve_tier(None) == TIER_LITE

    def test_the_caller_argument_beats_the_config(self, tier_config):
        tier_config("lite")
        assert builder._resolve_tier(TIER_FULL) == TIER_FULL
        tier_config("full")
        assert builder._resolve_tier(TIER_LITE) == TIER_LITE

    def test_an_unknown_tier_value_falls_back_to_full(self):
        assert builder._resolve_tier("bogus") == TIER_FULL

    def test_the_tier_reaches_the_base_provider(self, monkeypatch, tmp_path):
        seen: list[str] = []

        def provider(env):
            seen.append(env.prompt_tier)
            return f"tier:{env.prompt_tier}"

        monkeypatch.setattr(builder, "base_prompt", provider)
        full = builder.build_system_prompt(str(tmp_path), include_git_context=False)
        lite = builder.build_system_prompt(
            str(tmp_path), include_git_context=False, prompt_tier=TIER_LITE
        )

        assert "tier:full" in full and "tier:lite" in lite
        assert seen == [TIER_FULL, TIER_LITE]


class TestNoModelVariation:
    def test_the_build_takes_no_model(self):
        # A model id in the signature is how a prompt starts varying by model
        # again; the tier flag is the only switch.
        assert "model" not in builder.build_system_prompt.__code__.co_varnames

    def test_prompt_env_carries_no_model(self):
        from ctx.agent.prompts.registry import PromptEnv

        fields = set(PromptEnv.__dataclass_fields__)
        assert not {f for f in fields if f.startswith("model")}
