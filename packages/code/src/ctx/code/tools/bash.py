"""Bash tool for vx — run shell commands, and manage the ones still running.

Three ways to run something, none with a timeout:

* ``bash(command=..., wait_ms=N)`` — foreground for N ms, then a background task.
* ``bash(command=..., wait_ms=1)`` — returns the task almost at once.
* ``bash(command=..., wait_ms=0)`` — foreground until it exits, in the
  session's persistent shell (:mod:`ctx.agent.shell_session`), so ``cd``
  and exports carry into the next call. ``CTX_BASH_PERSISTENT=0`` opts
  back into a fresh process per call.

The background paths stay fresh processes per job: a long-running server
must outlive the turn that started it, which a busy persistent shell
cannot offer.

And four actions on those jobs, in agy's vocabulary: ``status``, ``list``,
``send_input``, ``kill``.
"""

import asyncio
import contextlib
import locale
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ctx.agent.shell_session import ShellSession, find_shell, msys_to_native
from ctx.agent.tools.base import BaseTool
from ctx.code.notifications import FINISHED, NOTICES, drain_text
from ctx.code.tools.grammars import constrained
from ctx.code.tools.reduce import note, recall_needed, reduce_detail
from ctx.protocol.types import ToolResult
from ctx.term.escapes import Escape

DEFAULT_WAIT_MS = 30_000
MAX_OUTPUT_BYTES = 50 * 1024
MAX_OUTPUT_LINES = 2000
_SUBPROCESS_DRAIN_TIMEOUT_SECONDS = 1.0
#: How long to keep reading after the command itself has exited. A daemon left
#: in the background inherits the pipe and never closes it; waiting for that is
#: waiting for a command the user already finished.
_PIPE_GRACE_SECONDS = 0.4
#: A single line can be a minified blob or a base64 image, so the reader's line
#: limit has to be well past the default 64 KiB.
_STREAM_LIMIT_BYTES = 8 * 1024 * 1024
#: How often to look for the child's exit. Cheap, and it does not depend on the
#: pipes, which is the whole point. The poll starts fast and backs off: a
#: handful of running jobs at a 5 ms cap is a negligible wakeup rate, and the
#: exit is seen within a few ms instead of half a 20 ms tick on average.
_EXIT_POLL_SECONDS = 0.005
_EXIT_POLL_MIN_SECONDS = 0.001

_IS_WINDOWS: bool = sys.platform == "win32"
_ANSI_ESCAPE_RE = re.compile(
    rf"{Escape.ESC}\[[0-9;]*[a-zA-Z]|{Escape.ESC}\][^{Escape.BEL}]*{Escape.BEL}|"
    rf"{Escape.ESC}[()][AB012]"
)


def _get_env() -> dict[str, str]:
    return {
        **os.environ,
        "CI": "true",
        "TERM": "xterm-256color",
        "FORCE_COLOR": "1",
        "CLICOLOR_FORCE": "1",
        "PY_COLORS": "1",
        "GIT_PAGER": "cat",
        "PAGER": "cat",
    }


def _get_shell() -> str | None:
    if _IS_WINDOWS:
        program_files = os.environ.get("PROGRAMFILES", "")
        program_files_x86 = os.environ.get("PROGRAMFILES(X86)", "")
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        paths = [
            os.path.join(program_files, "Git", "bin", "bash.exe"),
            os.path.join(program_files_x86, "Git", "bin", "bash.exe"),
            os.path.join(local_app_data, "Programs", "Git", "bin", "bash.exe"),
        ]
        for path in paths:
            if path and os.path.exists(path):
                return path
        return shutil.which("bash")
    return os.environ.get("SHELL") or "/bin/bash"


def _get_spawn_argv(command: str) -> list[str] | None:
    shell = _get_shell()
    if shell is None:
        return None
    return [shell, "-c", command]


