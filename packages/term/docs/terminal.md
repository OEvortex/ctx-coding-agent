# Terminal, keys, clipboard

Source: `terminal.py`, `keys.py`, `clipboard.py` in
`packages/term/src/ctx/term/`. This layer owns the tty. Painting frames is
[painting.md](painting.md)'s job.

```python
from ctx.term import terminal, keys, clipboard
```

| Module | Symbols |
|---|---|
| `ctx.term.terminal` | `TerminalError`, `Terminal` |
| `ctx.term.keys` | `Decoder`, `Event`, `Bindings`, `parse` |
| `ctx.term.clipboard` | `copy_text`, `read_text`, `read_image`, `capture_tool`, `paste_commands` |

## `terminal.Terminal`

```python
term = terminal.Terminal()  # stdin/stdout default to sys streams
with term:
    rows, cols = term.size()
    data = term.read_available()  # b"" when nothing's pending (or EOF)
    term.write(frame_string)
```

### `class Terminal(stdin=None, stdout=None, *, alternate_screen=True, mouse=True, mouse_pixels=False, focus_events=False, keyboard_protocol=False)`

Context manager: `__enter__` calls `enter()`, `__exit__` calls `exit()`.

| Parameter | Default | Description |
|---|---|---|
| `stdin` | `None` → `sys.stdin` | Injected in tests. |
| `stdout` | `None` → `sys.stdout` | |
| `alternate_screen` | `True` | `True` owns the whole screen (1049). `False` paints **inline**: no screen switch, the cursor is never hidden, autowrap stays on, so rows land in the terminal's own scrollback and survive exit. |
| `mouse` | `True` | `enter()` turns on button/drag/hover/wheel reporting (`1000`/`1002`/`1003`/`1015`/`1006`) and `exit()` restores it. `False` leaves the terminal's native drag-select alone and emits no mouse sequence at all. |
| `mouse_pixels` | `False` | Opt into SGR pixel reporting (`1016`): `enter()` asks the terminal for its cell pixel size, converts pixel reports back to cells, and falls back to cell reporting when the terminal does not answer. |
| `focus_events` | `False` | `enter()` asks for focus in/out reports (1004); `Decoder` reports them as `focus:in` / `focus:out`. |
| `keyboard_protocol` | `False` | `enter()` pushes the kitty keyboard protocol's enhancement flags (`CSI > 31 u`) and `exit()` pops them (`CSI < u`), so `shift+enter`, `ctrl+enter`, `shift+<letter>`, `f13` and key release events decode. Silent on a terminal that does not advertise the protocol, on `TERM=dumb` and on a non-tty. See [keys.md](keys.md). |

The options are read by `enter()`/`exit()`; set them before `enter()`.

#### The option matrix

`enter()` writes only the rows marked "yes", in this order (bracketed paste
is input handling, not painting, so it is on in every combination):

| `alternate_screen` | `mouse` | `focus_events` | `keyboard_protocol` | enter writes | exit writes |
|---|---|---|---|---|---|
| on | on | off | off | `1049h 25l` `2004h` `1000h 1002h 1003h 1015h 1006h` `7l`, then `2J H` | `1006l 1015l 1003l 1002l 1000l` `2004l` `25h` `7h` `1049l` |
| on | off | on | off | `1049h 25l` `2004h` `1004h` `7l`, then `2J H` | `1004l` `2004l` `25h` `7h` `1049l` |
| off | on | off | off | `2004h` `1000h 1002h 1003h 1015h 1006h` | `1006l 1015l 1003l 1002l 1000l` `2004l` |
| off | off | off | off | `2004h` | `2004l` |
| on | on | off | on (supported) | `1049h 25l` `2004h` `1000h 1002h 1003h 1015h 1006h` `>31u` `7l`, then `2J H` | `<u` `1006l 1015l 1003l 1002l 1000l` `2004l` `25h` `7h` `1049l` |

The `keyboard_protocol` column only adds its pair where the terminal
advertises support (`>31u` after the screen is up, `<u` before it is left —
the flags stack per screen); everywhere else the row is identical to the
`off` rows, so an unsupported terminal sees exactly the bytes it always
did.

