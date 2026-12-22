"""Mermaid diagrams as terminal text, standalone and through markdown fences."""

import re

from ctx.term import ansi, markdown, mermaid
from ctx.term import theme as _theme

_STRIP = re.compile(r"\x1b\[[0-9;]*m")


def plain(rows: list[str]) -> list[str]:
    return [ansi.strip_ansi(row) for row in rows]


def joined(rows: list[str] | None) -> str:
    assert rows is not None
    return "\n".join(plain(rows))


class TestFlowchartTD:
    def test_nodes_edges_and_labels(self):
        src = "flowchart TD\n  A[Start] --> B{Ok?}\n  B -->|yes| C[Done]\n"
        out = joined(mermaid.render(src, 70))
        assert "Start" in out and "Ok?" in out and "Done" in out
        assert "yes" in out
        assert "┌" in out and "╱" in out  # rect corner and diamond corner
        assert "▼" in out
        # top-down: Start sits above Ok? which sits above Done
        rows = plain(mermaid.render(src, 70) or [])
        assert next(i for i, r in enumerate(rows) if "Start" in r) < next(
            i for i, r in enumerate(rows) if "Ok?" in r
        )
        assert next(i for i, r in enumerate(rows) if "Ok?" in r) < next(
            i for i, r in enumerate(rows) if "Done" in r
        )

    def test_shapes_use_distinct_borders(self):
        src = (
            "graph TD\n"
            "  A([stadium]) --> B[[sub]]\n"
            "  B --> C((circ))\n"
            "  C --> D{decide}\n"
            "  D --> E(round)\n"
        )
        out = joined(mermaid.render(src, 70))
        assert "( stadium )" in out
        assert "║ sub ║" in out
        assert "( circ )" in out
        assert "╱" in out and "╲" in out
        assert "╭" in out and "╯" in out

    def test_chain_and_grouping(self):
        src = "flowchart TD\n  A & B --> C & D --> E\n"
        out = joined(mermaid.render(src, 70))
        for label in ("A", "B", "C", "D", "E"):
            assert f"│ {label} │" in out
        # four edges into the rank-1 pair, then merges into E
        assert out.count("▼") >= 3

    def test_cycle_uses_a_lane(self):
        src = "flowchart TD\n  A[One] --> B[Two]\n  B --> A\n"
        rows = plain(mermaid.render(src, 60) or [])
        assert rows
        # the back edge runs up a lane on the right, past the box width
        assert any(r.endswith("│") for r in rows)
        assert max(len(r) for r in rows) > len("│ One │")

    def test_skip_edge(self):
        src = "flowchart TD\n  A --> B --> C\n  A --> C\n"
        rows = plain(mermaid.render(src, 60) or [])
        assert any("C" in r for r in rows)
        assert any("├" in r or "┴" in r or "┬" in r for r in rows)

    def test_edge_heads(self):
        src = "flowchart TD\n  A --o B\n  A --x C\n  A --- D\n"
        out = joined(mermaid.render(src, 60))
        assert "○" in out and "✕" in out

    def test_self_loop(self):
        src = "flowchart TD\n  A[Only] -->|again| A\n"
        out = joined(mermaid.render(src, 60))
        assert "again" in out
        assert "◀" in out
        assert "└" in out and "┘" in out

    def test_inline_and_piped_labels(self):
        src = "flowchart TD\n  A -- yes --> B\n  A -.->|no| C\n"
        out = joined(mermaid.render(src, 60))
        assert "yes" in out and "no" in out

    def test_subgraph_and_classes_are_ignored(self):
        src = (
            "flowchart TD\n"
            "  subgraph one\n"
            "    A --> B\n"
            "  end\n"
            "  classDef hot fill:#f00\n"
            "  B --> C\n"
        )
        out = joined(mermaid.render(src, 60))
        assert "A" in out and "B" in out and "C" in out
        assert "subgraph" not in out and "classDef" not in out


class TestFlowchartLR:
    def test_left_to_right_boxes_share_rows(self):
        src = "flowchart LR\n  A[Start] --> B[Next]\n"
        rows = plain(mermaid.render(src, 60) or [])
        start_row = next(i for i, r in enumerate(rows) if "Start" in r)
        next_row = next(i for i, r in enumerate(rows) if "Next" in r)
        assert start_row == next_row
        line = rows[start_row]
        assert line.index("Start") < line.index("Next")
        assert "▶" in joined(rows)

    def test_lr_labels(self):
        src = "flowchart LR\n  A -->|yes| B\n  A -->|no| C\n"
        out = joined(mermaid.render(src, 60))
        assert "yes" in out and "no" in out


