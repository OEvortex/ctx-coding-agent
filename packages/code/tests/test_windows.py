"""Windows paths that a POSIX test runner cannot exercise directly."""

from __future__ import annotations

import asyncio
import types
from contextlib import suppress
from pathlib import Path
from typing import cast

import pytest
from ctx.agent import shell_session
from ctx.code import app as app_module
from ctx.code.app import VxApp
from ctx.code.tools import bash as bash_tool
from ctx.code.tools.read import ReadTool
from ctx.code.tools.search import results
from ctx.term.terminal import Terminal


class StubTerminal:
    _fd = -1

    def __init__(self) -> None:
        self.eof = False

    def size(self) -> tuple[int, int]:
        return (24, 80)

    def write(self, data: str) -> None:
        pass

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass

    def read_available(self, max_bytes: int = 65536) -> bytes:
        return b""


def _app() -> VxApp:
    return VxApp(cwd="/tmp", terminal=cast(Terminal, StubTerminal()))


@pytest.mark.asyncio
async def test_windows_polls_console_instead_of_add_reader(monkeypatch):
    monkeypatch.setattr(app_module, "_on_windows", lambda: True)
    monkeypatch.setattr(app_module, "_WINDOWS_INPUT_POLL_SECONDS", 0.001)
    app = _app()
    seen = asyncio.Event()

    def on_stdin() -> None:
        seen.set()
        app._exiting = True

    monkeypatch.setattr(app, "_on_stdin", on_stdin)
    app._start_input_reader(asyncio.get_running_loop())
    await asyncio.wait_for(seen.wait(), timeout=1)
    assert app._stdin_task is not None
    await app._stdin_task


@pytest.mark.asyncio
async def test_windows_startup_does_not_require_add_reader_or_sigwinch(monkeypatch):
    monkeypatch.setattr(app_module, "_on_windows", lambda: True)
    monkeypatch.setattr(app_module, "signal", types.SimpleNamespace())
    monkeypatch.setattr(app_module, "asyncio", asyncio)
    monkeypatch.setenv("VX_AMBIGUOUS_WIDTH", "narrow")
    app = _app()
    app._ready = asyncio.Event()
    await app._startup()
    assert app._stdin_task is not None
    app._exiting = True
    app._stdin_task.cancel()
    if app._boot_task is not None:
        app._boot_task.cancel()
    with suppress(asyncio.CancelledError):
        await app._stdin_task


def test_posix_keeps_using_add_reader(monkeypatch):
    monkeypatch.setattr(app_module, "_on_windows", lambda: False)
    app = _app()
    calls: list[tuple[int, object]] = []
    loop = types.SimpleNamespace(add_reader=lambda fd, callback: calls.append((fd, callback)))
    app._start_input_reader(loop)
    assert calls == [(-1, app._on_stdin)]
    assert app._stdin_task is None


def test_windows_without_sigwinch_installs_no_handler(monkeypatch):
    # Windows has no SIGWINCH. Resize is picked up by the ticker's _draw,
    # which compares the console size against the last painted frame.
    monkeypatch.setattr(app_module, "signal", types.SimpleNamespace())
    app = _app()
    called: list[bool] = []
    monkeypatch.setattr(app, "_on_resize", lambda: called.append(True))
    app._install_resize_handler()
    assert called == []


def test_sigwinch_installs_the_resize_handler(monkeypatch):
    installed: dict[int, object] = {}
    monkeypatch.setattr(
        app_module,
        "signal",
        types.SimpleNamespace(
            SIGWINCH=99, signal=lambda sig, handler: installed.setdefault(sig, handler)
        ),
    )
    app = _app()
    app._install_resize_handler()
    assert 99 in installed