def _fallback_encoding() -> str:
    """The code page native Windows tools write: OEM, not the ANSI locale."""
    if _IS_WINDOWS:
        try:
            import ctypes

            windll = getattr(ctypes, "windll", None)
            if windll is not None:
                cp = int(windll.kernel32.GetOEMCP())
                if cp:
                    return f"cp{cp}"
        except Exception:  # noqa: BLE001
            return locale.getpreferredencoding(False) or "utf-8"
    return locale.getpreferredencoding(False) or "utf-8"


def _decode_output(data: bytes) -> str:
    """Command output as text: UTF-8 when it is, the OEM/locale code page otherwise."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(_fallback_encoding(), errors="replace")


def _sanitize_output(text: str) -> str:
    text = _ANSI_ESCAPE_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "")
    text = "".join(c for c in text if c >= " " or c in "\t\n")
    return text


class TruncationResult:
    def __init__(self, content: str, truncated: bool, lines_kept: int, total_lines: int):
        self.content = content
        self.truncated = truncated
        self.lines_kept = lines_kept
        self.total_lines = total_lines


def _truncate_tail(text: str) -> TruncationResult:
    lines = text.split("\n")
    total_lines = len(lines)

    if total_lines <= MAX_OUTPUT_LINES and len(text.encode("utf-8")) <= MAX_OUTPUT_BYTES:
        return TruncationResult(text, False, total_lines, total_lines)

    output_lines: list[str] = []
    output_bytes = 0

    for i in range(total_lines - 1, -1, -1):
        line = lines[i]
        encoded_line = line.encode("utf-8")
        line_bytes = len(encoded_line) + (1 if output_lines else 0)

        if output_bytes + line_bytes > MAX_OUTPUT_BYTES:
            if not output_lines:
                output_lines.append(encoded_line[-MAX_OUTPUT_BYTES:].decode("utf-8", "ignore"))
            break
        if len(output_lines) >= MAX_OUTPUT_LINES:
            break

        output_lines.insert(0, line)
        output_bytes += line_bytes

    return TruncationResult("\n".join(output_lines), True, len(output_lines), total_lines)


def _elided(dropped: int, body: str) -> str:
    return f"<truncated {dropped} lines>\n{body}"


def _agy_body(text: str) -> tuple[str, bool]:
    """The output block as agy writes it: the elision marker, then the tail.

    Returns the body and whether it was cut. The caller decides where the full
    output went and appends that pointer itself.
    """
    trunc = _truncate_tail(text)
    if not trunc.truncated:
        return trunc.content, False
    dropped = trunc.total_lines - trunc.lines_kept
    return _elided(dropped, trunc.content), True


def _merge_streams(stdout: str, stderr: str) -> str:
    if not stdout and not stderr:
        return ""
    result = stdout or ""
    if stderr:
        result = f"{result}\n[stderr]\n{stderr}" if result else f"[stderr]\n{stderr}"
    return result.rstrip()


def _persistent_enabled() -> bool:
    return os.environ.get("CTX_BASH_PERSISTENT", "1").strip().lower() not in ("0", "false", "no")


def _exit_block(exit_code: int | None, output: str) -> str:
    """``The command exited with code N.`` + the output agy shows under it."""
    if exit_code is None:
        head = "The command was interrupted."
    else:
        head = f"The command exited with code {exit_code}."
    if not output:
        return head
    return f"{head}\nOutput:\n{output}"


async def _wait_exit(proc: asyncio.subprocess.Process, timeout: float | None = None) -> bool:
    """Wait for the child to be reaped, ignoring who still holds its pipes.

    ``Process.wait()`` looks like the obvious way to know a command finished,
    and it is a trap: asyncio only resolves it once *every* pipe is closed, so a
    command that leaves a daemon in the background -- ``npm run dev &``,
    ``sleep 300 &``, a server started by a test -- blocks it until that daemon
    lets go of the pipes. That is what a transcript stuck on "running bash"
    for three minutes was.
    ``returncode`` is set the moment the child is reaped, so that is the clock.

    The poll backs off (1 ms doubling to 20 ms): a short command is seen in a
    millisecond or two, while a long one costs almost nothing. ``pidfd`` would
    make this truly event-driven, but ``os.pidfd_open`` is not available in
    every Linux Python build, so the backoff stays portable.
    """
    deadline = None if timeout is None else time.monotonic() + timeout
    delay = _EXIT_POLL_MIN_SECONDS
    while proc.returncode is None:
        if deadline is not None and time.monotonic() > deadline:
            return False
        await asyncio.sleep(delay)
        delay = min(delay * 2, _EXIT_POLL_SECONDS)
    return True


async def _kill_process_tree(proc: asyncio.subprocess.Process, group: int | None = None) -> None:
    """Kill the child and everything it started, then wait for it to be gone.

    The group id is the child's own pid (it was started in a new session), and
    it has to be used even after the child is reaped: a command that leaves a
    daemon behind exits, and ``getpgid`` on a dead pid then fails while the
    group -- the daemon -- is still there.
    """
    try:
        if _IS_WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(group if group is not None else os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    with contextlib.suppress(Exception):
        await _wait_exit(proc, timeout=2.0)


async def _cancel_all(tasks: Iterable[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _drain_comm(comm_task: asyncio.Task) -> None:
    """Give a finished command's pipes a moment, then cancel whatever is left."""
    if comm_task.done():
        return
    with contextlib.suppress(asyncio.CancelledError, TimeoutError):
        await asyncio.wait_for(asyncio.shield(comm_task), _SUBPROCESS_DRAIN_TIMEOUT_SECONDS)
    if not comm_task.done():
        comm_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await comm_task


