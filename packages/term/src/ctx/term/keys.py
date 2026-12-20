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
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic
from typing import Any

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
    """

    def __init__(self, *, structured: bool = False) -> None:
        self._buf = b""
        self._in_paste = False
        self._wait_since: float | None = None
        self._structured = structured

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

    def _out(self, events: list[str]) -> list[Any]:
        if not self._structured:
            return events
        return [to_event(event) for event in events]

    def _expire(self) -> list[str]:
        if self._in_paste or self._wait_since is None:
            return []
        buf = self._buf
        lone_esc = buf == b"\x1b"
        utf8_len = 0 if lone_esc else _utf8_prefix_len(buf)
        if not lone_esc and utf8_len == 0:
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
        self._buf = buf[utf8_len:]
        return ["\ufffd"]

    def _drain(self) -> list[str]:
        events: list[str] = []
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

    def _parse_one(self) -> tuple[str | None, bool]:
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
            if nxt == 0x5B:  # '[' -> CSI
                m = _match_csi(buf)
                if m is None:
                    return None, False  # incomplete; wait for more bytes
                seq, length = m
                self._buf = buf[length:]
                focus = _FOCUS.get(seq)
                if focus is not None:
                    return focus, True
                modified = _modified_key(seq)
                if modified is not None:
                    return modified, True
                if seq.startswith("<"):
                    return _mouse_event(seq), True
                return _CSI_KEYS.get(seq, f"csi:{seq}"), True
            if nxt == 0x4F:  # 'O' -> SS3 (some terminals send ESC O A etc.)
                if len(buf) < 3:
                    return None, False
                if 0x30 <= buf[2] <= 0x39:
                    # Parameterised SS3 (``ESC O 1 ; 5 D``): same parameter
                    # shape as CSI, so the matcher works from index 2 as-is.
                    m = _match_csi(buf)
                    if m is None:
                        return None, False
                    seq, length = m
                    self._buf = buf[length:]
                    modified = _modified_key(seq)
                    if modified is not None:
                        return modified, True
                    return _CSI_KEYS.get(seq, f"ss3:{seq}"), True
                ch = chr(buf[2])
                self._buf = buf[3:]
                return _CSI_KEYS.get(ch, f"ss3:{ch}"), True
            # Alt+key: ESC followed by a printable char, control, or another
            # escape sequence (rxvt Meta+key is ESC + the normal sequence).
            self._buf = buf[1:]
            sub, _ = self._parse_one()
            if sub is None:
                return None, False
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


def _mouse_event(seq: str) -> str:
    """``<64;10;5M`` -> ``mouse:wheelup:10:5``.

    Wheel reports arrive as buttons 64/65 in the same stream as clicks, so the
    transcript can scroll under the pointer the way a pager would.
    """
    body = seq[1:-1]
    parts = body.split(";")
    if len(parts) != 3:
        return f"csi:{seq}"
    try:
        code, x, y = (int(part) for part in parts)
    except ValueError:
        return f"csi:{seq}"
    if code & 0x40:
        action = "wheelup" if code & 1 == 0 else "wheeldown"
    elif seq.endswith("m"):
        action = "release"
    else:
        action = _MOUSE_BUTTONS.get(code & 3, "click")
    if code & 32 and action not in ("wheelup", "wheeldown"):
        action = "move"
    return f"mouse:{action}:{x}:{y}"


def _match_csi(buf: bytes) -> tuple[str, int] | None:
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
        # Modifier/other byte — bail.
        return "", i + 1
    return None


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
    """

    name: str
    mods: frozenset[str] = frozenset()
    kind: str = "key"
    text: str | None = None

    @property
    def chord(self) -> str | None:
        if self.kind not in ("key", "text"):
            return None
        name = "space" if self.kind == "text" and self.name == " " else self.name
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