@pytest.mark.asyncio
async def test_windows_search_kill_uses_taskkill(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(results, "_IS_WINDOWS", True)
    monkeypatch.setattr(
        results.subprocess,
        "run",
        lambda command, **kwargs: calls.append(command) or types.SimpleNamespace(returncode=0),
    )

    class Proc:
        pid = 4123
        returncode = None

        def kill(self) -> None:
            raise AssertionError("taskkill should handle Windows")

    await results._kill(cast(asyncio.subprocess.Process, Proc()))
    assert calls == [["taskkill", "/F", "/T", "/PID", "4123"]]


@pytest.mark.asyncio
async def test_windows_search_kill_falls_back_when_taskkill_fails(monkeypatch):
    monkeypatch.setattr(results, "_IS_WINDOWS", True)
    monkeypatch.setattr(
        results.subprocess, "run", lambda *args, **kwargs: types.SimpleNamespace(returncode=1)
    )
    killed: list[bool] = []

    class Proc:
        pid = 4124
        returncode = None

        def kill(self) -> None:
            killed.append(True)

    await results._kill(cast(asyncio.subprocess.Process, Proc()))
    assert killed == [True]


@pytest.mark.asyncio
async def test_windows_search_kill_falls_back_to_proc_kill(monkeypatch):
    monkeypatch.setattr(results, "_IS_WINDOWS", True)

    def fail(*args, **kwargs):
        raise OSError("taskkill unavailable")

    monkeypatch.setattr(results.subprocess, "run", fail)
    killed: list[bool] = []

    class Proc:
        pid = 7
        returncode = None

        def kill(self) -> None:
            killed.append(True)

    await results._kill(cast(asyncio.subprocess.Process, Proc()))
    assert killed == [True]


@pytest.mark.asyncio
async def test_windows_search_does_not_use_posix_sessions(monkeypatch):
    seen: dict[str, object] = {}

    class Proc:
        pid = 1
        returncode = 0

        def __init__(self) -> None:
            self.stdout = asyncio.StreamReader()
            self.stdout.feed_eof()
            self.stderr = asyncio.StreamReader()
            self.stderr.feed_eof()

    async def fake_exec(*argv, **kwargs):
        seen.update(kwargs)
        return Proc()

    monkeypatch.setattr(results, "_IS_WINDOWS", True)
    monkeypatch.setattr(results.asyncio, "create_subprocess_exec", fake_exec)
    run = await results._run(["rg", "needle"], Path("."))
    assert run.code == 0
    assert seen["start_new_session"] is False


def test_git_bash_discovered_in_localappdata(monkeypatch, tmp_path):
    bash_dir = tmp_path / "Programs" / "Git" / "bin"
    bash_dir.mkdir(parents=True)
    exe = bash_dir / "bash.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(bash_tool, "_IS_WINDOWS", True)
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "missing"))
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "missing86"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(bash_tool.shutil, "which", lambda name: None)
    assert bash_tool._get_shell() == str(exe)
    assert bash_tool._get_spawn_argv("echo hi") == [str(exe), "-c", "echo hi"]


def test_msys_paths_translate_on_windows(monkeypatch):
    monkeypatch.setattr(shell_session, "IS_WINDOWS", True)
    assert shell_session.msys_to_native("/c/Users/me/proj") == "C:\\Users\\me\\proj"
    assert shell_session.msys_to_native("/cygdrive/d/work") == "D:\\work"
    assert shell_session.msys_to_native("/c") == "C:\\"
    assert shell_session.msys_to_native("C:\\already\\win") == "C:\\already\\win"
    assert shell_session._msys_env_path("/c/Windows:/usr/bin") == "C:\\Windows;/usr/bin"
    assert shell_session._msys_env_path("C:\\native;C:\\other") == "C:\\native;C:\\other"
    assert shell_session._msys_env_path("/c/Windows;C:\\native") == "C:\\Windows;C:\\native"


def test_find_shell_ignores_powershell_override(monkeypatch):
    monkeypatch.setattr(shell_session, "IS_WINDOWS", True)
    monkeypatch.setenv("CTX_SHELL", "powershell.exe")
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(shell_session.shutil, "which", lambda name: None)
    assert shell_session.find_shell() is None


def test_decode_output_does_not_raise_on_codepage_bytes():
    text = bash_tool._decode_output(b"caf\xe9 done")
    assert text.startswith("caf")
    assert text.endswith(" done")


@pytest.mark.asyncio
async def test_read_tool_handles_utf16_powershell_output(tmp_path):
    path = tmp_path / "out.txt"
    path.write_bytes("hello\r\nworld\r\n".encode("utf-16"))
    content = await ReadTool().read_file(path, None, None)
    assert "hello" in content
    assert "world" in content


@pytest.mark.asyncio
async def test_read_tool_replaces_undecodable_bytes(tmp_path):
    path = tmp_path / "legacy.txt"
    path.write_bytes(b"caf\xe9\r\n")
    content = await ReadTool().read_file(path, None, None)
    assert "caf" in content
