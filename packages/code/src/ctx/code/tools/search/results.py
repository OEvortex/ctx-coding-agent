"""What a search returns: one hit, one outcome, one run of the backend."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from .shared import _EXIT_POLL_MIN_SECONDS, _EXIT_POLL_SECONDS, MAX_OUTPUT_BYTES, TIMEOUT_SECONDS

_IS_WINDOWS = sys.platform == "win32"


@dataclass
class Hit:
    path: str
    line: int = 0
    text: str = ""


@dataclass
class Outcome:
    """What one rung of the ladder managed to find."""

    hits: list[Hit] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    backend: str = ""
    #: Hits the rung produced, before the cap: `+N more` needs the real number.
    total: int = 0
    scanned: int = 0
    truncated: bool = False
    counts: dict[str, int] = field(default_factory=dict)
    error: str = ""
    timed_out: bool = False
    #: The backend produced more than MAX_OUTPUT_BYTES and was killed: what is
    #: here is real, just incomplete.
    byte_capped: bool = False
    #: ``total`` is a lower bound (work stopped before the end), rendered ``N+``.
    total_at_least: bool = False

    def empty(self) -> bool:
        return not self.hits and not self.files


@dataclass
class Run:
    """One child process, and why it stopped."""

    out: bytes = b""
    err: str = ""
    code: int = 0
    timed_out: bool = False
    #: The byte cap stopped it before the deadline, so a non-zero exit is ours.
    capped: bool = False

    @property
    def failed(self) -> bool:
        return self.timed_out or self.code not in (0, 1)


async def _run(argv: list[str], cwd: Path, timeout: float = TIMEOUT_SECONDS) -> Run:
    """Run one backend, bounded in time and bytes.

    The exit code is polled rather than awaited with `communicate()`: a backend
    that spawns a child which inherits the pipe would otherwise hold the call
    open for the whole timeout after the answer was already complete.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=not _IS_WINDOWS,
        )
    except (FileNotFoundError, PermissionError, OSError) as exc:
        return Run(err=str(exc), code=127)

    chunks: list[bytes] = []
    size = 0
    capped = False

    async def drain() -> None:
        nonlocal size, capped
        assert proc.stdout is not None
        while True:
            try:
                chunk = await proc.stdout.read(1 << 16)
            except (asyncio.LimitOverrunError, ValueError):
                continue
            if not chunk:
                return
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_OUTPUT_BYTES:
                # Returning here left the backend writing into a pipe nobody
                # read, so it blocked until the deadline and the rung answered
                # "timed out" with no hits -- losing 8 MB of real matches.
                capped = True
                await _kill(proc)
                return

    async def drain_err() -> str:
        assert proc.stderr is not None
        try:
            data = await asyncio.wait_for(proc.stderr.read(8192), timeout)
        except (TimeoutError, asyncio.LimitOverrunError, ValueError):
            return ""
        return data.decode("utf-8", "replace")

    reader = asyncio.create_task(drain())
    err_reader = asyncio.create_task(drain_err())

    timed_out = False
    deadline = time.monotonic() + timeout
    delay = _EXIT_POLL_MIN_SECONDS
    while proc.returncode is None:
        if time.monotonic() >= deadline:
            timed_out = True
            await _kill(proc)
            break
        await asyncio.sleep(delay)
        delay = min(delay * 2, _EXIT_POLL_SECONDS)

    with_grace = 0.3
    for task in (reader, err_reader):
        try:
            await asyncio.wait_for(asyncio.shield(task), with_grace)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()

    err_text = ""
    if err_reader.done():
        with suppress(Exception):
            err_text = err_reader.result()
    return Run(
        out=b"".join(chunks),
        err=err_text,
        code=proc.returncode if proc.returncode is not None else -1,
        timed_out=timed_out,
        capped=capped,
    )


async def _kill(proc: asyncio.subprocess.Process) -> None:
    """Kill the whole group: a backend may have children of its own."""
    if proc.returncode is not None:
        return
    try:
        if _IS_WINDOWS:
            done = await asyncio.to_thread(
                subprocess.run,
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                timeout=5,
            )
            if done.returncode == 0:
                return
        else:
            os.killpg(proc.pid, 9)
            return
    except (ProcessLookupError, PermissionError, OSError, subprocess.SubprocessError):
        pass
    with suppress(ProcessLookupError, OSError):
        proc.kill()


def _text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


def _whole_lines(text: str, capped: bool) -> str:
    """Drop the half-written last line a killed backend left behind."""
    if not capped:
        return text
    end = text.rfind("\n")
    return text[: end + 1] if end >= 0 else ""
