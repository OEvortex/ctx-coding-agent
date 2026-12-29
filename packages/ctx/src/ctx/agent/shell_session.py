"""Persistent shell session: one shell process reused across commands.

A fresh ``shell -c <cmd>`` per call pays process startup every time and
throws away ``cd``, ``export`` and venv activation between calls. This
module keeps a single non-interactive shell alive on pipes and drives it
with a sentinel protocol:

* stdout stays the shell's pipe; after each command the wrapper prints
  ``<nonce>:<rc>:<cwd>`` so the caller learns the exact exit code and the
  directory the shell ended in without scraping a prompt.
* stderr is redirected to a per-command temp file (fd 3), keeping the two
  streams separate without a PTY.
* stdin for the command is ``/dev/null`` (heredocs inside the script still
  work, they override the outer redirection per-command), so a command
  that reads stdin cannot swallow the next command or the sentinel.

The shell is killed and respawned on cancel/timeout, and when the script
itself exits the shell (``exit 3``) the next call starts a fresh one.
Leftover background jobs (``sleep 60 &``) are reaped before the sentinel,
matching the fresh-process tool's process-group cleanup.

Product-neutral: no TUI, no notifications, no tool-result formatting.
Callers shape :class:`ShellResult` into whatever surface they own.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

IS_WINDOWS: bool = sys.platform == "win32"
_STREAM_LIMIT_BYTES = 8 * 1024 * 1024
_POLL_SECONDS = 0.05
_READ_CHUNK = 65536


@dataclass(frozen=True)
class ShellInfo:
    """How to spawn the fastest available POSIX-ish shell on this OS."""

    argv: tuple[str, ...]
    kind: str  # dash | bash | busybox | sh


@dataclass
class ShellResult:
    exit_code: int | None  # None when cancelled / timed out / shell died silently
    stdout: str = ""
    stderr: str = ""
    cwd: str | None = None
    duration_ms: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    shell_died: bool = False


_NON_POSIX_SHELLS = frozenset(
    {"powershell", "powershell.exe", "pwsh", "pwsh.exe", "cmd", "cmd.exe"}
)
_MSYS_PATH = re.compile(r"^/(?:cygdrive/)?([A-Za-z])(?:/(.*))?$")


def msys_to_native(path: str) -> str:
    """A Git-Bash/MSYS path as a native Windows path; POSIX paths unchanged."""
    if not IS_WINDOWS:
        return path
    match = _MSYS_PATH.match(path)
    if not match:
        return path
    drive, rest = match.group(1).upper(), (match.group(2) or "").replace("/", "\\")
    return f"{drive}:\\{rest}" if rest else f"{drive}:\\"


def _msys_env_path(value: str) -> str:
    """Translate an MSYS ``PATH`` (``/c/...:/usr/bin``) into Windows form.

    A native Windows process cannot resolve ``/c/Program Files/...`` entries,
    so a background job started from the persistent shell would fail to find
    every executable. Values already in Windows form pass through untouched.
    """
    if not IS_WINDOWS or not value:
        return value
    if ";" in value:
        parts = value.split(";")
    elif value.startswith("/") and not re.search(r"^[A-Za-z]:[\\/]", value):
        parts = value.split(":")
    else:
        return value
    return ";".join(
        msys_to_native(part) if part.startswith("/") else part for part in parts if part
    )


def _is_busybox(path: str) -> bool:
    return Path(path).name.lower().startswith("busybox")


def _argv_for(path: str) -> ShellInfo:
    name = Path(path).name.lower()
    if _is_busybox(path):
        return ShellInfo(argv=(path, "sh"), kind="busybox")
    if "bash" in name:
        return ShellInfo(argv=(path, "--norc", "--noprofile"), kind="bash")
    if "dash" in name:
        return ShellInfo(argv=(path,), kind="dash")
    return ShellInfo(argv=(path,), kind="sh")


def find_shell() -> ShellInfo | None:
    """Fastest shell to drive persistently, or None when there is none.

    POSIX order: ``$CTX_SHELL``, dash, bash, sh, ``$SHELL``. Windows order:
    ``$CTX_SHELL``, busybox (one 626 KB native exe with ``ash``), Git Bash,
    then ``bash``/``sh`` on PATH.
    """
    override = os.environ.get("CTX_SHELL", "").strip()
    candidates: list[str] = []
    if override and Path(override).name.lower() not in _NON_POSIX_SHELLS:
        candidates.append(override)
    if IS_WINDOWS:
        busybox = shutil.which("busybox")
        if busybox:
            candidates.append(busybox)
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            base = os.environ.get(var, "")
            if base:
                candidates.append(os.path.join(base, "Git", "bin", "bash.exe"))
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            candidates.append(os.path.join(local, "Programs", "Git", "bin", "bash.exe"))
        for name in ("bash", "sh"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    else:
        for name in ("dash", "bash", "sh"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        shell_env = os.environ.get("SHELL", "")
        if shell_env:
            candidates.append(shell_env)
        candidates += ["/bin/dash", "/bin/bash", "/bin/sh"]
    for path in candidates:
        if path and (os.path.exists(path) or shutil.which(path)):
            resolved = path if os.path.exists(path) else shutil.which(path)
            if resolved:
                return _argv_for(resolved)
    return None


def _shquote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def _shell_path(path: Path) -> str:
    text = str(path)
    return text.replace("\\", "/") if IS_WINDOWS else text


def _shell_code(code: int | None) -> int | None:
    """A signal death as the shell reports it: SIGKILL is 137, not -9."""
    if code is None:
        return None
    return 128 - code if code < 0 else code


def _terminate_pid(pid: int) -> None:
    with contextlib.suppress(Exception):
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                check=False,
                timeout=5,
            )
        else:
            os.killpg(pid, signal.SIGKILL)


@dataclass
class ShellSession:
    """One persistent shell. ``exec`` calls are serialized by a lock."""

    env: dict[str, str] | None = None
    cwd: str | None = None
    shell: ShellInfo | None = None

    _proc: asyncio.subprocess.Process | None = field(default=None, repr=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    _tmpdir: Path | None = field(default=None, repr=False)
    _orphan_stderr: bytearray = field(default_factory=bytearray, repr=False)
    _drain_task: asyncio.Task[None] | None = field(default=None, repr=False)
    _finalizer: weakref.finalize | None = field(default=None, repr=False)
    #: Where the live shell is now (sentinel ``$PWD`` after each command).
    _current_cwd: str | None = field(default=None, repr=False)
    #: Last captured environment, for jobs that want the shell's state.
    _env_cache: dict[str, str] | None = field(default=None, repr=False)

    # -- state ---------------------------------------------------------------

    @property
    def is_started(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def current_cwd(self) -> str:
        return self._current_cwd or self.cwd or os.getcwd()

    async def snapshot_env(self) -> dict[str, str] | None:
        """The live shell's environment, or the last known one.

        Never waits behind a running command: if the shell is busy the
        cached snapshot (seeded from the spawn env) is returned instead.
        """
        if not self.is_started or self._lock.locked():
            return self._env_cache
        result = await self.exec("env -0")
        if result.exit_code == 0 and "\x00" in result.stdout:
            entries = result.stdout.split("\x00")
        else:
            result = await self.exec("env")
            entries = result.stdout.splitlines()
        env: dict[str, str] = {}
        for entry in entries:
            key, sep, value = entry.partition("=")
            if sep and key:
                env[key] = _msys_env_path(value) if key.upper() == "PATH" else value
        self._env_cache = env
        return env

    # -- lifecycle -----------------------------------------------------------

    def _ensure_tmpdir(self) -> Path:
        if self._tmpdir is None:
            self._tmpdir = Path(tempfile.mkdtemp(prefix="ctx-shell-"))
        return self._tmpdir

    async def _spawn(self) -> asyncio.subprocess.Process:
        info = self.shell or find_shell()
        if info is None:
            raise RuntimeError("No shell found to run commands in")
        self.shell = info
        proc = await asyncio.create_subprocess_exec(
            *info.argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self.env,
            cwd=self.cwd,
            start_new_session=not IS_WINDOWS,
            limit=_STREAM_LIMIT_BYTES,
        )
        self._proc = proc
        self._orphan_stderr = bytearray()
        self._current_cwd = self.cwd or os.getcwd()
        self._env_cache = dict(self.env) if self.env else None
        # The shell's own stderr pipe (diagnostics outside the per-command
        # fd-3 file) must be drained or the pipe fills and blocks the shell.
        self._drain_task = asyncio.create_task(self._drain_shell_stderr(proc))
        if self._finalizer is None:
            self._finalizer = weakref.finalize(self, _terminate_pid, proc.pid)
        return proc

    async def _drain_shell_stderr(self, proc: asyncio.subprocess.Process) -> None:
        if proc.stderr is None:
            return
        try:
            while True:
                chunk = await proc.stderr.read(_READ_CHUNK)
                if not chunk:
                    return
                if len(self._orphan_stderr) < _STREAM_LIMIT_BYTES:
                    self._orphan_stderr.extend(chunk)
        except Exception:  # noqa: BLE001 - drain task owns no result
            return

    async def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        # A killed shell's state is gone: a respawn starts from the spawn
        # env/cwd, not from whatever the dead shell had accumulated.
        self._current_cwd = self.cwd or os.getcwd()
        self._env_cache = dict(self.env) if self.env else None
        if self._drain_task is not None:
            self._drain_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._drain_task
            self._drain_task = None
        if proc is None:
            return
        _terminate_pid(proc.pid)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=2.0)

    async def close(self) -> None:
        if self._finalizer is not None:
            self._finalizer.detach()
            self._finalizer = None
        await self._kill()
        if self._tmpdir is not None:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None

    # -- execution -----------------------------------------------------------

    def _build_wrapper(self, script: str, nonce: str, stderr_path: Path, cwd: str | None) -> str:
        lines = [f"exec 3>{_shquote(_shell_path(stderr_path))}", "__ctx_rc=0", "{"]
        if cwd:
            lines += [
                f"if cd -- {_shquote(_shell_path(Path(cwd)))}; then",
                script.rstrip("\n"),
                "__ctx_rc=$?",
                "else",
                "__ctx_rc=1",
                "fi",
            ]
        else:
            lines += [script.rstrip("\n"), "__ctx_rc=$?"]
        lines += [
            "} 2>&3 </dev/null",
            # ``$(jobs -p)`` would expand in a subshell, whose job table is
            # empty; capture the list to a file in this shell instead.
            f"jobs -p > {_shquote(_shell_path(stderr_path.with_suffix('.pids')))} 2>/dev/null",
            # SIGKILL + wait: TERM alone leaves a zombie the shell does not
            # reap until its next command cycle, and a job that traps TERM
            # would outlive the sentinel entirely.
            'while IFS= read -r __ctx_pid; do kill -9 "$__ctx_pid" 2>/dev/null; '
            'wait "$__ctx_pid" 2>/dev/null; '
            f"done < {_shquote(_shell_path(stderr_path.with_suffix('.pids')))}",
            "exec 3>&-",
            f'printf \'\\n{nonce}:%s:%s\\n\' "$__ctx_rc" "$PWD"',
        ]
        return "\n".join(lines) + "\n"

    async def exec(
        self,
        script: str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        cancel_event: asyncio.Event | None = None,
        on_stdout: Callable[[str], None] | None = None,
    ) -> ShellResult:
        """Run ``script`` in the persistent shell and wait for its sentinel.

        ``cwd`` (when given) is ``cd``-ed into first and itself persists.
        Stderr is captured to a file and only available whole at the end;
        stdout streams through ``on_stdout`` chunk by chunk.
        """
        async with self._lock:
            return await self._exec_locked(
                script, cwd=cwd, timeout=timeout, cancel_event=cancel_event, on_stdout=on_stdout
            )

    async def _exec_locked(
        self,
        script: str,
        *,
        cwd: str | None,
        timeout: float | None,
        cancel_event: asyncio.Event | None,
        on_stdout: Callable[[str], None] | None,
    ) -> ShellResult:
        started = time.monotonic()
        if self._proc is None or self._proc.returncode is not None:
            await self._spawn()
        proc = self._proc
        assert proc is not None
        assert proc.stdin is not None and proc.stdout is not None

        nonce = f"CTX_DONE_{secrets.token_hex(8)}"
        stderr_path = self._ensure_tmpdir() / f"{nonce}.err"
        self._orphan_stderr = bytearray()
        pattern = re.compile(rb"\n" + nonce.encode() + rb":(\d+):([^\n]*)\n")

        wrapper = self._build_wrapper(script, nonce, stderr_path, cwd)
        try:
            proc.stdin.write(wrapper.encode("utf-8"))
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError):
            stderr_text = self._read_stderr_file(stderr_path)
            await self._kill()
            return ShellResult(
                exit_code=_shell_code(proc.returncode),
                stderr=stderr_text,
                duration_ms=(time.monotonic() - started) * 1000,
                shell_died=True,
            )

        buf = bytearray()
        emitted = 0
        search_from = 0
        match: re.Match[bytes] | None = None
        timed_out = False
        cancelled = False
        deadline = None if timeout is None else started + timeout

        while match is None:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                break
            if proc.returncode is not None:
                break
            try:
                chunk = await asyncio.wait_for(proc.stdout.read(_READ_CHUNK), _POLL_SECONDS)
            except TimeoutError:
                continue
            except (ValueError, OSError):
                break
            if not chunk:
                break
            buf.extend(chunk)
            hit = pattern.search(buf, search_from)
            if hit is None:
                # Only a suffix can still be the start of an incomplete
                # sentinel; rescanning the whole accumulated buffer per chunk
                # makes large output quadratic.
                search_from = max(search_from, len(buf) - 65536)
            if on_stdout is not None:
                # Live-emit complete lines only; a partial sentinel tail
                # rides the next chunk. ``buf`` itself is never trimmed, so
                # the final result still holds everything.
                end = hit.start() if hit else buf.rfind(b"\n", emitted) + 1
                if end > emitted:
                    with contextlib.suppress(Exception):
                        on_stdout(bytes(buf[emitted:end]).decode("utf-8", errors="replace"))
                    emitted = end
            if hit:
                match = hit
                break

        duration_ms = (time.monotonic() - started) * 1000
        stderr_text = self._read_stderr_file(stderr_path)
        if self._orphan_stderr:
            orphan = bytes(self._orphan_stderr).decode("utf-8", errors="replace")
            stderr_text = (stderr_text + orphan) if stderr_text else orphan
        with contextlib.suppress(OSError):
            stderr_path.unlink(missing_ok=True)
            stderr_path.with_suffix(".pids").unlink(missing_ok=True)

        if cancelled or timed_out:
            await self._kill()
            return ShellResult(
                exit_code=None,
                stdout=self._strip_sentinel(bytes(buf), pattern),
                stderr=stderr_text,
                duration_ms=duration_ms,
                timed_out=timed_out,
                cancelled=cancelled,
                shell_died=True,
            )

        final = bytes(buf)
        if match is not None:
            stdout_text = final[: match.start()].decode("utf-8", errors="replace")
            cwd = match.group(2).decode("utf-8", errors="replace") or None
            if cwd:
                self._current_cwd = cwd
            return ShellResult(
                exit_code=int(match.group(1)),
                stdout=stdout_text,
                stderr=stderr_text,
                cwd=cwd,
                duration_ms=duration_ms,
            )

        # Shell died mid-command (``exit 3``, ``exec foo``, crash): its own
        # exit status is the command's, and the next call respawns.
        await self._kill()
        return ShellResult(
            exit_code=_shell_code(proc.returncode),
            stdout=self._strip_sentinel(final, pattern),
            stderr=stderr_text,
            cwd=cwd,
            duration_ms=duration_ms,
            shell_died=True,
        )

    @staticmethod
    def _strip_sentinel(data: bytes, pattern: re.Pattern[bytes]) -> str:
        return pattern.sub(b"", data).decode("utf-8", errors="replace")

    @staticmethod
    def _read_stderr_file(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""


__all__ = ["ShellInfo", "ShellResult", "ShellSession", "find_shell"]
