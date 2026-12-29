"""Terminal: the screen/mouse/focus options and the alt-screen lifecycle."""

import contextlib
import fcntl
import io
import os
import pty
import struct
import termios

import pytest
from ctx.term import keys, terminal
from ctx.term.terminal import Terminal, TerminalError
from ctx.term.utility import Escape


@contextlib.contextmanager
def _fake_tty(**options):
    """A Terminal on a real pty slave (so enter() passes) with captured writes.

    The pty is never read from, so nothing can block; 24x20 is written to the
    window size so size() is deterministic without depending on the host.
    """
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 20, 0, 0))

    class Stdin:
        def fileno(self):
            return slave

    out = io.StringIO()
    try:
        yield Terminal(stdin=Stdin(), stdout=out, **options), out
    finally:
        os.close(master)
        os.close(slave)


class TestMouseReporting:
    def test_alternate_screen_enables_mouse(self):
        # enter() writes _ALTERNATE_SCREEN_ON; the wheel must be live from the
        # first frame, with no pref to toggle it.
        assert Escape.MOUSE_ON in terminal._ALTERNATE_SCREEN_ON

    def test_exit_disables_mouse(self):
        assert Escape.MOUSE_OFF in terminal._ALTERNATE_SCREEN_OFF

    def test_sgr_mouse_coordinates(self):
        assert "?1006h" in Escape.MOUSE_ON  # SGR 1006 for x;y coords

    def test_autowrap_is_off_while_the_frame_owns_the_screen(self):
        # Every painted row is padded to the terminal width, and a GPU-rendered
        # terminal that resolves the pending-wrap state by scrolling turns a
        # repaint into a scroll. Off on enter, back on before leaving.
        assert Escape.WRAP_OFF in terminal._ALTERNATE_SCREEN_ON
        assert Escape.WRAP_ON in terminal._ALTERNATE_SCREEN_OFF
        assert terminal._ALTERNATE_SCREEN_OFF.index(
            Escape.WRAP_ON
        ) < terminal._ALTERNATE_SCREEN_OFF.index("?1049l")

    def test_signal_cleanup_restores_terminal(self):
        called = False

        class DummyTerminal(terminal.Terminal):
            def __init__(self):
                pass

            def exit(self, replay=None):
                nonlocal called
                called = True

        dummy = DummyTerminal()
        terminal._ACTIVE_TERMINALS.add(dummy)
        try:
            terminal._close_terminals()
            assert called is True
        finally:
            terminal._ACTIVE_TERMINALS.discard(dummy)


