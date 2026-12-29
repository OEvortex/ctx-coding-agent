"""Raw terminal access: bracketed keys, window size, alternate screen.

Stdlib only. POSIX uses termios/tty/select/ioctl; Windows uses the Win32
console API through ``ctypes`` (``kernel32``): VT input so the console
delivers the same escape sequences a POSIX terminal does, VT output so SGR
and the alternate screen work, and raw input mode (no echo, no line editing,
no Ctrl+C processing) equivalent to ``tty.setraw``. That needs a modern
console — Windows Terminal, or conhost on Windows 10+ with VT support —
because the input-translation layer is what VT input provides. No third-party
imports on either platform.
"""

from __future__ import annotations

import atexit
import contextlib
import errno
import os
import select
import shutil
import signal
import sys
import time
import unicodedata
from collections.abc import Sequence
from typing import Any, NamedTuple, Protocol

from ctx.term.utility import CELL_SIZE_RE, CPR_RE, Escape

try:
    import termios
    import tty
except ImportError:  # non-POSIX (e.g. Windows): the TUI cannot run
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

#: Button events (clicks and the wheel) plus drag, any-motion (hover) and SGR
#: coordinates. On by default: reporting the pointer is what lets the wheel
#: scroll the transcript, and shift+drag remains the terminal's own
#: drag-select escape hatch. ``1002`` is kept as the drag fallback for
#: terminals that ignore the newer modes; unknown private modes are ignored.
#: SGR pixel coordinates are opt-in and need the cell pixel size to convert back.

#: Autowrap off for the session: every frame writes rows padded to the full
#: width, and on a terminal with wrapping still on, the last cell of such a row
#: leaves the cursor in the pending-wrap state. A GPU-rendered terminal that
#: resolves that state by scrolling turns a repaint into a scroll.

#: The individual pieces the enter/exit sequences are built from, so a host
#: can ask for any subset (see the ``Terminal`` options).
#: Focus reports: ``ESC [ I`` in, ``ESC [ O`` out. Emitted only on request;
#: decoding them stays in ``keys.py``.

#: Kitty keyboard protocol: push the enhancement flags on enter, pop them on
#: exit. The flags are disambiguate (1), report event types (2), report
#: alternate keys (4), report all keys (8), report associated text (16); a
#: terminal ignores bits it does not implement.
_KEYBOARD_FLAGS = 1 | 2 | 4 | 8 | 16
#: ``TERM`` substrings and ``TERM_PROGRAM`` values that implement the protocol.
_KEYBOARD_TERMS = ("kitty", "wezterm", "foot", "ghostty", "alacritty", "contour", "rio")
_KEYBOARD_PROGRAMS = frozenset({"kitty", "wezterm", "ghostty", "iterm.app", "rio", "warp"})

#: The default (full-screen, mouse-reporting) lifecycle, byte for byte.
_ALTERNATE_SCREEN_ON = (
    Escape.ALT_SCREEN_ON + Escape.CURSOR_HIDE + Escape.PASTE_ON + Escape.MOUSE_ON + Escape.WRAP_OFF
)
_ALTERNATE_SCREEN_OFF = (
    Escape.MOUSE_OFF
    + Escape.PASTE_OFF
    + Escape.CURSOR_SHOW
    + Escape.WRAP_ON
    + Escape.ALT_SCREEN_OFF
)

#: Window/tab title (OSC 0). An empty title is the documented "back to the
#: default", which is what exit writes.
#: Taskbar/tab progress (OSC 9;4, the ConEmu extension Windows Terminal, VTE,
#: kitty and WezTerm adopted). State 1 is a normal determinate bar, state 0
#: hides it again.
#: Desktop notification: OSC 9 takes one line (iTerm2, kitty, WezTerm,
#: Windows Terminal, ConEmu); OSC 777 takes ``notify;<title>;<body>``
#: (rxvt-unicode, foot).

#: Terminals that do not interpret OSC 0 as a window title: they would print
#: or ignore the bytes, so :meth:`Terminal.set_title` stays silent there.
_NO_TITLE_TERMS = frozenset(
    {"dumb", "unknown", "linux", "cons25", "ansi", "vt100", "vt220", "vt52"}
)
#: ``TERM_PROGRAM`` values known to raise an OSC 9 notification.
_NOTIFY_OSC9_PROGRAMS = frozenset({"iterm.app", "wezterm", "ghostty"})
#: ``TERM`` substrings that raise OSC 9 / OSC 777 respectively.
_NOTIFY_OSC9_TERMS = ("kitty", "wezterm", "ghostty")
_NOTIFY_OSC777_TERMS = ("rxvt", "foot")
#: ``VTE_VERSION`` is ``major*1000 + minor*10 + patch`` (0.68.0 = 6800):
#: VTE gained OSC 9;4 progress in 0.68.
_VTE_PROGRESS_VERSION = 6800
#: Kitty pointer-shape protocol (OSC 22). Best effort: terminals that do not
#: implement it ignore the sequence, and terminals that do get a real pointer.
_POINTER_TERMS = ("kitty", "wezterm", "ghostty", "foot", "contour")
_POINTER_PROGRAMS = frozenset({"kitty", "wezterm", "ghostty"})
_POINTER_SHAPES = frozenset(
    {
        "default",
        "text",
        "pointer",
        "crosshair",
        "cell",
        "wait",
        "progress",
        "help",
        "all-scroll",
        "no-drop",
        "not-allowed",
        "grab",
        "grabbing",
        "zoom-in",
        "zoom-out",
        "resize-n",
        "resize-ne",
        "resize-e",
        "resize-se",
        "resize-s",
        "resize-sw",
        "resize-w",
        "resize-nw",
        "resize-ns",
        "resize-ew",
        "resize-nesw",
        "resize-nwse",
        "context-menu",
        "copy",
        "alias",
        "move",
        "vertical-text",
    }
)
#: Cell pixel size Query: ``CSI 16 t``; the reply is ``CSI 6 ; h ; w t``.
#: Unicode categories dropped from a label before it goes into an escape:
#: controls (a BEL would end the OSC early), surrogates, line/paragraph breaks.
_CONTROL_CATEGORIES = frozenset({"Cc", "Cs", "Zl", "Zp"})

