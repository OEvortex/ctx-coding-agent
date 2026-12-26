"""A ``run_python`` call published as a live job, so the session's views can watch it.

The run is not a subprocess: it is the sandbox interpreter on this event loop. Publishing
it into the job registry is what gives it a row in the sidebar, a line in the shell page
and a drawer — the live view of what the model's code is doing, written as it happens: the
program, the output it prints, every tool call it makes, and finally the exact text the
model reads back.

Nothing here imports the TUI. The tool feeds a :class:`RunTrace`, and the pages read the
registry they already read.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable
from typing import Any

from ctx.code.jobs import REGISTRY, Job, _shell_code

#: The gutter the program is printed with, so its lines read as a cell rather than output.
GUTTER = " │ "

#: Finished traces kept in the roster. A session that runs fifty programs should not push
#: its background commands off the page with them.
KEEP_FINISHED = 10

#: The same budget for finished foreground commands: they are the page's history, not tasks.
KEEP_FOREGROUND = 10

#: The owner a foreground ``bash`` row carries; background jobs leave theirs empty.
FOREGROUND_OWNER = "bash"


def _prune_owner(owner: str, keep: int) -> None:
    """Forget the oldest finished rows of one owner, newest kept."""
    finished = [job for job in REGISTRY.all() if job.owner == owner and job.status != "running"]
    for job in finished[:-keep] if len(finished) > keep else ():
        REGISTRY.forget(job)


class ForegroundRun:
    """A foreground ``bash`` run as a transient job, so the shell page can watch it.

    The command is not a background task: nothing can be polled through it, fed to it
    or signalled, so its row is display only. Stopping it from the page goes through
    the run's own cancel event.
    """

    def __init__(self, command: str, cancel_event: asyncio.Event | None = None) -> None:
        job_id = REGISTRY.new_id()
        self.job = Job(
            id=job_id,
            command=command,
            proc=None,
            group=None,
            owner=FOREGROUND_OWNER,
            transient=True,
        )
        # Nothing here can be signalled: the page's `k` aborts the run through the
        # same event the turn's cancel uses.
        self.job.stop_hook = cancel_event.set if cancel_event is not None else None
        REGISTRY.jobs[job_id] = self.job
        _prune_owner(FOREGROUND_OWNER, KEEP_FOREGROUND)

    def feed(self, text: str) -> None:
        self.job.write("out", text)

    def finish(self, exit_code: int | None, *, cancelled: bool = False) -> None:
        """Close the row. A row the page already stopped keeps its own ending."""
        job = self.job
        job.flush()
        if job.status != "running":
            return
        with contextlib.suppress(Exception):
            job.exit_code = _shell_code(exit_code)
        job.status = "stopped" if cancelled else ("done" if job.exit_code == 0 else "failed")
        if cancelled and job.exit_code is None:
            job.exit_code = 143
        job.ended = time.monotonic()
        job.drained.set()
        job.settled.set()
        _prune_owner(FOREGROUND_OWNER, KEEP_FOREGROUND)


def _short(text: str, width: int = 96) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= width else flat[: width - 1] + "…"


class RunTrace:
    """One call's live trace: a job, plus the lines the run reports into it."""

    def __init__(self, label: str, code: str, cell: int) -> None:
        self._stop: Callable[[], None] | None = None
        job_id = REGISTRY.new_id()
        self.job = Job(
            id=job_id,
            command=f"python · {_short(label, 60)}" if label else "python",
            proc=None,
            group=None,
            owner="run_python",
        )
        # A job with no process of its own stops through this hook: the page's `k` has
        # to reach the interpreter rather than a signal.
        self.job.stop_hook = self.stop
        REGISTRY.jobs[job_id] = self.job
        self._prune()
        self._cell = cell
        self._lines = len([line for line in code.splitlines() if line.strip()])
        self._say("meta", f"▸ c{cell} · {label or 'python'} · {self._lines} lines")
        for number, line in enumerate(code.splitlines(), 1):
            self._say("code", line, f"{number:>3}{GUTTER}{line}")

    @staticmethod
    def _prune() -> None:
        """Forget the oldest finished traces, so the roster stays about work in flight."""
        _prune_owner("run_python", KEEP_FINISHED)

    # -- what the tool calls ---------------------------------------------------

    def _say(self, kind: str, text: str, rendered: str | None = None) -> None:
        """Append one line to both the plain buffer and the typed trace."""
        self.job.trace.append((kind, text))
        self.job.note(rendered if rendered is not None else text)

    def on_stop(self, stop: Callable[[], None]) -> None:
        """Register what actually stops the run (a sandbox abort, a cancel event)."""
        self._stop = stop

    def stop(self) -> None:
        self._say("status", "✋ stop requested")
        if self._stop is not None:
            self._stop()

    def printed(self, text: str) -> None:
        """The sandbox's write hook: guest output arrives here as it is printed."""
        for line in text.splitlines():
            if line.strip():
                self.job.trace.append(("out", line))
        self.job.write("out", text)

    def tool_call(self, name: str, arguments: dict[str, Any]) -> None:
        rendered = ", ".join(f"{key}={_short(str(value), 40)}" for key, value in arguments.items())
        self._say("call", f"→ {name}({_short(rendered, 120)})")
        self._pending = (name, time.monotonic())

    def tool_done(self, name: str, chars: int, ok: bool = True) -> None:
        pending = getattr(self, "_pending", None)
        ms = int((time.monotonic() - pending[1]) * 1000) if pending and pending[0] == name else 0
        mark = "←" if ok else "✗"
        self._say("ret", f"{mark} {name} · {chars} chars · {ms} ms")

    def result(self, text: str) -> None:
        """The exact text the model is about to read, so the view shows what it sees."""
        # The plain buffer (the drawer's tail) needs the divider; the typed trace does
        # not, because its renderer labels the section.
        self.job.note("── result (what the model sees) ──")
        if text:
            for line in text.splitlines():
                self.job.trace.append(("result", line))
            self.job.write("out", text if text.endswith("\n") else text + "\n")

    def finish(self, status: str, chars: int = 0, note: str = "") -> None:
        """Close the trace. A run the page already stopped keeps its own ending."""
        job = self.job
        job.flush()
        if job.status != "running":
            return
        job.exit_code = 0 if status == "done" else 1
        job.status = status
        job.ended = time.monotonic()
        summary = f"{chars} chars" if chars else "no result"
        self._say(
            "status", f"✓ c{self._cell} {status} · {summary}" + (f" · {note}" if note else "")
        )
        job.drained.set()
        job.settled.set()
        self._prune()


__all__ = ["FOREGROUND_OWNER", "GUTTER", "KEEP_FOREGROUND", "ForegroundRun", "RunTrace"]
