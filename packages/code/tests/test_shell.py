"""The shell page: jobs, live output, keys, and the way in and out."""

from ctx.code.tui.shell import JobView, ShellBoard, ShellView
from ctx.term import ansi


def _view(*jobs: JobView, cwd: str = "/tmp") -> ShellView:
    return ShellView(jobs=list(jobs), cwd=cwd)


def _running(job_id: str = "j1", lines: int = 5) -> JobView:
    return JobView(
        id=job_id,
        command="npm run dev",
        status="running",
        started=100.0,
        lines_total=lines,
        lines=tuple(f"line {i}" for i in range(lines)),
        unread=2,
    )


def test_an_empty_registry_says_so():
    frame = ShellBoard().render(100, 24)
    text = "\n".join(frame)
    assert "no background jobs" in text
    assert len(frame) == 24


def test_a_narrow_terminal_asks_for_room_instead_of_crushing():
    frame = ShellBoard(view=_view(_running())).render(40, 8)
    assert any("needs" in row for row in frame)


def test_running_jobs_sort_first_then_recent():
    old = JobView(id="j1", status="done", started=1.0, ended=9.0)
    live = JobView(id="j2", status="running", started=5.0)
    newer_live = JobView(id="j3", status="running", started=6.0)
    ordered = _view(old, live, newer_live).ordered()
    assert [job.id for job in ordered] == ["j3", "j2", "j1"]


def test_the_output_column_follows_the_tail_and_holds_when_asked():
    job = _running(lines=40)
    board = ShellBoard(view=_view(job), now=130.0)
    tail = "\n".join(board.render(100, 20))
    assert "line 39" in tail
    board.key("f")  # stop following
    board.scroll = 0
    held = "\n".join(board.render(100, 20))
    assert "line 39" not in held
    assert "line 0" in held


def test_enter_opens_the_drawer_the_sidebar_opens():
    board = ShellBoard(view=_view(_running("j1"), _running("j2")), now=1.0)
    # The page hands the host the same job a click on the sidebar row would open.
    assert board.key("enter") == "open:j1"
    # Both running and started at the same second: the id breaks the tie.
    assert board.open_job == "j1"
    assert board.key("esc") == "redraw"
    assert board.open_job == ""
    assert board.key("esc") == "close"


def test_the_roster_draws_one_sidebar_shaped_row_per_job():
    running = _running("j1")
    done = JobView(id="j2", command="pytest -q", status="done", started=1.0, ended=2.5)
    board = ShellBoard(view=_view(running, done), now=2.0)
    roster = [ansi.strip_ansi(row).rstrip() for row in board._roster(40, 10)]
    rows = [row for row in roster if "npm run dev" in row or "pytest" in row]
    # One line each, the elapsed time and a chevron on the right, like the panel.
    assert any(row.startswith("▌ ") and "npm run dev" in row for row in rows)
    assert all(row.endswith("›") for row in rows)


def test_k_returns_the_selected_running_job_to_kill():
    board = ShellBoard(view=_view(_running("j7")), now=1.0)
    assert board.key("K") == "j7"


def test_k_ignores_a_job_that_is_already_done():
    board = ShellBoard(view=_view(JobView(id="j1", status="done", started=1.0, ended=2.0)))
    assert board.key("K") == "ignore"


def test_help_overlay_covers_the_page():
    board = ShellBoard(view=_view(_running()))
    plain = board.render(100, 24)
    board.key("?")
    helped = board.render(100, 24)
    assert helped != plain
    assert any("keys" in row for row in helped)
    assert len(helped) == 24


def test_a_live_job_spins_and_a_finished_one_does_not():
    board = ShellBoard(view=_view(_running()), now=1.0)
    live = board._state_face(board.view.jobs[0])[0]
    board.now = 1.2
    assert {live, board._state_face(board.view.jobs[0])[0]} <= set("◇◈◆")
    done = JobView(id="j2", status="done")
    assert board._state_face(done)[0] == "○"


def test_down_on_an_empty_composer_opens_the_shell_page():
    import asyncio
    from typing import cast

    from ctx.code.app import VxApp
    from ctx.term.terminal import Terminal

    class StubTerminal:
        _fd = -1

        def __init__(self, cols=100, rows=30):
            self.cols, self.rows = cols, rows

        def size(self):
            return self.rows, self.cols

        def write(self, text):
            pass

    app = VxApp(cwd="/tmp", terminal=cast(Terminal, StubTerminal()))
    app._ready = asyncio.Event()
    app._ready.set()
    app._open_shell()
    assert app._shell is not None
    assert app._shell_key("esc") is True
    assert app._shell is None
