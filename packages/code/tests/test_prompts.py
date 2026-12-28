"""Prompt shape: one text per model, one block per job.

The prompt is a tuple of blocks, each with one job. These tests hold the shape
rather than the wording: required blocks appear exactly once in the assembled
prompt, no block repeats another block's sentences, a block that describes an
optional tool disappears with the tool, and nothing in the text varies by model
or carries a per-family correction.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from ctx.agent.prompts import builder
from ctx.agent.prompts.registry import TIER_FULL, TIER_LITE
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
        # The core is allowed ~15k tokens (~55k chars) to work with; the lite
        # tier stays lean. Both are ceilings, not targets.
        assert len(prompts.render_blocks(prompts.VX_CORE, SWARM_TOOLS)) <= 55_000
        assert len(prompts.render_blocks(prompts.VX_LITE_BLOCKS, SWARM_TOOLS)) <= 4_560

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
    def test_agent_asks_only_for_essential_input_in_tools_block(self):
        tools_full = " ".join(
            next(b.body for b in prompts.VX_CORE if b.name == "tools").split()
        ).lower()
        assert "essential user-owned information" in tools_full
        assert "reversible implementation choices" in tools_full
        assert "choices in `options`" in tools_full
        assert "never a prose list" in tools_full
        assert "even when you would not call it essential" in tools_full

        tools_lite = " ".join(
            next(b.body for b in prompts.VX_LITE_BLOCKS if b.name == "tools").split()
        ).lower()
        assert "essential input or consequential authorization" in tools_lite
        assert "pick a default and proceed" in tools_lite
        assert "never ask in prose" in tools_lite

    def test_edits_prefers_reuse_over_new_dependencies(self):
        body = " ".join(next(b.body for b in prompts.VX_CORE if b.name == "edits").split())
        assert "existing codebase helpers" in body
        assert "stdlib/platform" in body
        assert "installed dependencies" in body

    def test_edits_keeps_critical_safeguards(self):
        body = " ".join(next(b.body for b in prompts.VX_CORE if b.name == "edits").split())
        for part in (
            "validation at trust boundaries",
            "error handling that prevents data loss",
            "security",
            "accessibility",
        ):
            assert part in body, part
        assert "shortcut:" in body

    def test_mermaid_guidance_names_the_supported_diagrams(self):
        for blocks in (prompts.VX_CORE, prompts.VX_LITE_BLOCKS):
            text = " ".join(block.body for block in blocks if block.name == "output")
            assert "mermaid" in text
            assert "flowchart" in text and "sequenceDiagram" in text

    def test_done_asks_for_a_check_and_reports_risks(self):
        body = " ".join(next(b.body for b in prompts.VX_CORE if b.name == "done").split())
        assert "small test or self-check" in body
        assert "trivial" in body.lower()
        assert "risks" in body


class TestToolDependentBlocks:
    def test_the_swarm_block_renders_when_the_tools_are_there(self):
        text = prompts.render_blocks(prompts.VX_CORE, SWARM_TOOLS)
        assert "# Swarm" in text
        assert "`swarm`" in text and "`board`" in text

    def test_the_swarm_block_is_absent_without_them(self):
        # Workers and subagents do not get swarm/board, so the procedure would
        # be a description of a tool they cannot call.
        text = prompts.render_blocks(prompts.VX_CORE, PLAIN_TOOLS)
        assert "# Swarm" not in text
        assert len(text) < len(prompts.render_blocks(prompts.VX_CORE))


class TestTheSessionToolSetShapesTheBullets:
    """An agent profile can allow or deny tools; the prompt follows.

    A bullet for a tool the session does not have is an instruction to call it,
    and the call fails as "unknown tool" — the model has no way to know the
    prompt was written for a different session.
    """

    @staticmethod
    def _env(names) -> Any:
        tools = None if names is None else [SimpleNamespace(name=n) for n in names]
        return SimpleNamespace(prompt_tier=TIER_FULL, tools=tools)

    def test_a_denied_tool_loses_its_bullet(self):
        text = prompts.vx_prompt(self._env(["read", "search", "bash"]))
        assert "`read` —" in text and "`search` —" in text
        assert "`apply_patch` —" not in text
        assert "`run_python` —" not in text

    def test_the_routing_line_names_only_tools_that_are_present(self):
        text = prompts.vx_prompt(self._env(["read", "bash"]))
        assert "`cat`" in text
        assert "`apply_patch`" not in text
        assert "`curl`" not in text

    def test_every_tool_present_is_still_listed(self):
        text = prompts.vx_prompt(self._env(list(prompts.ALL_TOOL_LINE_NAMES)))
        for tool in prompts.ALL_TOOL_LINE_NAMES:
            assert f"`{tool}` —" in text, tool

    def test_an_unknown_tool_set_renders_every_bullet(self):
        text = prompts.vx_prompt(self._env(None))
        assert "`run_python` —" in text and "`apply_patch` —" in text


class TestToolRouting:
    def test_every_tool_the_prompt_routes_has_a_bullet(self):
        # A stale routing line costs a malformed call per turn: the `# Tools`
        # block is what the model copies into its arguments.
        for tool in ("read", "search", "apply_patch", "web", "skill", "bash", "ask_user", "todo"):
            assert f"`{tool}`" in prompts.VX_BASE, tool

    def test_the_shell_is_scoped_to_commands(self):
        # "piping command output" used to hand bash the data work too, which is exactly
        # run_python's niche: the shell is for commands, not for combining results.
        text = " ".join(prompts.VX_BASE.split())
        assert "builds, tests, git, package managers" in text
        assert "shell commands whose output is short enough to read" in text
        assert "piping" not in text

    def test_combining_results_routes_to_run_python(self):
        text = " ".join(prompts.VX_BASE.split())
        assert "Prefer the builtin tools" in text
        assert (
            "use `run_python` when you can do the job better" in text.lower()
            or "Use `run_python` when you can do the job better" in text
        )

    def test_single_tool_calls_are_not_wrapped_in_universal_tools(self):
        text = " ".join(prompts.VX_BASE.split())
        assert "Never use `bash` or `run_python` to wrap a single dedicated tool call" in text
        assert "Never wrap a single read, search, edit, bash or web call" in text
        assert "await read(" not in text
        assert "await bash(" not in text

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
        assert len(lite) < len(prompts.VX_BASE)
        assert "autonomous coding agent" not in lite
        assert "autonomous coding agent" in prompts.VX_BASE
        assert len(lite) < len(prompts.VX_BASE)
