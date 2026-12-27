"""Translate raw stdin bytes into key events.

Emits strings: printable chars, "enter", "esc", "backspace", "delete",
"up", "down", "left", "right", "pageup", "pagedown", "home", "end",
"f1".."f12", "ctrl+<char>", "alt+<char>", "focus:in"/"focus:out" for focus
reports, and "paste:<text>" for bracketed paste.

``KeyDecoder(structured=True)`` reports the same stream as :class:`KeyEvent`
objects instead, so a host can match on a key's name and modifiers without
splitting strings. :class:`Bindings` is a chord registry on top of that, and
:func:`parse_chord` / :func:`bytes_for_chord` are its link back to the
decoder: a written chord is accepted only if feeding the bytes a terminal
sends for it really reports that chord back.

With the kitty keyboard protocol enabled (:func:`set_keyboard_protocol`, which
:meth:`ctx.term.terminal.Terminal.enter` turns on when it pushed the flags) the
decoder also reads kitty's ``CSI key ; mods ; text u`` form: ``shift+enter``,
``ctrl+enter``, ``shift+<letter>``, ``f13``..``f35`` and key release/repeat
events become real. Legacy decoding is untouched when the protocol is off.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ctx.term import ansi
from ctx.term import theme as _theme

#: How long a lone ESC or a split UTF-8 prefix is held for the rest of its
#: sequence before it is emitted on its own. Terminals deliver a sequence's
#: bytes within a read or two, so 100 ms covers slow links without making the
#: Escape key feel laggy.
_GRACE = 0.1

#: Cursor-block keys: the final byte of ``CSI <param> <final>``.
_CURSOR_FINAL = {"up": "A", "down": "B", "right": "C", "left": "D", "home": "H", "end": "F"}

#: Editing keys spelled with a numeric code: ``CSI <code> ; <mod> ~``.
_TILDE_CODE = {"insert": "2", "delete": "3", "pageup": "5", "pagedown": "6"}

#: F1-F4 arrive as ``SS3 <letter>``, or ``CSI 1 ; <mod> <letter>`` with modifiers.
_FUNC_SS3 = {"f1": "P", "f2": "Q", "f3": "R", "f4": "S"}

#: F5-F12 arrive as ``CSI <code> ~``, or ``CSI <code> ; <mod> ~``.
_FUNC_TILDE = {
    "f5": "15",
    "f6": "17",
    "f7": "18",
    "f8": "19",
    "f9": "20",
    "f10": "21",
    "f11": "23",
    "f12": "24",
}

#: Keys with a name rather than a character.
_PLAIN_KEYS = (
    frozenset({"enter", "tab", "backspace", "esc"})
    | frozenset(_CURSOR_FINAL)
    | frozenset(_TILDE_CODE)
    | frozenset(_FUNC_SS3)
    | frozenset(_FUNC_TILDE)
)

# CSI final bytes for special keys we care about.
_CSI_KEYS = {
    "A": "up",
    "B": "down",
    "C": "right",
    "D": "left",
    "H": "home",
    "F": "end",
    "Z": "shift+tab",
    "1~": "home",
    "4~": "end",
    **{f"{code}~": name for name, code in _TILDE_CODE.items()},
    **{letter: name for name, letter in _FUNC_SS3.items()},
    **{f"{code}~": name for name, code in _FUNC_TILDE.items()},
}

#: Focus reports: ``CSI I`` when the terminal gains focus, ``CSI O`` when it
#: loses it. Only sent when the host asked for them (``Terminal(focus_events)``).
_FOCUS = {"I": "focus:in", "O": "focus:out"}

_PASTE_START = b"\x1b[200~"
_PASTE_END = b"\x1b[201~"

#: CSI modifier parameters: 2 shift, 3 alt, 5 ctrl, and their sums.
_MODIFIERS = {
    2: "shift",
    3: "alt",
    4: "shift+alt",
    5: "ctrl",
    6: "shift+ctrl",
    7: "alt+ctrl",
    8: "shift+alt+ctrl",
}


#: A parameterised CSI: an optional code, an optional modifier, and a final.
_MODIFIED_CSI = re.compile(r"^(?P<code>\d*)(?:;(?P<mod>\d+))?(?P<final>[A-Za-z~])$")


# -- kitty keyboard protocol -------------------------------------------------
#
# ``CSI key[:shifted[:base]] ; mods[:event] ; text u``, plus the legacy-shaped
# forms for functional keys (``CSI 1;5:3A``). Enabled by the terminal pushing
# the enhancement flags (``CSI > 31 u``); see ``docs/keys.md``.

#: Whether the protocol is in effect for this process. The terminal flips it
#: around its lifetime; a host that owns the tty itself can set it by hand.
_KEYBOARD_PROTOCOL = False


def set_keyboard_protocol(enabled: bool) -> None:
    """Turn kitty-protocol decoding on or off process-wide.

    :meth:`ctx.term.terminal.Terminal.enter` turns it on when it pushed the
    enhancement flags and off again on exit. Call it yourself only when you
    manage the tty without :class:`~ctx.term.terminal.Terminal`.
    """
    global _KEYBOARD_PROTOCOL
    _KEYBOARD_PROTOCOL = bool(enabled)


def keyboard_protocol() -> bool:
    """Whether the decoder and the chord helpers are in kitty mode."""
    return _KEYBOARD_PROTOCOL


#: Functional keys as the protocol numbers them: C0 codes for the keys that
#: keep a legacy byte, the private-use range for everything else. F1..F35 are
#: one contiguous run, which is what makes ``f13`` addressable at all.
_KITTY_NAMES = {
    13: "enter",
    9: "tab",
    27: "esc",
    127: "backspace",
    57348: "insert",
    57349: "delete",
    57350: "left",
    57351: "right",
    57352: "up",
    57353: "down",
    57354: "pageup",
    57355: "pagedown",
    57356: "home",
    57357: "end",
    **{57364 + n: f"f{n + 1}" for n in range(35)},
}
_KITTY_CODES = {name: code for code, name in _KITTY_NAMES.items()}

#: What shift produces on a US layout for the keys where it does not simply
#: upper-case a letter, used for the shifted-key field and for the text.
_US_SHIFTED = {
    "1": "!",
    "2": "@",
    "3": "#",
    "4": "$",
    "5": "%",
    "6": "^",
    "7": "&",
    "8": "*",
    "9": "(",
    "0": ")",
    "-": "_",
    "=": "+",
    "[": "{",
    "]": "}",
    "\\": "|",
    ";": ":",
    "'": '"',
    ",": "<",
    ".": ">",
    "/": "?",
    "`": "~",
}

#: Event-type sub-field values; press is the default when it is absent.
_KITTY_EVENT = {1: "press", 2: "repeat", 3: "release"}

#: Tilde codes the protocol allows for F1-F4 and 7/8 for Home/End, which the
#: legacy tables do not carry (a legacy terminal sends SS3 for those).
_KITTY_TILDE = {"11": "f1", "12": "f2", "13": "f3", "14": "f4", "7": "home", "8": "end"}


def _modified_key(seq: str) -> str | None:
    """``1;5D`` -> ``ctrl+left``: a cursor key pressed with modifiers.

    Terminals report ctrl/alt/shift with a parameter before the final byte,
    such as ``ESC [ 1 ; 5 D`` for ctrl+left, so word-wise movement has to read
    the modifier rather than only the arrow.
    """
    match = _MODIFIED_CSI.match(seq)
    if match is None or not match.group("mod"):
        return None
    code = match.group("code")
    final = match.group("final")
    base = _CSI_KEYS.get(f"{code}{final}") or _CSI_KEYS.get(final)
    if base is None or "+" in base:
        # No known key, or a key that already carries a modifier of its own
        # (``shift+tab``): stacking another one would invent a key name.
        return None
    mod = int(match.group("mod"))
    if mod == 1:
        # ``CSI 5;1~`` is PageUp with an explicit "no modifiers" parameter;
        # some terminals send it that way and it must not be a distinct key.
        return base
    name = _MODIFIERS.get(mod)
    if name is None:
        return None
    return f"{name}+{base}"


def _decode_utf8(buf: bytes, pos: int) -> tuple[str | None, int]:
    """Decode one UTF-8 sequence at ``pos``. Returns (text, next_pos).

    ``text`` is None when ``buf`` ends mid-sequence: the bytes may be a
    character split across reads, so the caller waits for the rest rather
    than emitting a replacement character per fragment.
    """
    if pos >= len(buf):
        return None, pos
    b = buf[pos]
    if b < 0x80:
        return chr(b), pos + 1
    size = 2 if b < 0xE0 else 3 if b < 0xF0 else 4 if b < 0xF8 else 0
    if size == 0:
        return "\ufffd", pos + 1
    if pos + size > len(buf):
        return None, pos
    try:
        return buf[pos : pos + size].decode("utf-8"), pos + size
    except UnicodeDecodeError:
        return "\ufffd", pos + 1


def _utf8_prefix_len(buf: bytes) -> int:
    """Bytes at the start of ``buf`` forming an incomplete UTF-8 prefix."""
    if not buf or buf[0] < 0x80:
        return 0
    size = 2 if buf[0] < 0xE0 else 3 if buf[0] < 0xF0 else 4 if buf[0] < 0xF8 else 0
    if size == 0 or len(buf) >= size:
        return 0
    n = 1
    while n < len(buf) and 0x80 <= buf[n] < 0xC0:
        n += 1
    return n


class KeyDecoder:
    """Incremental decoder: feed bytes, get key events out.

    Input that may be the start of a split sequence — a lone ESC or an
    incomplete UTF-8 character — is held for ``_GRACE`` seconds. ``feed``
    resolves it as soon as the rest arrives; ``flush`` (call it on a timer)
    emits it on its own if nothing follows.

    With ``structured=True`` the same events come out as :class:`KeyEvent`
    objects; nothing else about the decoding changes, so a host can switch one
    call site at a time.

    ``kitty=True`` (or leaving it unset and calling
    :func:`set_keyboard_protocol`) reads the kitty keyboard protocol's ``CSI u``
    form alongside the legacy one, so ``shift+enter`` and friends arrive as
    events instead of ``"csi:..."``.
    """

    def __init__(self, *, structured: bool = False, kitty: bool | None = None) -> None:
        self._buf = b""
        self._in_paste = False
        self._wait_since: float | None = None
        self._structured = structured
        self._kitty = kitty
        self._mouse_last: tuple[str, int, int, float, int] | None = None

    def _kitty_on(self) -> bool:
        return _KEYBOARD_PROTOCOL if self._kitty is None else self._kitty

    @property
    def pending(self) -> bytes:
        """Bytes still held back: a lone ESC, a split character, a partial CSI."""
        return self._buf

    def feed(self, data: bytes) -> list[Any]:
        events = self._expire()
        if data:
            self._buf += data
        events.extend(self._drain())
        return self._out(events)

    def flush(self) -> list[Any]:
        """Emit anything still waiting on the grace period, then parse on."""
        events = self._expire()
        events.extend(self._drain())
        return self._out(events)

    def _out(self, events: list[str | KeyEvent]) -> list[Any]:
        if self._structured:
            return [e if isinstance(e, KeyEvent) else to_event(e) for e in events]
        return [e if isinstance(e, str) else _legacy_string(e) for e in events]

    def _expire(self) -> list[str | KeyEvent]:
        if self._in_paste or self._wait_since is None:
            return []
        buf = self._buf
        lone_esc = buf == b"\x1b"
        utf8_len = 0 if lone_esc else _utf8_prefix_len(buf)
        alt_utf8 = 0
        if not lone_esc and utf8_len == 0 and buf.startswith(b"\x1b"):
            alt_utf8 = _utf8_prefix_len(buf[1:])
        if not lone_esc and utf8_len == 0 and alt_utf8 == 0:
            # Waiting on something that cannot be resolved by a timeout
            # (an incomplete CSI, say); drop the stale timestamp.
            self._wait_since = None
            return []
        if monotonic() - self._wait_since < _GRACE:
            return []
        self._wait_since = None
        if lone_esc:
            self._buf = b""
            return ["esc"]
        if alt_utf8:
            self._buf = buf[1 + alt_utf8 :]
            return ["alt+\ufffd"]
        self._buf = buf[utf8_len:]
        return ["\ufffd"]

    def _drain(self) -> list[str | KeyEvent]:
        events: list[str | KeyEvent] = []
        while True:
            ev, consumed = self._parse_one()
            if ev is None:
                break
            if consumed:
                # Progress was made, so any wait timestamp belongs to a
                # fragment that no longer exists.
                self._wait_since = None
                if ev:
                    events.append(ev)
        return events

    def _mouse_name(self, event: MouseEvent) -> str:
        """The legacy string for a mouse report, with click chains tracked."""
        if event.action in _MOUSE_PRESSES:
            event = self._track_click(event)
        return event.name

    def _track_click(self, event: MouseEvent) -> MouseEvent:
        now = monotonic()
        last = self._mouse_last
        count = 1
        if (
            last is not None
            and last[0] == event.action
            and abs(last[1] - event.x) <= _CLICK_SLOP
            and abs(last[2] - event.y) <= _CLICK_SLOP
            and now - last[3] <= _CLICK_INTERVAL
        ):
            count = min(3, last[4] + 1)
        self._mouse_last = (event.action, event.x, event.y, now, count)
        if count == 1:
            return event
        return MouseEvent(
            event.action, event.x, event.y, event.modifiers, count, button=event.button
        )

    def _parse_one(self) -> tuple[str | KeyEvent | None, bool]:
        buf = self._buf
        if not buf:
            return None, False

        if self._in_paste:
            end = buf.find(_PASTE_END)
            if end == -1:
                # Wait for the terminator; keep buffering.
                return None, False
            text = buf[:end]
            self._buf = buf[end + len(_PASTE_END) :]
            self._in_paste = False
            try:
                return "paste:" + text.decode("utf-8", errors="replace"), True
            except Exception:  # noqa: BLE001
                return "paste:", True

        if buf.startswith(_PASTE_START):
            self._buf = buf[len(_PASTE_START) :]
            self._in_paste = True
            return "", True  # marker event, ignored by callers filtering ""

        b = buf[0]

        # Escape sequences.
        if b == 0x1B:
            if len(buf) == 1:
                # Lone ESC: probably the first byte of a sequence split across
                # reads. Hold it for the grace period instead of emitting a
                # phantom Escape; flush() emits "esc" if nothing follows.
                if self._wait_since is None:
                    self._wait_since = monotonic()
                return None, False
            nxt = buf[1]
            kitty = self._kitty_on()
            if nxt == 0x5B:  # '[' -> CSI
                if buf.startswith(b"\x1b[M"):
                    # X10/default mouse report: ESC [ M + 3 offset bytes.
                    if len(buf) < 6:
                        return None, False
                    raw = buf[3:6]
                    self._buf = buf[6:]
                    mouse = _mouse_from_x10(raw)
                    if mouse is None:
                        return "csi:M", True
                    return self._mouse_name(mouse), True
                m = _match_csi(buf, allow_colon=kitty)
                if m is None:
                    return None, False  # incomplete; wait for more bytes
                seq, length = m
                self._buf = buf[length:]
                focus = _FOCUS.get(seq)
                if focus is not None:
                    return focus, True
                if kitty:
                    special = _kitty_sequence(seq)
                    if special is not None:
                        return special, True
                modified = _modified_key(seq)
                if modified is not None:
                    return modified, True
                if seq.startswith("<"):
                    mouse = _mouse_from_sgr(seq)
                    if mouse is not None:
                        return self._mouse_name(mouse), True
                    return f"csi:{seq}", True
                mouse = _mouse_from_urxvt(seq)
                if mouse is not None:
                    return self._mouse_name(mouse), True
                return _CSI_KEYS.get(seq, f"csi:{seq}"), True
            if nxt == 0x4F:  # 'O' -> SS3 (some terminals send ESC O A etc.)
                if len(buf) < 3:
                    return None, False
                if 0x30 <= buf[2] <= 0x39:
                    # Parameterised SS3 (``ESC O 1 ; 5 D``): same parameter
                    # shape as CSI, so the matcher works from index 2 as-is.
                    m = _match_csi(buf, allow_colon=kitty)
                    if m is None:
                        return None, False
                    seq, length = m
                    self._buf = buf[length:]
                    if kitty:
                        special = _kitty_sequence(seq)
                        if special is not None:
                            return special, True
                    modified = _modified_key(seq)
                    if modified is not None:
                        return modified, True
                    return _CSI_KEYS.get(seq, f"ss3:{seq}"), True
                ch = chr(buf[2])
                self._buf = buf[3:]
                return _CSI_KEYS.get(ch, f"ss3:{ch}"), True
            # Alt+key: ESC followed by a printable char, control, or another
            # escape sequence (rxvt Meta+key is ESC + the normal sequence).
            if nxt >= 0x80:
                # Alt plus a multi-byte character: the UTF-8 sequence may be
                # split across reads. Hold the ESC instead of consuming it
                # before the character is complete.
                text, _ = _decode_utf8(buf, 1)
                if text is None:
                    if self._wait_since is None:
                        self._wait_since = monotonic()
                    return None, False
            self._buf = buf[1:]
            sub, _ = self._parse_one()
            if sub is None:
                return None, False
            if isinstance(sub, KeyEvent):
                return _with_alt(sub), True
            if not sub:
                return "", True  # paste marker: consumed, nothing to emit
            return f"alt+{sub}", True

        # Control characters.
        if b == 0x0D or b == 0x0A:
            self._buf = buf[1:]
            return "enter", True
        if b == 0x7F or b == 0x08:
            self._buf = buf[1:]
            return "backspace", True
        if b == 0x09:
            self._buf = buf[1:]
            return "tab", True
        if b < 0x20:
            self._buf = buf[1:]
            name = {0x03: "ctrl+c", 0x04: "ctrl+d", 0x1A: "ctrl+z"}.get(b)
            if name:
                return name, True
            return f"ctrl+{chr(b + 96)}", True

        # Printable / UTF-8.
        text, pos = _decode_utf8(buf, 0)
        if text is None:
            # Split multi-byte character: wait for the rest of it.
            if self._wait_since is None:
                self._wait_since = monotonic()
            return None, False
        self._buf = buf[pos:]
        return text, True


#: Mouse buttons as SGR reports them, by their low two bits.
_MOUSE_BUTTONS = {0: "left", 1: "middle", 2: "right"}
_MOUSE_PRESSES = frozenset({"left", "middle", "right", "back", "forward"})
_MOUSE_WHEELS = ("wheelup", "wheeldown", "wheelleft", "wheelright")
_MOUSE_ACTIONS = _MOUSE_PRESSES | {"click", "release", "move", "hover"} | set(_MOUSE_WHEELS)
_MOUSE_MODIFIER_BITS = ((4, "shift"), (8, "alt"), (16, "ctrl"))
#: Multi-click window and movement slop (cells).
_CLICK_INTERVAL = 0.5
_CLICK_SLOP = 1
#: Cell pixel size when SGR pixel coordinates are active: (width, height).
_mouse_cell_size: tuple[int, int] | None = None


def set_mouse_cell_size(size: tuple[int, int] | None) -> None:
    """Set the cell size used to convert SGR pixel coordinates back to cells."""
    global _mouse_cell_size
    if size is not None:
        width, height = int(size[0]), int(size[1])
        _mouse_cell_size = (width, height) if width > 0 and height > 0 else None
    else:
        _mouse_cell_size = None


@dataclass(frozen=True)
class MouseEvent:
    """One decoded mouse report, independent of its wire encoding."""

    action: str
    x: int
    y: int
    modifiers: frozenset[str] = frozenset()
    clicks: int = 1
    button: str | None = None

    @property
    def col(self) -> int:
        """0-based column."""
        return self.x - 1

    @property
    def row(self) -> int:
        """0-based row."""
        return self.y - 1

    @property
    def name(self) -> str:
        """The legacy string form: ``mouse:<action>:<x>:<y>``."""
        base = self.action
        if self.clicks >= 2:
            base = f"{'double' if self.clicks == 2 else 'triple'}-{base}"
        prefix = [name for name in ("shift", "alt", "ctrl") if name in self.modifiers]
        return f"mouse:{'+'.join([*prefix, base])}:{self.x}:{self.y}"


def parse_mouse(event: str) -> MouseEvent | None:
    """Parse a ``mouse:...`` event string back into :class:`MouseEvent`."""
    parts = event.split(":")
    if len(parts) != 4 or parts[0] != "mouse":
        return None
    try:
        x = int(parts[2])
        y = int(parts[3])
    except ValueError:
        return None
    tokens = parts[1].split("+")
    base = tokens[-1]
    modifiers = tokens[:-1]
    if any(name not in ("shift", "alt", "ctrl") for name in modifiers):
        return None
    clicks = 1
    for prefix, count in (("double-", 2), ("triple-", 3)):
        if base.startswith(prefix) and base[len(prefix) :] in _MOUSE_PRESSES:
            clicks, base = count, base[len(prefix) :]
            break
    if base not in _MOUSE_ACTIONS:
        return None
    button = base if base in _MOUSE_PRESSES else None
    return MouseEvent(base, x, y, frozenset(modifiers), clicks, button=button)


def _mouse_from_code(
    code: int, x: int, y: int, *, release: bool, cells: bool = True
) -> MouseEvent:
    if cells and _mouse_cell_size is not None:
        width, height = _mouse_cell_size
        x = max(1, (x - 1) // width + 1)
        y = max(1, (y - 1) // height + 1)
    modifiers = frozenset(name for bit, name in _MOUSE_MODIFIER_BITS if code & bit)
    low = code & 3
    button: str | None = None
    if code & 0x80:
        action = "back" if low == 0 else "forward" if low == 1 else "click"
        button = action if action in ("back", "forward") else None
    elif code & 0x40:
        action = _MOUSE_WHEELS[low]
    elif code & 0x20:
        if low == 3:
            action = "hover"
        else:
            action = "move"
            button = _MOUSE_BUTTONS.get(low)
    elif release or low == 3:
        action = "release"
        button = _MOUSE_BUTTONS.get(low) if low != 3 else None
    else:
        action = _MOUSE_BUTTONS[low]
        button = action
    return MouseEvent(action, x, y, modifiers, 1, button)


def _mouse_from_sgr(seq: str) -> MouseEvent | None:
    if not seq.startswith("<") or not seq.endswith(("M", "m")):
        return None
    fields = seq[1:-1].split(";")
    if len(fields) != 3:
        return None
    try:
        code, x, y = (int(part) for part in fields)
    except ValueError:
        return None
    return _mouse_from_code(code, x, y, release=seq.endswith("m"))


def _mouse_from_urxvt(seq: str) -> MouseEvent | None:
    if not seq.endswith(("M", "m")):
        return None
    fields = seq[:-1].split(";")
    if len(fields) != 3 or not all(part.isdigit() for part in fields):
        return None
    code, x, y = (int(part) for part in fields)
    return _mouse_from_code(code, x, y, release=seq.endswith("m"))


def _mouse_from_x10(raw: bytes) -> MouseEvent | None:
    if len(raw) != 3:
        return None
    code, x, y = (value - 32 for value in raw)
    if code < 0 or x < 1 or y < 1:
        return None
    return _mouse_from_code(code, x, y, release=False, cells=False)


def _match_csi(buf: bytes, *, allow_colon: bool = False) -> tuple[str, int] | None:
    """Match ``ESC [ params final`` and return (param-string, total length)."""
    i = 2
    params = bytearray()
    while i < len(buf):
        c = buf[i]
        if 0x40 <= c <= 0x7E:  # final byte
            seq = params.decode("ascii", errors="replace") + chr(c)
            return seq, i + 1
        if 0x30 <= c <= 0x39 or c in (0x3B, 0x3C, 0x3F):
            params.append(c)
            i += 1
            continue
        if allow_colon and c == 0x3A:  # ':' separates kitty's sub-fields
            params.append(c)
            i += 1
            continue
        # Modifier/other byte — bail.
        return "", i + 1
    return None


# -- kitty protocol parsing --------------------------------------------------


def _kitty_mods(field: str) -> tuple[frozenset[str], str] | None:
    """``"5:3"`` -> (``{"ctrl"}``, ``"release"``). None when unparseable.

    The modifier value is ``1 + bits`` (shift 1, alt 2, ctrl 4, then super,
    hyper, meta, the locks); the event type is ``1`` press, ``2`` repeat, ``3``
    release and defaults to press when absent.
    """
    bits, _, kind = field.partition(":")
    try:
        mask = int(bits or "1") - 1
        event = _KITTY_EVENT.get(int(kind or "1"))
    except ValueError:
        return None
    if mask < 0 or event is None:
        return None
    mods = frozenset(name for bit, name in ((1, "shift"), (2, "alt"), (4, "ctrl")) if mask & bit)
    return mods, event


def _kitty_text(field: str) -> str | None:
    """``"65"`` -> ``"A"``: the text field, as code points. None when bad."""
    if not field:
        return None
    try:
        return "".join(chr(int(part)) for part in field.split(":") if part)
    except (ValueError, OverflowError):
        return None


def _kitty_key(seq: str) -> KeyEvent | None:
    """``"97:65;2;65u"`` -> shift+a carrying the text ``A``.

    The form is ``CSI key[:shifted[:base]] ; mods[:event] ; text u``; only the
    key field is mandatory. Returns None for anything malformed so the caller
    degrades to the usual ``"csi:..."`` event.
    """
    fields = seq[:-1].split(";")
    if len(fields) > 3:
        return None  # a serial or a field this decoder does not know: unknown
    parts = fields[0].split(":")
    if len(parts) > 3:
        return None
    try:
        code = int(parts[0]) if parts[0] else 0
        shifted = int(parts[1]) if len(parts) > 1 and parts[1] else None
        if len(parts) > 2 and parts[2]:
            int(parts[2])  # base layout key: parsed, not used to name the key
    except ValueError:
        return None
    parsed = _kitty_mods(fields[1] if len(fields) > 1 else "")
    if parsed is None:
        return None
    mods, event = parsed
    text_field = fields[2] if len(fields) > 2 else ""
    text = _kitty_text(text_field)
    if text is None and text_field:
        return None

    if code == 0:
        # The terminal saw the OS deliver text (an IME, or alt consumed by the
        # compositor) and reports no key: the text is the whole event.
        if not text:
            return None
        return KeyEvent(text, mods, "text", text, event)

    name = _KITTY_NAMES.get(code)
    if name is not None:
        return KeyEvent(name, mods, "key", None, event)

    if 0x20 <= code < 0x110000 and not unicodedata.category(chr(code)).startswith("C"):
        ch = chr(code)
        if "ctrl" in mods:
            # A ctrl chord inserts nothing, exactly as its legacy byte does.
            return KeyEvent(ch, mods, "key", None, event)
        if text is None:
            text = chr(shifted) if shifted is not None and "shift" in mods else ch
        return KeyEvent(ch, mods, "text", text, event)
    return None


def _kitty_functional(seq: str) -> KeyEvent | None:
    """``"1;5:3A"`` -> ctrl+left released: a functional key with an event type."""
    body, final = seq[:-1], seq[-1]
    if final == "u" or ":" not in body:
        return None
    code, _, rest = body.partition(";")
    parsed = _kitty_mods(rest)
    if parsed is None:
        return None
    mods, event = parsed
    if final == "Z":
        # The legacy spelling of shift+tab, which the protocol keeps.
        return KeyEvent("tab", mods | {"shift"}, "key", None, event)
    if final == "~":
        name = _CSI_KEYS.get(f"{code}~") or _KITTY_TILDE.get(code)
    else:
        name = _CSI_KEYS.get(f"{code}{final}") or _CSI_KEYS.get(final)
    if name is None or "+" in name:
        return None
    return KeyEvent(name, mods, "key", None, event)


def _kitty_sequence(seq: str) -> KeyEvent | None:
    """A ``CSI`` parameter string in either kitty form, or None to fall back."""
    if not seq:  # the matcher reports a malformed CSI as an empty parameter set
        return None
    if seq.endswith("u"):
        return _kitty_key(seq)
    return _kitty_functional(seq)


def _with_alt(event: KeyEvent) -> KeyEvent:
    """``ESC`` wrapping an already-decoded kitty event means Alt was held."""
    if event.kind not in ("key", "text"):
        return event
    return KeyEvent(event.name, event.mods | {"alt"}, event.kind, event.text, event.event)


def _legacy_string(event: KeyEvent) -> str:
    """The string form of a kitty event, for hosts that still read strings.

    A press reports the same spelling a legacy terminal would (``"A"``,
    ``"ctrl+left"``); a repeat reports its press spelling; a release is
    prefixed ``"release:"`` so a string-only host can still debounce.
    """
    if event.kind == "text" and not event.mods and event.text:
        out = event.text
    elif event.kind in ("key", "text"):
        name = "space" if event.name == " " else event.name
        mods = [mod for mod in ("shift", "alt", "ctrl") if mod in event.mods]
        out = "+".join([*mods, name])
    else:
        out = event.name
    return f"release:{out}" if event.event == "release" else out


# -- structured events -------------------------------------------------------

#: Canonical modifier order in a chord: ``ctrl+alt+shift+<key>``.
_MOD_ORDER = ("ctrl", "alt", "shift")

#: Spellings a chord may be written with, and the key name each means.
_ALIASES = {
    "return": "enter",
    "escape": "esc",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "del": "delete",
    "ins": "insert",
    "space": " ",
}


@dataclass(frozen=True)
class KeyEvent:
    """One decoded event: a key press, a paste chunk, focus, or the mouse.

    ``kind`` says which: ``"key"`` for a named key (``enter``, ``up``, ``f5``),
    ``"text"`` for something the host would insert (``a``, ``é``, ``alt+k``),
    ``"paste"`` for a bracketed-paste payload, ``"focus"`` for ``in``/``out``,
    ``"mouse"`` for a report, and ``"unknown"`` for a sequence the decoder does
    not recognise — whose ``name`` is the legacy string it would have emitted
    (``csi:1;2Z``), so nothing is lost by going structured.

    ``chord`` is the canonical spelling a :class:`Bindings` registry keys on,
    and is ``None`` for the kinds a keyboard chord cannot name.

    ``event`` is the key event type — ``"press"`` (the only one a legacy
    terminal reports), ``"repeat"``, or ``"release"`` — and is only ever
    anything but a press when the kitty keyboard protocol is on.
    """

    name: str
    mods: frozenset[str] = frozenset()
    kind: str = "key"
    text: str | None = None
    event: str = "press"

    @property
    def chord(self) -> str | None:
        if self.kind not in ("key", "text"):
            return None
        name = "space" if self.name == " " else self.name
        mods = [mod for mod in _MOD_ORDER if mod in self.mods]
        return "+".join([*mods, name])


def to_event(event: str) -> KeyEvent:
    """The structured form of the string :meth:`KeyDecoder.feed` reports."""
    if event.startswith("paste:"):
        return KeyEvent("paste", frozenset(), "paste", event[len("paste:") :])
    if event.startswith("focus:"):
        return KeyEvent(event[len("focus:") :], frozenset(), "focus")
    if event.startswith("mouse:"):
        return KeyEvent(event, frozenset(), "mouse")
    mods: set[str] = set()
    rest = event
    while True:
        head, sep, tail = rest.partition("+")
        if not sep or head not in _MOD_ORDER or not tail:
            break
        mods.add(head)
        rest = tail
    if len(rest) == 1:
        if "ctrl" in mods:
            return KeyEvent(rest, frozenset(mods), "key")
        return KeyEvent(rest, frozenset(mods), "text", rest)
    if rest in _PLAIN_KEYS:
        return KeyEvent(rest, frozenset(mods), "key")
    return KeyEvent(event, frozenset(), "unknown")


def _split_chord(text: str) -> tuple[frozenset[str], str]:
    """``"Ctrl+Shift+Left"`` -> ``({"ctrl", "shift"}, "left")``."""
    parts = text.split("+")
    mods: set[str] = set()
    while len(parts) > 1 and parts[0].strip().lower() in _MOD_ORDER:
        mods.add(parts[0].strip().lower())
        parts.pop(0)
    base = "+".join(parts)
    if not base:
        raise ValueError(f"{text!r} names no key after its modifiers")
    if len(base) > 1:
        base = _ALIASES.get(base.strip().lower(), base.strip().lower())
    return frozenset(mods), base


def _encode_char(ch: str, mods: frozenset[str]) -> bytes | None:
    """The bytes a terminal sends for a character chord, or None if it can't."""
    if "shift" in mods:
        if not ("a" <= ch.lower() <= "z"):
            # Shift on a symbol needs a keyboard layout, not an escape sequence.
            return None
        ch = ch.upper()
        mods = mods - {"shift"}
    if "ctrl" in mods:
        low = ch.lower()
        if not ("a" <= low <= "z"):
            return None
        data = bytes([ord(low) - 0x60])
        mods = mods - {"ctrl"}
    else:
        data = ch.encode()
    if mods - {"alt"}:
        return None
    return (b"\x1b" if "alt" in mods else b"") + data


def _encode_named(base: str, mods: frozenset[str]) -> bytes | None:
    """The bytes for a named key, without any Alt prefix (the caller adds it)."""
    if base == "enter":
        return b"\r" if not mods else None
    if base == "backspace":
        return b"\x7f" if not mods else None
    if base == "esc":
        return b"\x1b" if not mods else None
    if base == "tab":
        if not mods:
            return b"\t"
        return b"\x1b[Z" if mods == {"shift"} else None
    param = 1 + ("shift" in mods) + 4 * ("ctrl" in mods)
    if base in _CURSOR_FINAL:
        final = _CURSOR_FINAL[base]
        seq = f"\x1b[{final}" if param == 1 else f"\x1b[1;{param}{final}"
    elif base in _TILDE_CODE:
        code = _TILDE_CODE[base]
        seq = f"\x1b[{code}~" if param == 1 else f"\x1b[{code};{param}~"
    elif base in _FUNC_SS3:
        letter = _FUNC_SS3[base]
        seq = f"\x1bO{letter}" if param == 1 else f"\x1b[1;{param}{letter}"
    elif base in _FUNC_TILDE:
        code = _FUNC_TILDE[base]
        seq = f"\x1b[{code}~" if param == 1 else f"\x1b[{code};{param}~"
    else:
        return None
    return seq.encode()


def _encode(base: str, mods: frozenset[str]) -> bytes | None:
    if len(base) == 1:
        return _encode_char(base, mods)
    if base not in _PLAIN_KEYS:
        return None
    alt = "alt" in mods
    if alt and base == "esc":
        # ESC ESC is one Escape after the grace window, not Alt+Escape.
        return None
    data = _encode_named(base, mods - {"alt"})
    if data is None:
        return None
    return b"\x1b" + data if alt else data


def _encode_kitty(base: str, mods: frozenset[str]) -> bytes | None:
    """The protocol's bytes for a chord: ``CSI key[:shifted];mods;text u``.

    A letter's shifted key is its upper case and a digit's is what shift types
    on a US layout, which is the pair a terminal reports. Ctrl chords carry no
    text field, exactly as their legacy bytes insert nothing.
    """
    if len(base) == 1:
        code = ord(base)
        shifted: int | None = None
        if "shift" in mods:
            if base.isalpha():
                shifted = ord(base.upper())
            elif base in _US_SHIFTED:
                shifted = ord(_US_SHIFTED[base])
        if "ctrl" in mods:
            text = None
        elif shifted is not None:
            text = chr(shifted)
        else:
            text = base
    elif base in _KITTY_CODES:
        code = _KITTY_CODES[base]
        shifted = None
        text = None
    else:
        return None
    key = str(code) if shifted is None else f"{code}:{shifted}"
    mask = 1 + ("shift" in mods) + 2 * ("alt" in mods) + 4 * ("ctrl" in mods)
    if text is None and mask == 1:
        return f"\x1b[{key}u".encode()
    params = f"\x1b[{key};{mask}"
    if text is not None:
        params += ";" + ":".join(str(ord(ch)) for ch in text)
    return (params + "u").encode()


def _decode_one(data: bytes, *, kitty: bool = False) -> KeyEvent | None:
    decoder = KeyDecoder(structured=True, kitty=kitty)
    events = decoder.feed(data)
    if not events and decoder.pending == b"\x1b" and not kitty:
        return KeyEvent("esc")
    if len(events) != 1 or not isinstance(events[0], KeyEvent):
        return None
    return events[0]


def _mode(kitty: bool | None) -> bool:
    return _KEYBOARD_PROTOCOL if kitty is None else kitty


def parse_chord(text: str, *, kitty: bool | None = None) -> KeyEvent:
    """The event a terminal reports for a written chord, e.g. ``"ctrl+shift+a"``.

    Normalisation is the decoder's own answer, so it cannot drift: ``shift+a``
    is the character ``a``, ``ctrl+i`` is ``tab``, ``ctrl+m`` is ``enter``, and
    ``ctrl+shift+a`` is ``ctrl+a`` — the last one because a legacy terminal
    sends its ctrl byte and no more. Raises :class:`ValueError` for a chord no
    legacy sequence can express (``shift+enter`` needs the kitty keyboard
    protocol).

    ``kitty=True`` (or the process-wide :func:`set_keyboard_protocol` state when
    it is unset) answers for a terminal running the protocol instead: nothing
    collapses, so ``shift+a`` is ``shift+a``, ``ctrl+i`` stays ``ctrl+i``, and
    ``shift+enter``, ``ctrl+enter``, ``shift+1`` and ``f13`` become real.
    """
    mode = _mode(kitty)
    mods, base = _split_chord(text)
    if mode and len(base) == 1 and base.isalpha() and base.isupper():
        # A capital is the shift+a chord in this mode, so it normalises to it.
        mods = mods | {"shift"}
        base = base.lower()
    data = _encode_kitty(base, mods) if mode else _encode(base, mods)
    event = None if data is None else _decode_one(data, kitty=mode)
    if event is None:
        if mode:
            raise ValueError(
                f"{text!r} is not a chord the decoder can report; "
                "the kitty keyboard protocol has no key for it"
            )
        raise ValueError(
            f"{text!r} is not a chord the decoder can report; "
            "a legacy terminal has no sequence for it "
            "(enable the kitty keyboard protocol to bind it)"
        )
    return event


def bytes_for_chord(text: str, *, kitty: bool | None = None) -> bytes:
    """The bytes a terminal sends for ``text``; the inverse of :func:`parse_chord`."""
    mode = _mode(kitty)
    event = parse_chord(text, kitty=mode)
    data = _encode_kitty(event.name, event.mods) if mode else _encode(event.name, event.mods)
    if data is None:  # pragma: no cover - parse_chord round-trips its own answer
        raise ValueError(f"{text!r} is not a chord the decoder can report")
    return data


def canonical(text: str, *, kitty: bool | None = None) -> str:
    """``"Ctrl+Shift+Left"`` -> ``"ctrl+shift+left"``; raises for a dead chord."""
    chord = parse_chord(text, kitty=kitty).chord
    if chord is None:  # pragma: no cover - keyboard chords always have one
        raise ValueError(f"{text!r} is not a chord")
    return chord


#: Cells between the key column and the description column of a help row.
_HELP_GAP = 2


class Bindings:
    """A registry of ``chord -> description``, for dispatch and help rows.

    ``b = Bindings().on("ctrl+r", "search history")``; the chord is normalised
    through :func:`parse_chord` on the way in and looked up through
    :meth:`KeyEvent.chord` on the way out, so the registry and the decoder
    cannot drift apart. Re-registering a chord keeps its place in the list and
    keeps its first description unless the new call passes one (last wins for
    the description, first wins for the order).

    ``kitty=True`` registers chords only the kitty keyboard protocol delivers
    (``shift+enter``, ``ctrl+enter``, ``shift+1``, ``f13``); the default of
    ``None`` follows :func:`set_keyboard_protocol`, which
    :class:`~ctx.term.terminal.Terminal` maintains.
    """

    def __init__(self, *, kitty: bool | None = None) -> None:
        self._rows: dict[str, str] = {}
        self._kitty = kitty

    def on(self, chord: str, description: str = "") -> Bindings:
        key = canonical(chord, kitty=self._kitty)
        if key not in self._rows or description:
            self._rows[key] = description
        return self

    def lookup(self, event: KeyEvent | str) -> str | None:
        if isinstance(event, str):
            event = to_event(event)
        chord = event.chord
        return None if chord is None else self._rows.get(chord)

    def chords(self) -> list[str]:
        return list(self._rows)

    def help_rows(self, cols: int) -> list[str]:
        """A two-column cheat sheet, every row exactly ``cols`` cells wide.

        Chords are clipped to the key column and descriptions to what is left
        of the row; at a narrow ``cols`` the descriptions disappear rather than
        the keys. Styled with the theme's tag slot when colour is on.
        """
        if cols <= 0 or not self._rows:
            return []
        keyw = min(max(ansi.width(chord) for chord in self._rows), max(1, cols // 2 - 1))
        descw = cols - keyw - _HELP_GAP
        paint = _theme.style("tag_style") if _theme.color_enabled() else ""
        rows: list[str] = []
        for chord, description in self._rows.items():
            key = ansi.clip_ellipsis(chord, keyw)
            cell = f"{paint}{key}{ansi.RESET}" if paint else key
            row = cell + " " * (keyw - ansi.width(key) + _HELP_GAP)
            if descw > 0:
                row += ansi.clip_ellipsis(description, descw)
            rows.append(ansi.pad(ansi.clip(row, cols), cols))
        return rows