Notes that follow from the table: inline mode never emits `1049`, `25l` or
`7l`, so the cursor stays visible and ordinary line wrapping keeps working;
mouse-off never emits `1000`/`1002`/`1003`/`1015`/`1006` in either direction, so a
terminal left in the caller's own mouse mode is not disturbed; and the
default row is byte-identical to the sequence the toolkit emitted before
the options existed. Inline hosts should **not** pad rows to the full width
(the autowrap trade-off only applies to a padded, screen-owning frame).

One terminal is exempt from both rows: `TERM=dumb` has no escape parser, so
`enter()` and `exit()` write **nothing** there — no screen switch, no mouse,
no focus, no bracketed paste, no clear. That is the only exemption: an unset
`TERM` and `NO_COLOR=1` still get the full lifecycle, because the screen is
not colour. `probe_ambiguous()` is skipped there too, so no cursor-position
query is printed.

#### Capability fallbacks

Window-level escapes go through one gate (`_escapes_ok()`): stdout must be a
tty and the theme's colour gate must be on (`NO_COLOR`, `TERM=dumb`). On top
of that each feature checks whether the terminal advertises the protocol —
nothing here raises, it just goes quiet:

| Method | Emitted when | Silent when |
|---|---|---|
| `set_title(text)` | tty + colour, `TERM` is not `dumb`/`unknown`/`linux`/`cons25`/`ansi`/`vt100`/`vt220`/`vt52`, title is non-empty after cleaning | anything else; the title is never sent unescaped, controls are stripped so it cannot terminate the OSC early |
| `notify(text, title=…)` | OSC 777 for `TERM` containing `rxvt`/`foot`; OSC 9 for `TERM` containing `kitty`/`wezterm`/`ghostty`, `TERM_PROGRAM` = iTerm.app/WezTerm/ghostty, `KITTY_WINDOW_ID`, `WT_SESSION`, `ConEmuANSI=ON` | every other terminal (xterm, VS Code, tmux-only hosts), non-tty, `NO_COLOR`, `TERM=dumb` |
| `set_progress(fraction)` | `TERM` kitty/wezterm/ghostty, `TERM_PROGRAM` WezTerm/ghostty, `KITTY_WINDOW_ID`, `WT_SESSION`, `ConEmuANSI=ON`, `VTE_VERSION ≥ 6800` | everywhere else — OSC 9;4 has no fallback |
| `bell()` | tty + colour | non-tty, `NO_COLOR`, `TERM=dumb` |
| `set_pointer(shape)` | tty + colour and a Kitty pointer-shape terminal (`TERM` kitty/wezterm/ghostty/foot/contour, `TERM_PROGRAM` kitty/wezterm/ghostty, `KITTY_WINDOW_ID`, or `VX_POINTER_SHAPES=1`) | anything else, unknown shape names, non-tty, `NO_COLOR`, `TERM=dumb` |
| `keyboard_protocol=True` | tty, `TERM` kitty/wezterm/foot/ghostty/alacritty/contour/rio, `TERM_PROGRAM` kitty/wezterm/ghostty/iTerm.app/rio/warp, `KITTY_WINDOW_ID`, or `VX_KEYBOARD_PROTOCOL=1` | every other terminal, non-tty, `TERM=dumb`, `VX_KEYBOARD_PROTOCOL=0` |
| `write_scrollback(rows)` | any stdout; SGR is kept only when the escape gate is on, otherwise rows are written as plain text | never silent unless every row is blank |

`exit()` clears the title (OSC 0 with an empty title) and the progress bar
(state 0) **only if this run set them**, so a crashed re-entry does not have
to guess, and a shell prompt never inherits `ctx`'s title.

| Attribute | Description |
|---|---|
| `early_input: bytes` | Starts `b""`. The toolkit never writes it. Hosts stash bytes read during a startup probe here; the Ctx CLI appends probe leftovers and its app consumes and clears them before the first decode. |
| `eof: bool` (property) | Latched once stdin hits EOF or a pty hangup (`EIO`). Check it instead of guessing from empty reads. |

#### `enter() -> None` (`terminal.py:688`)

POSIX path: reconfigure stdin/stdout text streams to UTF-8 (so a C/POSIX
locale, ASCII or cp1252 stdout cannot silently drop a frame on encode),
save `termios` attrs, `tty.setraw(fd)`, write the alternate
screen sequence (1049, hide cursor, bracketed paste 2004, mouse 1000+1002+1003+1015+1006,
autowrap off, clear+home). The option matrix above says what that
sequence drops when an option is off.

