"""The sidebar: the plan and the stats, real data, and the frame around it."""

import asyncio
import time
from typing import cast

import pytest
from ctx.code import prefs
from ctx.code.app import _MIN_TRANSCRIPT_COLS, _RULE_GAP, VxApp
from ctx.code.jobs import REGISTRY, Job
from ctx.code.tui import blocks
from ctx.code.tui.sidebar import Sidebar, Stats, Todo, sidebar_cols
from ctx.core.events import ToolResultEvent
from ctx.protocol.types import TextContent, ToolResultMessage
from ctx.term import ansi
from ctx.term.terminal import Terminal


class StubTerminal:
    _fd = -1

    def __init__(self, cols: int = 100, rows: int = 26) -> None:
        self.cols, self.rows = cols, rows

    def size(self) -> tuple[int, int]:
        return self.rows, self.cols

    def write(self, data: str) -> None:
        pass

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _own_prefs(tmp_path, monkeypatch):
    """Every test here gets its own prefs store; the real one is not ours."""
    from ctx.core import store

    monkeypatch.setattr(store, "db_path", lambda: tmp_path / "ctx.db")
    monkeypatch.setattr(prefs, "_LEGACY_CHECKED", False)


def write_raw_prefs(value: str) -> None:
    """Seed the meta row exactly, including values that are not valid JSON."""
    from ctx.core import store

    store.set_meta(prefs._PREF_KEY, value)


@pytest.fixture(autouse=True)
def _quiet_registry():
    """A job another test started must not appear in this one's panel."""
    REGISTRY.jobs.clear()
    REGISTRY._next = 0
    yield
    REGISTRY.jobs.clear()
    REGISTRY._next = 0


def plain(rows: list[str]) -> list[str]:
    return [ansi.strip_ansi(row).rstrip() for row in rows]


def make_app(cols: int = 100, rows: int = 26) -> VxApp:
    app = VxApp(cwd="/tmp", terminal=cast(Terminal, StubTerminal(cols, rows)))
    app._ready = asyncio.Event()
    app._ready.set()
    return app


def give_plan(app: VxApp, *todos: Todo) -> VxApp:
    """Put work in the panel, opened the way only alt+t opens it."""
    app._sidebar.todos = list(todos)
    app._show_sidebar = True
    return app


def has_panel(app: VxApp) -> bool:
    app._draw(force=True)
    return any("PLAN" in row for row in plain(app._frame))


# -- layout ----------------------------------------------------------------


def test_the_panel_never_takes_more_than_a_quarter_of_the_width():
    assert sidebar_cols(132, 34) == 30
    assert sidebar_cols(100, 26) == 25
    assert sidebar_cols(240, 40) == 30


def test_a_small_terminal_gets_no_panel_at_all():
    # A canvas narrower than a diff hunk, or shorter than the plan needs.
    assert sidebar_cols(90, 26) == 0
    assert sidebar_cols(100, 16) == 0
    assert sidebar_cols(92, 20) == sidebar_cols(92, 20) > 0


def test_the_panel_fills_exactly_the_height_it_is_given():
    panel = Sidebar([Todo("read it", "done")])
    for height in (3, 4, 7, 12, 30):
        assert len(panel.rows(30, height)) == height
    assert len(Sidebar().rows(30, 5)) == 5


def test_no_row_is_wider_than_the_panel():
    todos = [Todo("a step " * 12, "active"), Todo("another step", "done")]
    for width in (12, 18, 24, 30, 61):
        for height in range(3, 40):
            for todos_open in (True, False):
                panel = Sidebar(todos, todos_open=todos_open)
                for row in panel.rows(width, height):
                    assert ansi.width(row) <= max(width, 0), (width, height, row)


# -- the plan --------------------------------------------------------------


