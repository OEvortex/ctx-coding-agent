"""Prompt registration and shape: the neutral core, the LITE tier, overlays.

The prompt is a tuple of blocks, each with one job. These tests hold the shape
rather than the wording: required blocks appear exactly once in the assembled
prompt, no block repeats another block's sentences, a block that describes an
optional tool disappears with the tool, a small model gets the shorter body,
and a family overlay reaches only its own family.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from ctx.agent.prompts import builder
from ctx.agent.prompts.model import FAMILY_ANTHROPIC, FAMILY_OPENAI, TIER_LITE, select_prompt_tier
from ctx.code import prompts


@pytest.fixture(autouse=True)
def _vx_registered():
    """The product registers its persona at startup; tests do it per module."""
    prompts._registered = False
    prompts.register()


SWARM_TOOLS = (SimpleNamespace(name="swarm"), SimpleNamespace(name="board"))
PLAIN_TOOLS = (SimpleNamespace(name="read"), SimpleNamespace(name="bash"))


class TestRegister:
    def test_registers_once(self, monkeypatch):
        calls = []
        monkeypatch.setattr(prompts, "register_base_prompt", lambda fn: calls.append(fn))
        prompts._registered = False
        try:
            prompts.register()
            prompts.register()
        finally:
            prompts._registered = False
        assert len(calls) == 1

    def test_the_registered_provider_returns_vx(self):
        assert "You are vx" in prompts.vx_prompt(_env())


def _env(model=None, tools=None, window=None):
    from ctx.agent.prompts.registry import PromptEnv

    return PromptEnv(
        cwd="/tmp",
        context=None,
        tools=list(tools) if tools is not None else None,
        skills=None,
        include_git_context=False,
        include_ponytail=False,
        model=model,
        model_context_window=window,
    )


class TestSections:
    #: One heading per job: harness facts and tool protocol, autonomy, editing,
    #: verification, optional swarm coordination, voice, safety.
    REQUIRED = ("# Role", "# Tools", "# Act", "# Change", "# Verify", "# Output", "# Safety")

    def test_each_required_section_appears_exactly_once(self, tmp_path):
        prompt = builder.build_system_prompt(str(tmp_path), include_git_context=False)
        for heading in self.REQUIRED:
            assert prompt.count(heading) == 1, heading

    def test_no_block_repeats_another_block_line(self):
        # The cheap guard against re-bloating: content that belongs to one job
        # must not be restated in another, because the second copy is the one
        # that drifts.
        lines: dict[str, str] = {}
        for block in prompts.VX_CORE:
            for line in block.body.splitlines():
                text = line.strip().lstrip("- ").strip()
                if len(text) < 40:
                    continue
                assert text not in lines, f"{block.name} repeats {lines[text]}: {text}"
                lines[text] = block.name

    def test_the_core_stays_within_its_budget(self):
        # A regression guard, not a target: growth is allowed only with a
        # deletion that pays for it.
        assert len(prompts.render_blocks(prompts.VX_CORE, SWARM_TOOLS)) <= 4_600
        assert len(prompts.render_blocks(prompts.VX_LITE_BLOCKS, SWARM_TOOLS)) <= 1_200

    def test_it_makes_no_capability_claim_the_harness_cannot_keep(self):
        text = prompts.VX_BASE.lower()
        for claim in ("sandbox", "verified", "automatic"):
            assert claim not in text, claim


class TestToolDependentBlocks:
    def test_the_swarm_block_renders_when_the_tools_are_there(self):
        text = prompts.render_blocks(prompts.VX_CORE, SWARM_TOOLS)
        assert "# Swarm" in text
        for call in ('swarm{action:"add"}', 'board{action:"post"', 'board{action:"wait"'):
            assert call in text, call

    def test_the_swarm_block_is_absent_without_them(self):
        # Workers and subagents do not get swarm/board, so the procedure would
        # be a description of a tool they cannot call.
        text = prompts.render_blocks(prompts.VX_CORE, PLAIN_TOOLS)
        assert "# Swarm" not in text
        assert len(text) < len(prompts.render_blocks(prompts.VX_CORE))


class TestToolRouting:
    def test_every_tool_the_prompt_routes_has_a_bullet(self):
        # A stale routing line costs a malformed call per turn: the `# Tools`
        # block is what the model copies into its arguments.
        for tool in ("read", "search", "apply_patch", "web", "skill", "bash", "ask_user", "todo"):
            assert f"`{tool}`" in prompts.VX_BASE, tool

    def test_it_routes_through_the_shell_only_for_other_work(self):
        text = " ".join(prompts.VX_BASE.split())
        assert "never `cat`, `sed`, `ls` or `tree`" in text
        assert "`bash`" in text


class TestSkillsAreOptional:
    def test_the_prompt_does_not_command_a_load(self):
        # "You MUST load / err on the side of loading" made every turn try to
        # justify a skill; the catalog is a menu, not an obligation.
        text = prompts.VX_BASE.lower()
        assert "must load" not in text
        assert "err on the side of loading" not in text


class TestTier:
    def test_a_small_model_gets_the_lite_body(self):
        assert select_prompt_tier("claude-haiku-4-5", context_window=200_000) == TIER_LITE
        text = prompts.vx_prompt(_env("gpt-5-nano"))
        assert "# Rules" in text
        assert "# Act" not in text
        assert len(text) < len(prompts.vx_prompt(_env("gpt-5.1")))

    def test_a_large_model_gets_the_full_body(self):
        text = prompts.vx_prompt(_env("claude-opus-4-1", window=200_000))
        assert "# Act" in text and "# Rules" not in text

    def test_the_tier_reaches_the_assembled_prompt(self, tmp_path):
        small = builder.build_system_prompt(
            str(tmp_path), include_git_context=False, model="gpt-5-nano"
        )
        large = builder.build_system_prompt(
            str(tmp_path), include_git_context=False, model="claude-opus-4-1"
        )
        assert "# Rules" in small and "# Rules" not in large
        assert len(small) < len(large)


class TestOverlaysInTheAssembledPrompt:
    def test_the_anthropic_overlay_lands_once(self, tmp_path):
        prompt = builder.build_system_prompt(
            str(tmp_path), include_git_context=False, model="claude-sonnet-4-5"
        )
        assert prompt.count("# Model notes") == 1
        assert prompts.MODEL_OVERLAYS[FAMILY_ANTHROPIC] in prompt

    def test_another_family_gets_its_own_and_not_anthropic_s(self, tmp_path):
        prompt = builder.build_system_prompt(
            str(tmp_path), include_git_context=False, model="gpt-5.1"
        )
        assert prompts.MODEL_OVERLAYS[FAMILY_OPENAI] in prompt
        assert prompts.MODEL_OVERLAYS[FAMILY_ANTHROPIC] not in prompt

    def test_a_model_without_an_overlay_gets_no_section(self, tmp_path):
        prompt = builder.build_system_prompt(
            str(tmp_path), include_git_context=False, model="qwen3-32b"
        )
        assert "# Model notes" not in prompt