The fd is **not** made non-blocking. Stdin and stdout usually share one
terminal file description, so `O_NONBLOCK` would also apply to stdout and
`flush()` would start failing mid-frame. `select()` is what stops reads
blocking.

Windows path (`terminal.py:727`): save both console modes, set VT input +
raw input on stdin and VT processing with wrap off on stdout (Win32 via
`ctypes`), reconfigure both streams to UTF-8, then the same escape
sequence as POSIX. Legacy consoles and pty wrappers (MSYS/mintty, winpty)
that expose no Win32 console handle raise `TerminalError`.

If setup fails after raw mode/console modes are set, `enter()` rolls the
terminal back before re-raising: callers never get a raw-mode terminal from
a failed `with` entry.

Both paths hook cleanup once: `atexit` plus `SIGTERM`/`SIGINT`/`SIGHUP`/
`SIGBREAK` where the platform has them (Windows has no `SIGHUP`; Linux has
no `SIGBREAK`). If handler installation fails (for example `enter()` is
called from a non-main thread), a later `enter()` on the main thread retries.
Cleanup restores the terminal, then calls the previous handler or re-raises
with the default handler.

Raises `TerminalError` if there's no POSIX support, stdin isn't a TTY, or
(Windows) there's no usable console. The non-TTY messages say to use
`-p/--prompt`. That's written for the Ctx CLI — catch the exception type
and print something of your own.

#### `exit(replay: Sequence[str] | None = None) -> None`

Teardown sequence (mouse/paste off, cursor shown, autowrap on, leave
alternate screen), restore saved attrs. No-op if not running.

`replay` is the host's last frame: in **inline** mode its rows are written
after the teardown and before the cursor is shown, so the transcript stays
above the shell prompt. In alternate-screen mode the replay is ignored —
leaving the screen discards the rows anyway.

#### `write_scrollback(rows, *, cols=None) -> bool`

The helper behind `exit(replay=…)`, callable on its own (for example right
after `exit()` in alt-screen mode, to print a transcript into the normal
screen):

- trailing all-blank rows are dropped (frames are padded to the screen height);
- each row is clipped to `cols` cells (the terminal width by default) with
  `ansi.clip`, so a row painted at a wider size cannot wrap and any SGR it
  still has open is closed at the cut;
- each line is written as `"\r" + row + "\r\n"` — raw mode has the kernel's
  newline translation off, so a bare `"\n"` would not return to column 0;
- styles are stripped when the output cannot carry colour (redirected
  stdout, `NO_COLOR`, `TERM=dumb`).

Returns whether anything was written.

#### `set_title(text) -> None`

OSC 0 (`ESC ] 0 ; text BEL`). The text is flattened to one line of printable
characters first. Cleared on `exit()`.

#### `set_pointer(shape) -> bool` / `clear_pointer() -> None`

Kitty pointer-shape protocol (OSC 22): asks a capable terminal to draw
`shape` as the mouse pointer (`default`, `text`, `pointer`, `crosshair`,
`cell`, `wait`, `grab`, `grabbing`, resize arrows, …). Returns whether the
request was sent; unsupported terminals and invalid names stay silent.
`exit()` restores `default` if this run set a shape. `VX_POINTER_SHAPES=1/0`
overrides the terminal guess.

#### `mouse_pixels` reporting

With `Terminal(mouse_pixels=True)`, `enter()` queries the cell pixel size
(`CSI 16 t`) and, when the terminal answers, enables SGR pixel coordinates
(`1016h`) and asks `keys` to divide incoming pixel coordinates back to cells.
If the probe goes unanswered it stays in cell mode. Residual bytes from the
probe are kept in `early_input` for the host decoder.

#### `notify(text, *, title="ctx") -> None`

Desktop notification, protocol chosen by the capability table above:
`ESC ] 777 ; notify ; title ; text BEL` (rxvt-unicode, foot) or
`ESC ] 9 ; text BEL` (iTerm2, kitty, WezTerm, Windows Terminal, ConEmu).
This is how a three-minute turn says "done" without the user polling the
screen. Nothing is emitted on a terminal that does not advertise one.