#: One sweep per process is enough; the logs are only read by the model.
_SWEPT_TEMP_LOGS = False


def _sweep_temp_logs() -> None:
    """Drop yesterday's full-output logs: nothing else ever removes them."""
    global _SWEPT_TEMP_LOGS
    if _SWEPT_TEMP_LOGS:
        return
    _SWEPT_TEMP_LOGS = True
    cutoff = time.time() - 24 * 3600
    with contextlib.suppress(OSError):
        for old in Path(tempfile.gettempdir()).glob("vx-bash-*.log"):
            with contextlib.suppress(OSError):
                if old.stat().st_mtime < cutoff:
                    old.unlink()


def _write_full_output_to_temp(output: str) -> str:
    """Keep the untruncated output where the model can read it later.

    ``os.write`` can return short, so the pointer a truncated result hands the
    model could name a file with the tail missing.
    """
    _sweep_temp_logs()
    fd, path = tempfile.mkstemp(prefix="vx-bash-", suffix=".log")
    with os.fdopen(fd, "wb") as f:
        f.write(output.encode("utf-8"))
    return path


#: A poll hands the model the tail, not a job's whole life: the drawer is where
#: output is read, and this is what the model needs to decide the next move.
JOB_READ_LINES = 200


class BashParams(BaseModel):
    action: str = Field(
        default="",
        description=(
            "Empty runs `command`. 'status' polls a task, 'list' names them, "
            "'send_input' feeds it `command`, 'kill' stops it."
        ),
    )
    command: str = Field(
        default="",
        description=(
            "The command line; with action='send_input', the text to send. "
            "Required except for list/status."
        ),
    )
    commentary: str = Field(
        default="",
        description=(
            "A 3-6 word note on what this command does, shown in the UI in place of "
            "the command line. Write it for every run, e.g. 'install deps', 'run unit tests'."
        ),
    )
    wait_ms: int = Field(
        default=DEFAULT_WAIT_MS,
        description=(
            f"Foreground wait in ms (default {DEFAULT_WAIT_MS}); a run still going then carries "
            "on as a task. 0 waits for exit; with status, how long to await output."
        ),
    )
    task_id: str = Field(
        default="",
        description="Task id (j1, j2…) that `action` acts on; omit for the latest running task.",
    )

    def resolved_action(self) -> str:
        """The action, normalized; empty means run ``command``."""
        return self.action.strip().lower()

    def target(self) -> str:
        return self.task_id.strip()