def test_the_plan_shows_status_glyphs_and_a_count():
    panel = Sidebar([Todo("read", "done"), Todo("write", "active"), Todo("test")])
    text = "\n".join(plain(panel.rows(30, 12)))
    assert "1/3" in text
    assert "✓ read" in text
    assert "▸ write" in text
    assert "○ test" in text


def test_the_header_is_one_line_with_a_progress_meter():
    panel = Sidebar([Todo("read", "done"), Todo("write", "active")])
    rows = plain(panel.rows(30, 12))
    assert rows[0].startswith("▾ PLAN")
    assert rows[0].endswith("1/2")
    assert "━" in rows[0]  # filled progress sits in the header, not a separate rule
    assert rows[0].count("━") < 30


def test_a_folded_plan_keeps_the_active_step():
    # Folded, the section still answers "what is it doing now".
    panel = Sidebar([Todo("read", "done"), Todo("write the panel", "active")], todos_open=False)
    rows = plain(panel.rows(30, 8))
    assert "▸ PLAN" in rows[0]
    assert "write the panel" in rows[1]
    assert "read" not in "\n".join(rows)


def test_a_long_plan_says_how_much_is_cut_not_that_it_ended():
    panel = Sidebar([Todo(f"step {i}") for i in range(12)])
    text = "\n".join(plain(panel.rows(30, 12)))
    assert "more…" in text
    assert "12" not in text.split("more…")[0].splitlines()[-1]


# -- the terminals live in the shell page, not the panel ------------------


def test_the_panel_never_draws_a_terminals_section():
    app = make_app(100, 26)
    REGISTRY.jobs["j1"] = Job(id="j1", command="npm run dev", proc=None, group=None)
    REGISTRY._next = 1
    give_plan(app, Todo("read", "active"))
    app._draw(force=True)
    text = "\n".join(plain(app._frame))
    assert "PLAN" in text
    assert "TERMINALS" not in text
    assert "npm run dev" not in text


def test_a_running_job_does_not_open_or_show_in_the_panel():
    app = make_app(100, 26)
    REGISTRY.jobs["j1"] = Job(id="j1", command="npm run dev", proc=None, group=None)
    REGISTRY._next = 1
    assert not has_panel(app)
    app._handle_key("alt+t")
    app._draw(force=True)
    text = "\n".join(plain(app._frame))
    assert "TERMINALS" not in text
    assert "npm run dev" not in text


def test_the_shell_page_is_where_a_running_job_shows():
    app = make_app(100, 26)
    REGISTRY.jobs["j1"] = Job(id="j1", command="npm run dev", proc=None, group=None)
    REGISTRY._next = 1
    app._open_shell()
    app._draw(force=True)
    assert app.shell_page is not None
    assert app.shell_page.board is not None
    assert [job.id for job in app.shell_page.board.view.jobs] == ["j1"]
    assert "npm run dev" in "\n".join(plain(app.shell_page.frame))


def test_the_panel_opens_only_on_alt_t():
    app = make_app(100, 26)
    app._sidebar.todos = [Todo("read", "active")]
    assert not app._show_sidebar  # work arriving never opens it
    app._handle_key("alt+t")
    assert app._show_sidebar
    app._handle_key("alt+t")  # the user closes it again
    assert not app._show_sidebar
    app._sidebar.todos.append(Todo("write it", "active"))  # new work arrives
    assert not app._show_sidebar  # still closed: alt+t is the only door


# -- the frame -------------------------------------------------------------


def test_the_panel_sits_beside_the_transcript_and_the_composer_stops_at_the_rule():
    app = make_app(100, 26)
    app.viewport.add(blocks.Assistant(text="hello"))
    give_plan(app, Todo("read", "active"))
    app._draw(force=True)
    frame = app._frame
    assert len(frame) == 26
    assert all(ansi.width(row) <= 100 for row in frame)
    assert "PLAN" in frame[0]
    # The rule sits _RULE_GAP columns past the transcript, on every body row.
    rule_col = app._side_main + _RULE_GAP
    for row in frame[: app._body_rows]:
        assert ansi.strip_ansi(row)[rule_col] == "│"
    # The composer no longer runs under the panel: it stops at the transcript.
    assert all(ansi.width(row) <= app._side_main for row in frame[app._body_rows :])