#: Device Status Report: the terminal answers with its cursor position.
#: ``ESC [ row ; col R`` (DECXCPR may repeat the ``?`` prefix).
#: The glyph the probe measures. Ambiguous-width is exactly what makes it 1 or 2.
_PROBE_GLYPH = "\u2502"

_ACTIVE_TERMINALS: set[Terminal] = set()
_SIGNALS_HOOKED = False
_ATEXIT_REGISTERED = False
_OLD_SIGNAL_HANDLERS: dict[int, Any] = {}

# -- Windows console (Win32) ---------------------------------------------------
#
# Console mode bitflags (wincon.h). Input modes clear the cooked-mode bits
# tty.setraw clears; output gains VT processing so the ANSI this toolkit emits
# is interpreted instead of printed, and loses wrap-at-EOL to match the
# autowrap-off the POSIX path enables with DEC 7.

_WIN_ENABLE_PROCESSED_INPUT = 0x0001
_WIN_ENABLE_LINE_INPUT = 0x0002
_WIN_ENABLE_ECHO_INPUT = 0x0004
_WIN_ENABLE_WINDOW_INPUT = 0x0008
_WIN_ENABLE_INSERT_MODE = 0x0020
_WIN_ENABLE_QUICK_EDIT_MODE = 0x0040
_WIN_ENABLE_EXTENDED_FLAGS = 0x0080
_WIN_ENABLE_VIRTUAL_TERMINAL_INPUT = 0x0200

_WIN_ENABLE_WRAP_AT_EOL_OUTPUT = 0x0002
_WIN_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004

_WIN_STD_INPUT_HANDLE = -10
_WIN_STD_OUTPUT_HANDLE = -11
_WIN_UTF8_CODEPAGE = 65001


def _on_windows() -> bool:
    return os.name == "nt"


def _win_in_mode(mode: int) -> int:
    """Console input mode equivalent to ``tty.setraw`` for stdin."""
    cooked = (
        _WIN_ENABLE_PROCESSED_INPUT
        | _WIN_ENABLE_LINE_INPUT
        | _WIN_ENABLE_ECHO_INPUT
        | _WIN_ENABLE_INSERT_MODE
        | _WIN_ENABLE_QUICK_EDIT_MODE
    )
    # ENABLE_EXTENDED_FLAGS is what makes clearing QUICK_EDIT/INSERT take
    # effect; without it a click on the console can still pause input.
    return (
        (mode & ~cooked)
        | _WIN_ENABLE_EXTENDED_FLAGS
        | _WIN_ENABLE_VIRTUAL_TERMINAL_INPUT
        | _WIN_ENABLE_WINDOW_INPUT
    )


def _win_out_mode(mode: int) -> int:
    """Console output mode: interpret VT escapes, no wrap-at-EOL."""
    return (mode | _WIN_ENABLE_VIRTUAL_TERMINAL_PROCESSING) & ~_WIN_ENABLE_WRAP_AT_EOL_OUTPUT


class _WindowsConsoleApi(Protocol):
    """The slice of ``kernel32`` the Windows backend needs (injectable)."""

    def get_std_handle(self, which: int) -> int: ...
    def get_console_mode(self, handle: int) -> int | None: ...
    def set_console_mode(self, handle: int, mode: int) -> bool: ...
    def wait_readable(self, handle: int, timeout_ms: int) -> bool: ...
    def read(self, handle: int, max_bytes: int) -> bytes: ...
    def console_size(self, handle: int) -> tuple[int, int] | None: ...
    def get_console_cp(self) -> int: ...
    def set_console_cp(self, codepage: int) -> bool: ...
    def get_console_output_cp(self) -> int: ...
    def set_console_output_cp(self, codepage: int) -> bool: ...