class BashTool(BaseTool):
    name = "bash"
    constrained_sampling = constrained("bash")
    tool_icon = "$"
    params = BashParams
    mutating = True
    #: Routing lives in the `# Tools` prompt block, which names every tool once
    #: (see ctx.code.prompts); a second copy here is sent twice per request.
    description = (
        "Run a shell command (builds, tests, git, package managers). With wait_ms=0 the shell "
        "persists, so cd/exports carry between calls; a run that outlives wait_ms becomes a "
        "task you can poll, feed or kill. Output keeps the last "
        f"{MAX_OUTPUT_LINES} lines/{MAX_OUTPUT_BYTES // 1024}KB and returns the full log path. "
        "Not for reading, searching or editing files, or fetching URLs — use read, search, "
        "apply_patch, web."
    )

    def __init__(self) -> None:
        #: The persistent shell behind ``wait_ms=0`` runs, spawned lazily so
        #: merely constructing the tool (tests, catalogs) costs no process.
        self._shell_session: ShellSession | None = None

    def _get_shell_session(self) -> ShellSession:
        if self._shell_session is None:
            self._shell_session = ShellSession(env=_get_env(), cwd=str(Path.cwd()))
        return self._shell_session

    async def aclose(self) -> None:
        """End the persistent shell, if one was started. Background jobs are
        owned by the job registry, not by this tool, and are not touched."""
        if self._shell_session is not None:
            await self._shell_session.close()
            self._shell_session = None

    def format_call(self, params: BashParams) -> str:
        action = params.resolved_action()
        if action == "list":
            return "tasks"
        if action:
            extra = f" · {params.command}" if params.command else ""
            return f"{action} {params.target()}{extra}".strip()
        suffix = f" · wait {params.wait_ms}ms" if params.wait_ms != DEFAULT_WAIT_MS else ""
        return f"{params.command}{suffix}"

    # -- entry --------------------------------------------------------------

    async def execute(
        self,
        params: BashParams,
        cancel_event: asyncio.Event | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> ToolResult:
        action = params.resolved_action()
        if action:
            return await self._dispatch(action, params)
        if params.wait_ms > 0:
            return await self._run_with_promotion(params, cancel_event=cancel_event)
        return await self._run_foreground(params, cancel_event=cancel_event, on_output=on_output)

    # -- actions ------------------------------------------------------------

    async def _dispatch(self, action: str, params: BashParams) -> ToolResult:
        if action == "list":
            result = self._list()
            result.result = self._with_notices(result.result or "")
            return result
        if action not in ("status", "kill", "send_input"):
            return self._fail(f"Unknown action “{action}”; use status, list, send_input or kill")
        if action == "send_input" and not params.command.strip():
            return self._fail("send_input needs input: pass it as `command`")
        from ctx.code.jobs import REGISTRY

        # Omitting task_id acts on the most recent *running* task -- the one a
        # person is watching -- instead of making them copy a jN out of `list`.
        target = params.target()
        job = REGISTRY.get(target) if target else REGISTRY.latest_running()
        if job is not None and job.transient:
            return self._fail(
                f"Task “{job.id}” is a foreground run shown on the shell page, not a task; "
                'use bash(action="list") for the running ones.'
            )
        if job is None:
            if target:
                return self._unknown_target(target)
            return self._fail(
                f'No running task to {action}; pass a task_id (see bash(action="list")).'
            )
        return await self._job_action(action, job, params)

    def _list(self) -> ToolResult:
        from ctx.code.jobs import REGISTRY

        # A transient row (a foreground run) is on the shell page, not a task the
        # model owns: listing it would make the same call answer differently.
        jobs = [job for job in REGISTRY.all() if not job.transient]
        if not jobs:
            msg = "No running tasks."
            return ToolResult(success=True, result=msg, ui_summary="no tasks")
        body = "\n\n".join(self._job_status_block(job, tail=0) for job in jobs)
        return ToolResult(
            success=True,
            result=body,
            ui_summary=f"{len(jobs)} task{'s' if len(jobs) != 1 else ''}",
        )

    def _unknown_target(self, target: str) -> ToolResult:
        from ctx.code.jobs import REGISTRY

        known = ", ".join(job.id for job in REGISTRY.all() if not job.transient)
        return self._fail(
            f'No task “{target}”; known: {known or "none"}. Use bash(action="list").'
        )

    async def _job_action(self, action: str, job, params: BashParams) -> ToolResult:
        from ctx.code.jobs import REGISTRY

        if action == "kill":
            await REGISTRY.kill(job)
            tail = "\n".join(job.tail(20))
            msg = f'Task "{job.id}" cancelled.'
            body = f"{msg}\nStatus: {job.status_word()}"
            NOTICES.forget(job.id)
            if job.exit_code is not None:
                body += f" (exit {job.exit_code})"
            if tail:
                body += f"\n\n{tail}"
            return ToolResult(success=True, result=body, ui_summary=f"[yellow]{msg}[/yellow]")
        if action == "send_input":
            if not job.send_input(params.command):
                return self._fail(f"Task “{job.id}” is not running, so it cannot take input")
            job.asked_for_input = None
            NOTICES.discard(job.id, "input_required")
            msg = f'Input sent to task "{job.id}".'
            return ToolResult(success=True, result=msg, ui_summary=f"{job.id} · input sent")
        return await self._job_status(job, params)

    async def _job_status(self, job, params: BashParams) -> ToolResult:
        from ctx.code.jobs import REGISTRY

        # The 30s default is for runs; a status poll waits only if asked to.
        if "wait_ms" in params.model_fields_set and params.wait_ms:
            await REGISTRY.wait_for(job, params.wait_ms / 1000.0)
        lines = job.take_unread()
        dropped = 0
        if len(lines) > JOB_READ_LINES:
            dropped = len(lines) - JOB_READ_LINES
            lines = lines[-JOB_READ_LINES:]
        body = "\n".join(lines)
        if dropped:
            body = _elided(dropped, body)
        if not body:
            body = "(no new output)"
        result = self._job_status_block(job, tail=0, body=body)
        if job.status != "running":
            NOTICES.discard(job.id, FINISHED)
        summary = f"{job.id} · {job.status_word().lower()} · {job.elapsed():.0f}s"
        if job.unread():
            summary += f" · {job.unread()} unread"
        return ToolResult(success=True, result=self._with_notices(result), ui_summary=summary)

    @staticmethod
    def _job_status_block(job, *, tail: int = 0, body: str | None = None) -> str:
        """agy's task block: what it is, how it is doing, where its log lives.

        Metadata first: the model reads the size of an answer (per-stream
        line counts, elapsed, unread) before any payload, so it can decide
        to read the log file instead of pulling lines into context.
        """
        out = f"Task: {job.id}\nStatus: {job.status_word()}"
        if job.exit_code is not None:
            out += f" (exit {job.exit_code})"
        out += f"\nElapsed: {job.elapsed():.1f}s"
        out += (
            f"\nOutput: {job.stdout_lines} stdout lines, {job.stderr_lines} stderr lines"
            f" ({job.total} total, {job.unread()} unread)"
        )
        out += f"\nLog: {job.log_path if job.log_path else '(in memory)'}"
        if body is None and tail:
            body = "\n".join(job.tail(tail))
        if body:
            out += f"\nLog output:\n{body}"
        return out

    async def _run_with_promotion(
        self, params: BashParams, *, cancel_event: asyncio.Event | None
    ) -> ToolResult:
        """agy's WaitMsBeforeAsync: wait, then hand back the task that is still going."""
        from ctx.code.jobs import REGISTRY

        started = await self._start_job(params)
        if isinstance(started, ToolResult):
            return started
        job = started
        # Sleep on the job's settle event (and the cancel event) instead of
        # ticking: the reply lands the moment the command exits.
        wait_task = asyncio.create_task(REGISTRY.wait_settled(job, params.wait_ms / 1000.0))
        cancel_task = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )
        waits = [wait_task] + ([cancel_task] if cancel_task is not None else [])
        done, _pending = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        for task in waits:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        if cancel_event is not None and cancel_task in done and cancel_event.is_set():
            await REGISTRY.kill(job)
            return ToolResult(
                success=False,
                result="Command aborted",
                ui_summary="[yellow]Command aborted by user[/yellow]",
            )
        # Past the wait: the job lives on in the registry either way.
        exit_code = None if job.status == "running" else job.exit_code
        job.cursor = job.total
        body, cut = _agy_body("\n".join(job.lines))
        if cut:
            body += f"\n\nFull output: {job.log_path}"
        if exit_code is None:
            result = (
                f"Background command is still running after {params.wait_ms / 1000:.0f}s: "
                f"{params.command}\n"
                f"Task: {job.id}\nLog: {job.log_path}\nOutput so far:\n{body}\n"
                f"Vx resumes with output on completion. For progress use "
                f'bash(action="status", task_id="{job.id}"); use bash(action="kill") to stop.'
            )
            return ToolResult(
                success=True,
                result=self._with_notices(result),
                ui_summary=f"{job.id} · still running",
                ui_data={"background_task_id": job.id},
            )
        result = _exit_block(exit_code, body)
        NOTICES.discard(job.id, FINISHED)
        # The command finished inside the wait window, so it is not a task: it
        # stays on the shell page as history, like a wait_ms=0 run.
        from ctx.code.live import FOREGROUND_OWNER, KEEP_FOREGROUND, _prune_owner

        job.transient = True
        job.owner = FOREGROUND_OWNER
        _prune_owner(FOREGROUND_OWNER, KEEP_FOREGROUND)
        return ToolResult(
            success=exit_code == 0,
            result=self._with_notices(result),
            ui_summary=self._summary_for(exit_code, body),
        )

    async def _start_job(self, params: BashParams) -> Any | ToolResult:
        """Validate and start the registry job, or return the refusal."""
        from ctx.code.jobs import REGISTRY

        if not params.command.strip():
            return self._fail("Command cannot be empty")
        session = self._shell_session
        workdir = Path(msys_to_native(session.current_cwd)) if session is not None else Path.cwd()
        # Hand the job the session's state: a background build started after
        # `. .venv/bin/activate` or `cd src` should see both.
        env = await session.snapshot_env() if session is not None else None
        job = await REGISTRY.start(params.command, cwd=workdir, env=env)
        if job is None:
            return self._fail("No shell to run the command in")
        return job

    async def _run_foreground(
        self,
        params: BashParams,
        *,
        cancel_event: asyncio.Event | None,
        on_output: Callable[[str], None] | None,
    ) -> ToolResult:
        """Foreground (``wait_ms=0``) runs in the persistent shell when one is
        available; ``CTX_BASH_PERSISTENT=0`` or no shell falls back to a
        fresh process per call. Either way the run gets a row on the shell page."""
        from ctx.code.live import ForegroundRun

        if not params.command.strip():
            return self._fail("Command cannot be empty")
        run = ForegroundRun(params.commentary.strip() or params.command, cancel_event)

        def _feed(text: str) -> None:
            # The page's row sees every delta the real consumer sees.
            run.feed(text)
            if on_output is not None:
                on_output(text)

        def _settle(exit_code: int | None, cancelled: bool = False) -> None:
            run.finish(exit_code, cancelled=cancelled)

        try:
            if _persistent_enabled() and find_shell() is not None:
                return await self._run_foreground_persistent(
                    params, cancel_event=cancel_event, on_output=_feed, on_exit=_settle
                )
            return await self._run_foreground_fresh(
                params, cancel_event=cancel_event, on_output=_feed, on_exit=_settle
            )
        finally:
            # Every way out closes the row: one left running would sit on the
            # page claiming work that is already over.
            run.finish(None)

    async def _run_foreground_persistent(
        self,
        params: BashParams,
        *,
        cancel_event: asyncio.Event | None,
        on_output: Callable[[str], None] | None,
        on_exit: Callable[[int | None, bool], None] | None = None,
    ) -> ToolResult:
        if not params.command.strip():
            return self._fail("Command cannot be empty")
        session = self._get_shell_session()

        def _forward(text: str) -> None:
            if on_output is None:
                return
            clean = _sanitize_output(text)
            if clean:
                on_output(clean)

        try:
            result = await session.exec(
                params.command,
                cwd=None,
                cancel_event=cancel_event,
                on_stdout=_forward if on_output else None,
            )
        except Exception as e:  # noqa: BLE001
            return self._fail(f"Error running command: {e}")

        if result.cancelled:
            if on_exit is not None:
                on_exit(None, True)
            return ToolResult(
                success=False,
                result="Command aborted",
                ui_summary="[yellow]Command aborted by user[/yellow]",
            )

        stdout = _sanitize_output(result.stdout)
        stderr = _sanitize_output(result.stderr)
        full_output = _merge_streams(stdout, stderr)
        reduced, kind = reduce_detail(params.command, full_output)
        body, cut = _agy_body(reduced)
        if cut or recall_needed(full_output, reduced):
            body += f"\n\nFull output: {_write_full_output_to_temp(full_output)}"
        note(
            params.command,
            kind,
            len(full_output),
            len(reduced),
            result.exit_code or 0,
            result.duration_ms,
        )
        result_text = _exit_block(result.exit_code, body)
        if on_exit is not None:
            on_exit(result.exit_code, False)
        return ToolResult(
            success=result.exit_code == 0,
            result=self._with_notices(result_text),
            ui_summary=self._summary_for(result.exit_code, body),
        )

    async def _run_foreground_fresh(
        self,
        params: BashParams,
        *,
        cancel_event: asyncio.Event | None,
        on_output: Callable[[str], None] | None,
        on_exit: Callable[[int | None, bool], None] | None = None,
    ) -> ToolResult:
        if not params.command.strip():
            return self._fail("Command cannot be empty")

        command = params.command
        workdir = Path.cwd()

        proc = None
        #: The child's process group, kept from before it could exit.
        group: int | None = None
        try:
            spawn_argv = _get_spawn_argv(command)
            if spawn_argv is None:
                proc = await asyncio.create_subprocess_shell(
                    command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    stdin=asyncio.subprocess.DEVNULL,
                    env=_get_env(),
                    cwd=str(workdir),
                    start_new_session=not _IS_WINDOWS,
                    limit=_STREAM_LIMIT_BYTES,
                )
            else:
                proc = await asyncio.create_subprocess_exec(
                    *spawn_argv,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    stdin=asyncio.subprocess.DEVNULL,
                    env=_get_env(),
                    cwd=str(workdir),
                    start_new_session=not _IS_WINDOWS,
                    limit=_STREAM_LIMIT_BYTES,
                )

            # The child leads its own group, so the group outlives the child and
            # can be cleaned up even when the child exited first.
            group = None if _IS_WINDOWS else proc.pid
            if (
                hasattr(proc, "stdout")
                and hasattr(proc, "stderr")
                and proc.stdout is not None
                and proc.stderr is not None
            ):
                stdout_chunks: list[bytes] = []
                stderr_chunks: list[bytes] = []

                async def _stream_pipe(
                    reader: asyncio.StreamReader | None, dest: list[bytes]
                ) -> None:
                    if not reader:
                        return
                    while True:
                        try:
                            chunk = await reader.readline()
                        except (asyncio.LimitOverrunError, ValueError):
                            # Longer than the stream limit: take what is
                            # buffered instead of failing the whole call.
                            chunk = await reader.read(1 << 16)
                        if not chunk:
                            break
                        dest.append(chunk)
                        if on_output and callable(on_output):
                            with contextlib.suppress(Exception):
                                text = _sanitize_output(_decode_output(chunk))
                                if text:
                                    on_output(text)

                async def _stream_all() -> tuple[bytes, bytes]:
                    pipes = [
                        asyncio.create_task(_stream_pipe(proc.stdout, stdout_chunks)),
                        asyncio.create_task(_stream_pipe(proc.stderr, stderr_chunks)),
                    ]
                    await _wait_exit(proc)
                    # The command is done. Whatever still holds these pipes is
                    # a child it left behind, and the caller is waiting on the
                    # command, not on the daemon.
                    await asyncio.wait(pipes, timeout=_PIPE_GRACE_SECONDS)
                    for task in pipes:
                        if not task.done():
                            task.cancel()
                            with contextlib.suppress(asyncio.CancelledError):
                                await task
                    return b"".join(stdout_chunks), b"".join(stderr_chunks)

                comm_task = asyncio.create_task(_stream_all())
            else:
                comm_task = asyncio.create_task(proc.communicate())

            # No timeout: wait until exit or user abort.
            if cancel_event:
                cancel_wait = asyncio.create_task(cancel_event.wait())
                done, pending = await asyncio.wait(
                    [comm_task, cancel_wait], return_when=asyncio.FIRST_COMPLETED
                )

                if cancel_wait in done and cancel_event.is_set():
                    await _cancel_all(pending)
                    await _kill_process_tree(proc, group)
                    await _drain_comm(comm_task)
                    if on_exit is not None:
                        on_exit(None, True)
                    return ToolResult(
                        success=False,
                        result="Command aborted",
                        ui_summary="[yellow]Command aborted by user[/yellow]",
                    )

                await _cancel_all(pending)

                stdout_bytes, stderr_bytes = comm_task.result()
            else:
                stdout_bytes, stderr_bytes = await comm_task

            stdout_raw = _decode_output(stdout_bytes)
            stderr_raw = _decode_output(stderr_bytes)
            stdout = _sanitize_output(stdout_raw)
            stderr = _sanitize_output(stderr_raw)

            full_output = _merge_streams(stdout, stderr)

            reduced, kind = reduce_detail(params.command, full_output)
            body, cut = _agy_body(reduced)
            if cut or recall_needed(full_output, reduced):
                body += f"\n\nFull output: {_write_full_output_to_temp(full_output)}"
            note(params.command, kind, len(full_output), len(reduced), proc.returncode or 0, 0.0)

            result_text = _exit_block(proc.returncode, body)
            if on_exit is not None:
                on_exit(proc.returncode, False)

            return ToolResult(
                success=proc.returncode == 0,
                result=self._with_notices(result_text),
                ui_summary=self._summary_for(proc.returncode, body),
            )

        except Exception as e:  # noqa: BLE001
            return self._fail(f"Error running command: {e}")
        finally:
            if proc is not None:
                with contextlib.suppress(Exception):
                    await _kill_process_tree(proc, group)

    # -- results ------------------------------------------------------------

    @staticmethod
    def _fail(msg: str) -> ToolResult:
        return ToolResult(success=False, result=msg, ui_summary=f"[red]{msg}[/red]")

    @staticmethod
    def _summary_for(exit_code: int | None, body: str) -> str:
        if exit_code != 0:
            return f"[red]Exit code {exit_code}[/red]"
        non_empty = [line for line in body.split("\n") if line.strip()]
        if len(non_empty) <= 1:
            return body.strip().replace("\n", " ")
        return ""

    @staticmethod
    def _with_notices(text: str) -> str:
        notices = drain_text()
        return f"{notices}\n\n{text}" if notices else text
