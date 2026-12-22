"""Sequence-diagram rendering: framing, wrapping, arrows and notes."""

import re

from ctx.term import ansi, mermaid
from ctx.term.mermaid import sequence

_STRIP = re.compile(r"\x1b\[[0-9;]*m")


def plain(rows: list[str] | None) -> list[str]:
    assert rows is not None
    return [ansi.strip_ansi(row) for row in rows]


def joined(source: str, cols: int = 70) -> str:
    return "\n".join(plain(mermaid.render(source, cols)))


def rows_of(source: str, cols: int = 70) -> list[str]:
    return plain(mermaid.render(source, cols))


THREE = """sequenceDiagram
  participant W as Web Frontend
  participant A as Payments API
  participant P as External Payment Provider
  W->>A: POST /checkout
  A->>P: authorize(amount)
  P-->>A: authorized
  A-->>W: 201 Created
"""


class TestFraming:
    def test_fits_inside_cols(self):
        for cols in (30, 44, 60, 80):
            rows = rows_of(THREE, cols)
            assert rows
            assert max(ansi.width(row) for row in rows) <= cols

    def test_no_row_loses_a_box_corner(self):
        rows = rows_of(THREE, 44)
        for row in rows:
            if "┌" in row or "┐" in row:
                assert "┐" in row, row
            if "└" in row or "┘" in row:
                assert "┘" in row, row

    def test_frame_is_centred(self):
        rows = rows_of("sequenceDiagram\n  A->>B: hi\n", 60)
        header = rows[0]
        left = len(header) - len(header.lstrip())
        right = 60 - len(header.rstrip())
        assert abs(left - right) <= 1

    def test_long_label_is_clipped_with_ellipsis(self):
        src = "sequenceDiagram\n  participant X as A very long participant name\n  X->>Y: go\n"
        out = joined(src, 32)
        assert "…" in out
        assert "A very long participant name" not in out

    def test_many_participants_fold_into_a_counted_column(self):
        src = "sequenceDiagram\n" + "\n".join(
            f"  participant P{i} as Service {i}" for i in range(1, 9)
        )
        src += "\n  P1->>P8: fan out\n"
        rows = rows_of(src, 40)
        out = "\n".join(rows)
        assert max(ansi.width(row) for row in rows) <= 40
        assert "fan out" in out
        match = re.search(r"│\+(\d+)│", out)
        assert match is not None
        folded = int(match.group(1))
        assert folded > 0
        assert rows[0].count("┌") - 1 + folded == 8


class TestParse:
    def test_arrow_specs(self):
        parsed = sequence.parse(
            "sequenceDiagram\n"
            "  A->>B: a\n"
            "  B-->>A: b\n"
            "  A->C: c\n"
            "  C-->A: d\n"
            "  A-xB: e\n"
            "  B--xC: f\n"
        )
        assert parsed is not None
        got = [(e.dashed, e.head) for e in parsed.events]
        assert got == [
            (False, "arrow"),
            (True, "arrow"),
            (False, "none"),
            (True, "none"),
            (False, "cross"),
            (True, "cross"),
        ]

    def test_activation_flags_and_missing_destination(self):
        parsed = sequence.parse(
            "sequenceDiagram\n  A->>+B: start\n  B-->>-A: done\n  A->> : note\n"
        )
        assert parsed is not None
        assert [(e.src, e.dst) for e in parsed.events] == [("A", "B"), ("B", "A"), ("A", "A")]

    def test_note_resolves_aliases(self):
        src = "sequenceDiagram\n  participant A as Alice\n  A->>A: hi\n  Note over Alice: alone\n"
        parsed = sequence.parse(src)
        assert parsed is not None
        assert parsed.events[-1].who == ["A"]
        assert len(parsed.participants) == 1

    def test_autonumber_start_and_step(self):
        src = "sequenceDiagram\n  autonumber 10 5\n  A->>B: one\n  B->>A: two\n"
        out = joined(src, 50)
        assert "10. one" in out
        assert "15. two" in out

    def test_header_required(self):
        assert sequence.parse("A->>B: hi\n") is None
        assert sequence.parse("sequenceDiagram\n") is None


