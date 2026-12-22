"""Mermaid diagrams as terminal text, standalone and through markdown fences."""

import re
import time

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
        assert any(set(r) & set("├┤┬┴┼") for r in rows)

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


_TOP = set("─╱╭┌║(<")
_SIDE = set("│()║<>")
_BOTTOM = set("─╲╰└║)>")
_ARROWS = {"▼": (1, 0, _TOP), "▲": (-1, 0, _BOTTOM), "◀": (0, -1, _SIDE), "▶": (0, 1, _SIDE)}


_CORNERS = {"┌": "└", "╭": "╰", "╱": "╲"}
_RIGHT = set("┐╮╲")


def boxes(rows: list[str]) -> list[tuple[int, int, int, int]]:
    """(top, bottom, left, right) for every box, matched by its corners."""
    found = []
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            close = _CORNERS.get(ch)
            if close is None:
                continue
            bottom = next(
                (
                    y2
                    for y2 in range(y + 1, len(rows))
                    if x < len(rows[y2]) and rows[y2][x] == close
                ),
                None,
            )
            right = next((x2 for x2 in range(x + 1, len(row)) if row[x2] in _RIGHT), None)
            if bottom is not None and right is not None:
                found.append((y, bottom, x, right))
    return found


def box_of(rows: list[str], label: str) -> tuple[int, int, int, int]:
    y = next(i for i, r in enumerate(rows) if label in r)
    for box in boxes(rows):
        if box[0] < y < box[1]:
            return box
    raise AssertionError(f"no box around {label!r}")


class TestLayoutQuality:
    """The layered layout: bands, centres, orthogonal routes, width budget."""

    HUB = (
        "flowchart TD\n"
        "  Root[User request] --> A[Auth middleware]\n"
        "  Root --> B[Rate limiter]\n"
        "  Root --> C[Request router]\n"
        "  Root --> D[Session store]\n"
        "  Root --> E[Tool registry]\n"
        "  Root --> F[Provider pool]\n"
        "  Root --> G[Telemetry sink]\n"
        "  Root --> H[Config loader]\n"
        "  Root --> I[Plugin loader]\n"
        "  A --> Sink[Transcript sink]\n"
        "  B --> Sink\n"
        "  C --> Sink\n"
        "  D --> Sink\n"
        "  E --> Sink\n"
        "  F --> Sink\n"
        "  G --> Sink\n"
        "  H --> Sink\n"
        "  I --> Sink\n"
    )

    def test_wide_rank_falls_back_instead_of_returning_none(self):
        # A rank this wide used to make _plan give up: no wrap width fit.
        for cols in (96, 90, 80):
            rows = mermaid.render(self.HUB, cols)
            assert rows, f"no render at {cols} columns"
            assert all(ansi.width(row) <= cols for row in rows)
        out = joined(mermaid.render(self.HUB, 96))
        for label in ("User", "Auth", "sink"):
            assert label in out

    def test_boxes_of_one_rank_share_a_band(self):
        src = "flowchart TD\n  R[Root] --> A[one long label that wraps]\n  R --> B[x]\n"
        rows = plain(mermaid.render(src, 40) or [])
        tall = box_of(rows, "one long label")
        short = box_of(rows, "x")
        assert abs((tall[0] + tall[1]) - (short[0] + short[1])) <= 2
        assert abs(tall[0] - short[0]) <= 2

    def test_arrowheads_land_on_the_box_they_point_at(self):
        src = (
            "flowchart TD\n"
            "  A([start]) --> B{decide}\n"
            "  B -->|yes| C[done]\n"
            "  B -->|no| D[next step]\n"
            "  D --> C\n"
        )
        rows = plain(mermaid.render(src, 60) or [])
        hits = 0
        for y, row in enumerate(rows):
            for x, ch in enumerate(row):
                spot = _ARROWS.get(ch)
                if spot is None:
                    continue
                dy, dx, want = spot
                ty, tx = y + dy, x + dx
                assert 0 <= ty < len(rows) and 0 <= tx < len(rows[ty]), (ch, x, y)
                assert rows[ty][tx] in want, f"{ch} at {(y, x)} points at {rows[ty][tx]!r}"
                hits += 1
        assert hits >= 4

    def test_a_skipped_rank_gets_a_lane_beside_the_box(self):
        src = "flowchart TD\n  A[Top] --> B[Mid]\n  A --> C[Bottom]\n  B --> C\n"
        rows = plain(mermaid.render(src, 60) or [])
        top = box_of(rows, "Top")
        mid = box_of(rows, "Mid")
        bottom = box_of(rows, "Bottom")
        lanes = [
            x
            for x in range(max(len(row) for row in rows))
            if not mid[2] <= x <= mid[3]
            and all(
                x < len(rows[y]) and rows[y][x] in "│├┤┌┐└┘▼" for y in range(mid[0], mid[1] + 1)
            )
        ]
        assert lanes, "the A --> C edge has no vertical lane beside the Mid box"
        assert top[1] < bottom[0] and bottom[0] - top[0] > 3

    def test_a_back_edge_runs_up_a_channel_beside_the_diagram(self):
        src = "flowchart TD\n  A[Retry loop] --> B[Work]\n  B --> C{ok?}\n  C --> A\n"
        rows = plain(mermaid.render(src, 60) or [])
        right = max(box_of(rows, label)[3] for label in ("Retry loop", "Work", "ok?"))
        channels = [
            x
            for x in range(right + 1, max(len(r) for r in rows))
            if sum(1 for y in range(len(rows)) if x < len(rows[y]) and rows[y][x] == "│") >= 4
        ]
        assert channels, "no channel column to the right of the boxes"
        # nothing but the channel lives out there: no box reaches past it
        assert all(box[3] <= right for box in boxes(rows))

    def test_wide_labels_wrap_inside_their_box(self):
        src = "flowchart TD\n  A[the configuration loader for every profile] --> B[ok]\n"
        rows = plain(mermaid.render(src, 40) or [])
        assert all(ansi.width(row) <= 40 for row in rows)
        top, bottom, left, right = box_of(rows, "the configuration")
        assert right - left <= 26  # a sensible max node width, not the terminal
        assert bottom - top > 2  # wrapped onto more than one row
        for row in rows[top + 1 : bottom]:
            assert row[left] == "│" and row[right] == "│"

    def test_narrow_columns_still_render(self):
        src = "flowchart TD\n  A[first stage] --> B[second stage] --> C[third stage]\n"
        for cols in (30, 24, 16, 12, 8, 5):
            rows = mermaid.render(src, cols)
            assert rows, f"no render at {cols} columns"
            assert all(ansi.width(row) <= cols for row in rows)

    def test_the_diagram_is_centred(self):
        src = "flowchart TD\n  A[One] --> B[Two]\n"
        rows = plain(mermaid.render(src, 80) or [])
        left = min(len(row) - len(row.lstrip()) for row in rows if row.strip())
        right = max(len(row.rstrip()) for row in rows)
        assert abs(left - (80 - right)) <= 1

    def test_rendering_is_deterministic(self):
        for src in (self.HUB, "flowchart LR\n  A --> B --> C\n  A --> C\n"):
            first = plain(mermaid.render(src, 72) or [])
            again = plain(mermaid.render(src, 72) or [])
            assert first == again


