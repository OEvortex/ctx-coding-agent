"""The shell page: the jobs of this session, one job's output, and the keys.

Same shape as the swarm board (header, strip, roster, detail column, footer,
help overlay) because it is the same kind of page: a live room seen from one
terminal. Nothing here imports the app or the registry at import time: the page
reads a :class:`ShellView` snapshot, so it renders and tests without a process.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ctx.term import ansi, theme

from ..swarm.helpers import duration, spinner
from .controller import ShellPage

#: Below this there is no room for both columns: the page says what it needs.
MIN_COLS = 52
MIN_ROWS = 10

#: The roster column: a job id, a status glyph and a clipped command.
ROSTER_MIN = 30
ROSTER_MAX = 46

#: The states a job can be in, in roster order, with glyph and word.
STATES: tuple[tuple[str, str, str], ...] = (
    ("running", "◈", "running"),
    ("failed", "✕", "failed"),
    ("stopped", "■", "stopped"),
    ("done", "○", "done"),
)
STATE_ORDER = {name: index for index, (name, _glyph, _word) in enumerate(STATES)}
STATE_WORD = {name: word for name, _glyph, word in STATES}


def _short(text: str, width: int) -> str:
    return ansi.ellipsis(" ".join((text or "").split()), max(1, width))


def _elapsed(seconds: float) -> str:
    return duration(max(0.0, seconds))


@dataclass
class JobView:
    """One background command, as the page draws it."""

    id: str
    command: str = ""
    status: str = "running"  # running | done | failed | stopped
    started: float = 0.0
    ended: float | None = None
    exit_code: int | None = None
    lines_total: int = 0
    lines: tuple[str, ...] = ()
    unread: int = 0
    owner: str = ""
    log_path: str = ""
    waiting_for_input: str = ""
    #: Typed trace lines for a ``run_python`` view; empty for a command.
    trace: tuple[tuple[str, str], ...] | list[tuple[str, str]] = ()

    @property
    def running(self) -> bool:
        return self.status == "running"

    def secs(self, now: float) -> float:
        end = self.ended if self.ended is not None else now
        return max(0.0, end - self.started) if self.started else 0.0

    def state_word(self) -> str:
        if self.running:
            return "running"
        if self.status in ("failed", "stopped"):
            return f"exit {self.exit_code if self.exit_code is not None else '?'}"
        return "exited 0"


@dataclass
class ShellView:
    """Every job of the session."""

    jobs: list[JobView] = field(default_factory=list)
    cwd: str = ""
    #: ``(version, ordered)`` for the last sort: one render asks for the
    #: ordering in the strip, the roster, and the output column alike.
    _ordered_cache: tuple[tuple, list[JobView]] | None = field(
        default=None, repr=False, compare=False
    )

    @property
    def exists(self) -> bool:
        return bool(self.jobs)

    def counts(self) -> dict[str, int]:
        out = {name: 0 for name, _glyph, _word in STATES}
        for job in self.jobs:
            out[job.status] = out.get(job.status, 0) + 1
        return out

    def ordered(self) -> list[JobView]:
        """Running first, then the ones that just ended, newest first in a state."""
        version = (len(self.jobs), *((job.status, job.started) for job in self.jobs))
        cached = self._ordered_cache
        if cached is not None and cached[0] == version:
            return cached[1]
        ordered = sorted(self.jobs, key=lambda job: (STATE_ORDER.get(job.status, 9), -job.started))
        self._ordered_cache = (version, ordered)
        return ordered

    def job(self, job_id: str) -> JobView | None:
        return next((job for job in self.jobs if job.id == job_id), None)


# ---------------------------------------------------------------------------
# the page
# ---------------------------------------------------------------------------


@dataclass
class ShellBoard:
    """Roster of jobs on the left, the selected job's output on the right.

    Keys mirror the swarm board: ``↑↓`` select, ``⏎`` pin the output open,
    ``tab`` switch columns, ``f`` follow the tail, ``k`` stop the selected job,
    ``?`` keys, ``esc``/``left`` close.
    """

    view: ShellView = field(default_factory=ShellView)
    selected: int = 0
    focus: str = "roster"  # roster | output
    follow: bool = True
    scroll: int = 0
    open_job: str = ""
    help: bool = False
    now: float = 0.0

    # -- page --------------------------------------------------------------

    def render(self, width: int, height: int) -> list[str]:
        if width < MIN_COLS or height < MIN_ROWS:
            rows = self._too_small(width, height)
        elif not self.view.exists:
            rows = self._empty(width, height)
        else:
            rows = [self._header(width), self._rule(width), self._strip(width), self._rule(width)]
            body_h = max(0, height - len(rows) - 1)
            rows.extend(self._body(width, body_h))
            rows.append(self._footer(width))
        rows = self._fit(rows, height)
        if self.help:
            rows = self._overlay_help(rows, width, height)
        return [ansi.pad(ansi.clip(row, width), width) for row in rows]

    def _too_small(self, width: int, height: int) -> list[str]:
        t = theme.current()
        return self._centred(
            [
                f"{t.swarm.accent}❯ vx shell{ansi.RESET}",
                "",
                f"{t.dim_style}this page needs {MIN_COLS}x{MIN_ROWS}{ansi.RESET}",
                f"{t.dim_style}the terminal is {max(0, width)}x{max(0, height)}{ansi.RESET}",
            ],
            width,
            height,
        )

    def _empty(self, width: int, height: int) -> list[str]:
        t = theme.current()
        return self._centred(
            [
                f"{t.swarm.accent}❯{ansi.RESET} {t.swarm.accent}{ansi.BOLD}vx shell{ansi.RESET}",
                "",
                f"{t.hint_style}no background jobs in this session{ansi.RESET}",
                "",
                f"{t.dim_style}a command the model leaves running (a dev server,{ansi.RESET}",
                f"{t.dim_style}a build) shows up here with its live output.{ansi.RESET}",
                "",
                f"{t.dim_style}esc or left goes back{ansi.RESET}",
            ],
            width,
            height,
        )

    def _centred(self, lines: list[str], width: int, height: int) -> list[str]:
        top = max(0, (height - len(lines)) // 2)
        out = self._fit([""] * top + lines, height)
        centred = []
        for row in out:
            left = max(0, (width - ansi.width(row)) // 2)
            centred.append(" " * left + row)
        return [ansi.pad(ansi.clip(row, width), width) for row in centred]

    # -- bands -------------------------------------------------------------

    def _header(self, width: int) -> str:
        t = theme.current()
        counts = self.view.counts()
        left = f"{t.swarm.accent}❯{ansi.RESET} {t.swarm.accent}{ansi.BOLD}vx shell{ansi.RESET}"
        chips: list[str] = []
        for name, glyph, word in STATES:
            count = counts.get(name, 0)
            if not count:
                continue
            chips.append(
                f"{self._state_style(name)}{glyph}{ansi.RESET}"
                f"{t.dim_style} {count} {word}{ansi.RESET}"
            )
        joined = f"{t.dim_style}   {ansi.RESET}".join(chips)
        right = f"{t.dim_style}{len(self.view.jobs)} jobs{ansi.RESET}"
        for candidate in (f"{joined}   {right}" if joined else "", right):
            if candidate and ansi.width(left) + ansi.width(candidate) + 2 <= width:
                right = candidate
                break
        return ansi.clip(ansi.pad(left, max(1, width - ansi.width(right))) + right, width)

    def _rule(self, width: int) -> str:
        t = theme.current()
        return f"{t.divider_style}{ansi.repeat('─', max(0, width))}{ansi.RESET}"

    def _strip(self, width: int) -> str:
        """Where we are on the left; whether the output follows, on the right."""
        t = theme.current()
        where = f"{t.dim_style}{_short(self.view.cwd or '~', max(8, width // 2))}{ansi.RESET}"
        left = " " + where
        state = (
            f"{t.swarm.working}● live{ansi.RESET}"
            if self.follow
            else f"{t.swarm.waiting}‖ held{ansi.RESET}"
        )
        job = self._current()
        if job is not None and job.running:
            state = f"{t.swarm.accent}{spinner(self.now)}{ansi.RESET} " + state
        right = state
        if ansi.width(left) + ansi.width(right) + 1 <= width:
            return ansi.pad(left, width - ansi.width(right)) + right
        return ansi.clip(left, width)

    def _footer(self, width: int) -> str:
        t = theme.current()
        if self.open_job:
            keys = "esc back · ↑↓ job · tab roster · k kill · f follow"
        elif self.focus == "output":
            keys = "tab roster · ↑↓ scroll · f follow · k kill · ? keys"
        else:
            keys = "↑↓ select · ⏎ output · tab · k kill · f follow · ? keys · left close"
        hint = f"{t.dim_style}{ansi.ellipsis(keys, width)}{ansi.RESET}"
        if self.open_job:
            tag = f"{t.swarm.accent}{ansi.BOLD}>{self.open_job}{ansi.RESET}"
            if ansi.width(tag) + 2 < width:
                return ansi.pad(tag, width - ansi.width(hint)) + hint
        return ansi.pad(hint, width)

    # -- the body ----------------------------------------------------------

    def _body(self, width: int, height: int) -> list[str]:
        if height <= 0:
            return []
        if width >= 84:
            roster_w = self._roster_width(width)
            output_w = max(20, width - roster_w - 3)
            left = self._roster(roster_w, height)
            right = self._output(output_w, height)
            t = theme.current()
            rule = f"{t.divider_style}│{ansi.RESET}"
            return [
                ansi.pad(left[index] if index < len(left) else "", roster_w)
                + f" {rule} "
                + (right[index] if index < len(right) else "")
                for index in range(height)
            ]
        jobs = len(self.view.jobs)
        roster_h = min(jobs * 2, max(2, height // 2))
        roster = self._roster(width, roster_h, compact=True)
        rest = height - len(roster) - (1 if height - len(roster) > 2 else 0)
        rows = list(roster)
        if rest > 0:
            rows.append(self._rule(width))
        rows.extend(self._output(width, max(0, rest)))
        return rows[:height]

    def _roster_width(self, cols: int) -> int:
        return max(ROSTER_MIN, min(ROSTER_MAX, cols * 34 // 100))

    # -- roster ------------------------------------------------------------

    def _roster(self, width: int, height: int, *, compact: bool = False) -> list[str]:
        t = theme.current()
        jobs = self.view.ordered()
        if not jobs:
            return [f"{t.dim_style}  no jobs yet{ansi.RESET}"]
        lines: list[str] = []
        last_state = ""
        for position, job in enumerate(jobs):
            card = self._card(job, width, position == self.selected, compact=compact)
            addition: list[str] = []
            if not compact and job.status != last_state:
                if lines:
                    addition.append("")
                addition.append(self._group_head(job.status, jobs))
                last_state = job.status
            addition.extend(card)
            if len(lines) + len(addition) > height:
                remaining = len(jobs) - position
                marker = f"{t.dim_style}  +{remaining} more…{ansi.RESET}"
                if height - len(lines) >= 1:
                    lines.append(marker)
                elif len(lines) > 1:
                    lines[-1] = marker
                break
            lines.extend(addition)
        return lines[:height]

    def _group_head(self, status: str, jobs: list[JobView]) -> str:
        count = sum(1 for job in jobs if job.status == status)
        word = STATE_WORD.get(status, status)
        return f"{self._state_style(status)}{word.upper()} {count}{ansi.RESET}"

    def _card(self, job: JobView, width: int, chosen: bool, *, compact: bool) -> list[str]:
        """One row per job: the glyph says how it went, the right edge how long.

        ``● python · count defs per file    1.2s`` and a chevron: the right edge says
        the row opens, so the page teaches the same gesture the drawer answers.
        """
        t = theme.current()
        bar = f"{t.swarm.accent}▌{ansi.RESET}" if chosen else " "
        glyph, style = self._state_face(job)
        badge = f"{t.swarm.accent}+{job.unread}{ansi.RESET}  " if job.unread else ""
        meta = f"{badge}{t.dim_style}{_elapsed(job.secs(self.now))} ›{ansi.RESET}"
        lead = f"{bar} {style}{glyph}{ansi.RESET} "
        name = job.command or job.id
        room = max(6, width - ansi.width(lead) - ansi.width(meta) - 1)
        bold = ansi.BOLD if chosen else ""
        row = f"{lead}{t.hint_style}{bold}{ansi.ellipsis(name, room)}{ansi.RESET}"
        row = ansi.pad(row, max(1, width - ansi.width(meta)))
        return [ansi.clip(f"{row}{meta}", width)]

    def _state_face(self, job: JobView) -> tuple[str, str]:
        glyphs = {"running": "◈", "failed": "✕", "stopped": "■", "done": "○"}
        if job.running:
            frames = ("◇", "◈", "◆", "◈")
            pulse = frames[0 if theme.reduced_motion() else int(self.now * 3) % 4]
            return pulse, self._state_style("running")
        return glyphs.get(job.status, "·"), self._state_style(job.status)

    @staticmethod
    def _state_style(status: str) -> str:
        palette = theme.current().swarm
        return {
            "running": palette.working,
            "failed": palette.fail,
            "stopped": palette.killed,
            "done": palette.ok,
        }.get(status, palette.waiting)

    # -- output column -----------------------------------------------------

    def _current(self) -> JobView | None:
        if self.open_job:
            job = self.view.job(self.open_job)
            if job is not None:
                return job
        ordered = self.view.ordered()
        if not ordered:
            return None
        return ordered[min(self.selected, len(ordered) - 1)]

    def _output(self, width: int, height: int) -> list[str]:
        t = theme.current()
        if height <= 0:
            return []
        job = self._current()
        if job is not None and job.trace:
            return self._trace_output(job, width, height)
        rows: list[str] = [self._panel_head(width, job)]
        height -= 1
        if job is None or height <= 0:
            return rows
        lines = job.lines
        if not lines:
            rows.append(f"{t.dim_style}  no output yet{ansi.RESET}")
            return rows
        room = max(0, height)
        first = (
            max(0, len(lines) - room)
            if self.follow
            else max(0, min(self.scroll, len(lines) - room))
        )
        shown = list(lines[first : first + room])
        while len(shown) < room:
            shown.append("")
        rows.extend(
            f" {t.statusline_style if index < len(shown) - 1 else t.hint_style}"
            f"{ansi.ellipsis(line, max(1, width - 1))}{ansi.RESET}"
            for index, line in enumerate(shown)
        )
        return rows[: height + 1]

    def _trace_output(self, job: JobView, width: int, height: int) -> list[str]:
        """A run composes its trace; a command prints its tail. See ``trace.render``."""
        from ctx.code.tui.shell import trace as trace_view

        return trace_view.render(
            job.trace,
            width=width,
            height=height,
            elapsed=job.secs(self.now),
            names=trace_view.names_in(job.trace),
            status=job.status,
            follow=self.follow,
            scroll=self.scroll,
        )

    def _panel_head(self, width: int, job: JobView | None) -> str:
        t = theme.current()
        title = f"{t.swarm.accent}▾{ansi.RESET} {t.swarm.accent}{ansi.BOLD}OUTPUT{ansi.DIM_OFF}"
        if job is None:
            return ansi.clip(title, width)
        right = f"{t.dim_style}{job.id} · {job.state_word()} · {job.lines_total} lines{ansi.RESET}"
        if ansi.width(title) + ansi.width(right) + 1 <= width:
            return ansi.pad(title, width - ansi.width(right)) + right
        return ansi.clip(title + " " + right, width)

    # -- keys --------------------------------------------------------------

    def key(self, name: str) -> str:
        """Handle one key: ``close``, ``redraw``, a job id to kill, or ``ignore``."""
        ordered = self.view.ordered()
        if name in ("left", "esc", "q"):
            if self.open_job:
                self.open_job = ""
                return "redraw"
            if self.help:
                self.help = False
                return "redraw"
            return "close"
        if name == "?":
            self.help = not self.help
            return "redraw"
        if name == "tab":
            self.focus = "output" if self.focus == "roster" else "roster"
            return "redraw"
        if name in ("up", "down", "k", "j"):
            delta = -1 if name in ("up", "k") else 1
            if self.focus == "roster" or self.open_job:
                if ordered:
                    self.selected = max(0, min(len(ordered) - 1, self.selected + delta))
            elif delta < 0:
                self.follow = False
                self.scroll = max(0, self.scroll - 1)
            else:
                self.scroll += 1
            return "redraw"
        if name in ("enter", "o"):
            if ordered:
                job = ordered[min(self.selected, len(ordered) - 1)]
                self.open_job = job.id
                self.focus = "roster"
                # A terminal is a drawer over the frame; the page hands it the job,
                # so ⏎ opens one run exactly as a click does.
                return f"open:{job.id}"
            return "redraw"
        if name == "f":
            self.follow = not self.follow
            if self.follow:
                self.scroll = 0
            return "redraw"
        if name in ("K", "ctrl+x"):
            job = self._current()
            if job is not None and job.running:
                return job.id
        return "ignore"

    # -- help --------------------------------------------------------------

    def _overlay_help(self, rows: list[str], width: int, height: int) -> list[str]:
        t = theme.current()
        lines = [
            f"{t.tag_style}{ansi.BOLD}keys{ansi.RESET}",
            "",
            f"{t.hint_style}↑ ↓{ansi.RESET}   move the selection",
            f"{t.hint_style}⏎{ansi.RESET}     open the job's output",
            f"{t.hint_style}esc{ansi.RESET}   back, then close the page",
            f"{t.hint_style}tab{ansi.RESET}   switch between roster and output",
            f"{t.hint_style}f{ansi.RESET}     follow the tail",
            f"{t.hint_style}k{ansi.RESET}     stop the selected job",
            f"{t.hint_style}left{ansi.RESET}  close",
        ]
        box_w = min(width - 6, max(34, *(ansi.width(line) + 6 for line in lines)))
        box_h = len(lines) + 2
        top = max(0, (height - box_h) // 2)
        left = max(0, (width - box_w) // 2)
        out = list(rows)
        for index in range(box_h):
            if not 0 <= top + index < len(out):
                continue
            if index == 0:
                box = f"{t.divider_style}╭{ansi.repeat('─', box_w - 2)}╮{ansi.RESET}"
            elif index == box_h - 1:
                box = f"{t.divider_style}╰{ansi.repeat('─', box_w - 2)}╯{ansi.RESET}"
            else:
                box = (
                    f"{t.divider_style}│{ansi.RESET} "
                    + ansi.pad(lines[index - 1], box_w - 4)
                    + f" {t.divider_style}│{ansi.RESET}"
                )
            base = ansi.clip(out[top + index], left)
            out[top + index] = ansi.pad(base, left) + box + " " * max(0, width - left - box_w)
        return out

    @staticmethod
    def _fit(rows: list[str], height: int) -> list[str]:
        out = list(rows[:height])
        while len(out) < height:
            out.append("")
        return out


#: Job -> the tuple of its tail lines, keyed by job id and refreshed only when
#: the job has appended. The shell page redraws at ticker speed, and copying
#: the last 2,000 lines of every job per frame was pure refuse.
_LINES_CACHE: dict[int, tuple[Any, int, int, str, tuple[str, ...]]] = {}


def _tail_lines(job: Any) -> tuple[str, ...]:
    key = id(job)
    total = job.total
    lines = getattr(job, "lines", ())
    count = len(lines)
    last = lines[-1] if count else ""
    cached = _LINES_CACHE.get(key)
    if (
        cached is not None
        and cached[0] is job
        and cached[1] == total
        and cached[2] == count
        and cached[3] == last
    ):
        return cached[4]
    tail = tuple(job.tail(2000))
    if len(_LINES_CACHE) >= 64:
        _LINES_CACHE.clear()
    _LINES_CACHE[key] = (job, total, count, last, tail)
    return tail


def snapshot_from_registry(registry: Any = None, *, cwd: str = "") -> ShellView:
    """Read the live job registry into the page's own shape.

    Imported lazily so rendering a page never needs the job machinery. Job
    clocks are monotonic seconds; the page only ever compares them to each
    other, so it keeps them as they are.
    """
    if registry is None:
        from ctx.code.jobs import REGISTRY

        registry = REGISTRY
    jobs: list[JobView] = []
    for job in registry.all():
        jobs.append(
            JobView(
                id=job.id,
                command=job.command,
                status=job.status,
                started=getattr(job, "started", 0.0),
                ended=getattr(job, "ended", None),
                exit_code=job.exit_code,
                lines_total=job.total,
                lines=_tail_lines(job),
                unread=job.unread(),
                owner=job.owner,
                log_path=str(job.log_path or ""),
                waiting_for_input=job.asked_for_input or "",
                trace=getattr(job, "trace", ()) or (),
            )
        )
    return ShellView(jobs=jobs, cwd=cwd)


__all__ = [
    "MIN_COLS",
    "MIN_ROWS",
    "JobView",
    "ShellBoard",
    "ShellPage",
    "ShellView",
    "snapshot_from_registry",
]
