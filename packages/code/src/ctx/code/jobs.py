"""Background commands: a name to poll and a terminal to open.

The model starts one with ``bash(background=True)``, reads it by name with
``bash(action="status")`` and stops it with ``bash(action="kill")``. One ``Job``
object feeds every view -- the panel's terminal list, the drawer's output and
the model's poll -- so there is no second copy of a job's state to disagree
with.

A job is not a transcript row: a dev server runs for hours, and rows that age
the moment they land are history, not work in progress. The panel says it is
running; the drawer shows what it is saying.

Alongside the buffer every job also writes a log file, because a status reply is
a window onto a job and the model eventually needs the whole thing -- the same
reason agy keeps ``.system_generated/tasks/task-N.log`` per task.
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import tempfile
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ctx.code.notifications import (
    FINISHED,
    INPUT_REQUIRED,
    NOTICES,
    JobNotice,
    looks_like_a_prompt,
)
from ctx.code.tools.bash import (
    _IS_WINDOWS,
    _STREAM_LIMIT_BYTES,
    _get_env,
    _get_spawn_argv,
    _kill_process_tree,
    _sanitize_output,
    _wait_exit,
)

#: Lines kept per job. A dev server's whole life does not fit, and the tail is
#: what anyone reads; the model gets the same window the drawer draws.
MAX_LINES = 2000
#: Bytes kept per job's log file. A chatty build can emit gigabytes; the log
#: is for the model, not an archive, and the in-memory tail survives the cap.
MAX_LOG_BYTES = 8 * 1024 * 1024
#: How much a pipe reader takes per call: a chatty build should be a few
#: big reads, not thousands of 4 KB ones.
_READ_CHUNK_BYTES = 64 * 1024
#: How long a reader may go without producing a line after the command exited
#: before it is cancelled: a command that leaves a daemon behind holds its
#: pipes open forever, and the job is over either way. The clock restarts on
#: every line, so a slow reader that is still making progress is never cut off.
_DRAIN_GRACE_SECONDS = 0.3
#: Where a job's full output lands. One file per job, appended as it speaks.
LOG_DIR = Path(tempfile.gettempdir()) / "vx-jobs"


def _shell_code(code: int | None) -> int | None:
    """A signal death as the shell reports it: SIGKILL is 137, not -9."""
    if code is None:
        return None
    return 128 - code if code < 0 else code


@dataclass
class Job:
    """One command the session left running in the background."""

    id: str
    command: str
    proc: Any
    group: int | None
    owner: str = ""
    status: str = "running"  # running | done | failed | stopped
    started: float = field(default_factory=time.monotonic)
    ended: float | None = None
    exit_code: int | None = None
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=MAX_LINES))
    #: How many lines have ever been appended, and how many the model has read.
    #: Absolute counters, because the buffer drops the oldest lines.
    total: int = 0
    cursor: int = 0
    #: The tail of whichever stream is mid-line, per stream, so a partial write
    #: is completed rather than printed twice.
    partial: dict[str, str] = field(default_factory=dict)
    #: Where the full output goes, and the handle writing it.
    log_path: Path | None = None
    _log: Any = None
    #: Bytes written to the log, and whether MAX_LOG_BYTES stopped it.
    _log_bytes: int = 0
    log_capped: bool = False
    #: Set once the output appears to be waiting for user input.
    asked_for_input: str | None = None
    #: The raw tail used to recognize prompts that may not end with a newline.
    _recent: str = ""
    #: Set on every write or status change; ``wait_for`` sleeps on this
    #: instead of polling, so a waiter wakes the moment there is something.
    updated: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    #: Set once nothing can append another line: every pipe reader has finished
    #: or been cancelled and the last unterminated line is flushed. ``status``
    #: never leaves ``running`` before this, so a job that reads as finished
    #: has its final output already in ``lines`` and its log.
    drained: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    #: Set only when the job reaches a terminal status; promotion waits here.
    settled: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    #: True from the moment a kill starts: the job is still running, but it is
    #: on its way out, so it takes no more input and posts no finished notice.
    _stopping: bool = field(default=False, repr=False)
    #: Lines ever written per stream, so a status reply can lead with counts
    #: and let the model decide whether to read the payload at all.
    stdout_lines: int = 0
    stderr_lines: int = 0
    #: How a job with no process of its own is stopped -- a ``run_python`` trace running
    #: on this event loop takes a cooperative abort, never a signal.
    stop_hook: Callable[[], None] | None = field(default=None, repr=False)
    #: True for a row that is only there to be watched: a foreground run or a
    #: ``run_python`` trace is not a task the model polls, so it posts no notices.
    transient: bool = False
    #: The same stream as ``lines``, but typed (``meta``/``code``/``out``/``call``/``ret``/
    #: ``result``/``status``), so a view can compose it instead of printing a grey tail.
    #: Empty for a real command: its output has no structure beyond stdout and stderr.
    trace: list[tuple[str, str]] = field(default_factory=list, repr=False)

    # -- what every view asks ------------------------------------------------

    def elapsed(self) -> float:
        return (self.ended if self.ended is not None else time.monotonic()) - self.started

    def label(self) -> str:
        """``12s`` while it runs, ``137 · 12s`` once it is over."""
        seconds = f"{self.elapsed():.0f}s"
        if self.status in ("failed", "stopped"):
            return f"{self.exit_code if self.exit_code is not None else 1} · {seconds}"
        return seconds

    def state_text(self) -> str:
        seconds = f"{self.elapsed():.0f}s"
        if self.status == "running":
            return f"running · {seconds}"
        if self.status == "done":
            return f"exited 0 · {seconds}"
        return f"exit {self.exit_code} · {seconds}"

    def status_word(self) -> str:
        """The status a tool reply prints, in agy's vocabulary."""
        return {
            "running": "RUNNING",
            "done": "COMPLETED",
            "failed": "FAILED",
            "stopped": "STOPPED",
        }.get(self.status, self.status.upper())

    def head(self, count: int) -> list[str]:
        """The first lines ever written, for the head/tail elision."""
        return list(self.lines)[:count]

    def tail(self, count: int) -> list[str]:
        if count <= 0:
            return []
        return list(self.lines)[-count:]

    def unread(self) -> int:
        return max(0, self.total - self.cursor)

    def take_unread(self) -> list[str]:
        """The lines the model has not seen yet, and move its cursor past them."""
        pending = min(self.unread(), len(self.lines))
        chunk = list(self.lines)[-pending:] if pending else []
        self.cursor = self.total
        return chunk

    # -- writing ------------------------------------------------------------

    def _log_write(self, text: str) -> None:
        if self._log is None or not text or self.log_capped:
            return
        with contextlib.suppress(Exception):
            size = len(text.encode("utf-8", "replace"))
            room = MAX_LOG_BYTES - self._log_bytes
            if size > room:
                if room > 0:
                    kept = text.encode("utf-8", "replace")[:room]
                    self._log.write(kept.decode("utf-8", "ignore"))
                self._log.write(
                    f"\n[vx] log capped at {MAX_LOG_BYTES // (1024 * 1024)} MB; "
                    "later output stays in the in-memory tail and job status.\n"
                )
                self.log_capped = True
            else:
                self._log.write(text)
                self._log_bytes += size
            self._log.flush()

    def write(self, stream: str, text: str) -> None:
        """Append what a stream said, completing any line it left half-written."""
        if not text:
            return
        self._log_write(text)
        buf = self.partial.get(stream, "") + text
        parts = buf.split("\n")
        partial = parts.pop()
        for line in parts:
            self.lines.append(line.rstrip("\r"))
            self.total += 1
        if parts:
            if stream == "err":
                self.stderr_lines += len(parts)
            else:
                self.stdout_lines += len(parts)
        self.partial[stream] = partial
        self._recent = (self._recent + text)[-400:]
        self._note_input_request()
        self.updated.set()

    def _note_input_request(self) -> None:
        """One model notice when the job's output turns into a question."""
        if self.status != "running" or self._stopping or self.asked_for_input is not None:
            return
        if self.transient:
            # A foreground run is not a task: a prompt in its output is not news
            # the model can act on, because nothing can be fed to it.
            return
        hint = looks_like_a_prompt(self._recent)
        if hint is None:
            return
        self.asked_for_input = hint
        NOTICES.post(
            JobNotice(
                kind=INPUT_REQUIRED,
                job_id=self.id,
                text=(
                    f"Task {self.id} is waiting for input: {hint}\n"
                    f'bash(action="send_input", task_id="{self.id}", command="...") '
                    "sends the response; action=kill stops it."
                ),
            )
        )

    def flush(self) -> None:
        """Keep a last line that never got its newline."""
        for stream, partial in list(self.partial.items()):
            if partial.strip():
                self.lines.append(partial.rstrip("\r"))
                self.total += 1
                if stream == "err":
                    self.stderr_lines += 1
                else:
                    self.stdout_lines += 1
            self.partial[stream] = ""
        self.updated.set()

    def note(self, text: str) -> None:
        self.lines.append(text)
        self.total += 1
        self._log_write(text + "\n")
        self.updated.set()

    def open_log(self, path: Path) -> None:
        self.log_path = path
        with contextlib.suppress(Exception):
            path.parent.mkdir(parents=True, exist_ok=True)
            self._log = path.open("w", encoding="utf-8", errors="replace")

    def close_log(self) -> None:
        if self._log is not None:
            with contextlib.suppress(Exception):
                self._log.close()
            self._log = None

    # -- input --------------------------------------------------------------

    def can_take_input(self) -> bool:
        return (
            self.status == "running"
            and not self._stopping
            and getattr(self.proc, "stdin", None) is not None
        )

    def send_input(self, text: str) -> bool:
        """Write raw keystrokes to a running command's stdin. True if written."""
        if not self.can_take_input():
            return False
        if not text.endswith("\n"):
            text += "\n"
        try:
            self.proc.stdin.write(text.encode())
            self.note(f"[vx] input sent: {text.rstrip()}")
            return True
        except Exception:  # noqa: BLE001
            return False