class TestWidthLadder:
    """The wrap ladder fills the coarse rungs in so whole words survive."""

    ARCH = (
        "flowchart TD\n"
        "  U[User Input] --> T[vx TUI]\n"
        "  T --> C[ctx cli]\n"
        "  C --> R[Agent Runtime]\n"
        "  R --> S[Session Store]\n"
        "  R --> G[Tool Registry]\n"
        "  S --> K[ctx-sdk / ctx core]\n"
        "  G --> F[File Tools]\n"
        "  G --> H[Shell Tools]\n"
        "  K --> P[Providers]\n"
        "  F --> B[Sandbox]\n"
        "  H --> B\n"
        "  P --> L[LLM Backend]\n"
        "  B --> L\n"
        "  L --> X[Transcript]\n"
    )

    def test_a_word_stays_whole_when_a_fitting_wrap_exists(self):
        # The rungs step 12 -> 8, but a wrap of 10 fits this graph in 40 cells;
        # without it "Providers" splits into "Provider" / "s".
        rows = plain(mermaid.render(self.ARCH, 40) or [])
        assert rows and all(ansi.width(row) <= 40 for row in rows)
        out = "\n".join(rows)
        assert "│ Providers │" in out
        assert "│ Transcript │" in out
        assert "│ Provider │" not in out

    def test_the_hub_takes_the_wrap_between_two_rungs(self):
        # The 11-node hub steps 4 -> 2 at 80 cols; a wrap of 3 fits in 79.
        rows = plain(mermaid.render(TestLayoutQuality.HUB, 80) or [])
        assert rows and all(ansi.width(row) <= 80 for row in rows)
        out = "\n".join(rows)
        assert "│ Use │" in out  # "User request" at a 3-cell wrap
        assert "│ Us │" not in out
        assert "│ Pro │" in out  # "Provider pool"
        assert "│ Pr │" not in out

    def test_the_finer_ladder_is_deterministic(self):
        for src in (self.ARCH, TestLayoutQuality.HUB):
            for cols in (40, 80):
                first = plain(mermaid.flowchart.render(src, cols) or [])
                assert first, (cols, src.splitlines()[0])
                assert plain(mermaid.flowchart.render(src, cols) or []) == first

    def test_the_finer_ladder_stays_inside_its_time_budget(self):
        def best_ms(src: str, cols: int, runs: int = 5) -> float:
            mermaid.flowchart.render(src, cols)
            fastest = float("inf")
            for _ in range(runs):
                started = time.perf_counter()
                mermaid.flowchart.render(src, cols)
                fastest = min(fastest, (time.perf_counter() - started) * 1000)
            return fastest

        hub = TestLayoutQuality.HUB
        typical = best_ms(self.ARCH, 60)
        narrow_hub = best_ms(hub, 80)
        hostile = best_ms(hub, 40)
        assert typical < 20, f"typical render took {typical:.1f} ms"
        assert narrow_hub < 40, f"hub at 80 cols took {narrow_hub:.1f} ms"
        assert hostile < 60, f"hostile hub took {hostile:.1f} ms"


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
            markdown.register_fence("bad", 123)  # ty: ignore[invalid-argument-type]
        except TypeError:
            pass
        else:  # pragma: no cover - the assert is the test
            raise AssertionError("register_fence accepted a non-callable")
        assert "bad" not in markdown.fence_renderers()