#### `set_progress(fraction) -> None`

OSC 9;4 taskbar/tab progress: `ESC ] 9 ; 4 ; 1 ; <percent> BEL`, value
clamped to 0–100. `None` clears the bar (`ESC ] 9 ; 4 ; 0 BEL`). Silent
where progress is not advertised. `exit()` clears a bar this run set.

#### `bell() -> None`

One `BEL`. Silent on a non-tty / `TERM=dumb` / `NO_COLOR` like the rest.

#### `write(data: str) -> None`

Write + flush. `BrokenPipeError`/`OSError` are swallowed; a dead terminal
shouldn't crash the host on the way out. Once a write hits `OSError` (a pty
closed mid-run, a broken pipe), the stream is marked dead: later writes are
skipped, and `exit()` closes the stream so CPython's shutdown flush does not
raise "Exception ignored on flushing sys.stdout" and exit 120.

#### `read_available(max_bytes: int = 65536) -> bytes`

Non-blocking read. `b""` means both "nothing pending" and EOF — use `eof`
to tell them apart. Once EOF latches, this returns `b""` immediately
instead of polling a dead fd. On Windows an empty read never latches EOF:
a VT console read with no complete sequence yet just returns `b""`, and
closing the window kills the process anyway.

#### `size() -> TerminalSize`

A `NamedTuple` of `(rows, cols)`. Tries the `TIOCGWINSZ` ioctl (POSIX) or the console buffer
(Windows), then `shutil.get_terminal_size()`, then `LINES`/`COLUMNS`, then
24×80. A zero from any source falls through to the next.

#### `probe_ambiguous(*, timeout: float = 0.15) -> tuple[int | None, bytes]` (`terminal.py:1130`)

How wide this terminal draws `│` — every rule/box glyph in the toolkit is
East-Asian Ambiguous, 1 cell normally and 2 on terminals set to draw them
double. No env var says which, so the probe asks: cursor-position report,
write `│`, report again, diff the columns.

Returns `(width, leftover)`. `width` is `1`, `2`, or `None` (terminal
didn't answer — common — or this isn't a running TTY). `leftover` is any
user bytes read meanwhile; feed them to your decoder. The glyph gets
erased after (`"\r  \r"`). Hosts pass a measured `2` to
`ansi.set_ambiguous(True)`; policy order is in
[text-and-layout.md](text-and-layout.md#ambiguous-width-policy).

## Recipes

### Inline agent transcript

No alternate screen, no mouse capture: the conversation stays in the
terminal's own scrollback with the user's native drag-select and scrolling,
and the last frame is replayed above the prompt on the way out.

```python
from ctx.term import terminal

term = terminal.Terminal(alternate_screen=False, mouse=False)
term.set_title("ctx — running")
term.enter()
rows: list[str] = []
try:
    while not term.eof:
        term.read_available()  # hand the bytes to keys.Decoder
        repaint = f"\x1b[{len(rows)}A" if rows else ""  # cursor back to the top
        rows = paint(cols=term.size()[1])  # your frame; do not pad rows
        term.write(repaint + "\r" + "\r\n".join(rows))
finally:
    term.exit(replay=rows)  # transcript survives above the prompt
    term.notify("turn finished")  # silent where the terminal can't
```

Inline rules of thumb:

- don't pad rows to the width (autowrap is on here, so padding wraps and
  scrolls);
- use `\r\n` in anything you emit while raw mode is on;
- keep the last frame, so `exit(replay=…)` has something to leave behind;
- `mouse=False` is what keeps the terminal's drag-select alive, and
  `alternate_screen=False` is what keeps the history.

### Full-screen dashboard

Own the screen, report the pointer, and treat title/progress/notify as
best-effort extras that cost nothing when unsupported.

```python
from ctx.term import terminal

term = terminal.Terminal()  # alt screen + mouse, no focus reports
term.set_title("ctx — dashboard")
term.enter()
try:
    rows, cols = term.size()
    term.set_progress(0.62)  # OSC 9;4 where advertised
    term.write(render(rows, cols))  # padded, absolutely positioned rows
    if done:
        term.bell()
        term.notify("turn finished")
finally:
    term.exit()  # replay is ignored in this mode
```