class JobRegistry:
    """Every background command this session started."""

    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self._next = 0
        self._watchers: dict[str, asyncio.Task[None]] = {}
        self._readers: dict[str, list[asyncio.Task[None]]] = {}

    # -- reads ---------------------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id.strip())

    def all(self) -> list[Job]:
        return list(self.jobs.values())

    def running(self) -> list[Job]:
        return [job for job in self.jobs.values() if job.status == "running"]

    def latest_running(self) -> Job | None:
        running = [job for job in self.running() if not job.transient]
        return running[-1] if running else None

    def new_id(self) -> str:
        self._next += 1
        return f"j{self._next}"

    # -- lifecycle -----------------------------------------------------------

    async def start(
        self,
        command: str,
        owner: str = "",
        *,
        cwd: Path | str | None = None,
        env: dict[str, str] | None = None,
    ) -> Job | None:
        """Spawn ``command`` as a job. None when the shell could not be found.

        ``env``/``cwd`` let the caller hand the job the persistent session's
        state, so a background build sees the same venv, exports and
        directory as the commands before it.
        """
        job_id = self.new_id()
        argv = _get_spawn_argv(command)
        spawn_kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "stdin": asyncio.subprocess.PIPE,
            "env": env if env is not None else _get_env(),
            "cwd": str(cwd) if cwd else None,
            "start_new_session": not _IS_WINDOWS,
            "limit": _STREAM_LIMIT_BYTES,
        }
        if argv is None:
            # No POSIX shell found (Windows without Git Bash): cmd.exe is the
            # platform shell the foreground fallback already uses, rather
            # than failing every background task outright. A process that
            # cannot spawn at all raises; the caller sees the error.
            proc = await asyncio.create_subprocess_shell(command, **spawn_kwargs)
        else:
            proc = await asyncio.create_subprocess_exec(*argv, **spawn_kwargs)
        job = Job(
            id=job_id,
            command=command,
            proc=proc,
            group=None if _IS_WINDOWS else proc.pid,
            owner=owner,
        )
        job.open_log(LOG_DIR / f"{job_id}.log")
        self.jobs[job_id] = job
        self._watchers[job_id] = asyncio.create_task(self._watch(job))
        return job

    async def _watch(self, job: Job) -> None:
        readers = [
            asyncio.create_task(self._read(job, "out", job.proc.stdout)),
            asyncio.create_task(self._read(job, "err", job.proc.stderr)),
        ]
        self._readers[job.id] = readers
        try:
            # Not proc.wait(): that also waits for pipe EOF, which a command that
            # leaves a daemon behind ("npm run dev &") never delivers. Same trap
            # as bash.py's _wait_exit.
            await _wait_exit(job.proc)
        except asyncio.CancelledError:
            for reader in readers:
                reader.cancel()
            raise
        except Exception:  # noqa: BLE001 - a broken watcher must not strand the job
            # Nobody else will ever settle this job, so it ends here: drained,
            # failed, and with the exit code the process was able to report.
            job.exit_code = _shell_code(getattr(job.proc, "returncode", None)) or 1
        await self._finish(job)

    async def _drain(self, job: Job, readers: list[asyncio.Task[None]]) -> None:
        """Let the readers finish, then close the buffer for good.

        The exit is not the end of the output: the pipe still holds what the
        process wrote in its last moments, and a child it left behind can hold
        that pipe open forever. So the readers get a grace period that restarts
        every time a line lands, and are cancelled only once the output has
        stopped moving. Either way nothing can write after this returns.
        """
        pending = [reader for reader in readers if not reader.done()]
        while pending:
            seen = job.total
            _done, pending = await asyncio.wait(pending, timeout=_DRAIN_GRACE_SECONDS)
            if pending and job.total == seen:
                break
        for reader in pending:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader
        for reader in readers:
            if reader.done() and not reader.cancelled():
                # Retrieve the exception so a dead reader does not log
                # "never retrieved"; the job's exit code still stands.
                reader.exception()
        job.flush()
        job.drained.set()

    async def _finish(self, job: Job) -> None:
        """Drain the job, close its log, then publish how it ended.

        Order matters: ``status`` and ``settled`` are what every other view
        waits on, so they change only after the tail is final. A status reply,
        a promotion and ``tail()`` that see a finished job see all its output.
        """
        if job.settled.is_set():
            return
        await self._drain(job, list(self._readers.pop(job.id, ())))
        if job.exit_code is None:
            job.exit_code = _shell_code(getattr(job.proc, "returncode", None))
        job.ended = job.ended or time.monotonic()
        if job._stopping:
            # The terminal line goes in before the status does: once the job
            # reads as stopped, no line may be added to it.
            job.note(f"[vx] {job.id} terminated · exit {job.exit_code}")
            job.status = "stopped"
        else:
            job.status = "done" if getattr(job.proc, "returncode", None) == 0 else "failed"
            if not job.transient:
                NOTICES.post(
                    JobNotice(
                        kind=FINISHED,
                        job_id=job.id,
                        text=(
                            f"Task {job.id} finished with status {job.status_word()} "
                            f"(exit {job.exit_code}) after {job.elapsed():.0f}s: {job.command}\n"
                            f"Log: {job.log_path}\n" + "\n".join(job.tail(20))
                        ).rstrip(),
                    )
                )
        # The footer is for the log file: a status reply is about the command's
        # own output, not about vx narrating its bookkeeping.
        job._log_write(f"\n[vx] {job.id} {job.status} · exit {job.exit_code}\n")
        job.close_log()
        job.settled.set()
        job.updated.set()

    async def _read(self, job: Job, stream: str, reader: Any) -> None:
        if reader is None:
            return
        # ``read`` rather than ``readline``: a prompt is a line that never gets
        # its newline, and that is exactly the line the input-needed notice is
        # about. Decoding is incremental so a split multibyte character is not
        # turned into a replacement glyph mid-stream.
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            try:
                chunk = await reader.read(_READ_CHUNK_BYTES)
            except (asyncio.LimitOverrunError, ValueError):
                chunk = await reader.read(1 << 16)
            if not chunk:
                tail = decoder.decode(b"", True)
                if tail:
                    job.write(stream, _sanitize_output(tail))
                return
            job.write(stream, _sanitize_output(decoder.decode(chunk)))

    async def kill(self, job: Job) -> None:
        """Stop a job's whole process group and record how it went."""
        if job.status != "running":
            return
        # Still "running" and still drained-in-progress: whatever the dying
        # command already wrote reaches the buffer before anyone can read the
        # job as stopped.
        job._stopping = True
        # A job with no process of its own (a ``run_python`` trace) stops through its
        # hook: the page's `k` has to reach the interpreter, not a signal.
        if job.stop_hook is not None:
            job.stop_hook()
        job.note("[vx] stopped" if job.proc is None else "[vx] sent SIGTERM to the process group")
        with contextlib.suppress(Exception):
            # Best effort, like the helper itself: a process handle that is
            # already gone must not leave the job running with nobody to stop
            # it a second time.
            await _kill_process_tree(job.proc, job.group)
        if job.exit_code is None:
            job.exit_code = _shell_code(getattr(job.proc, "returncode", None)) or 143
        with contextlib.suppress(Exception):
            await self._settle(job)
        await self._finish(job)

    async def _settle(self, job: Job) -> None:
        """Give the watcher a moment to record the exit it is about to see."""
        watcher = self._watchers.get(job.id)
        if watcher is not None and not watcher.done():
            with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                await asyncio.wait_for(asyncio.shield(watcher), 2.0)

    async def kill_all(self) -> None:
        """Nothing outlives the session: no orphaned servers, no stray builds."""
        for job in self.running():
            await self.kill(job)

    async def wait_for(self, job: Job, seconds: float) -> bool:
        """Block until the job says something new or stops; True when it did.

        Sleeps on the job's event rather than polling: a waiter wakes on the
        write that produced the output, not on the next tick. New output can
        arrive long before the job is over, so this is a progress wait, not a
        completion one; a stop is only reported once the tail is final.
        """
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            if job.unread() or job.status != "running":
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            job.updated.clear()
            # Re-check after clearing: a write between the check and the
            # clear would otherwise be lost until the next write.
            if job.unread() or job.status != "running":
                return True
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(job.updated.wait(), remaining)

    async def wait_settled(self, job: Job, seconds: float) -> bool:
        """Block until the job is over and its output drained; False on timeout."""
        if job.status != "running":
            return True
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(job.settled.wait(), max(0.0, seconds))
        return job.status != "running"

    def forget(self, job: Job) -> None:
        """Remove a finished task after its output has been delivered."""
        if job.status != "running":
            self.jobs.pop(job.id, None)
            self._watchers.pop(job.id, None)
            self._readers.pop(job.id, None)


#: One registry per process: the panel, the drawer and the tool all read it.
REGISTRY = JobRegistry()