def test_ctrl_t_no_longer_touches_the_panel():
    app = give_plan(make_app(100, 26), Todo("read", "active"))
    assert has_panel(app)
    app._handle_key("ctrl+t")
    assert has_panel(app)


def test_ctrl_g_closes_both_sections():
    app = make_app(100, 26)
    app._sidebar.todos = [Todo("read", "active")]
    app._handle_key("ctrl+g")
    assert not app._sidebar.todos_open and not app._sidebar.stats_open
    app._handle_key("ctrl+g")
    assert app._sidebar.todos_open and app._sidebar.stats_open


def test_alt_t_hides_and_restores_the_whole_panel():
    app = give_plan(make_app(100, 26), Todo("read", "active"))
    assert has_panel(app)
    app._handle_key("alt+t")
    assert not has_panel(app)
    # While hidden, new work does not force the panel back open.
    app._sidebar.todos = [Todo("read", "active"), Todo("write", "active")]
    assert not has_panel(app)
    app._handle_key("alt+t")
    assert has_panel(app)


def test_alt_t_is_session_scoped():
    app = give_plan(make_app(100, 26), Todo("read", "active"))
    app._handle_key("alt+t")
    assert not has_panel(app)
    # A fresh session is born closed again: alt+t in another session is not saved.
    fresh = make_app(100, 26)
    assert not fresh._show_sidebar
    assert not has_panel(fresh)


def test_a_small_terminal_hides_the_panel_without_losing_it():
    app = give_plan(make_app(90, 26), Todo("read", "active"))
    assert not has_panel(app)
    app.term = cast(Terminal, StubTerminal(120, 30))
    assert has_panel(app)


def test_a_fresh_session_draws_no_panel():
    app = make_app(100, 26)
    app.viewport.add(blocks.Assistant(text="hello"))
    assert not has_panel(app)
    # and the transcript gets the whole width back
    assert "│" not in ansi.strip_ansi(app._frame[1])


# -- clicks ----------------------------------------------------------------


def sidebar_x(app: VxApp) -> int:
    # First column of the panel's content: past the gap and the rule.
    return app._side_main + _RULE_GAP + 3


def test_clicking_the_section_header_folds_it():
    app = make_app(100, 26)
    give_plan(app, Todo("read", "active"))
    app._draw(force=True)
    app._mouse_key(f"mouse:left:{sidebar_x(app)}:{cast(int, app._sidebar.tasks_header_row) + 1}")
    assert not app._sidebar.todos_open
    app._mouse_key(f"mouse:left:{sidebar_x(app)}:{cast(int, app._sidebar.tasks_header_row) + 1}")
    assert app._sidebar.todos_open


def test_a_click_in_the_transcript_is_not_a_panel_click():
    app = make_app(100, 26)
    give_plan(app, Todo("read", "active"))
    app._draw(force=True)
    app._mouse_key(f"mouse:left:10:{cast(int, app._sidebar.tasks_header_row) + 1}")
    assert app._sidebar.todos_open


def test_dragging_the_divider_widens_the_panel():
    app = give_plan(make_app(100, 26), Todo("read", "active"))
    app._draw(force=True)
    start = app._side_main
    app._mouse_key(f"mouse:left:{start + _RULE_GAP + 1}:5")
    app._mouse_key(f"mouse:move:{start - 10}:5")
    app._mouse_key("mouse:release:1:5")
    app._draw(force=True)
    assert app._side_main < start  # divider moved left => wider panel


def test_dragging_the_divider_narrows_the_panel():
    app = give_plan(make_app(100, 26), Todo("read", "active"))
    app._draw(force=True)
    start = app._side_main
    app._mouse_key(f"mouse:left:{start + _RULE_GAP + 1}:5")
    app._mouse_key(f"mouse:move:{start + 15}:5")
    app._mouse_key("mouse:release:1:5")
    app._draw(force=True)
    assert app._side_main > start  # divider moved right => narrower panel


