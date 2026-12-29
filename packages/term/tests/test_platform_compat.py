"""Platform compatibility: OS branches, locale/encoding, paths and signals.

Live POSIX behaviour runs against a real pty; the Windows and macOS branches
are driven through the injectable backends and faked subprocesses.
"""

from __future__ import annotations

import base64
import contextlib
import io
import os
import pty
import sys
import termios
import time
import types
from typing import Any, cast

import pytest
from ctx.term import clipboard, keys, terminal
from ctx.term.terminal import Terminal, TerminalError

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


class _Stdin:
    def __init__(self, fd, tty=True):
        self._fd = fd
        self._tty = tty

    def fileno(self):
        return self._fd

    def isatty(self):
        return self._tty


@contextlib.contextmanager
def _fake_tty(**options):
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    out = io.StringIO()
    term = Terminal(stdin=_Stdin(slave), stdout=out, **options)
    try:
        yield term, out, master, slave, before
    finally:
        with contextlib.suppress(OSError):
            os.close(master)
        with contextlib.suppress(OSError):
            os.close(slave)


def _read_available(term, timeout=1.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = term.read_available()
        if data:
            return data
        time.sleep(0.005)
    return b""


class TestPosixEncodingAndTermios:
    def test_ascii_stdout_is_reconfigured_to_utf8(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-256color")
        master, slave = pty.openpty()
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="ascii", errors="surrogateescape")
        term = Terminal(stdin=_Stdin(slave), stdout=out)
        try:
            term.enter()
            assert out.encoding == "utf-8"
            term.write("héllo \u2502")
            term.exit()
            out.flush()
            assert "héllo \u2502".encode() in raw.getvalue()
        finally:
            out.detach()
            os.close(master)
            os.close(slave)

    def test_split_multibyte_and_ctrl_c_arrive_as_raw_bytes(self):
        master, slave = pty.openpty()
        term = Terminal(stdin=_Stdin(slave), stdout=io.StringIO())
        decoder = keys.Decoder()
        try:
            term.enter()
            os.write(master, b"\xc3")
            first = _read_available(term)
            os.write(master, b"\xa9")
            second = _read_available(term)
            assert first == b"\xc3"
            assert second == b"\xa9"
            assert decoder.feed(first) + decoder.feed(second) == ["é"]
            os.write(master, b"\x03")
            assert _read_available(term) == b"\x03"
            assert decoder.feed(b"\x03") == ["ctrl+c"]
        finally:
            term.exit()
            os.close(master)
            os.close(slave)

    def test_exception_inside_context_restores_termios_and_teardown(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-256color")
        with _fake_tty() as (term, out, _master, slave, before):
            with pytest.raises(RuntimeError, match="boom"), term:
                raise RuntimeError("boom")
            assert termios.tcgetattr(slave)[:4] == before[:4]
            assert term._running is False
            assert "?1049l" in out.getvalue()
            assert "?25h" in out.getvalue()

    def test_failed_enter_rolls_back_raw_mode(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-256color")
        with _fake_tty(mouse_pixels=True) as (term, out, _master, slave, before):
            monkeypatch.setattr(
                term,
                "_probe_cell_pixels",
                lambda **kwargs: (_ for _ in ()).throw(RuntimeError("probe boom")),
            )
            with pytest.raises(RuntimeError, match="probe boom"):
                term.enter()
            assert termios.tcgetattr(slave)[:4] == before[:4]
            assert term._running is False
            assert term not in terminal._ACTIVE_TERMINALS
            assert "?1049l" in out.getvalue()

    def test_missing_termios_raises_terminal_error(self, monkeypatch):
        monkeypatch.setattr(terminal, "termios", None)
        monkeypatch.setattr(terminal, "tty", None)
        master, slave = pty.openpty()
        try:
            term = Terminal(stdin=_Stdin(slave), stdout=io.StringIO())
            with pytest.raises(TerminalError, match="no POSIX terminal support"):
                term.enter()
            assert term._running is False
        finally:
            os.close(master)
            os.close(slave)

    def test_size_falls_back_when_fcntl_is_missing(self, monkeypatch):
        master, slave = pty.openpty()
        try:
            monkeypatch.setitem(sys.modules, "fcntl", None)

            def no_terminal_size():
                raise OSError("no terminal")

            monkeypatch.setattr(terminal.shutil, "get_terminal_size", no_terminal_size)
            monkeypatch.setenv("LINES", "31")
            monkeypatch.setenv("COLUMNS", "101")
            term = Terminal(stdin=_Stdin(slave), stdout=io.StringIO())
            assert term.size() == (31, 101)
        finally:
            os.close(master)
            os.close(slave)


class _FakeSignal:
    SIGINT = 2
    SIGTERM = 15
    SIG_IGN = 1
    SIG_DFL = 0

    def __init__(self, failures=0):
        self.failures = failures
        self.installed = []

    def signal(self, sig, handler):
        if self.failures:
            self.failures -= 1
            raise ValueError("signal only works in main thread")
        self.installed.append((sig, handler))
        return self.SIG_DFL


class _FakeAtexit:
    def __init__(self):
        self.registered = []

    def register(self, fn):
        self.registered.append(fn)


class TestSignalHookUp:
    @pytest.fixture(autouse=True)
    def _isolated(self, monkeypatch):
        monkeypatch.setattr(terminal, "_SIGNALS_HOOKED", False)
        monkeypatch.setattr(terminal, "_ATEXIT_REGISTERED", False)
        monkeypatch.setattr(terminal, "_OLD_SIGNAL_HANDLERS", {})

    def test_skips_signals_the_platform_does_not_have(self, monkeypatch):
        fake_signal = _FakeSignal()
        fake_atexit = _FakeAtexit()
        monkeypatch.setattr(terminal, "signal", fake_signal)
        monkeypatch.setattr(terminal, "atexit", fake_atexit)
        terminal._hook_signals()
        assert [sig for sig, _ in fake_signal.installed] == [2, 15]
        assert len(fake_atexit.registered) == 1
        assert terminal._SIGNALS_HOOKED is True

    def test_retries_after_signal_install_fails_off_the_main_thread(self, monkeypatch):
        fake_signal = _FakeSignal(failures=2)
        fake_atexit = _FakeAtexit()
        monkeypatch.setattr(terminal, "signal", fake_signal)
        monkeypatch.setattr(terminal, "atexit", fake_atexit)
        terminal._hook_signals()
        assert fake_signal.installed == []
        assert terminal._SIGNALS_HOOKED is False
        assert len(fake_atexit.registered) == 1
        terminal._hook_signals()
        assert [sig for sig, _ in fake_signal.installed] == [2, 15]
        assert terminal._SIGNALS_HOOKED is True
        assert len(fake_atexit.registered) == 1

    def test_cleanup_keeps_restoring_after_one_terminal_fails(self):
        restored = []

        class Broken:
            def exit(self, replay=None):
                raise RuntimeError("cleanup failed")

        class Good:
            def exit(self, replay=None):
                restored.append(True)

        broken, good = Broken(), Good()
        terminal._ACTIVE_TERMINALS.update({cast(Any, broken), cast(Any, good)})
        try:
            terminal._close_terminals()
        finally:
            terminal._ACTIVE_TERMINALS.discard(broken)
            terminal._ACTIVE_TERMINALS.discard(good)
        assert restored == [True]


class _FakeWinApi:
    def __init__(self, modes=None):
        self.modes = dict({-10: 0x0007, -11: 0x0003} if modes is None else modes)
        self.sets = []
        self.in_cp = 850
        self.out_cp = 850

    def get_std_handle(self, which):
        return which

    def get_console_mode(self, handle):
        return self.modes.get(handle)

    def set_console_mode(self, handle, mode):
        self.sets.append((handle, mode))
        self.modes[handle] = mode
        return True

    def wait_readable(self, handle, timeout_ms):
        return True

    def read(self, handle, max_bytes):
        return b""

    def console_size(self, handle):
        return (24, 80)

    def get_console_cp(self):
        return self.in_cp

    def set_console_cp(self, codepage):
        self.in_cp = codepage
        return True

    def get_console_output_cp(self):
        return self.out_cp

    def set_console_output_cp(self, codepage):
        self.out_cp = codepage
        return True


class _FakeWinConsole:
    def __init__(self):
        self.saved = ("handle", 1)
        self.exited_with = None

    def enter(self):
        return self.saved

    def exit(self, saved):
        self.exited_with = saved

    def readable(self, timeout):
        return False

    def read(self, max_bytes):
        return b""

    def size(self):
        return (0, 0)


class TestWindowsEmulation:
    def test_only_the_console_handles_present_are_touched(self):
        api = _FakeWinApi(modes={-10: 0x0007})
        console = terminal._WindowsConsole(api=api)
        saved = console.enter()
        assert api.sets == [(-10, terminal._win_in_mode(0x0007))]
        console.exit(saved)
        assert api.modes == {-10: 0x0007}

    def test_non_console_raises_terminal_error(self, monkeypatch):
        class Stdin:
            def fileno(self):
                return 0

            def isatty(self):
                return True

        monkeypatch.setattr(terminal, "_on_windows", lambda: True)
        api = _FakeWinApi(modes={})
        api.in_cp = 0
        api.out_cp = 0
        term = Terminal(stdin=Stdin(), stdout=io.StringIO())
        term._console_backend = terminal._WindowsConsole(api=api)
        with pytest.raises(TerminalError, match="Windows console unavailable"):
            term.enter()
        assert term._running is False
        assert term not in terminal._ACTIVE_TERMINALS

    def test_enter_rolls_back_console_mode_when_setup_fails(self, monkeypatch):
        class Stdin:
            def fileno(self):
                return 0

            def isatty(self):
                return True

        monkeypatch.setattr(terminal, "_on_windows", lambda: True)
        fake = _FakeWinConsole()
        term = Terminal(stdin=Stdin(), stdout=io.StringIO(), mouse_pixels=True)
        term._console_backend = fake
        monkeypatch.setattr(
            term,
            "_probe_cell_pixels",
            lambda **kwargs: (_ for _ in ()).throw(RuntimeError("probe boom")),
        )
        with pytest.raises(RuntimeError, match="probe boom"):
            term.enter()
        assert fake.exited_with == fake.saved
        assert term._win_saved is None
        assert term._running is False
        assert term not in terminal._ACTIVE_TERMINALS

    def test_streams_without_reconfigure_do_not_break_enter(self, monkeypatch):
        class Stdin:
            def fileno(self):
                return 0

            def isatty(self):
                return True

            def reconfigure(self, **kwargs):
                raise ValueError("read-only stream")

        class Stdout:
            def __init__(self):
                self.written = []

            def write(self, data):
                self.written.append(data)
                return len(data)

            def flush(self):
                pass

            def reconfigure(self, **kwargs):
                raise ValueError("read-only stream")

        monkeypatch.setattr(terminal, "_on_windows", lambda: True)
        monkeypatch.setenv("TERM", "xterm-256color")
        fake = _FakeWinConsole()
        out = Stdout()
        term = Terminal(stdin=Stdin(), stdout=out)
        term._console_backend = fake
        term.enter()
        try:
            assert terminal._ALTERNATE_SCREEN_ON in "".join(out.written)
        finally:
            term.exit()
        assert fake.exited_with == fake.saved

    def test_size_falls_back_when_console_reports_nothing(self, monkeypatch):
        def no_terminal_size():
            raise OSError("no terminal")

        monkeypatch.setattr(terminal, "_on_windows", lambda: True)
        monkeypatch.setattr(terminal.shutil, "get_terminal_size", no_terminal_size)
        monkeypatch.setenv("LINES", "33")
        monkeypatch.setenv("COLUMNS", "111")
        term = Terminal(stdin=io.StringIO("x"), stdout=io.StringIO())
        term._console_backend = _FakeWinConsole()
        assert term.size() == (33, 111)


class TestMacOsAndClipboardPaths:
    def test_applescript_string_escapes_special_characters(self):
        assert clipboard._applescript_string('a"b\\c') == 'a\\"b\\\\c'
        assert clipboard._applescript_string("a\nb\tc") == "a\\nb\\tc"

    def test_mac_image_handles_spaces_quotes_and_unicode_in_temp_path(self, tmp_path, monkeypatch):
        weird = tmp_path / 'qa "quoted" \\ dir ü'
        weird.mkdir()
        target = weird / "clip.png"
        target.write_bytes(b"")
        monkeypatch.setattr(clipboard.sys, "platform", "darwin")
        monkeypatch.setattr(clipboard.shutil, "which", lambda name: "/usr/bin/osascript")

        def fake_mkstemp(suffix=""):
            return os.open(target, os.O_RDWR), str(target)

        monkeypatch.setattr(clipboard.tempfile, "mkstemp", fake_mkstemp)
        scripts = []

        def fake_run(command, **kwargs):
            scripts.append(command)
            target.write_bytes(PNG)
            return types.SimpleNamespace(stdout=b"")

        monkeypatch.setattr(clipboard.subprocess, "run", fake_run)
        assert clipboard._mac_image() == (PNG, "image/png")
        escaped = str(target).replace("\\", "\\\\").replace('"', '\\"')
        assert f'POSIX file "{escaped}"' in scripts[0][2]
        assert "ü" in scripts[0][2]
        assert not target.exists()

    def test_mac_image_without_osascript_is_none(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "darwin")
        monkeypatch.setattr(clipboard.shutil, "which", lambda name: None)
        assert clipboard._mac_image() is None

    def test_copy_text_tolerates_lone_surrogates(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "darwin")
        monkeypatch.setattr(clipboard.shutil, "which", lambda name: f"/usr/bin/{name}")
        calls = []

        def fake_run(command, **kwargs):
            calls.append((list(command), kwargs))
            return types.SimpleNamespace(stdout=b"")

        monkeypatch.setattr(clipboard.subprocess, "run", fake_run)
        out = io.StringIO()
        monkeypatch.setattr(clipboard.sys, "stdout", out)
        clipboard.copy_text("bad\udcffname")
        payload = out.getvalue().split("]52;c;", 1)[1].split("\x07")[0]
        assert base64.b64decode(payload).decode() == "bad?name"
        assert calls[0][1]["encoding"] == "utf-8"
        assert calls[0][1]["errors"] == "replace"
        assert calls[0][1]["input"] == "bad\udcffname"
