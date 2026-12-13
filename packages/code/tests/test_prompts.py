"""Prompt registration: idempotent install of vx's base persona."""

from ctx.code import prompts


class TestRegister:
    def test_registers_once(self, monkeypatch):
        calls = []
        # ctx.code.prompts binds the function at import time, so patch it there.
        monkeypatch.setattr(prompts, "register_base_prompt", lambda fn: calls.append(fn))
        prompts._registered = False
        try:
            prompts.register()
            prompts.register()
        finally:
            prompts._registered = False
        assert len(calls) == 1
        # The registered factory returns vx's persona.
        assert "vx" in calls[0]()

    def test_base_prompt_content(self):
        assert "You are vx" in prompts.VX_BASE
        assert "apply_patch" in prompts.VX_BASE

    def test_laziness_is_scoped_to_implementation(self):
        assert "Laziness governs what you write, never how you read" in prompts.VX_BASE
        assert "Laziness is for the diff, not the investigation." in prompts.VX_BASE


class TestToolRouting:
    def test_every_tool_the_prompt_routes_has_a_bullet(self):
        # A stale routing line costs a malformed call per turn: the `# Act`
        # bullets are what the model copies into its arguments.
        for tool in ("read", "search", "apply_patch", "web", "skill", "bash", "ask_user", "todo"):
            assert f"`{tool}`" in prompts.VX_BASE, tool

    def test_it_does_not_teach_a_bash_parameter_that_was_removed(self):
        assert "background=true" not in prompts.VX_BASE
        assert "wait_ms=1" in prompts.VX_BASE


class TestSkillsAreOptional:
    def test_the_prompt_does_not_command_a_load(self):
        # "You MUST load / err on the side of loading" made every turn try to
        # justify a skill; the catalog is a menu, not an obligation.
        text = prompts.VX_BASE.lower()
        assert "must load" not in text
        assert "err on the side of loading" not in text