### Follow-ups

- **Scrollback rows are clipped, not reflowed.** `write_scrollback` cuts each
  row at the current width; a frame painted at a wider size is truncated
  rather than re-rendered. Replaying through the renderer at the new width is
  the next step.
- **No resize handling in inline mode.** The replay uses the width at exit
  time; a host that tracks resizes should keep rows from its own last paint.

## `keys.Decoder` (`keys.py:119`)

Feed bytes, get events out. Two methods, no other public surface.

```python
d = keys.Decoder()
d.feed(b"hi\x1b[A")  # ['h', 'i', 'up']
d.feed(b"\x03")  # ['ctrl+c']
d.feed(b"\x1b[200~a\nb\x1b[201~")  # ['paste:a\nb']
d.feed(b"\x1b")  # []  held — could be a split sequence
d.flush()  # ['esc'] once 100 ms passes
```

- `feed(data: bytes) -> list[str]` — append bytes, return completed events.
- `flush() -> list[str]` — emit anything still held after the 100 ms grace
  period (lone `ESC`, split UTF-8 prefix). Call it from your event loop
  timer or a bare Escape keypress never surfaces.

What gets held: a lone `ESC` and an incomplete UTF-8 character, for up to
100 ms. An incomplete CSI/SS3 sequence is different — it waits for its
final byte and `flush()` won't expire it.

`Decoder(kitty=True)` — or the process flag `keys.set_keyboard_protocol`,
which `Terminal(keyboard_protocol=True)` maintains — adds the kitty keyboard
protocol's `CSI u` form on top of everything below; see [keys.md](keys.md) for
its sequences, its release/repeat event type, and the chords it makes
bindable. Legacy decoding is untouched while it is off.

### Events