def test_the_divider_drag_leaves_the_transcript_a_floor():
    app = give_plan(make_app(100, 26), Todo("read", "active"))
    app._draw(force=True)
    app._mouse_key(f"mouse:left:{app._side_main + _RULE_GAP + 1}:5")
    app._mouse_key("mouse:move:1:5")
    app._mouse_key("mouse:release:1:5")
    app._draw(force=True)
    assert app._side_main == _MIN_TRANSCRIPT_COLS


# -- real events -----------------------------------------------------------


def test_the_plan_comes_from_the_todo_tool():
    app = make_app()
    app._handle_event(
        ToolResultEvent(
            tool_call_id="t1",
            tool_name="todo",
            result=ToolResultMessage(
                tool_call_id="t1",
                tool_name="todo",
                content=[TextContent(text="Plan")],
                ui_data={
                    "todos": [
                        {"text": "read the code", "status": "done"},
                        {"text": "write it", "status": "active"},
                    ]
                },
            ),
        )
    )
    assert [(t.text, t.status) for t in app._sidebar.todos] == [
        ("read the code", "done"),
        ("write it", "active"),
    ]


def test_a_started_job_does_not_open_the_panel():
    app = make_app(100, 26)
    REGISTRY.jobs["j1"] = Job(id="j1", command="npm run dev", proc=None, group=None)
    REGISTRY._next = 1
    assert not has_panel(app)
    app._handle_key("alt+t")
    app._draw(force=True)
    assert app._show_sidebar  # the panel opens, but the job is not in it
    assert "TERMINALS" not in "\n".join(plain(app._frame))


def test_a_replayed_session_gets_its_plan_back():
    app = make_app()
    app._render_history_messages(
        [
            ToolResultMessage(
                tool_call_id="t1",
                tool_name="todo",
                content=[TextContent(text="Plan")],
                ui_data={"todos": [{"text": "read", "status": "done"}]},
            )
        ]
    )
    assert [t.text for t in app._sidebar.todos] == ["read"]


# -- the panel follows the work --------------------------------------------


def test_the_panel_starts_closed():
    assert make_app(100, 26)._show_sidebar is False


def test_stale_pin_preferences_are_ignored():
    write_raw_prefs('{"sidebar_pinned": true, "sidebar_shown": true}')
    app = make_app(100, 26)
    assert app._show_sidebar is False
    assert not has_panel(app)


def test_folded_sections_come_back_folded():
    give_plan(make_app(100, 26), Todo("read", "active"))._handle_key("ctrl+g")
    fresh = make_app(100, 26)
    assert not fresh._sidebar.todos_open
    assert not fresh._sidebar.stats_open
    fresh._sidebar.todos = [Todo("read", "active")]
    assert fresh._sidebar.rows(30, 10)[0].find("PLAN") >= 0


def test_fold_preferences_survive_a_corrupt_file():
    write_raw_prefs("{not json")
    assert prefs.sidebar_folds() == (True, True)
    assert make_app(100, 26)._show_sidebar is False


def test_a_non_boolean_fold_pref_falls_back_to_the_default():
    write_raw_prefs('{"sidebar_plan_open": "yes"}')
    assert prefs.sidebar_folds() == (True, True)


def test_a_stale_terminals_fold_is_dropped():
    # The panel has no terminals section any more, so its fold is nobody's.
    write_raw_prefs('{"sidebar_files_open": false, "sidebar_jobs_open": false}')
    assert prefs.sidebar_folds() == (True, True)
    prefs.set_sidebar_folds(True, True)
    assert prefs.sidebar_folds() == (True, True)
    assert "sidebar_jobs_open" not in prefs._read()


# -- scrolling beside the panel ---------------------------------------------


