"""Host wiring for interactive genui blocks in the transcript."""

from __future__ import annotations

from ctx.code.tui import blocks
from ctx.code.tui.viewport import Viewport
from ctx.core.config import config
from ctx.term import ansi


def plain(rows: list[str]) -> str:
    return ansi.strip_ansi("\n".join(rows))


class TestGenUIAssistantBlock:
    def test_fenced_genui_program_renders_in_the_reply(self):
        reply = (
            "Here is a tool:\n\n```genui\n"
            'root = Col([Title("Unit price"), Text("Total " + $qty * 10)])\n'
            "$qty = 2"
            "\n```\n\nAnd some trailing prose."
        )
        block = blocks.Assistant(text=reply)
        text = plain(block.rows(60))
        assert "Here is a tool" in text
        assert "Unit price" in text
        assert "Total 20" in text
        assert "trailing prose" in text
        assert len(block.genui_units()) == 1

    def test_focused_program_registers_widgets_and_keeps_state(self):
        src = (
            '```genui\nroot = Col([Button("Go", @Set($n, $n + 1)), Text("n " + $n)])\n$n = 0\n```'
        )
        block = blocks.Assistant(text=src + "\n\n" + src)
        block.rows(60)
        units = block.genui_units()
        assert len(units) == 2
        block.set_genui_program(0)
        block.rows(60)
        assert units[0].focusables
        assert units[0].handle_key("enter") is True
        assert units[0].state["n"] == 1
        block.genui_changed()
        rendered = plain(block.rows(60))
        assert rendered.count("n 1") == 1 and rendered.count("n 0") == 1


class TestGenUIPromptGate:
    def test_prompt_includes_genui_only_when_enabled(self, monkeypatch):
        from ctx.code import prompts as vx_prompts

        monkeypatch.setattr(config.ui, "genui", False)
        assert "```genui" not in vx_prompts.vx_prompt()
        monkeypatch.setattr(config.ui, "genui", True)
        prompt = vx_prompts.vx_prompt()
        assert "# Interactive answers" in prompt
        assert "```genui" in prompt and "Slider(" in prompt

    def test_config_default_is_off(self):
        assert config.ui.genui is False


class TestViewportRowMapping:
    def test_block_row_at_maps_transcript_rows(self):
        viewport = Viewport()
        first = blocks.Assistant(text="alpha")
        second = blocks.Assistant(text="beta")
        viewport.add(first)
        viewport.add(second)
        rows = viewport.lines(60)
        assert rows
        found = viewport.block_row_at(0)
        assert found is not None and found[0] is first and found[1] == 0
        # rows is non-empty and len(rows) - 1 is a valid row, so the lookup hits.
        last = viewport.block_row_at(len(rows) - 1)
        assert last is not None
        last_block, last_local = last
        assert last_block is second
        assert last_local == len(second.rows(60)) - 1
        assert viewport.block_row_at(len(rows) + 5) is None