class _Kernel32ConsoleApi:
    """``_WindowsConsoleApi`` over ``ctypes``/``kernel32``. Windows only."""

    def __init__(self) -> None:
        import ctypes

        self._ctypes = ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # ty: ignore[missing-attribute]
        kernel32.GetStdHandle.argtypes = [ctypes.c_int]
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        kernel32.GetConsoleMode.restype = ctypes.c_int
        kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel32.SetConsoleMode.restype = ctypes.c_int
        kernel32.ReadFile.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_uint),
            ctypes.c_void_p,
        ]
        kernel32.ReadFile.restype = ctypes.c_int
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint

        class _SmallRect(ctypes.Structure):
            _fields_ = [
                ("Left", ctypes.c_short),
                ("Top", ctypes.c_short),
                ("Right", ctypes.c_short),
                ("Bottom", ctypes.c_short),
            ]

        class _Coord(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class _ScreenBufferInfo(ctypes.Structure):
            _fields_ = [
                ("dwSize", _Coord),
                ("dwCursorPosition", _Coord),
                ("wAttributes", ctypes.c_uint16),
                ("srWindow", _SmallRect),
                ("dwMaximumWindowSize", _Coord),
            ]

        self._SmallRect = _SmallRect
        self._ScreenBufferInfo = _ScreenBufferInfo
        kernel32.GetConsoleScreenBufferInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_ScreenBufferInfo),
        ]
        kernel32.GetConsoleScreenBufferInfo.restype = ctypes.c_int
        kernel32.GetConsoleCP.argtypes = []
        kernel32.GetConsoleCP.restype = ctypes.c_uint
        kernel32.SetConsoleCP.argtypes = [ctypes.c_uint]
        kernel32.SetConsoleCP.restype = ctypes.c_int
        kernel32.GetConsoleOutputCP.argtypes = []
        kernel32.GetConsoleOutputCP.restype = ctypes.c_uint
        kernel32.SetConsoleOutputCP.argtypes = [ctypes.c_uint]
        kernel32.SetConsoleOutputCP.restype = ctypes.c_int
        self._kernel32 = kernel32

    def get_std_handle(self, which: int) -> int:
        return int(self._kernel32.GetStdHandle(which) or 0)

    def get_console_mode(self, handle: int) -> int | None:
        mode = self._ctypes.c_uint(0)
        if not self._kernel32.GetConsoleMode(handle, self._ctypes.byref(mode)):
            return None
        return int(mode.value)

    def set_console_mode(self, handle: int, mode: int) -> bool:
        return bool(self._kernel32.SetConsoleMode(handle, self._ctypes.c_uint(mode)))

    def wait_readable(self, handle: int, timeout_ms: int) -> bool:
        # WAIT_OBJECT_0 (0): input is pending. A console handle signals when
        # an input record is available, which is how the POSIX select() path
        # learns a read will not block.
        return self._kernel32.WaitForSingleObject(handle, max(0, int(timeout_ms))) == 0

    def read(self, handle: int, max_bytes: int) -> bytes:
        buffer = self._ctypes.create_string_buffer(max(1, int(max_bytes)))
        read_count = self._ctypes.c_uint(0)
        ok = self._kernel32.ReadFile(
            handle, buffer, len(buffer), self._ctypes.byref(read_count), None
        )
        if not ok:
            return b""
        return buffer.raw[: read_count.value]

    def console_size(self, handle: int) -> tuple[int, int] | None:
        info = self._ScreenBufferInfo()
        if not self._kernel32.GetConsoleScreenBufferInfo(handle, self._ctypes.byref(info)):
            return None
        cols = int(info.srWindow.Right) - int(info.srWindow.Left) + 1
        rows = int(info.srWindow.Bottom) - int(info.srWindow.Top) + 1
        if rows <= 0 or cols <= 0:
            return None
        return rows, cols

    def get_console_cp(self) -> int:
        return int(self._kernel32.GetConsoleCP())

    def set_console_cp(self, codepage: int) -> bool:
        return bool(self._kernel32.SetConsoleCP(codepage))

    def get_console_output_cp(self) -> int:
        return int(self._kernel32.GetConsoleOutputCP())

    def set_console_output_cp(self, codepage: int) -> bool:
        return bool(self._kernel32.SetConsoleOutputCP(codepage))


class _WindowsConsole:
    """Raw-mode console for Windows: the ``termios``/``tty`` analogue.

    Duck-typed at the Terminal level (``enter``/``exit``/``readable``/
    ``read``/``size``) so tests can substitute a fake without a console.
    """

    def __init__(self, api: _WindowsConsoleApi | None = None) -> None:
        self._api = api

    def _backend(self) -> _WindowsConsoleApi:
        if self._api is None:
            self._api = _Kernel32ConsoleApi()
        return self._api

    def enter(self) -> tuple[Any, ...]:
        api = self._backend()
        handle_in = api.get_std_handle(_WIN_STD_INPUT_HANDLE)
        handle_out = api.get_std_handle(_WIN_STD_OUTPUT_HANDLE)
        saved_in = api.get_console_mode(handle_in)
        saved_out = api.get_console_mode(handle_out)
        if saved_in is None and saved_out is None:
            raise OSError("stdin/stdout is not a Windows console")
        saved_cp = api.get_console_cp()
        saved_out_cp = api.get_console_output_cp()

        def _restore() -> None:
            if saved_cp:
                api.set_console_cp(saved_cp)
            if saved_out_cp:
                api.set_console_output_cp(saved_out_cp)
            if saved_in is not None:
                api.set_console_mode(handle_in, saved_in)
            if saved_out is not None:
                api.set_console_mode(handle_out, saved_out)

        if saved_cp:
            api.set_console_cp(_WIN_UTF8_CODEPAGE)
        if saved_out_cp:
            api.set_console_output_cp(_WIN_UTF8_CODEPAGE)
        if saved_in is not None and not api.set_console_mode(handle_in, _win_in_mode(saved_in)):
            _restore()
            raise OSError(
                "console refused VT input mode (needs Windows Terminal or modern conhost)"
            )
        if saved_out is not None and not api.set_console_mode(
            handle_out, _win_out_mode(saved_out)
        ):
            _restore()
            raise OSError(
                "console refused VT output mode (needs Windows Terminal or modern conhost)"
            )
        return (handle_in, saved_in, handle_out, saved_out, saved_cp, saved_out_cp)

    def exit(self, saved: tuple[Any, ...] | None) -> None:
        if not saved:
            return
        api = self._backend()
        handle_in, mode_in, handle_out, mode_out, cp, out_cp = saved
        if mode_in is not None:
            api.set_console_mode(handle_in, mode_in)
        if mode_out is not None:
            api.set_console_mode(handle_out, mode_out)
        if cp:
            api.set_console_cp(cp)
        if out_cp:
            api.set_console_output_cp(out_cp)

    def readable(self, timeout: float) -> bool:
        api = self._backend()
        handle = api.get_std_handle(_WIN_STD_INPUT_HANDLE)
        return api.wait_readable(handle, int(max(0.0, timeout) * 1000))

    def read(self, max_bytes: int) -> bytes:
        api = self._backend()
        handle = api.get_std_handle(_WIN_STD_INPUT_HANDLE)
        return api.read(handle, max_bytes)

    def size(self) -> tuple[int, int] | None:
        api = self._backend()
        return api.console_size(api.get_std_handle(_WIN_STD_OUTPUT_HANDLE)) or api.console_size(
            api.get_std_handle(_WIN_STD_INPUT_HANDLE)
        )


def _close_terminals() -> None:
    for term in list(_ACTIVE_TERMINALS):
        with contextlib.suppress(Exception):
            term.exit()