def tall_app(cols: int = 140, rows: int = 30) -> VxApp:
    """A transcript long enough to scroll, with the plan open."""
    app = give_plan(make_app(cols, rows), Todo("wire the fix", "active"))
    for index in range(40):
        app.viewport.add(blocks.Assistant(text=f"row {index} " + "word " * 30))
    app._draw(force=True)
    return app


def test_scrolling_uses_the_transcript_column_not_the_terminal_width():
    """The scroll width must be the width the frame was painted at.

    Scrolling at the terminal width rebuilt every block at a width no frame
    used, and the rewrap delta landed in the scroll position: one wheel notch
    moved the window dozens of rows and the whole transcript was re-rendered
    twice per event.
    """
    app = tall_app()
    assert 0 < app._side_main < 140
    assert app._size()[0] == app._side_main


def test_one_wheel_notch_moves_three_rows():
    app = tall_app()
    app.viewport.scroll.bottom()
    app._mouse_key("mouse:wheelup:10:3")
    assert app.viewport.scroll == 3
    app._mouse_key("mouse:wheeldown:10:3")
    assert app.viewport.scroll == 0


def test_an_arrow_scrolls_a_few_lines_rather_than_a_screen():
    app = tall_app()
    app.viewport.scroll.bottom()
    app._handle_key("up")
    assert app.viewport.scroll == 3
    # ``down`` in an empty composer opens the shell page, so scrolling back
    # down needs a composer with a line to move through (or the wheel).
    app._input = "x"
    app._handle_key("down")
    assert app.viewport.scroll == 0
    app._input = ""
    app._handle_key("pageup")
    assert app.viewport.scroll > 3


def test_streaming_while_scrolled_back_holds_the_readers_row():
    """A reply streaming in must not drag the window out from under a reader."""
    app = tall_app()
    live = blocks.Assistant(text="first line\n\n")
    app.viewport.add(live)
    app._draw(force=True)
    app.viewport.scroll.by(6, *app._size())
    app._draw()
    top = app._frame[2]
    for _ in range(30):
        live.text += "another sentence that streams in while you read.\n\n"
        app.viewport.touch()
        app._draw()
    assert app._frame[2] == top
    assert app.viewport.unseen > 0


# -- live stats ------------------------------------------------------------


def _stats_plain(panel: Sidebar, width: int = 30, height: int = 12) -> list[str]:
    return [ansi.strip_ansi(row) for row in panel.rows(width, height)]


def test_stats_footer_shows_numbers_only():
    panel = Sidebar(
        todos=[Todo("a", "active")],
        stats=Stats(tps=182.0, cache=0.912, live=True, tps_series=[1, 2]),
    )
    rows = "\n".join(_stats_plain(panel))
    assert "182 tok/s" in rows
    assert "91.2%" in rows
    assert "STATS" not in rows  # no header
    assert "cache" not in rows  # no label or bar


def test_stats_footer_sits_at_the_bottom():
    panel = Sidebar(
        todos=[Todo("a", "active")], stats=Stats(tps=100.0, cache=0.5, live=False, tps_series=[1])
    )
    bottom = ansi.strip_ansi(panel.rows(30, 12)[-1])
    assert "100 tok/s" in bottom
    assert "50%" in bottom


def test_stats_footer_is_absent_without_data():
    panel = Sidebar(todos=[Todo("a", "active")], stats=Stats())
    rows = "\n".join(_stats_plain(panel))
    assert "tok/s" not in rows


def test_live_stats_do_not_open_the_panel():
    app = make_app(100, 26)
    app._is_running = True
    app._tps_history.append(150.0)
    app._draw(force=True)
    assert not app._show_sidebar
    assert not any("tok/s" in ansi.strip_ansi(row) for row in app._frame)
    app._handle_key("alt+t")
    app._draw(force=True)
    assert app._show_sidebar
    assert any("tok/s" in ansi.strip_ansi(row) for row in app._frame)


