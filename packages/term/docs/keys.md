# Keys: events, chords and the kitty keyboard protocol

Source: `keys.py` in `packages/term/src/ctx/term/`; the tty end (raw mode,
which flags are pushed) lives in [terminal.md](terminal.md).

```python
from ctx.term import keys
```

A legacy terminal can express exactly one ctrl combination and one alt
combination per character, and nothing else. That is why `shift+enter`,
`ctrl+enter`, `shift+<letter>` and `f13` have no byte sequence: a host that
wants them is out of luck until the terminal runs the
[kitty keyboard protocol](https://sw.kovidgoyal.net/kitty/keyboard-protocol/).
`ctx.term` speaks it on request.

## The event

```python
@dataclass(frozen=True)
class KeyEvent:
    name: str  # "enter", "up", "f5", "a", " "
    mods: frozenset[str] = frozenset()  # subset of {"ctrl", "alt", "shift"}
    kind: str = "key"  # key | text | paste | focus | mouse | unknown
    text: str | None = None  # what kind="text" would insert
    event: str = "press"  # press | repeat | release

    @property
    def chord(self) -> str | None: ...  # "ctrl+alt+shift+<name>", None for non-keys
```

| `kind` | `name` | `chord` |
|---|---|---|
| `"key"` | the key: `enter`, `tab`, `up`, `f13`, `[` | the chord |
| `"text"` | the unshifted character; `text` holds what it types | the chord |
| `"paste"` | `paste` | `None` |
| `"focus"` | `in` / `out` | `None` |
| `"mouse"` | `mouse:wheelup:10:5` | `None` |
| `"unknown"` | the legacy string it would have been, `csi:1;2Z` | `None` |

``KeyEvent("a", frozenset({"shift"}), "text", "A")`` is *shift+a typed the
letter A*: the chord is `shift+a`, the text a composer would insert is `A`.
In legacy mode shift is folded into the character instead (`KeyEvent("A",
frozenset(), "text", "A")`), because a legacy terminal sends no shift bit for
a letter. The protocol is what makes the two distinguishable.

`event` is `"press"` for everything a legacy terminal can report, and
`"repeat"` / `"release"` only while the protocol is on with its event-type
flag. A host that debounces reads it; `chord` and `Bindings.lookup` ignore it,
so a release resolves to the same row as its press.

```python
decoder = keys.KeyDecoder(structured=True)  # list[KeyEvent] instead of list[str]
for event in decoder.feed(data):
    ...
decoder.flush()  # the lone-ESC grace period expired
```

`KeyDecoder(structured=False)` (the default) reports the legacy strings —
`"enter"`, `"ctrl+left"`, `"A"`, `"paste:…"` — with the semantics documented
in [terminal.md](terminal.md#keyskeydecoder-keyspy119). The two modes decode
the same bytes; structured mode just keeps the fields a string cannot carry.

## Mouse reports

`Terminal.enter()` requests modes `1000`/`1002`/`1003`/`1015`/`1006`. Mouse
reports decode from all three wire encodings terminals choose between — SGR
(`1006`, `CSI < b ; x ; y M/m`), urxvt (`1015`, `CSI b ; x ; y M/m`), and the
X10 default (`CSI M` + three offset bytes) — into one flat string per event:

```
mouse:<action>:<x>:<y>          # 1-based cell coordinates
```

| Report | Event |
|---|---|
| press | `mouse:left:x:y`, `middle`, `right`, `back`, `forward` |
| release | `mouse:release:x:y` |
| drag / motion while a button is held | `mouse:move:x:y` |
| motion with no button (any-event tracking) | `mouse:hover:x:y` |
| wheel | `mouse:wheelup:x:y` / `wheeldown` / `wheelleft` / `wheelright` |

Modifier bits (shift 4, alt 8, ctrl 16) prefix the action in chord order:
`mouse:shift+ctrl+left:10:5`. A second/third press on the same button within
0.5 s and one cell becomes `mouse:double-left:x:y` or
`mouse:triple-left:x:y` (modifier prefixes compose). `keys.parse_mouse(event)`
returns a `MouseEvent(action, x, y, modifiers, clicks, button)` with 0-based
`.row`/`.col`; `KeyDecoder(structured=True)` still reports the same event as
`KeyEvent(kind="mouse", name="mouse:...")`.

With `Terminal(mouse_pixels=True)` the terminal may report 1016 pixel
coordinates; `keys.set_mouse_cell_size((width, height))` tells the decoder
how to convert them back (Terminal does this automatically after a successful
cell-size probe). See [mouse.md](mouse.md) for the pointer routing helper.

## Turning the protocol on

```python
term = terminal.Terminal(keyboard_protocol=True)  # opt-in, default False
with term:
    decoder = keys.KeyDecoder(structured=True)  # follows the terminal
```

`enter()` pushes the enhancement flags and `exit()` pops them:

| Sequence | Meaning |
|---|---|
| `\x1b[>31u` | push flags `31` = `1+2+4+8+16` |
| `\x1b[<u` | pop one entry |

The flags are the protocol's own bits: **1** disambiguate escape codes,
**2** report event types (press/repeat/release), **4** report alternate keys
(the shifted and base-layout key), **8** report all keys as escape codes,
**16** report associated text. A terminal ignores bits it does not implement.

The pop is written **before** the alternate screen is left, because the
protocol keeps a separate flag stack per screen. `exit()` is the only teardown
path, so an exception, the context manager and the signal hook all pop.

### When it is pushed

| Gate | Result |
|---|---|
| `keyboard_protocol=True` and the terminal advertises support | pushed |
| `keyboard_protocol` left at its default `False` | nothing, exactly as before |
| terminal does not advertise it (xterm, screen, VS Code, tmux without passthrough) | nothing |
| `TERM=dumb`, or stdout is not a tty | nothing |
| `VX_KEYBOARD_PROTOCOL=1` | pushed even if the name is not recognised |
| `VX_KEYBOARD_PROTOCOL=0` | never pushed |

Support is detected from the environment the terminal advertises — `TERM`
containing `kitty`/`wezterm`/`foot`/`ghostty`/`alacritty`/`contour`/`rio`,
`TERM_PROGRAM` of `kitty`/`wezterm`/`ghostty`/`iterm.app`/`rio`/`warp`, or
`KITTY_WINDOW_ID` — the same advertisements `set_progress()` and `notify()`
use, because querying the terminal means reading its reply out of the key
stream at startup. Use `terminal.keyboard_protocol_supported()` to ask the
same question, and `VX_KEYBOARD_PROTOCOL` to overrule it.

While the flags are up, `Terminal.enter()` calls
`keys.set_keyboard_protocol(True)` and `exit()` calls it with `False`. That
module flag is the capability the decoder, `parse_chord`, `bytes_for_chord`
and `Bindings` read. A host that manages the tty itself (its own raw mode, its
own `\x1b[>31u`) can call `keys.set_keyboard_protocol(True)` directly; a
decoder can also pin its own answer with `KeyDecoder(kitty=True)` or
`KeyDecoder(kitty=False)`.

## What the decoder understands

Legacy decoding is unchanged when the protocol is off — the whole of
[terminal.md's event table](terminal.md#events) still applies byte for byte.
With it on, these come too:

```
CSI unicode-key-code[:shifted[:base]] ; modifiers[:event-type] ; text-as-codepoints u
```

| Bytes | Event |
|---|---|
| `\x1b[13;2u` | `shift+enter` |
| `\x1b[13;5u` | `ctrl+enter` |
| `\x1b[97:65;2;65u` | `KeyEvent("a", {"shift"}, "text", "A")` — the shifted key and the text |
| `\x1b[49:33;2;33u` | `shift+1`, text `!` |
| `\x1b[97;1;97u` | `a` (all keys reported, text attached) |
| `\x1b[105;5u` | `ctrl+i`, which is now *not* `tab` |
| `\x1b[91;5u` | `ctrl+[`, which is now *not* an unterminated CSI |
| `\x1b[57376u` / `\x1b[57376;2u` | `f13` / `shift+f13` |
| `\x1b[13;5:3u` | `ctrl+enter` **released** (`event="release"`) |
| `\x1b[97;1:2u` | `a` repeated (`event="repeat"`) |
| `\x1b[1;5:3A` | `ctrl+left` released — a functional key keeps its legacy shape |
| `\x1b[13;2:1~` | `shift+f3` — the tilde codes legacy never used |
| `\x1b[0;;229u` | `å` with no key name: the OS delivered text (an IME) |

Modifiers are the protocol's bit field `1 + shift(1) + alt(2) + ctrl(4)` —
the same numbering the legacy `CSI 1;5D` form uses, so `5` is ctrl in both.
Super, hyper, meta and the locks are not modelled and are dropped from
`mods`.

Sequences the decoder has no name for degrade to `kind="unknown"` with the
legacy spelling (`csi:57441u` for `LEFT_SHIFT`, `csi:97;1;97;4714u` for a
serial field it did not ask for), exactly as other unknown CSIs do. Split
reads still work byte by byte, and bracketed paste is unaffected.

For a host that only reads strings, the protocol's events are spelled the
way a legacy terminal would spell the press (`shift+enter`, `shift+a`, `A`),
with `release:` in front of a release (`release:a`) and repeats spelled like
presses.

## What becomes bindable

`parse_chord` always answers with what the decoder reports for a chord's own
bytes, so it accepts a chord only when the terminal can really deliver it:

| Chord | Legacy | Protocol on |
|---|---|---|
| `ctrl+r`, `alt+enter`, `f5`, `shift+tab` | ✅ | ✅ |
| `shift+enter`, `ctrl+enter`, `shift+tab+…` | ❌ `ValueError` | ✅ |
| `shift+<letter>`, `ctrl+shift+<letter>` | ❌ (folded into one ctrl byte) | ✅ distinct chords |
| `shift+1`, `ctrl+1`, `shift+space` | ❌ | ✅ |
| `f13`…`f35` | ❌ | ✅ |
| `ctrl+i`, `ctrl+m`, `ctrl+[` | ❌ (they *are* `tab`, `enter`, `esc`) | ✅ distinct chords |
| `alt+esc` | ❌ (`ESC ESC` is one Escape) | ✅ |
| `super+a`, `caps_lock`, `f36` | ❌ | ❌ — no key name exists |
| `ctrl+` (nothing after the modifiers) | ❌ | ❌ |

In protocol mode nothing collapses. ``.on("A")`` is the *character* A, which
on a keyboard is shift+a, so it registers as `shift+a`; write `shift+a` if
that is what you mean. `shift+1` names the physical key, and its `text` is
`!`. A written `!` is the character, encoded as the key that types it.

### The round-trip invariant

Every chord the registry accepts is one the decoder reports: `parse_chord`
encodes the written chord, feeds the bytes through a `KeyDecoder` in the same
mode and returns whatever comes out. `Bindings` keys rows on that answer, so a
row can never print a chord that would not fire. `packages/term/tests/`
asserts the whole cross-product of names and modifiers: accepted chords
round-trip through `bytes_for_chord`, refused ones raise there too.

## A host that binds `shift+enter` for newline and `ctrl+enter` for submit

```python
from ctx.term import keys, terminal

bindings = keys.Bindings(kitty=True).on("shift+enter", "newline").on("ctrl+enter", "submit")
term = terminal.Terminal(keyboard_protocol=True)
decoder = keys.KeyDecoder(structured=True)

draft = ""
with term:
    term.write("type: ")
    while True:
        if term.eof:
            break
        done = False
        for event in decoder.feed(term.read_available()):
            if event.event == "release":
                continue  # a release is not a second action
            action = bindings.lookup(event)  # "newline" / "submit" / None
            if action == "submit":
                term.write("\r\nsent: " + draft + "\r\n")
                draft = ""
            elif action == "newline":
                draft += "\n"
            elif event.kind == "text" and event.text:
                draft += event.text
            elif event.kind == "key" and event.name == "esc":
                done = True
        if done:
            break
```

`Bindings` cannot know which terminal it is running in, so a host that has to
work on both kinds should ask `terminal.keyboard_protocol_supported()` and
register a fallback (`alt+enter` for newline is the usual one) when the answer
is `False`; the registry only guarantees that a chord it accepts is one the
decoder can report.