class TestSequence:
    SRC = """sequenceDiagram
  autonumber
  participant A as Alice
  participant B as Bob
  A->>B: Hello Bob
  B-->>A: Hi Alice
  Note over A,B: they talk
  A->>A: think
"""

    def test_participants_messages_and_notes(self):
        out = joined(mermaid.render(self.SRC, 70))
        assert "│Alice│" in out and "│Bob│" in out
        assert "1. Hello Bob" in out and "2. Hi Alice" in out
        assert "they talk" in out
        assert "▶" in out and "◀" in out
        assert "┄" in out  # dashed arrow
        assert "3. think" in out

    def test_box_only_ids_default_label(self):
        src = "sequenceDiagram\n  Alice->>Bob: hi\n"
        out = joined(mermaid.render(src, 60))
        assert "│Alice│" in out and "│Bob│" in out

    def test_unknown_notes_and_blocks_ignored(self):
        src = (
            "sequenceDiagram\n"
            "  loop every minute\n"
            "    A->>B: ping\n"
            "  end\n"
            "  activate B\n"
            "  deactivate B\n"
        )
        out = joined(mermaid.render(src, 60))
        assert "ping" in out
        assert "loop" not in out and "activate" not in out


class TestEdges:
    def test_not_a_diagram_returns_none(self):
        assert mermaid.render("hello world", 60) is None
        assert mermaid.render("", 60) is None
        assert mermaid.render("", 0) == []

    def test_rows_fit_in_cols(self):
        src = "flowchart TD\n  A[a very long label here] --> B[another long label]\n"
        rows = mermaid.render(src, 30) or []
        assert rows
        assert all(ansi.width(row) <= 30 for row in rows)

    def test_repeat_render_is_cached_but_returns_fresh_rows(self):
        src = "flowchart TD\n  A[Start] --> B[End]\n"
        first = mermaid.render(src, 60)
        assert first is not None
        first[0] = "mutated"
        again = mermaid.render(src, 60)
        assert again is not None and again[0] != "mutated"
        assert again == mermaid.render(src, 60)

    def test_tiny_cols_fall_back(self):
        src = "flowchart TD\n  A[Start] --> B[Long Label] --> C[End]\n"
        assert mermaid.render(src, 4) is None


class TestMarkdownFence:
    MD = "# Title\n\n```mermaid\nflowchart TD\n  A[Start] --> B[End]\n```\n"

    def test_mermaid_fence_is_rendered(self):
        rows = plain(markdown.render(self.MD, 70))
        assert any("mermaid" in r for r in rows)
        assert any("Start" in r for r in rows)
        assert any("End" in r for r in rows)
        assert not any("flowchart TD" in r for r in rows)

    def test_unknown_mermaid_falls_back_to_code_panel(self):
        md = "```mermaid\nnot valid mermaid at all\n```\n"
        rows = plain(markdown.render(md, 60))
        assert any("not valid mermaid at all" in r for r in rows)

    def test_non_mermaid_fence_unchanged(self):
        md = "```python\nx = 1\n```\n"
        rows = plain(markdown.render(md, 60))
        assert any("python" in r for r in rows)
        assert any("x = 1" in r for r in rows)

    def test_registry_round_trip(self):
        assert "mermaid" in markdown.fence_renderers()

        def custom(body: list[str], cols: int) -> list[str]:
            return [f"custom:{'|'.join(body)}"]

        markdown.register_fence("myfence", custom)
        try:
            rows = plain(markdown.render("```myfence\na\nb\n```\n", 60))
            assert any("custom:a|b" in r for r in rows)
        finally:
            markdown.unregister_fence("myfence")
        assert "myfence" not in markdown.fence_renderers()

    def test_declining_renderer_falls_back(self):
        markdown.register_fence("maybe", lambda body, cols: None)
        try:
            rows = plain(markdown.render("```maybe\nkeep me\n```\n", 60))
            assert any("keep me" in r for r in rows)
        finally:
            markdown.unregister_fence("maybe")

    def test_framed_fence_follows_the_theme_and_returns_fresh_rows(self):
        md = "```mermaid\nflowchart TD\n  A[Start] --> B[End]\n```\n"
        _theme.apply_named("vx-dark")
        dark = markdown.render(md, 60)
        _theme.apply_named("vx-light")
        light = markdown.render(md, 60)
        assert dark != light
        _theme.apply_named("vx-dark")
        assert markdown.render(md, 60) == dark
        dark[0] = "mutated"
        fresh = markdown.render(md, 60)
        assert fresh[0] != "mutated"

    def test_framed_fence_follows_ambiguous_width(self):
        md = "```mermaid\nflowchart TD\n  A[Start] --> B[End]\n```\n"
        ansi.set_ambiguous(False)
        try:
            narrow = markdown.render(md, 60)
            ansi.set_ambiguous(True)
            wide = markdown.render(md, 60)
        finally:
            ansi.set_ambiguous(None)
        assert narrow != wide
        assert all(ansi.width(row) <= 60 for row in wide)

    def test_reregistering_a_fence_clears_the_cached_panel(self):
        md = "```swap\nx\n```\n"
        markdown.register_fence("swap", lambda body, cols: [f"one:{body[0]}"])
        try:
            assert any("one:x" in r for r in plain(markdown.render(md, 60)))
            markdown.register_fence("swap", lambda body, cols: [f"two:{body[0]}"])
            assert any("two:x" in r for r in plain(markdown.render(md, 60)))
        finally:
            markdown.unregister_fence("swap")

    def test_registering_non_callable_raises(self):
        try:
            markdown.register_fence("bad", 123)  # type: ignore[arg-type]
        except TypeError:
            pass
        else:  # pragma: no cover - the assert is the test
            raise AssertionError("register_fence accepted a non-callable")
        assert "bad" not in markdown.fence_renderers()