def test_stats_fold_preference_round_trips():
    prefs.set_sidebar_folds(True, False)
    assert prefs.sidebar_folds() == (True, False)


# -- queued prompts and steering -------------------------------------------


def test_queued_prompts_show_a_folded_summary():
    app = make_app(100, 26)
    app._is_running = True
    app._pending_queue.extend(["switch to JWT", "then add the tests"])
    rows = "\n".join(ansi.strip_ansi(row) for row in app._queue_rows(60))
    assert "2 queued" in rows
    assert "alt+q to view" in rows
    assert "switch to JWT" not in rows  # folded: items hidden


def test_alt_q_expands_the_queued_prompts():
    app = make_app(100, 26)
    app._pending_queue.extend(["switch to JWT", "then add the tests"])
    app._handle_key("alt+q")
    assert app._queue_open
    rows = "\n".join(ansi.strip_ansi(row) for row in app._queue_rows(60))
    assert "1  switch to JWT" in rows
    assert "2  then add the tests" in rows
    app._handle_key("alt+q")
    assert not app._queue_open


def test_alt_enter_steers_the_running_turn():
    class FakeAgent:
        def __init__(self):
            self.steered: list[str] = []

        def steer(self, text):
            self.steered.append(text)

    app = make_app(100, 26)
    agent = FakeAgent()
    app._live_agent = agent
    app._is_running = True
    app._input = "reuse the existing helper"
    app._cursor = len(app._input)
    app._handle_key("alt+enter")
    assert agent.steered == ["reuse the existing helper"]
    assert app._input == ""


def test_alt_enter_is_a_newline_when_idle():
    app = make_app(100, 26)
    app._is_running = False
    app._input = "a"
    app._cursor = 1
    app._handle_key("alt+enter")
    assert app._input == "a\n"


def test_an_interrupt_is_reported_once():
    from ctx.core import InterruptedEvent

    app = make_app(100, 26)
    app._is_running = True
    for _ in range(3):
        app._handle_event(InterruptedEvent())
    notes = [
        b for b in app.viewport.blocks if isinstance(b, blocks.Notice) and "interrupted" in b.body
    ]
    assert len(notes) == 1


def _todo_result(*items: tuple[str, str]):
    from ctx.protocol.types import ToolResult

    todos = [{"text": text, "status": status} for text, status in items]
    return ToolResult(success=True, result="", ui_data={"todos": todos})


def test_a_finished_plan_lingers_then_hides():
    app = make_app(100, 26)
    app._note_result(_todo_result(("a", "done")))
    app._handle_key("alt+t")  # a finished plan alone never opens the panel
    app._draw(force=True)
    assert any("PLAN" in ansi.strip_ansi(row) for row in app._frame)
    # The linger runs out -> the plan section hides, the panel stays open.
    app._plan_hide_at = time.monotonic() - 1
    app._draw(force=True)
    assert app._sidebar.tasks_hidden
    assert not any("PLAN" in ansi.strip_ansi(row) for row in app._frame)
    assert app._show_sidebar


def test_an_open_plan_cancels_a_pending_hide():
    app = make_app(100, 26)
    app._sidebar.tasks_hidden = True
    app._plan_hide_at = time.monotonic() + 60
    app._note_result(_todo_result(("b", "active")))
    assert not app._sidebar.tasks_hidden
    assert app._plan_hide_at is None


def test_cache_skips_a_missing_denominator():
    from ctx.protocol.types import Usage

    app = make_app(100, 26)
    app._cache_history.clear()
    # Cache reads but no uncached prompt count is a missing denominator, not 100%.
    app._tel_finish_turn(Usage(output_tokens=5, cache_read_tokens=900))
    assert not app._cache_history
    app._tel_finish_turn(Usage(input_tokens=100, output_tokens=5, cache_read_tokens=900))
    assert app._cache_history and abs(app._cache_history[-1] - 0.9) < 1e-9