class TestScreenOptions:
    """Default options reproduce the old lifecycle; each option removes its escapes."""

    def test_defaults_are_byte_identical_to_the_old_sequences(self):
        term = Terminal()
        assert term.alternate_screen is True
        assert term.mouse is True
        assert term.focus_events is False
        assert term._enter_sequences() == terminal._ALTERNATE_SCREEN_ON + "\x1b[2J\x1b[H"
        assert term._exit_sequences() == terminal._ALTERNATE_SCREEN_OFF

    def test_dumb_terminal_gets_no_escape_at_all(self, monkeypatch):
        monkeypatch.setenv("TERM", "dumb")
        with _fake_tty() as (term, out):
            term.enter()
            assert out.getvalue() == ""  # no alt screen, mouse, paste or clear
            _reset(out)
            term.exit()
            assert out.getvalue() == ""

    def test_no_color_terminal_still_gets_the_lifecycle(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        with _fake_tty() as (term, out):
            term.enter()
            assert out.getvalue() == terminal._ALTERNATE_SCREEN_ON + "\x1b[2J\x1b[H"
            term.exit()

    def test_enter_and_exit_write_only_the_historical_sequences(self):
        with _fake_tty() as (term, out):
            term.enter()
            assert out.getvalue() == terminal._ALTERNATE_SCREEN_ON + "\x1b[2J\x1b[H"
            _reset(out)
            term.exit()
            assert out.getvalue() == terminal._ALTERNATE_SCREEN_OFF

    def test_inline_mode_skips_the_screen_switch_and_keeps_the_cursor(self):
        with _fake_tty(alternate_screen=False) as (term, out):
            term.enter()
            written = out.getvalue()
            assert written == Escape.PASTE_ON + Escape.MOUSE_ON
            assert "?1049h" not in written  # no alternate screen
            assert "?25l" not in written  # cursor stays visible
            assert "?7l" not in written  # ordinary wrapping stays on
            _reset(out)
            term.exit()
            assert out.getvalue() == Escape.MOUSE_OFF + Escape.PASTE_OFF
            assert "?1049l" not in out.getvalue()

    def test_mouse_off_emits_and_restores_no_mouse_mode(self):
        with _fake_tty(mouse=False) as (term, out):
            term.enter()
            assert "?1000h" not in out.getvalue()
            _reset(out)
            term.exit()
            assert "?1000l" not in out.getvalue()
            # Everything other than the mouse pair is unchanged.
            assert out.getvalue() == terminal._ALTERNATE_SCREEN_OFF.replace(Escape.MOUSE_OFF, "")

    def test_focus_events_are_opt_in_and_restored(self):
        with _fake_tty(focus_events=True) as (term, out):
            term.enter()
            assert Escape.FOCUS_ON in out.getvalue()
            _reset(out)
            term.exit()
            assert out.getvalue() == (
                Escape.MOUSE_OFF
                + Escape.FOCUS_OFF
                + Escape.PASTE_OFF
                + Escape.CURSOR_SHOW
                + Escape.WRAP_ON
                + Escape.ALT_SCREEN_OFF
            )

    def test_inline_and_mouse_off_is_paste_only(self):
        term = Terminal(alternate_screen=False, mouse=False)
        assert term._enter_sequences() == Escape.PASTE_ON
        assert term._exit_sequences() == Escape.PASTE_OFF

    def test_non_tty_still_raises_before_any_escape_is_written(self):
        stdin, read_fd, write_fd = _pipe_stdin()
        out = io.StringIO()
        try:
            term = Terminal(stdin=stdin, stdout=out, alternate_screen=False, mouse=False)
            with pytest.raises(TerminalError, match="not a terminal"):
                term.enter()
            assert out.getvalue() == ""
        finally:
            os.close(read_fd)
            os.close(write_fd)


def _reset(out):
    """Clear the captured output between enter() and exit()."""
    out.seek(0)
    out.truncate()


def _window_text(monkeypatch, action, env=None):
    """Bytes ``action(term)`` writes on a capable tty under ``env``."""
    for name, value in (env or {}).items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    with _fake_tty() as (term, out):
        term.enter()
        _reset(out)
        action(term)
        text = out.getvalue()
        term.exit()  # leave nothing in _ACTIVE_TERMINALS for the atexit hook
        return text


class TestScrollbackReplay:
    """Rows survive the exit in inline mode; plain lines, clipped to the width."""

    def test_inline_exit_writes_the_rows_then_shows_the_cursor(self):
        with _fake_tty(alternate_screen=False, mouse=False) as (term, out):
            term.enter()
            _reset(out)
            term.exit(replay=["first", "second"])
            assert out.getvalue() == (
                Escape.PASTE_OFF + "\rfirst\r\n\rsecond\r\n" + "\x1b[0m" + Escape.CURSOR_SHOW
            )

    def test_alt_screen_exit_ignores_the_replay(self):
        with _fake_tty() as (term, out):
            term.enter()
            _reset(out)
            term.exit(replay=["first", "second"])
            assert out.getvalue() == terminal._ALTERNATE_SCREEN_OFF

    def test_trailing_blank_rows_are_dropped_but_inner_ones_kept(self):
        with _fake_tty(alternate_screen=False, mouse=False) as (term, out):
            term.enter()
            _reset(out)
            term.exit(replay=["a", "", "b", "   ", "\x1b[0m   "])
            assert out.getvalue() == (
                Escape.PASTE_OFF + "\ra\r\n\r\r\n\rb\r\n" + "\x1b[0m" + Escape.CURSOR_SHOW
            )

    def test_rows_are_clipped_to_the_terminal_width(self):
        with _fake_tty(alternate_screen=False, mouse=False) as (term, out):  # 20 cols
            term.enter()
            _reset(out)
            term.exit(replay=["x" * 40])
            assert out.getvalue() == (
                Escape.PASTE_OFF + "\r" + "x" * 20 + "\r\n" + "\x1b[0m" + Escape.CURSOR_SHOW
            )

    def test_explicit_cols_beats_the_screen_width(self):
        with _fake_tty(alternate_screen=False, mouse=False) as (term, out):
            term.enter()
            _reset(out)
            term.write_scrollback(["hello world"], cols=5)
            assert out.getvalue() == "\rhello\r\n\x1b[0m"
            term.exit()

    def test_colour_survives_the_clip(self):
        with _fake_tty(alternate_screen=False, mouse=False) as (term, out):
            term.enter()
            _reset(out)
            term.write_scrollback(["\x1b[31m" + "x" * 30 + "\x1b[0m"], cols=10)
            written = out.getvalue()
            assert written.startswith("\r\x1b[31m" + "x" * 10)
            assert "\x1b[0m" in written  # the style is closed at the cut
            assert written.count("x") == 10
            term.exit()

    def test_nothing_to_replay_writes_nothing(self):
        with _fake_tty(alternate_screen=False, mouse=False) as (term, out):
            term.enter()
            _reset(out)
            term.exit(replay=[])
            assert out.getvalue() == Escape.PASTE_OFF

    def test_dumb_terminal_gets_plain_text_without_styles(self, monkeypatch):
        monkeypatch.setenv("TERM", "dumb")
        with _fake_tty(alternate_screen=False, mouse=False) as (term, out):
            term.enter()
            _reset(out)
            term.write_scrollback(["\x1b[31mred\x1b[0m"], cols=10)
            assert out.getvalue() == "\rred\r\n"
            term.exit()


class TestWindowState:
    """Title/notify/progress/bell: exact bytes when supported, silence otherwise."""

    def test_title_is_osc_0(self, monkeypatch):
        text = _window_text(monkeypatch, lambda t: t.set_title("ctx — running bash"))
        assert text == "\x1b]0;ctx — running bash\x07"

    def test_title_cannot_smuggle_a_second_escape(self, monkeypatch):
        text = _window_text(monkeypatch, lambda t: t.set_title("a\x07b\x1b]0;evil\nc"))
        assert text == "\x1b]0;ab]0;evilc\x07"
        assert text.count("\x07") == 1

    def test_title_is_cleared_on_exit_so_the_tab_does_not_keep_ctx(self, monkeypatch):
        with _fake_tty() as (term, out):
            term.enter()
            term.set_title("ctx")
            _reset(out)
            term.exit()
            assert out.getvalue().startswith("\x1b]0;\x07")

    def test_untitled_exit_writes_no_clear(self, monkeypatch):
        with _fake_tty() as (term, out):
            term.enter()
            _reset(out)
            term.exit()
            assert out.getvalue() == terminal._ALTERNATE_SCREEN_OFF

    def test_empty_title_is_a_no_op(self, monkeypatch):
        assert _window_text(monkeypatch, lambda t: t.set_title("")) == ""
        assert _window_text(monkeypatch, lambda t: t.set_title("\x00\x1b")) == ""

    def test_legacy_terminal_gets_no_title(self, monkeypatch):
        assert _window_text(monkeypatch, lambda t: t.set_title("ctx"), {"TERM": "linux"}) == ""

    def test_notify_uses_osc_9_where_it_is_understood(self, monkeypatch):
        for env in (
            {"TERM": "xterm-kitty"},
            {"TERM": "xterm-256color", "TERM_PROGRAM": "iTerm.app"},
            {"TERM": "xterm-256color", "WT_SESSION": "1"},
            {"TERM": "xterm-256color", "KITTY_WINDOW_ID": "3"},
        ):
            text = _window_text(monkeypatch, lambda t: t.notify("turn finished"), env)
            assert text == "\x1b]9;turn finished\x07", env

    def test_notify_uses_osc_777_where_that_is_the_protocol(self, monkeypatch):
        for env in ({"TERM": "rxvt-unicode-256color"}, {"TERM": "foot-extra"}):
            text = _window_text(monkeypatch, lambda t: t.notify("done", title="ctx"), env)
            assert text == "\x1b]777;notify;ctx;done\x07", env

    def test_notify_is_silent_on_an_unknown_terminal(self, monkeypatch):
        assert (
            _window_text(monkeypatch, lambda t: t.notify("done"), {"TERM": "xterm-256color"}) == ""
        )

    def test_notify_body_is_sanitised(self, monkeypatch):
        text = _window_text(monkeypatch, lambda t: t.notify("a\x07b\nc"), {"WT_SESSION": "1"})
        assert text == "\x1b]9;abc\x07"

    def test_progress_only_where_the_terminal_advertises_it(self, monkeypatch):
        expected = "\x1b]9;4;1;42\x07"
        for env in (
            {"TERM": "xterm-kitty"},
            {"TERM": "xterm-256color", "WT_SESSION": "1"},
            {"TERM": "xterm-256color", "TERM_PROGRAM": "WezTerm"},
            {"TERM": "xterm-256color", "VTE_VERSION": "7000"},
            {"TERM": "xterm-256color", "ConEmuANSI": "ON"},
        ):
            text = _window_text(monkeypatch, lambda t: t.set_progress(0.42), env)
            assert text == expected, env

    def test_progress_degrades_to_nothing(self, monkeypatch):
        for env in (
            {"TERM": "xterm-256color"},
            {"TERM": "xterm-256color", "VTE_VERSION": "5000"},
            {"TERM": "linux"},
        ):
            assert _window_text(monkeypatch, lambda t: t.set_progress(0.42), env) == "", env

    def test_progress_clamps_and_clears(self, monkeypatch):
        env = {"TERM": "xterm-256color", "WT_SESSION": "1"}
        assert (
            _window_text(monkeypatch, lambda t: t.set_progress(1.5), env) == "\x1b]9;4;1;100\x07"
        )
        assert _window_text(monkeypatch, lambda t: t.set_progress(-2), env) == "\x1b]9;4;1;0\x07"
        assert _window_text(monkeypatch, lambda t: t.set_progress(None), env) == "\x1b]9;4;0\x07"

    def test_progress_is_cleared_on_exit(self, monkeypatch):
        monkeypatch.setenv("WT_SESSION", "1")
        with _fake_tty() as (term, out):
            term.enter()
            term.set_progress(0.5)
            _reset(out)
            term.exit()
            assert out.getvalue().startswith("\x1b]9;4;0\x07")

    def test_bell_is_one_bel(self, monkeypatch):
        assert _window_text(monkeypatch, lambda t: t.bell()) == "\x07"

    def test_everything_is_silent_on_a_dumb_terminal(self, monkeypatch):
        env = {"TERM": "dumb"}
        for action in (
            lambda t: t.set_title("x"),
            lambda t: t.notify("x"),
            lambda t: t.set_progress(0.5),
            lambda t: t.bell(),
        ):
            assert _window_text(monkeypatch, action, env) == ""

    def test_no_color_silences_notifications(self, monkeypatch):
        assert (
            _window_text(
                monkeypatch, lambda t: t.notify("x"), {"WT_SESSION": "1", "NO_COLOR": "1"}
            )
            == ""
        )

    def test_non_tty_stdout_is_a_no_op_and_never_raises(self):
        read_fd, write_fd = os.pipe()
        written = []

        class Stdout:
            def fileno(self):
                return write_fd

            def write(self, data):
                written.append(data)
                return len(data)

            def flush(self):
                pass

        try:
            term = Terminal(stdin=None, stdout=Stdout())
            term.set_title("x")
            term.notify("x")
            term.set_progress(0.5)
            term.bell()
            term.exit()
            assert written == []
        finally:
            os.close(read_fd)
            os.close(write_fd)


def test_enter_keeps_the_tty_blocking():
    """stdin and stdout share one fd; O_NONBLOCK would drop whole frames."""
    master, slave = pty.openpty()

    class Stdin:
        def fileno(self):
            return slave

    class Stdout:
        def write(self, data):
            return len(data)

        def flush(self):
            pass

    try:
        term = terminal.Terminal(stdin=Stdin(), stdout=Stdout())
        term.enter()
        try:
            assert os.get_blocking(slave) is True
        finally:
            term.exit()
    finally:
        os.close(master)
        os.close(slave)


def _pipe_stdin():
    """A stdin-like object backed by a pipe (never a tty)."""
    read_fd, write_fd = os.pipe()

    class Stdin:
        def fileno(self):
            return read_fd

    return Stdin(), read_fd, write_fd


def test_enter_rejects_non_tty_stdin():
    stdin, read_fd, write_fd = _pipe_stdin()
    try:
        term = Terminal(stdin=stdin)
        with pytest.raises(TerminalError, match="not a terminal"):
            term.enter()
        assert term._running is False
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_read_available_latches_eof_instead_of_polling_forever():
    stdin, read_fd, write_fd = _pipe_stdin()
    try:
        term = Terminal(stdin=stdin, stdout=None)
        # Nothing pending: empty, not EOF.
        assert term.read_available() == b""
        assert term.eof is False
        # Writer closes: the read end reports EOF exactly once, then latches.
        os.close(write_fd)
        write_fd = -1
        assert term.read_available() == b""
        assert term.eof is True
        # Subsequent calls short-circuit without touching the fd.
        assert term.read_available() == b""
        assert term.eof is True
    finally:
        os.close(read_fd)
        if write_fd != -1:
            os.close(write_fd)


class TestWindowsConsole:
    """Windows raw mode, exercised through fakes (no console needed)."""

    def test_raw_input_mode_clears_cooked_bits_and_sets_vt(self):
        cooked = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0040  # processed/line/echo/mouse/quick
        mode = terminal._win_in_mode(cooked)
        assert mode & 0x0001 == 0  # ENABLE_PROCESSED_INPUT off (Ctrl+C arrives as input)
        assert mode & 0x0002 == 0  # ENABLE_LINE_INPUT off
        assert mode & 0x0004 == 0  # ENABLE_ECHO_INPUT off
        assert mode & 0x0040 == 0  # ENABLE_QUICK_EDIT_MODE off
        assert mode & 0x0200  # ENABLE_VIRTUAL_TERMINAL_INPUT on
        assert mode & 0x0008  # ENABLE_WINDOW_INPUT on
        assert mode & 0x0010  # unrelated bits (mouse) preserved

    def test_raw_output_mode_enables_vt_and_disables_wrap(self):
        mode = terminal._win_out_mode(0x0002)
        assert mode & 0x0004  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        assert mode & 0x0002 == 0  # ENABLE_WRAP_AT_EOL_OUTPUT off

    def test_backend_sets_raw_then_restores(self):
        class FakeApi:
            def __init__(self):
                self.modes = {-10: 0x0007, -11: 0x0003}
                self.sets = []
                self.in_cp = 850
                self.out_cp = 850

            def get_std_handle(self, which):
                return which

            def get_console_mode(self, handle):
                return self.modes[handle]

            def set_console_mode(self, handle, mode):
                self.sets.append((handle, mode))
                self.modes[handle] = mode
                return True

            def wait_readable(self, handle, timeout_ms):
                return True

            def read(self, handle, max_bytes):
                return b"a"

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

        api = FakeApi()
        console = terminal._WindowsConsole(api=api)
        saved = console.enter()
        assert api.sets[0] == (-10, terminal._win_in_mode(0x0007))
        assert api.sets[1] == (-11, terminal._win_out_mode(0x0003))
        assert (api.in_cp, api.out_cp) == (65001, 65001)
        console.exit(saved)
        assert api.modes == {-10: 0x0007, -11: 0x0003}
        assert (api.in_cp, api.out_cp) == (850, 850)

    def test_backend_refuses_a_console_without_vt_input(self):
        class FakeApi:
            def get_std_handle(self, which):
                return which

            def get_console_mode(self, handle):
                return 0x0007

            def set_console_mode(self, handle, mode):
                return False

            def get_console_cp(self):
                return 850

            def get_console_output_cp(self):
                return 850

            def set_console_cp(self, codepage):
                return True

            def set_console_output_cp(self, codepage):
                return True

            def wait_readable(self, handle, timeout_ms):
                return True

            def read(self, handle, max_bytes):
                return b""

            def console_size(self, handle):
                return (24, 80)

        with pytest.raises(OSError):
            terminal._WindowsConsole(api=FakeApi()).enter()

    def test_terminal_drives_the_windows_backend(self, monkeypatch):
        writes = []

        class FakeConsole:
            def __init__(self):
                self.saved = ("handle", 1)
                self.chunks = [b"\x1b[A", b"x"]
                self.exited_with = None

            def enter(self):
                return self.saved

            def exit(self, saved):
                self.exited_with = saved

            def readable(self, timeout):
                return bool(self.chunks)

            def read(self, max_bytes):
                return self.chunks.pop(0) if self.chunks else b""

            def size(self):
                return (40, 120)

        class Stdin:
            def fileno(self):
                return 0

            def isatty(self):
                return True

        class Stdout:
            def write(self, data):
                writes.append(data)
                return len(data)

            def flush(self):
                pass

        monkeypatch.setattr(terminal, "_on_windows", lambda: True)
        fake = FakeConsole()
        term = Terminal(stdin=Stdin(), stdout=Stdout())
        term._console_backend = fake
        term.enter()
        try:
            assert term._win_saved == fake.saved
            assert terminal._ALTERNATE_SCREEN_ON in "".join(writes)
            assert term.read_available() == b"\x1b[A"
            assert term.read_available() == b"x"
            assert term.read_available() == b""
            assert term.eof is False  # an empty console read is not EOF
            assert term.size() == (40, 120)
        finally:
            term.exit()
        assert fake.exited_with == fake.saved

    def test_windows_enter_rejects_non_tty_stdin(self, monkeypatch):
        class Stdin:
            def fileno(self):
                return 0

            def isatty(self):
                return False

        monkeypatch.setattr(terminal, "_on_windows", lambda: True)
        term = Terminal(stdin=Stdin(), stdout=None)
        with pytest.raises(TerminalError, match="not a terminal"):
            term.enter()
        assert term._running is False


def test_eof_on_pty_hangup_via_eio():
    """Closing the pty master makes the slave read fail with EIO on Linux."""
    master, slave = pty.openpty()

    class Stdin:
        def fileno(self):
            return slave

    try:
        term = Terminal(stdin=Stdin(), stdout=None)
        os.close(master)
        # Drain whatever the hangup delivered, then the next read reports EIO.
        for _ in range(3):
            term.read_available()
        assert term.eof is True
    finally:
        os.close(slave)


class TestAmbiguousProbe:
    """The width probe asks only a terminal that can answer a cursor report."""

    def test_a_dumb_terminal_is_never_asked(self, monkeypatch):
        # TERM=dumb has no escape parser, so the report would be echoed as the
        # two literal strings: write nothing and let the caller assume 1 cell.
        monkeypatch.setenv("TERM", "dumb")
        with _fake_tty() as (term, out):
            term._running = True
            assert term.probe_ambiguous(timeout=0.05) == (None, b"")
            assert out.getvalue() == ""

    def test_a_terminal_that_is_not_running_is_never_asked(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-256color")
        with _fake_tty() as (term, out):
            assert term.probe_ambiguous(timeout=0.05) == (None, b"")
            assert out.getvalue() == ""


class TestKeyboardProtocol:
    """The kitty keyboard protocol: opt-in, detected, pushed and popped."""

    PUSH = Escape.KEYBOARD_PUSH.format(terminal._KEYBOARD_FLAGS)

    @pytest.fixture(autouse=True)
    def clean_state(self, monkeypatch):
        monkeypatch.delenv("VX_KEYBOARD_PROTOCOL", raising=False)
        monkeypatch.delenv("KITTY_WINDOW_ID", raising=False)
        monkeypatch.delenv("TERM_PROGRAM", raising=False)
        keys.set_keyboard_protocol(False)
        yield
        keys.set_keyboard_protocol(False)

    def test_off_by_default_so_nothing_moves_for_existing_hosts(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        term = Terminal()
        assert term.keyboard_protocol is False
        assert term.keyboard_protocol_active is False
        assert self.PUSH not in term._enter_sequences()
        assert Escape.KEYBOARD_POP not in term._exit_sequences()

    def test_push_on_enter_and_pop_on_exit(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            term.enter()
            written = out.getvalue()
            assert self.PUSH in written
            # After the alternate screen is current: the stack is per screen.
            assert written.index(self.PUSH) > written.index("?1049h")
            assert term.keyboard_protocol_active is True
            assert keys.keyboard_protocol() is True
            _reset(out)
            term.exit()
            teardown = out.getvalue()
            assert teardown.startswith(Escape.KEYBOARD_POP)
            assert teardown.index(Escape.KEYBOARD_POP) < teardown.index("?1049l")
            assert term.keyboard_protocol_active is False
            assert keys.keyboard_protocol() is False

    def test_enter_writes_the_exact_sequence(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            term.enter()
            assert out.getvalue() == (
                Escape.ALT_SCREEN_ON
                + Escape.CURSOR_HIDE
                + Escape.PASTE_ON
                + Escape.MOUSE_ON
                + self.PUSH
                + Escape.WRAP_OFF
                + "\x1b[2J\x1b[H"
            )
            term.exit()

    def test_inline_mode_pushes_too_it_is_input_not_painting(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty(alternate_screen=False, mouse=False, keyboard_protocol=True) as (term, out):
            term.enter()
            assert out.getvalue() == Escape.PASTE_ON + self.PUSH
            _reset(out)
            term.exit()
            assert out.getvalue() == Escape.KEYBOARD_POP + Escape.PASTE_OFF

    def test_a_terminal_that_does_not_advertise_it_gets_nothing(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-256color")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            term.enter()
            assert self.PUSH not in out.getvalue()
            assert term.keyboard_protocol_active is False
            assert keys.keyboard_protocol() is False
            _reset(out)
            term.exit()
            assert Escape.KEYBOARD_POP not in out.getvalue()

    def test_a_dumb_terminal_gets_nothing_even_when_forced(self, monkeypatch):
        monkeypatch.setenv("TERM", "dumb")
        monkeypatch.setenv("VX_KEYBOARD_PROTOCOL", "1")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            term.enter()
            assert out.getvalue() == ""
            assert term.keyboard_protocol_active is False
            term.exit()
            assert out.getvalue() == ""

    def test_non_tty_stdout_is_a_silent_no_op(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        out = os.fdopen(os.pipe()[1], "w")
        try:
            term = Terminal(stdin=object(), stdout=out, keyboard_protocol=True)
            assert term._keyboard_push() == ""
        finally:
            out.close()

    def test_env_forces_it_on_where_detection_misses(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-256color")
        monkeypatch.setenv("VX_KEYBOARD_PROTOCOL", "1")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            term.enter()
            assert self.PUSH in out.getvalue()
            term.exit()

    def test_env_forces_it_off(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        monkeypatch.setenv("VX_KEYBOARD_PROTOCOL", "0")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            term.enter()
            assert self.PUSH not in out.getvalue()
            term.exit()

    def test_detection_recognises_the_terminals_that_ship_it(self, monkeypatch):
        for term in ("xterm-kitty", "wezterm", "foot", "xterm-ghostty", "alacritty"):
            monkeypatch.setenv("TERM", term)
            assert terminal.keyboard_protocol_supported(), term
        monkeypatch.setenv("TERM", "screen-256color")
        assert not terminal.keyboard_protocol_supported()
        monkeypatch.setenv("TERM_PROGRAM", "WezTerm")
        assert terminal.keyboard_protocol_supported()
        monkeypatch.delenv("TERM_PROGRAM")
        monkeypatch.setenv("KITTY_WINDOW_ID", "1")
        assert terminal.keyboard_protocol_supported()

    def test_teardown_on_an_exception_pops_and_clears_the_flag(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            with pytest.raises(RuntimeError, match="boom"), term:
                _reset(out)
                raise RuntimeError("boom")
            assert out.getvalue().startswith(Escape.KEYBOARD_POP)
            assert keys.keyboard_protocol() is False

    def test_signal_cleanup_pops_the_flags(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty(keyboard_protocol=True) as (term, out):
            term.enter()
            _reset(out)
            terminal._close_terminals()
            assert out.getvalue().startswith(Escape.KEYBOARD_POP)
            assert keys.keyboard_protocol() is False

    def test_a_kitty_escape_reaches_the_decoder_as_a_chord(self, monkeypatch):
        # The capability flag the decoder reads is the one enter() sets.
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty(keyboard_protocol=True) as (term, _):
            term.enter()
            decoder = keys.Decoder(structured=True)
            (event,) = decoder.feed(b"\x1b[13;2u")
            assert event.chord == "shift+enter"
            assert keys.Bindings().on("shift+enter", "newline").lookup(event) == "newline"
            term.exit()


class TestNonFdStreams:
    def test_read_available_without_a_fd_is_empty(self):
        term = Terminal(stdin=io.StringIO("x"), stdout=io.StringIO())
        assert term.read_available() == b""

    def test_size_without_a_fd_uses_environment_fallback(self, monkeypatch):
        def unavailable():
            raise OSError("no terminal")

        monkeypatch.setattr(terminal.shutil, "get_terminal_size", unavailable)
        monkeypatch.setenv("LINES", "33")
        monkeypatch.setenv("COLUMNS", "111")
        term = Terminal(stdin=io.StringIO("x"), stdout=io.StringIO())
        size = term.size()
        assert isinstance(size, terminal.TerminalSize)
        assert size == (33, 111)
        assert (size.rows, size.cols) == (33, 111)

    def test_bad_environment_dimensions_fall_back(self, monkeypatch):
        def unavailable():
            raise OSError("no terminal")

        monkeypatch.setattr(terminal.shutil, "get_terminal_size", unavailable)
        monkeypatch.setenv("LINES", "abc")
        monkeypatch.setenv("COLUMNS", "-5")
        term = Terminal(stdin=io.StringIO("x"), stdout=io.StringIO())
        assert term.size() == (24, 80)

    def test_write_without_stdout_is_a_noop(self):
        term = Terminal(stdin=io.StringIO("x"), stdout=None)
        term.write("ignored")

    def test_signal_handler_keeps_an_ignored_signal_ignored(self, monkeypatch):
        import signal

        monkeypatch.setitem(terminal._OLD_SIGNAL_HANDLERS, signal.SIGTERM, signal.SIG_IGN)
        terminal._handle_signal(signal.SIGTERM, None)


class TestMouseModesAndPointer:
    def test_mouse_modes_request_any_motion_and_fallbacks(self):
        for mode in ("1000h", "1002h", "1003h", "1015h", "1006h"):
            assert f"?{mode}" in Escape.MOUSE_ON
        for mode in ("1000l", "1002l", "1003l", "1015l", "1006l"):
            assert f"?{mode}" in Escape.MOUSE_OFF

    def test_mouse_off_never_requests_mouse_modes(self):
        with _fake_tty(mouse=False) as (term, out):
            term.enter()
            assert "?1000h" not in out.getvalue()
            assert "?1006h" not in out.getvalue()
            _reset(out)
            term.exit()
            assert "?1000l" not in out.getvalue()

    def test_pointer_shape_is_best_effort_by_terminal(self, monkeypatch):
        monkeypatch.delenv("VX_POINTER_SHAPES", raising=False)
        monkeypatch.setenv("TERM", "xterm-256color")
        with _fake_tty() as (term, out):
            assert term.set_pointer("pointer") is False
            assert out.getvalue() == ""

    def test_pointer_shape_is_sent_and_reset_on_exit(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty() as (term, out):
            term.enter()
            _reset(out)
            assert term.set_pointer("pointer") is True
            assert out.getvalue() == "\x1b]22;pointer\x07"
            out.seek(0)
            out.truncate()
            term.exit()
            assert out.getvalue().startswith("\x1b]22;default\x07")

    def test_pointer_shape_rejects_unknown_names(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-kitty")
        with _fake_tty() as (term, out):
            term.enter()
            try:
                _reset(out)
                assert term.set_pointer("not-a-real-shape") is False
                assert out.getvalue() == ""
            finally:
                term.exit()

    def test_pointer_shape_env_override(self, monkeypatch):
        monkeypatch.setenv("TERM", "xterm-256color")
        monkeypatch.setenv("VX_POINTER_SHAPES", "1")
        assert terminal.pointer_shapes_supported() is True
        monkeypatch.setenv("VX_POINTER_SHAPES", "0")
        monkeypatch.setenv("TERM", "xterm-kitty")
        assert terminal.pointer_shapes_supported() is False


class TestMousePixels:
    def test_probe_reads_the_cell_size_reply(self, monkeypatch):
        term = Terminal(stdin=io.StringIO("x"), stdout=io.StringIO(), mouse_pixels=True)
        term._running = True
        monkeypatch.setattr(terminal, "_is_tty", lambda fd: True)
        monkeypatch.setattr(terminal, "_stdout_is_tty", lambda out: True)
        chunks = [b"\x1b[6;20;10t"]
        monkeypatch.setattr(term, "_wait_readable", lambda timeout: bool(chunks))
        monkeypatch.setattr(term, "_read_fd", lambda n: chunks.pop(0) if chunks else b"")
        assert term._probe_cell_pixels(timeout=0.05) == (10, 20)

    def test_probe_leaves_user_bytes_in_early_input(self, monkeypatch):
        term = Terminal(stdin=io.StringIO("x"), stdout=io.StringIO(), mouse_pixels=True)
        term._running = True
        monkeypatch.setattr(terminal, "_is_tty", lambda fd: True)
        monkeypatch.setattr(terminal, "_stdout_is_tty", lambda out: True)
        chunks = [b"a\x1b[6;20;10tb"]
        monkeypatch.setattr(term, "_wait_readable", lambda timeout: bool(chunks))
        monkeypatch.setattr(term, "_read_fd", lambda n: chunks.pop(0) if chunks else b"")
        assert term._probe_cell_pixels(timeout=0.05) == (10, 20)
        assert term.early_input == b"ab"

    def test_pixel_mode_enables_1016_and_converts_coordinates(self, monkeypatch):
        out = io.StringIO()
        term = Terminal(stdin=io.StringIO("x"), stdout=out, mouse_pixels=True)
        term._running = True
        monkeypatch.setattr(term, "_probe_cell_pixels", lambda **kw: (10, 20))
        try:
            term._activate_mouse_pixels()
            assert "\x1b[?1016h" in out.getvalue()
            decoder = keys.Decoder()
            assert decoder.feed(b"\x1b[<0;101;41M") == ["mouse:left:11:3"]
            assert "?1016l" in term._exit_sequences()
            term.exit()
            assert decoder.feed(b"\x1b[<0;101;41M") == ["mouse:left:101:41"]
        finally:
            from ctx.term import mouse

        mouse.set_cell_size(None)

    def test_pixel_mode_falls_back_when_probe_is_unanswered(self, monkeypatch):
        out = io.StringIO()
        term = Terminal(stdin=io.StringIO("x"), stdout=out, mouse_pixels=True)
        term._running = True
        monkeypatch.setattr(term, "_probe_cell_pixels", lambda **kw: None)
        term._activate_mouse_pixels()
        assert "?1016h" not in out.getvalue()
        assert term._pixel_mouse_active is False


def test_exit_survives_a_dead_tty(monkeypatch):
    def dead(_fd, _when, _attrs):
        raise termios.error(5, "Input/output error")

    monkeypatch.setattr(termios, "tcsetattr", dead)
    with _fake_tty() as (term, out):
        term.enter()
        term.exit()
    assert "?1049l" in out.getvalue()


def test_dead_stdout_write_is_swallowed_and_stream_released_on_exit():
    class FlushFails:
        def __init__(self):
            self.writes = 0
            self.closed = False

        def write(self, data):
            self.writes += 1
            return len(data)

        def flush(self):
            raise OSError(5, "Input/output error")

        def close(self):
            self.closed = True

    out = FlushFails()
    term = Terminal(stdin=io.StringIO("x"), stdout=out)
    term._running = True
    term.write("frame")
    assert out.writes == 1
    term.write("second frame")  # skipped once the stream is known dead
    assert out.writes == 1
    term.exit()
    assert out.closed is True


def test_closed_pty_does_not_leave_a_dirty_stdout_buffer():
    """A pty closed mid-run must not fail sys.stdout's shutdown flush (exit 120)."""
    master, slave = pty.openpty()
    out = os.fdopen(os.dup(slave), "w", encoding="utf-8", buffering=1)

    class Stdin:
        def fileno(self):
            return slave

    term = Terminal(stdin=Stdin(), stdout=out)
    try:
        term.enter()
        os.close(master)
        master = -1
        term.write("frame \u2502\r\n")
        term.write("frame 2 \u2502\r\n")
        term.exit()
        assert out.closed is True
    finally:
        if master != -1:
            os.close(master)
        os.close(slave)
