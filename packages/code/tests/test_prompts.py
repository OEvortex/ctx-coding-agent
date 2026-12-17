"""Prompt shape: one text per model, one block per job.

The prompt is a tuple of blocks, each with one job. These tests hold the shape
rather than the wording: required blocks appear exactly once in the assembled
prompt, no block repeats another block's sentences, a block that describes an
optional tool disappears with the tool, and nothing in the text varies by model
or carries a per-family correction.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from ctx.agent.prompts import builder
from ctx.agent.prompts.registry import TIER_LITE
from ctx.code import prompts

SWARM_TOOLS = (SimpleNamespace(name="swarm"), SimpleNamespace(name="board"))
PLAIN_TOOLS = (SimpleNamespace(name="read"), SimpleNamespace(name="bash"))


@pytest.fixture(autouse=True)
def _vx_registered():
    """The product registers its persona at startup; tests do it per module."""
    prompts._registered = False
    prompts.register()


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
        assert "You are vx" in prompts.vx_prompt()


class TestSections:
    #: One heading per job: identity, tool choice, the work loop, edits,
    #: definition of done, optional swarm coordination, voice, safety.
    REQUIRED = ("# You", "# Tools", "# Work loop", "# Edits", "# Done", "# Output", "# Safety")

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
        assert len(prompts.render_blocks(prompts.VX_CORE, SWARM_TOOLS)) <= 4_560
        assert len(prompts.render_blocks(prompts.VX_LITE_BLOCKS, SWARM_TOOLS)) <= 1_200

    def test_it_makes_no_capability_claim_the_harness_cannot_keep(self):
        text = prompts.VX_BASE.lower()
        for claim in ("sandbox", "verified", "automatic"):
            assert claim not in text, claim

    def test_it_names_no_model_family(self):
        # One prompt, identical for every model: no vendor text, no family
        # correction, nothing a swap would make stale.
        text = prompts.VX_BASE.lower()
        for family in ("claude", "anthropic", "openai", "gpt-", "gemini", "google"):
            assert family not in text, family


class TestLazyRules:
    def test_the_ladder_runs_in_order(self):
        # The order is the rule: take the first rung that fully works, so a
        # reordering changes behaviour rather than the wording.
        body = next(block.body for block in prompts.VX_CORE if block.name == "edits")
        rungs = (
            "1. Nothing:",
            "2. Something already in this codebase",
            "3. Standard library or platform feature",
            "4. An installed dependency",
            "5. One line a reader gets at a glance",
            "6. Otherwise the minimum code that works",
        )
        positions = [body.index(rung) for rung in rungs]
        assert positions == sorted(positions)

    def test_the_rungs_stop_short_of_the_things_never_cut(self):
        body = " ".join(next(b.body for b in prompts.VX_CORE if b.name == "edits").split())
        for part in (
            "validation at trust boundaries",
            "error handling that prevents data loss",
            "security",
            "accessibility",
        ):
            assert part in body, part
        assert "shortcut: <the limit>, <when to" in body

    def test_done_asks_for_a_check_and_ends_on_the_risk(self):
        body = next(block.body for block in prompts.VX_CORE if block.name == "done")
        assert "one small test" in body and "Trivial changes need none." in body
        assert body.rstrip().endswith("and the risk it carries.")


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

    def test_the_shell_is_scoped_to_commands(self):
        text = " ".join(prompts.VX_BASE.split())
        assert "Never read, search or edit with it." in text

    def test_the_prompt_names_the_shell_spellings_each_tool_replaces(self):
        # An abstract "never read with bash" does not stop `grep`/`cat`/`ls`:
        # the routing has to name the exact commands being replaced.
        text = " ".join(prompts.VX_BASE.split())
        assert "No grep/rg/find, no cat/sed/head/tail, no ls" in text

        from ctx.agent.prompts.tooling import build_tool_guidelines_section
        from ctx.code.tools import get_tools

        section = build_tool_guidelines_section(get_tools())
        assert "never grep/rg/find in `bash`" in section
        assert "never cat/sed/head/tail/ls in `bash`" in section

    def test_long_background_task_waits_for_completion_instead_of_polling(self):
        text = prompts.VX_BASE.lower()
        assert "vx resumes with output on completion" in text
        assert "poll `status`" in text


class TestSkillsAreOptional:
    def test_the_prompt_does_not_command_a_load(self):
        # "You MUST load / err on the side of loading" made every turn try to
        # justify a skill; the catalog is a menu, not an obligation.
        text = prompts.VX_BASE.lower()
        assert "must load" not in text
        assert "err on the side of loading" not in text


class TestLiteIsOptIn:
    def test_the_default_prompt_is_the_same_for_every_session(self, tmp_path):
        first = builder.build_system_prompt(str(tmp_path), include_git_context=False)
        second = builder.build_system_prompt(str(tmp_path), include_git_context=False)
        assert first == second
        assert "# Work loop" in first

    def test_lite_is_only_what_the_flag_asks_for(self, tmp_path):
        lite = builder.build_system_prompt(
            str(tmp_path), include_git_context=False, prompt_tier=TIER_LITE
        )
        assert "# Rules" in lite and "# Rules" not in prompts.VX_BASE
        assert len(lite) < len(prompts.VX_BASE)