class TestArrows:
    def test_heads_and_styles(self):
        out = joined(
            "sequenceDiagram\n  A->>B: solid\n  B-->>A: dashed\n  A-xB: lost\n  B--)A: fork\n"
        )
        assert "▶" in out and "◀" in out
        assert "┄" in out
        assert "✕" in out and "○" in out

    def test_open_arrow_reaches_the_lifeline(self):
        rows = rows_of("sequenceDiagram\n  A->B: open\n  B-->A: open back\n", 50)
        shaft = [row for row in rows if "─" in row and "▶" not in row and "◀" not in row]
        assert any(row.rstrip().endswith("│") and "─│" in row for row in shaft)
        assert not any("─ │" in row for row in rows)

    def test_head_meets_the_destination_lifeline(self):
        shaft = next(row for row in rows_of("sequenceDiagram\n  A->>B: go\n", 40) if "▶" in row)
        assert shaft[shaft.index("▶") + 1] == "│"
        assert shaft[shaft.index("▶") - 1] == "─"

    def test_reverse_arrow_points_left(self):
        out = joined("sequenceDiagram\n  A->>B: go\n  B->>A: back\n", 40)
        assert "▶" in out and "◀" in out

    def test_crossing_keeps_the_lifeline_joined(self):
        rows = rows_of("sequenceDiagram\n  A->>B: hop\n  A->>C: skip\n", 60)
        crossing = [row for row in rows if "┼" in row]
        assert crossing, "\n".join(rows)

    def test_lifelines_are_straight_between_events(self):
        src = "sequenceDiagram\n  participant A\n  participant B\n  A->>B: one\n  B->>A: two\n"
        rows = rows_of(src, 40)
        lifelines = [i for i, ch in enumerate(rows[3]) if ch == "│"]
        assert len(lifelines) == 2
        for row in rows[4:-3]:
            for column in lifelines:
                assert row[column] != " ", (column, row)


class TestSelfMessages:
    def test_loop_and_label(self):
        out = joined("sequenceDiagram\n  A->>A: think hard\n", 40)
        assert "think hard" in out
        assert "─┐" in out and "◀┘" in out

    def test_loop_styles(self):
        out = joined("sequenceDiagram\n  A--xA: drop\n  A--)A: fork\n", 40)
        assert "┄┐" in out
        assert "✕┘" in out and "○┘" in out

    def test_long_self_label_wraps_inside_the_frame(self):
        src = (
            "sequenceDiagram\n  A->>A: a really long self message that keeps going "
            "well past the right edge of the frame\n"
        )
        rows = rows_of(src, 40)
        assert max(ansi.width(row) for row in rows) <= 40
        assert any("edge" in row for row in rows)


class TestNotes:
    def test_positions(self):
        out = joined(
            "sequenceDiagram\n"
            "  participant Alice\n"
            "  participant Bob\n"
            "  Alice->>Bob: hi\n"
            "  Note over Alice,Bob: shared\n"
            "  Note left of Alice: lhs\n"
            "  Note right of Bob: rhs\n",
            60,
        )
        assert "shared" in out and "lhs" in out and "rhs" in out

    def test_multiline_note_gets_a_tall_box(self):
        src = (
            "sequenceDiagram\n"
            "  A->>B: hi\n"
            "  Note over A,B: a note long enough to need two rows of text\n"
        )
        rows = rows_of(src, 30)
        note = [i for i, row in enumerate(rows) if "a note long" in row or "of text" in row]
        assert note
        top = note[0] - 1
        assert rows[top].lstrip().startswith("┌")
        bottom = next(i for i in range(note[0], len(rows)) if "└" in rows[i])
        assert bottom > note[-1]
        for row in rows[top + 1 : bottom]:
            assert row.endswith("│"), row
        assert all("a note" not in row for row in rows[bottom:])

    def test_note_stays_inside_the_frame(self):
        for cols in (30, 46, 70):
            rows = rows_of(
                "sequenceDiagram\n  A->>B: hi\n  Note right of B: an overlong right note text\n",
                cols,
            )
            assert max(ansi.width(row) for row in rows) <= cols


class TestRobustness:
    def test_unparsable_rows_do_not_drop_the_diagram(self):
        rows = mermaid.render("sequenceDiagram\n  A->> : whoops\n  A->>B: ok\n", 40)
        out = "\n".join(plain(rows))
        assert "ok" in out and "whoops" in out

    def test_ignored_keywords_stay_out(self):
        out = joined(
            "sequenceDiagram\n  alt ok\n    A->>B: hi\n  else bad\n    A->>B: no\n  end\n"
            "  activate B\n  deactivate B\n",
            50,
        )
        assert "alt" not in out and "activate" not in out
        assert "hi" in out and "no" in out

    def test_renders_are_deterministic(self):
        src = "sequenceDiagram\n  A->>B: one\n  Note over A,B: two\n  B->>B: three\n"
        assert mermaid.render(src, 50) == mermaid.render(src, 50)

    def test_tiny_cols_never_raise(self):
        for cols in (1, 2, 6, 12):
            rows = mermaid.render("sequenceDiagram\n  A->>B: hello there\n", cols)
            assert rows is not None
            assert max((ansi.width(row) for row in rows), default=0) <= cols

    def test_unicode_labels_keep_their_width(self):
        rows = rows_of(
            "sequenceDiagram\n  participant Клиент\n  participant Сервер\n"
            "  Клиент->>Сервер: привет\n",
            60,
        )
        assert any("привет" in row for row in rows)
        assert max(ansi.width(row) for row in rows) <= 60