def _handle_signal(sig: int, frame: Any) -> None:
    _close_terminals()
    old_handler = _OLD_SIGNAL_HANDLERS.get(sig)
    if old_handler == signal.SIG_IGN:
        # The host asked to ignore this signal; keep honouring that.
        return
    if callable(old_handler):
        old_handler(sig, frame)
    else:
        # Re-raise or default terminate with proper signal exit code
        signal.signal(sig, signal.SIG_DFL)
        os.kill(os.getpid(), sig)


def _is_tty(fd: int) -> bool:
    try:
        return os.isatty(fd)
    except OSError:
        return False


def _stdin_is_tty(stdin: Any, fd: int) -> bool:
    try:
        return bool(stdin.isatty())
    except (AttributeError, OSError, ValueError):
        pass
    try:
        return bool(os.isatty(fd))
    except (OSError, ValueError):
        return False


def _stdout_is_tty(out: Any) -> bool:
    """Whether the probe queries can reach a screen, not a redirected file."""
    if out is None:
        return False
    try:
        return bool(os.isatty(out.fileno()))
    except (AttributeError, OSError, ValueError):
        return True  # unknown stream (a buffer in tests): let the timeout decide


# -- advertised capabilities ------------------------------------------------


def _term_name() -> str:
    return os.environ.get("TERM", "").strip().lower()


def _term_is_dumb() -> bool:
    """``TERM=dumb``: the terminal has no escape parser, so nothing is written."""
    return _term_name() == "dumb"


def _term_program() -> str:
    return os.environ.get("TERM_PROGRAM", "").strip().lower()


def _single_line(text: str, limit: int = 200) -> str:
    """One line of printable text: no controls (no OSC terminator can hide)."""
    flat = "".join(ch for ch in str(text) if unicodedata.category(ch) not in _CONTROL_CATEGORIES)
    return flat[:limit]


def _notify_sequence(text: str, title: str) -> str | None:
    """The notification escape this terminal understands, or ``None``."""
    term = _term_name()
    program = _term_program()
    if any(part in term for part in _NOTIFY_OSC777_TERMS):
        return Escape.NOTIFY_OSC777.format(title, text)
    if (
        any(part in term for part in _NOTIFY_OSC9_TERMS)
        or program in _NOTIFY_OSC9_PROGRAMS
        or os.environ.get("KITTY_WINDOW_ID")
        or os.environ.get("WT_SESSION")
        or os.environ.get("ConEmuANSI") == "ON"  # noqa: SIM112 - the variable is spelled this way
    ):
        return Escape.NOTIFY_OSC9.format(text)
    return None


def _progress_supported() -> bool:
    """Whether this terminal draws OSC 9;4 progress."""
    if any(
        part in _term_name() for part in ("kitty", "wezterm", "ghostty")
    ) or _term_program() in ("wezterm", "ghostty"):
        return True
    if os.environ.get("KITTY_WINDOW_ID") or os.environ.get("WT_SESSION"):
        return True
    # ConEmu spells this variable with lower-case letters in the middle.
    if os.environ.get("ConEmuANSI") == "ON":  # noqa: SIM112
        return True
    vte = os.environ.get("VTE_VERSION", "").strip()
    return vte.isdigit() and int(vte) >= _VTE_PROGRESS_VERSION


def pointer_shapes_supported() -> bool:
    """Whether this terminal understands Kitty pointer shapes (OSC 22).

    ``VX_POINTER_SHAPES=1``/``0`` overrides the environment guess either way.
    """
    override = os.environ.get("VX_POINTER_SHAPES", "").strip().lower()
    if override in ("1", "true", "on", "yes"):
        return True
    if override in ("0", "false", "off", "no"):
        return False
    if _term_is_dumb():
        return False
    if any(part in _term_name() for part in _POINTER_TERMS):
        return True
    return _term_program() in _POINTER_PROGRAMS or bool(os.environ.get("KITTY_WINDOW_ID"))


def keyboard_protocol_supported() -> bool:
    """Whether this terminal implements the kitty keyboard protocol.

    Detection is the environment's own advertisement — ``TERM``,
    ``TERM_PROGRAM``, ``KITTY_WINDOW_ID`` — the same way ``set_progress`` and
    ``notify`` find out what the terminal understands, because querying it
    means reading the reply out of the key stream at startup.
    ``VX_KEYBOARD_PROTOCOL=1``/``0`` overrides the guess either way, for a
    terminal whose name does not advertise it (or one that lies).

    A push the terminal does not understand is a no-op there — it ignores the
    sequence — so a wrong guess costs nothing but the flags never take effect.
    """
    override = os.environ.get("VX_KEYBOARD_PROTOCOL", "").strip().lower()
    if override in ("1", "true", "on", "yes"):
        return True
    if override in ("0", "false", "off", "no"):
        return False
    if _term_is_dumb():
        return False
    if any(part in _term_name() for part in _KEYBOARD_TERMS):
        return True
    return _term_program() in _KEYBOARD_PROGRAMS or bool(os.environ.get("KITTY_WINDOW_ID"))


def _hook_signals() -> None:
    global _ATEXIT_REGISTERED, _SIGNALS_HOOKED
    if not _ATEXIT_REGISTERED:
        atexit.register(_close_terminals)
        _ATEXIT_REGISTERED = True
    if _SIGNALS_HOOKED:
        return
    # SIGHUP/SIGBREAK do not exist on every platform (Windows has no SIGHUP);
    # hook whichever this platform offers.
    hooked = False
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        with contextlib.suppress(ValueError, OSError):
            _OLD_SIGNAL_HANDLERS[sig] = signal.signal(sig, _handle_signal)
            hooked = True
    # signal.signal() raises in a non-main thread; leave the flag clear so a
    # later enter() on the main thread still hooks the handlers.
    if hooked:
        _SIGNALS_HOOKED = True


class TerminalSize(NamedTuple):
    """Terminal dimensions in rows/columns order."""

    rows: int
    cols: int