| Input | Event |
|---|---|
| Printable char | the char itself, one code point per event (`"é"` is one event; a ZWJ emoji is several) |
| `\r`, `\n` | `"enter"` |
| `\t` | `"tab"` (Ctrl+I is the same byte) |
| `0x7F`, `0x08` | `"backspace"` (Ctrl+H is `0x08`) |
| `0x03` / `0x04` / `0x1A` | `"ctrl+c"` / `"ctrl+d"` / `"ctrl+z"` |
| Other byte `< 0x20` | `"ctrl+" + chr(byte + 96)` — `0x01` → `"ctrl+a"`, `0x00` → ``"ctrl+`" `` |
| Arrows, Home, End (CSI or SS3) | `"up"` `"down"` `"left"` `"right"` `"home"` `"end"` |
| `1~`…`6~` | `"home"` `"insert"` `"delete"` `"end"` `"pageup"` `"pagedown"` |
| `ESC[Z` | `"shift+tab"` |
| Modified CSI/SS3, e.g. `ESC[1;5D` | `"ctrl+left"`. Modifier param: 2 shift, 3 alt, 4 shift+alt, 5 ctrl, 6 shift+ctrl, 7 alt+ctrl, 8 shift+alt+ctrl; `1` means none. |
| `ESC` + key | `"alt+" + sub-event`, recursively. `ESC` + CSI key → `"alt+up"`. |
| Bracketed paste | `"paste:<text>"` |
| Mouse (SGR 1006, urxvt 1015, X10) | `"mouse:<action>:<x>:<y>"` with 1-based cells. Presses: `left`/`middle`/`right`/`back`/`forward`; `release`; drag → `move`; motion with no button → `hover`; wheel 64–67 → `wheelup`/`wheeldown`/`wheelleft`/`wheelright`. Modifier bits prefix the action (`mouse:ctrl+shift+left:10:5`); a double/triple press within 0.5 s and 1 cell is `double-left`/`triple-left`. See [keys.md](keys.md#mouse-reports) and [mouse.md](mouse.md). |
| Unknown CSI/SS3 | `"csi:<seq>"` / `"ss3:<seq>"`, raw params preserved |

Modified forms only apply to known base keys, and never stack onto a key
that already has a modifier (`shift+tab` stays `shift+tab`). `feed()` never
returns the internal `""` paste-start marker.

## Clipboard (`clipboard.py`)

### `copy_text(text: str) -> None`

Emits OSC 52 to stdout first — that alone works over SSH/tmux when the
outer terminal allows it — then tries a native tool, 5 s timeout each,
failures swallowed. Returns `None` always; there's no success signal.

| Platform | Tools, in order |
|---|---|
| macOS | `pbcopy` |
| Windows | `clip` |
| Termux | `termux-clipboard-set` |
| Wayland | `wl-copy`, `xclip`, `xsel` |
| X11 | `xclip`, `xsel` |

`copy_text` encodes the payload as UTF-8 with replacement for characters that
cannot be encoded (a lone surrogate from a stroke-unsafe filename becomes `?`)
rather than raising. `read_text()` decodes with replacement and drops exactly
one trailing `\n`/`\r\n`; every tool invocation is an argv list with a 5 s
timeout and a payload on stdin, never through a shell.

### `read_text() -> str | None`

The clipboard's text, or `None`. Tries the platform's paste tools in the
order `paste_commands()` returns, and hands back the first text one of them
produces. `None` — never an exception — when no tool is installed, a tool
exits non-zero, or an `OSError` is raised; a host pasting into a composer
wants silence, not a traceback. Bytes are decoded as UTF-8 with
`errors="replace"`.

The Linux paste tools end their output with a newline the clipboard does not
hold, so **exactly one** trailing `\n` is dropped from whatever comes back.
macOS's `pbpaste` is treated the same way, so the rule is one rule instead of
two; the cost is that a clipboard genuinely ending in a blank line loses one
of them. `wl-paste` is asked for `--no-newline`, which leaves nothing to drop.

| Platform | `paste_commands()`, in order |
|---|---|
| macOS | `pbpaste` |
| Windows | `powershell -NoProfile -Command "Get-Clipboard -Raw"` |
| Termux | `termux-clipboard-get` (when `TERMUX_VERSION` is set) |
| Wayland | `wl-paste --no-newline`, `xclip -selection clipboard -o`, `xsel --clipboard --output` |
| X11 | `xclip -selection clipboard -o`, `xsel --clipboard --output` |

### `paste_commands() -> tuple[list[str], ...]`

The paste commands tried on this platform, in preference order, as argv
lists. Public so a host that wants its own flavour (an image target, a
selection rather than the clipboard) can reuse the same selection instead of
hard-coding a second list that drifts. Termux comes first, then the Wayland
pair, then X11.

### `capture_tool(command: list[str]) -> bytes | None`

Run one command and return its stdout bytes, or `None` when the binary is not
on `PATH`, the call fails, or it times out (5 s). The building block behind
`read_text()` and `read_image()`; the command is passed as an argv list and
the payload never goes through a shell. `clipboard._capture_tool` is an alias
of it, kept because `ctx.code.attachments` imports the old spelling.

### `read_image() -> tuple[bytes, str] | None`

`(bytes, mime)` from the clipboard image, or `None`. macOS dumps PNG via
`osascript` to a temp file (deleted after); the temp path is escaped before it
is embedded in the AppleScript string so spaces, quotes, backslashes and
non-ASCII directory names survive. Windows reads PNG via
PowerShell `Get-Clipboard` (base64, 10 s). Wayland: `wl-paste --type
image/png`. X11: ask `xclip` for `TARGETS`, take the first `image/*` that
captures. MIME is sniffed from magic bytes — PNG, JPEG, GIF, WebP, BMP.

### Platform compatibility

| Platform | Runtime path | Verification |
|---|---|---|
| Linux x86_64 | POSIX `termios`/`tty`/`select`/`fcntl`, X11/Wayland clipboard | Live pty/tmux runs |
| macOS | POSIX terminal path, `pbpaste`/`pbcopy`/`osascript` clipboard | Code-path/emulated only |
| Windows | Win32 console via `ctypes` (`ENABLE_VIRTUAL_TERMINAL_INPUT` / `ENABLE_VIRTUAL_TERMINAL_PROCESSING`, codepage 65001), `clip`/PowerShell clipboard | Code-path/emulated only |

Windows requires a VT-capable console (Windows Terminal or modern conhost);
there is no `SIGHUP`/`SIGWINCH` there (resize is polled through `size()`).
Streams are reconfigured to UTF-8 on both POSIX and Windows so C/POSIX and
cp1252 locales do not drop non-ASCII frames.
