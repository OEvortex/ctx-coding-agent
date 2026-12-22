"""Mermaid fences render inside the ctx-code transcript blocks.

``ctx.term.markdown`` registers ``mermaid`` as a fence renderer, so every
markdown block in the TUI (assistant replies, recaps, compaction summaries)
gets diagrams for ```` ```mermaid ```` fences with no code-side wiring. These
tests pin that link: a finished reply shows the diagram instead of the source,
a streaming reply matches the finished render at every prefix, and a reply
that mixes a genui fence with a mermaid fence paints both.
"""

from __future__ import annotations

from ctx.code.tui import blocks
from ctx.term import ansi, theme

FLOW = """\
Here is the flow:

```mermaid
flowchart TD
  A[Prompt] --> B{Route}
  B -->|code| C[Edit]
  B -->|chat| D[Reply]
```

Then a sequence:

```mermaid
sequenceDiagram
  participant U as User
  participant S as Server
  U->>S: request
  S-->>U: stream
```

Done.
"""


def plain(block: blocks.Block, width: int = 80) -> str:
    return "\n".join(ansi.strip_ansi(row) for row in block.rows(width))


def test_assistant_draws_mermaid_fences_as_text_diagrams() -> None:
    out = plain(blocks.Assistant(text=FLOW))
    # the fences became panels, not source
    assert out.count("─ mermaid ─") == 2
    assert "flowchart TD" not in out
    assert "sequenceDiagram" not in out
    # flowchart nodes, shape and labelled branches
    assert "│ Prompt │" in out
    assert "╱───────╲" in out
    assert "│ Route │" in out
    assert "code" in out and "chat" in out
    assert "│ Edit │" in out and "│ Reply │" in out
    # sequence participants and both arrow directions
    assert "│User│" in out and "│Server│" in out
    assert "request" in out and "stream" in out
    assert "▶" in out and "◀" in out and "┄" in out


def test_a_mermaid_fence_in_a_tool_style_block_renders_too() -> None:
    out = plain(blocks.RecapCard(text="Diagram:\n\n```mermaid\nflowchart LR\n  A --> B\n```"))
    assert "─ mermaid ─" in out
    assert "flowchart LR" not in out
    assert "│ A │" in out and "│ B │" in out


def test_streaming_a_reply_with_mermaid_matches_the_whole_render() -> None:
    theme.apply_theme()
    block = blocks.Assistant(text="", streaming=True)
    for end in range(0, len(FLOW) + 1, 9):
        prefix = FLOW[:end]
        block.text = prefix
        whole = blocks.Assistant(text=prefix, streaming=False)
        assert block.rows(80) == whole.rows(80), f"prefix of {end} chars diverged"


def test_a_long_streamed_reply_keeps_the_diagram_when_settled_cache_splits() -> None:
    filler = "\n\n".join(f"Paragraph {i} with some prose to settle." for i in range(6))
    text = filler + "\n\n" + FLOW
    block = blocks.Assistant(text="", streaming=True)
    for end in range(0, len(text) + 1, 23):
        prefix = text[:end]
        block.text = prefix
        whole = blocks.Assistant(text=prefix, streaming=False)
        assert block.rows(80) == whole.rows(80), f"prefix of {end} chars diverged"
    assert "│ Prompt │" in plain(blocks.Assistant(text=text))


def test_mermaid_and_genui_fences_side_by_side() -> None:
    text = (
        "```mermaid\nflowchart LR\n  A[read] --> B[write]\n```\n\n"
        "```genui\nroot = Card([Title('Hello')])\n```\n"
    )
    out = plain(blocks.Assistant(text=text))
    assert "─ mermaid ─" in out
    assert "│ read │" in out and "│ write │" in out
    assert "Hello" in out