class TerminalError(RuntimeError):
    """The TUI cannot take over this terminal; the caller prints it."""


class Terminal:
    """Owns the tty in raw mode while the app runs.

    The screen lifecycle is configurable so a host can choose between owning
    the whole screen and painting inline above the prompt:

    * ``alternate_screen`` (default ``True``) switches to the alternate screen
      on :meth:`enter` and back on :meth:`exit`. Turn it off to keep the
      transcript in the terminal's own scrollback and history; inline mode
      never hides the cursor and leaves wrapping alone.
    * ``mouse`` (default ``True``) turns on button/drag/wheel reporting and
      restores it on exit. Turn it off to keep the terminal's native
      drag-select; reports are then neither requested nor expected.
    * ``mouse_pixels`` (default ``False``) asks for SGR pixel coordinates
      when the terminal answers a cell-pixel-size query; the decoder converts
      them back to cell coordinates. Falls back to cell reporting when the
      terminal does not answer.
    * ``focus_events`` (default ``False``) asks the terminal for focus in/out
      reports. Decoding them is the host's job (``ESC [ I`` / ``ESC [ O``).
    * ``keyboard_protocol`` (default ``False``) turns on the kitty keyboard
      protocol: ``enter`` pushes the enhancement flags (``CSI > 31 u``) and
      ``exit`` pops them (``CSI < u``), and :mod:`ctx.term.keys` is switched
      into protocol mode for the same span, so ``shift+enter`` and key release
      events decode. Silent on a terminal that does not advertise the
      protocol, on ``TERM=dumb`` and on a non-tty.

    The options are read by :meth:`enter` and :meth:`exit`; set them before
    :meth:`enter`.
    """

    def __init__(
        self,
        stdin: Any = None,
        stdout: Any = None,
        *,
        alternate_screen: bool = True,
        mouse: bool = True,
        mouse_pixels: bool = False,
        focus_events: bool = False,
        keyboard_protocol: bool = False,
    ) -> None:
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        try:
            self._fd = self.stdin.fileno()
        except (AttributeError, OSError, ValueError):
            self._fd = -1
        self.alternate_screen = alternate_screen
        self.mouse = mouse
        self.mouse_pixels = mouse_pixels
        self.focus_events = focus_events
        self.keyboard_protocol = keyboard_protocol
        #: Whether the flags are pushed right now (the protocol was requested
        #: and this terminal advertised it).
        self.keyboard_protocol_active = False
        self._saved_attrs: Any = None
        self._win_saved: tuple[Any, ...] | None = None
        #: The Windows console backend; lazily the real one, injectable in tests.
        self._console_backend: Any = None
        self._running = False
        self._eof = False
        #: Keys that arrived during a startup probe, for the app's decoder.
        self.early_input: bytes = b""
        #: Whether a title/progress was set, so exit can clear what it set.
        self._title_set = False
        self._progress_set = False
        #: The pointer shape currently requested, so exit can restore default.
        self._pointer_set: str | None = None
        self._pixel_mouse_active = False
        #: A write hit a dead tty/pipe: stop writing and release the stream on exit.
        self._stdout_broken = False

    def _is_windows(self) -> bool:
        return _on_windows()

    def _windows_console(self) -> Any:
        if self._console_backend is None:
            self._console_backend = _WindowsConsole()
        return self._console_backend

    @staticmethod
    def _set_utf8(stream: Any) -> None:
        """Paint UTF-8 on a Windows text stream (a cp1252 console drops glyphs)."""
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(ValueError, OSError, AttributeError):
                reconfigure(encoding="utf-8", errors="replace")

    @property
    def eof(self) -> bool:
        """Stdin hit EOF/hangup; the app should quit instead of polling."""
        return self._eof

    # -- lifecycle ---------------------------------------------------------

    def enter(self) -> None:
        if self._is_windows():
            self._enter_windows()
            return
        if termios is None or tty is None or not hasattr(termios, "tcgetattr"):
            raise TerminalError(
                f"{os.name} has no POSIX terminal support; "
                "use -p/--prompt for non-interactive runs"
            )
        if not _stdin_is_tty(self.stdin, self._fd):
            raise TerminalError(
                "stdin is not a terminal; use -p/--prompt for piped or redirected input"
            )
        # Raw mode delivers UTF-8 bytes and the frame is UTF-8; an ASCII/C
        # locale or cp1252 console would otherwise fail to encode it and drop
        # the whole frame. Reconfigure before writing anything.
        self._set_utf8(self.stdin)
        self._set_utf8(self.stdout)
        _hook_signals()
        self._saved_attrs = termios.tcgetattr(self._fd)
        tty.setraw(self._fd)
        # Keep IUTF8-ish decoding simple: raw mode still delivers UTF-8 bytes.
        self._running = True
        _ACTIVE_TERMINALS.add(self)
        # Do NOT make the fd non-blocking: in an interactive shell stdin and
        # stdout share one terminal file description, so O_NONBLOCK would also
        # apply to stdout. A full output buffer then makes flush() raise and
        # the whole frame is silently dropped, leaving torn, half-painted
        # screens. select() below already guarantees a read cannot block.
        try:
            self._activate_keyboard_protocol()
            self.write(self._enter_sequences())
            self._activate_mouse_pixels()
        except BaseException:
            # Roll back the raw mode and escapes: __exit__ does not run when
            # __enter__ raises.
            self.exit()
            raise

    def _enter_windows(self) -> None:
        if not _stdin_is_tty(self.stdin, self._fd):
            raise TerminalError(
                "stdin is not a terminal; use -p/--prompt for piped or redirected input"
            )
        console = self._windows_console()
        try:
            _hook_signals()
            self._win_saved = console.enter()
        except TerminalError:
            raise
        except Exception as exc:
            raise TerminalError(
                f"Windows console unavailable ({exc}); "
                "use -p/--prompt for non-interactive runs, or a VT-capable "
                "terminal (Windows Terminal / conhost on Windows 10+)"
            ) from exc
        self._set_utf8(self.stdin)
        self._set_utf8(self.stdout)
        self._running = True
        _ACTIVE_TERMINALS.add(self)
        try:
            self._activate_keyboard_protocol()
            self.write(self._enter_sequences())
            self._activate_mouse_pixels()
        except BaseException:
            self.exit()
            raise

    def _enter_sequences(self) -> str:
        """The screen/paste/mouse/focus escapes :meth:`enter` writes.

        With every default the result is :data:`_ALTERNATE_SCREEN_ON` plus the
        clear+home, byte for byte. Inline mode drops the screen switch, the cursor hide and the
        autowrap toggle the full-screen frame depends on; bracketed paste is
        input, not painting, so it stays on in both.

        A ``TERM=dumb`` terminal has no escape parser, so every sequence here
        (and the clear+home) is dropped rather than printed as garbage. That is
        the only terminal exempted: ``NO_COLOR`` and an unset ``TERM`` still
        get the full-screen lifecycle.
        """
        if _term_is_dumb():
            return ""
        parts: list[str] = []
        if self.alternate_screen:
            parts.append(Escape.ALT_SCREEN_ON + Escape.CURSOR_HIDE)
        parts.append(Escape.PASTE_ON)
        if self.mouse:
            parts.append(Escape.MOUSE_ON)
        if self.focus_events:
            parts.append(Escape.FOCUS_ON)
        parts.append(self._keyboard_push())
        if self.alternate_screen:
            parts.append(Escape.WRAP_OFF)
            parts.append(Escape.CLEAR_AND_HOME)
        return "".join(parts)

    def _keyboard_push(self) -> str:
        """The flag-push sequence, or ``""`` when it would be a no-op."""
        if not self.keyboard_protocol or _term_is_dumb() or not _stdout_is_tty(self.stdout):
            return ""
        if not keyboard_protocol_supported():
            return ""
        return Escape.KEYBOARD_PUSH.format(_KEYBOARD_FLAGS)

    def _activate_keyboard_protocol(self) -> None:
        """Switch the decoder into protocol mode when the flags went out."""
        self.keyboard_protocol_active = bool(self._keyboard_push())
        if self.keyboard_protocol_active:
            from ctx.term import keys

            keys.set_keyboard_protocol(True)

    def _deactivate_keyboard_protocol(self) -> None:
        if not self.keyboard_protocol_active:
            return
        self.keyboard_protocol_active = False
        from ctx.term import keys

        keys.set_keyboard_protocol(False)

    def _exit_sequences(self) -> str:
        """The exact teardown counterpart of :meth:`_enter_sequences`."""
        if _term_is_dumb():
            return ""
        parts: list[str] = []
        if self.keyboard_protocol_active:
            # Pop before leaving the alternate screen: the protocol keeps a
            # separate flag stack per screen.
            parts.append(Escape.KEYBOARD_POP)
        if self.mouse:
            if self._pixel_mouse_active:
                parts.append(Escape.MOUSE_PIXELS_OFF)
            parts.append(Escape.MOUSE_OFF)
        if self.focus_events:
            parts.append(Escape.FOCUS_OFF)
        parts.append(Escape.PASTE_OFF)
        if self.alternate_screen:
            parts.append(Escape.CURSOR_SHOW + Escape.WRAP_ON + Escape.ALT_SCREEN_OFF)
        return "".join(parts)

    def exit(self, replay: Sequence[str] | None = None) -> None:
        """Restore the terminal; in inline mode, keep ``replay`` as history.

        ``replay`` is the host's last painted frame. In inline mode it is
        written as plain lines after the teardown, so the transcript survives
        the process and sits above the shell prompt. In alternate-screen mode
        it is ignored: that screen is discarded on the way out, so the rows
        would only duplicate what the user already saw.
        """
        if not self._running:
            return
        self._running = False
        _ACTIVE_TERMINALS.discard(self)
        self.write(self._reset_sequences())
        self.write(self._exit_sequences())
        self._deactivate_keyboard_protocol()
        if self._pixel_mouse_active:
            from ctx.term import mouse

            mouse.set_cell_size(None)
            self._pixel_mouse_active = False
        if replay is not None and not self.alternate_screen and self.write_scrollback(replay):
            self.write(Escape.CURSOR_SHOW)
        self._release_broken_stdout()
        if self._is_windows():
            if self._win_saved is not None:
                with contextlib.suppress(Exception):
                    self._windows_console().exit(self._win_saved)
                self._win_saved = None
            return
        if self._saved_attrs is not None and termios is not None:
            with contextlib.suppress(termios.error, OSError, ValueError):
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._saved_attrs)
            self._saved_attrs = None

    def __enter__(self) -> Terminal:
        self.enter()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.exit()

    # -- title, notifications, progress, bell ------------------------------

    def _escapes_ok(self) -> bool:
        """Whether escape output can reach a terminal that interprets it.

        False for a non-tty stdout, ``TERM=dumb``/``NO_COLOR`` (through the
        theme's existing colour gate), and if that gate is unavailable.
        """
        if not _stdout_is_tty(self.stdout):
            return False
        try:
            from ctx.term import theme
        except ImportError:  # pragma: no cover - the package is one unit
            return False
        try:
            return bool(theme.color_enabled())
        except AttributeError:  # pragma: no cover - gate removed upstream
            return False

    def set_title(self, text: str) -> None:
        """Set the window/tab title (OSC 0); :meth:`exit` clears it again.

        No-op on an unsupported terminal, an empty title, or when the title was
        cleaned down to nothing.
        """
        title = _single_line(text)
        if not title or _term_name() in _NO_TITLE_TERMS or not self._escapes_ok():
            return
        self._title_set = True
        self.write(Escape.TITLE_SET.format(title))

    def notify(self, text: str, *, title: str = "ctx") -> None:
        """Raise a desktop notification, if this terminal supports one.

        OSC 9 (iTerm2, kitty, WezTerm, Windows Terminal, ConEmu) or OSC 777
        (rxvt-unicode, foot); silent everywhere else, including a non-tty,
        ``TERM=dumb`` and ``NO_COLOR``. Never raises.
        """
        body = _single_line(text)
        if not body or not self._escapes_ok():
            return
        sequence = _notify_sequence(body, _single_line(title, limit=64))
        if sequence is not None:
            self.write(sequence)

    def set_progress(self, fraction: float | None) -> None:
        """Report a 0..1 task progress (OSC 9;4); ``None`` clears the bar.

        Silent where progress is not advertised (see the capability notes in
        ``docs/terminal.md``); the value is clamped, so ``1.5`` is 100%.
        """
        if not self._escapes_ok() or not _progress_supported():
            return
        if fraction is None:
            self._progress_set = False
            self.write(Escape.PROGRESS_CLEAR)
            return
        percent = round(max(0.0, min(1.0, float(fraction))) * 100)
        self._progress_set = True
        self.write(Escape.PROGRESS_SET.format(percent))

    def bell(self) -> None:
        """Ring the terminal bell once (``BEL``); no-op on a dumb/non-tty."""
        if self._escapes_ok():
            self.write("\x07")

    def write_scrollback(self, rows: Sequence[str], *, cols: int | None = None) -> bool:
        """Write finished frame rows into the terminal's own history.

        Each row becomes one plain line: clipped to ``cols`` cells (the
        terminal width by default) so a row painted at a wider size cannot
        wrap, carried over with its SGR colour, and terminated with ``\\r\\n``
        because raw mode leaves the kernel's newline translation off. Trailing
        blank rows are dropped — a frame is padded to the screen height — and
        styles are stripped when the output cannot carry colour.

        Returns whether any row was written (a frame of only blanks writes
        nothing, so exit does not move the cursor for it).
        """
        lines = list(rows)
        from ctx.term import ansi

        while lines and not ansi.strip_ansi(lines[-1]).strip():
            lines.pop()
        if not lines:
            return False
        width = cols if cols is not None else self.size()[1]
        escapes = self._escapes_ok()
        out: list[str] = []
        for row in lines:
            text = ansi.clip(row, width) if width > 0 else ""
            out.append("\r" + (text if escapes else ansi.strip_ansi(text)) + "\r\n")
        if escapes:
            out.append(Escape.RESET)
        self.write("".join(out))
        return True

    def _reset_sequences(self) -> str:
        """Clear the window-level state this run set, so exit leaves no trace."""
        parts: list[str] = []
        if self._title_set:
            parts.append(Escape.TITLE_CLEAR)
            self._title_set = False
        if self._progress_set:
            parts.append(Escape.PROGRESS_CLEAR)
            self._progress_set = False
        if self._pointer_set is not None:
            parts.append(Escape.POINTER_RESET)
            self._pointer_set = None
        return "".join(parts)

    def set_pointer(self, shape: str) -> bool:
        """Ask the terminal to draw ``shape`` as the mouse pointer (OSC 22).

        Supported by Kitty-protocol terminals (kitty, WezTerm, Ghostty, foot,
        contour); silent elsewhere, on a non-tty, ``TERM=dumb`` and
        ``NO_COLOR``. Returns whether the request was sent. ``default``
        restores the normal pointer.
        """
        name = str(shape).strip().lower()
        if name == "default":
            self.clear_pointer()
            return True
        if name not in _POINTER_SHAPES or not self._can_emit_pointer():
            return False
        self._pointer_set = name
        self.write(Escape.POINTER_SET.format(name))
        return True

    def clear_pointer(self) -> None:
        """Restore the terminal's default mouse pointer (OSC 22)."""
        if self._pointer_set is None:
            return
        self._pointer_set = None
        if self._escapes_ok():
            self.write(Escape.POINTER_RESET)

    def _can_emit_pointer(self) -> bool:
        return self._escapes_ok() and pointer_shapes_supported()

    # -- mouse pixel mode --------------------------------------------------

    def _activate_mouse_pixels(self) -> None:
        if not (self.mouse and self.mouse_pixels) or _term_is_dumb():
            return
        size = self._probe_cell_pixels()
        if size is None:
            return
        from ctx.term import mouse

        mouse.set_cell_size(size)
        self._pixel_mouse_active = True
        self.write(Escape.MOUSE_PIXELS_ON)

    def _probe_cell_pixels(self, *, timeout: float = 0.15) -> tuple[int, int] | None:
        """Ask the terminal for its cell size in pixels (``CSI 16 t``)."""
        if not self._running or not _is_tty(self._fd) or not _stdout_is_tty(self.stdout):
            return None
        deadline = time.monotonic() + timeout
        self.write(Escape.CELL_SIZE_QUERY)
        buf = b""
        while True:
            match = CELL_SIZE_RE.search(buf)
            if match is not None:
                self.early_input += buf[: match.start()] + buf[match.end() :]
                height = int(match.group(1))
                width = int(match.group(2))
                return (width, height) if width > 0 and height > 0 else None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.early_input += buf
                return None
            if not self._wait_readable(remaining):
                self.early_input += buf
                return None
            try:
                chunk = self._read_fd(64)
            except (BlockingIOError, InterruptedError):
                continue
            except OSError:
                self.early_input += buf
                return None
            if not chunk:
                if self._is_windows():
                    continue
                self.early_input += buf
                return None
            buf += chunk

    # -- io ----------------------------------------------------------------

    def _release_broken_stdout(self) -> None:
        """Close a stream whose tty died, so exit does not flush into EIO.

        CPython flushes ``sys.stdout`` at shutdown; a half-full buffer on a
        closed pty raises "Exception ignored on flushing sys.stdout" and exits
        120. Closing marks the wrapper closed and drops its pending bytes.
        """
        if not self._stdout_broken or self.stdout is None:
            return
        self._stdout_broken = False
        with contextlib.suppress(Exception):
            self.stdout.close()

    def write(self, data: str) -> None:
        if self.stdout is None or self._stdout_broken:
            return
        try:
            self.stdout.write(data)
            self.stdout.flush()
        except (AttributeError, ValueError):
            pass
        except OSError:
            # Broken pipe / EIO on a closed pty: stop writing rather than
            # filling the buffer or leaving it for interpreter shutdown.
            self._stdout_broken = True

    def read_available(self, max_bytes: int = 65536) -> bytes:
        """Non-blocking read of whatever is pending on stdin.

        Returns ``b""`` both when nothing is pending and at EOF; once EOF (or a
        pty hangup, which surfaces as EIO) is seen, ``self.eof`` latches so the
        caller can stop polling a descriptor that will never produce data.
        """
        if self._eof:
            return b""
        if self._is_windows():
            # VT console input: WaitForSingleObject replaces select(), and a
            # read with nothing complete yet returns b"" rather than EOF —
            # a console byte stream has no EOF to latch (closing the window
            # kills the process itself), so never latch from an empty read.
            try:
                if not self._windows_console().readable(0):
                    return b""
                return self._windows_console().read(max_bytes)
            except OSError:
                return b""
        try:
            r, _, _ = select.select([self._fd], [], [], 0)
            if not r:
                return b""
            data = os.read(self._fd, max_bytes)
        except (BlockingIOError, InterruptedError):
            return b""
        except ValueError:
            # No usable file descriptor (a non-fd stdin or a closed stream):
            # nothing can ever arrive, so report empty instead of raising.
            return b""
        except OSError as exc:
            if exc.errno == errno.EIO:
                # pty/tty hangup: the fd stays "readable" forever after this.
                self._eof = True
            return b""
        if not data:
            self._eof = True
        return data

    def _wait_readable(self, timeout: float) -> bool:
        """Platform polling wait: ``select`` on POSIX, console wait on Windows."""
        if self._is_windows():
            try:
                return bool(self._windows_console().readable(timeout))
            except OSError:
                return False
        try:
            ready, _, _ = select.select([self._fd], [], [], max(0.0, timeout))
        except (OSError, ValueError):
            return False
        return bool(ready)

    def _read_fd(self, max_bytes: int) -> bytes:
        if self._is_windows():
            return self._windows_console().read(max_bytes)
        return os.read(self._fd, max_bytes)

    # -- capability probe --------------------------------------------------

    def probe_ambiguous(self, *, timeout: float = 0.15) -> tuple[int | None, bytes]:
        """How many cells this terminal gives an East-Asian-Ambiguous glyph.

        Every rule, separator and box glyph vx draws is ambiguous-width, so a
        terminal set to draw them double tears the whole frame. No environment
        variable says whether this one does, so ask it: write one glyph and read
        the cursor column before and after it with a Device Status Report.

        Returns ``(width, leftover)``: ``width`` is 1, 2, or None when the
        terminal does not answer (many do not), and ``leftover`` holds any bytes
        that arrived meanwhile, which belong to the key decoder.
        """
        if (
            not self._running
            or _term_is_dumb()
            or not _is_tty(self._fd)
            or not _stdout_is_tty(self.stdout)
        ):
            return None, b""
        deadline = time.monotonic() + timeout
        self.write("\r" + Escape.CPR_QUERY)
        start, leftover = self._read_cpr(deadline)
        if start is None:
            return None, leftover
        self.write(_PROBE_GLYPH + Escape.CPR_QUERY)
        end, more = self._read_cpr(deadline)
        leftover += more
        # Take the glyph back off the screen; the first frame paints over it.
        self.write("\r  \r")
        if end is None or end <= start:
            return None, leftover
        width = end - start
        return (width if width in (1, 2) else None), leftover

    def _read_cpr(self, deadline: float) -> tuple[int | None, bytes]:
        """Read until a cursor-position report lands, or the deadline passes."""
        buf = b""
        while True:
            match = CPR_RE.search(buf)
            if match is not None:
                column = int(match.group(2))
                return column, buf[: match.start()] + buf[match.end() :]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, buf
            if not self._wait_readable(remaining):
                return None, buf
            try:
                chunk = self._read_fd(64)
            except (BlockingIOError, InterruptedError):
                continue
            except OSError:
                return None, buf
            if not chunk:
                if self._is_windows():
                    continue  # no complete VT sequence yet; keep waiting
                self._eof = True
                return None, buf
            buf += chunk

    # -- size ---------------------------------------------------------------

    def size(self) -> TerminalSize:
        """Terminal dimensions as ``(rows, cols)``."""
        if self._is_windows():
            try:
                size = self._windows_console().size()
            except Exception:  # noqa: BLE001
                size = None
            if size and size[0] and size[1]:
                return TerminalSize(int(size[0]), int(size[1]))
            return self._fallback_size()
        try:
            import fcntl
            import struct
            import termios as _t

            data = fcntl.ioctl(self._fd, _t.TIOCGWINSZ, b"\x00" * 8)
            rows, cols = struct.unpack("HH", data[:4])
            if rows and cols:
                return TerminalSize(rows, cols)
        except (ImportError, OSError, ValueError):
            pass
        return self._fallback_size()

    @staticmethod
    def _fallback_size() -> TerminalSize:
        try:
            shutil_size = shutil.get_terminal_size()
            if shutil_size.lines and shutil_size.columns:
                return TerminalSize(int(shutil_size.lines), int(shutil_size.columns))
        except (OSError, ValueError):
            pass

        def _dimension(name: str, default: int) -> int:
            try:
                value = int(os.environ.get(name, default))
            except (TypeError, ValueError):
                return default
            return value if value > 0 else default

        return TerminalSize(_dimension("LINES", 24), _dimension("COLUMNS", 80))
