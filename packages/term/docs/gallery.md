# The gallery: every renderer on one screen

`examples/gallery.py` is the toolkit made visible: one stdlib-only program,
eight panes, a tab strip to switch them. Everything below is the demo's own
output, captured with `--capture` -- not a mock-up.

```bash
uv run python packages/term/examples/gallery.py                 # the full screen
uv run python packages/term/examples/gallery.py --cols 100 --rows 30   # fixed frame
uv run python packages/term/examples/gallery.py --capture       # three frames, plain text
uv run python packages/term/examples/gallery.py --capture --styled     # keep SGR + OSC 8
```

## Keys

| Key | Does |
|---|---|
| `1`..`8` | jump to a pane |
| `n` / `p`, `]` / `[` | next / previous pane |
| `↑` `↓`, `PgUp` `PgDn`, `Home` `End` | scroll the pane (menu: move the cursor) |
| letters, `backspace` | filter the menu's list |
| `space` / `enter` | toggle the highlighted menu row |
| `tab` / `shift+tab` | focus the next genui widget; arrows then change it |
| `q`, `esc`, `ctrl+c` | quit |

## Which screen, and why

The demo takes the **alternate screen** and leaves **mouse reporting off**.
The frame is a fixed grid (the terminal's size, or `--cols`/`--rows`), so it
needs a screen it owns; mouse reporting stays off because this is a reading
demo first -- with it off, the terminal's own drag-select still copies the
markdown straight out of the frame -- and every pane is keyboard-driven
anyway. `Terminal.exit()` runs in a `finally`, so `q`, `esc`, `ctrl+c`, a
closed stdin and an exception all restore the tty, mouse mode, bracketed
paste and the cursor.

`--capture` needs no terminal at all. It prints the first three panes
(markdown, diff, table) as plain text at exactly `--cols` x `--rows`;
`tests/test_gallery.py` checks that every row measures exactly `--cols`
cells, that a piped run paints one plain frame, and -- from the `--styled`
variant -- that no escape but SGR styling and OSC 8 links ever reaches the
output, though the markdown pane is fed a hostile tool string on purpose.

## Frame 1 — markdown

Headings, nested lists and tasks, a table that shrinks, a highlighted code
fence, a footnote block, and a line of untrusted tool output whose escapes are
stripped while its colour survives.

```text
--- frame 1/3: markdown 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
 1 markdown  2 diff  3 table  4 chrome  5 numbers  6 menu  7 genui  8 graphics                   1/8
────────────────────────────────────────────────────────────────────────────────────────────────────
— ctx.term.markdown · render(text, cols)
Rows, all the way down

One call turns a reply into rows: bold, italic, inline code, a link and a footnote[1].

Nested lists

• every renderer paints rows
  • markdown goes through ansi.wrap
  • tables shrink by column, never overflow
• widths are terminal cells, never bytes

☑ streaming replies
☐ emoji width tables

rect    │module          │                    why it is here
────────┼────────────────┼──────────────────────────────────
heading │markdown        │           one bold row, no gutter
footnote│markdown        │    numbered, collected at the end
code    │markdown + theme│one keyword set per fence language

─ python ────────────────────────────────────
def frame(text: str, cols: int) -> list[str]:
    return markdown.render(text, cols)
─────────────────────────────────────────────

│ A quote keeps a hanging indent when it wraps, and its footnote follows it[2].

Untrusted output. untrusted tool output this red survives and nothing else does

[1] The terminal is a grid, and every glyph is measured before it is drawn.
[2] Hanging indents are two cells on this theme.




untrusted output keeps its colour and loses every escape · 1-8 / n p panes · q quits        all rows
```

## Frame 2 — diff

One module, three looks: a `card` diff of a changed function, the `split`
of a real commit on this branch (`92ad2d42`), and the default `unified`.

```text
--- frame 2/3: diff 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
 1 markdown  2 diff  3 table  4 chrome  5 numbers  6 menu  7 genui  8 graphics                   2/8
────────────────────────────────────────────────────────────────────────────────────────────────────
— ctx.term.diff · render(old, new, cols, style='card')
  ╭─ ± packages/term/src/ctx/term/formatting.py ───────────────────────────────────────────────────╮
  │ 1 │   def elapsed(start: float, now: float) -> str:                                            │
  │ 2 │ -     return f"{now - start:.1f}s"                                                         │
  │ 2 │ +     seconds = now - start                                                                │
  │ 3 │ +     if seconds < 60:                                                                     │
  │ 4 │ +         return f"{seconds:.1f}s"                                                         │
  │ 5 │ +     return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"                              │
  ╰────────────────────────────────────────────────────────────────────────────────────────────────╯

— render_patch(..., style='split') · a real commit on v1.4.0
  ── ± packages/term/src/ctx/term/keys.py ──────────────────────────────────────────────────────────
                                       ··· 611 lines unchanged
  612                                             │ 612
  613   def _kitty_sequence(seq: str) -> KeyEvent │ 613   def _kitty_sequence(seq: str) -> KeyEvent
  614       """A ``CSI`` parameter string in      │ 614       """A ``CSI`` parameter string in
                                                  │ 615 +     if not seq:  # the matcher reports a
                                                  │     ↪     malformed CSI as an empty parameter
                                                  │     ↪     set
                                                  │ 616 +         return None
  615       if seq.endswith("u"):                 │ 617       if seq.endswith("u"):
  616           return _kitty_key(seq)            │ 618           return _kitty_key(seq)
  617       return _kitty_functional(seq)         │ 619       return _kitty_functional(seq)

— render(old, new, cols) · the default, unified
  ± formatting.py
  1 │  def elapsed(start: float, now: float) -> str:
  2 │-     return f"{now - start:.1f}s"
  2 │+     seconds = now - start
  3 │+     if seconds < 60:
  4 │+         return f"{seconds:.1f}s"
  5 │+     return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"




card, split and unified from one module · 1-8 / n p panes · q quits                         all rows
```

## Frame 3 — table

Mixed-width data: CJK, an unbroken identifier, numbers right-aligned. The
first table wraps cells, the second cuts them with `…`, the third is the same
data at 72 cells so the columns give up cells in proportion.

```text
--- frame 3/3: table 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
 1 markdown  2 diff  3 table  4 chrome  5 numbers  6 menu  7 genui  8 graphics                   3/8
────────────────────────────────────────────────────────────────────────────────────────────────────
— ctx.term.table · headers=True, align='lrlr', wrap=True
worker                                                        │  state│cells │elapsed
──────────────────────────────────────────────────────────────┼───────┼──────┼───────
markdown.render                                               │  green│1,565 │  12.4s
viewport · hit_test                                           │  green│41    │   0.8s
グラフ描画 (jp)                                               │ queued│7     │      —
tui/blocks/diff.py                                            │blocked│303   │ 2m 09s
bench · canvas.quiet                                          │  green│3.1 µs│   0.1s
x                                                             │  green│1     │     0s
a_very_long_identifier_with_no_breaks_at_all_anywhere_in_it   │  green│88    │     1m
untrusted tool output  this red survives and nothing else does│ queued│0     │      —

— wrap=False · a dense listing cuts each cell with …
worker                                                        │  state│cells │elapsed
──────────────────────────────────────────────────────────────┼───────┼──────┼───────
markdown.render                                               │  green│1,565 │  12.4s
viewport · hit_test                                           │  green│41    │   0.8s
グラフ描画 (jp)                                               │ queued│7     │      —
tui/blocks/diff.py                                            │blocked│303   │ 2m 09s
bench · canvas.quiet                                          │  green│3.1 µs│   0.1s
x                                                             │  green│1     │     0s
a_very_long_identifier_with_no_breaks_at_all_anywhere_in_it   │  green│88    │     1m
untrusted tool output  this red survives and nothing else does│ queued│0     │      —

— the same rows at 72 cells: columns shrink, cells wrap
worker                                              │ state│cells│elapse
                                                    │      │     │     d
────────────────────────────────────────────────────┼──────┼─────┼──────
markdown.render                                     │ green│1,565│ 12.4s
viewport · hit_test                                 │ green│41   │  0.8s
グラフ描画 (jp)                                     │queued│7    │     —
tui/blocks/diff.py                                  │blocke│303  │2m 09s
                                                    │     d│     │
bench · canvas.quiet                                │ green│3.1  │  0.1s
                                                    │      │µs   │
x                                                   │ green│1    │    0s
columns shrink in proportion, cells wrap · 1-8 / n p panes · q quits                        ↓ 4 more
```

## The panes the capture does not show

| Pane | Module | What it proves |
|---|---|---|
| `chrome` | `ctx.term.chrome` | `box`/`card` frames with title, note, foot; `progress` meters; every `spinner` frame; `status_line`, `chip_row`, `centered_pill` |
| `numbers` | `ctx.term.formatting` | `duration`, `bytes`, `percent`, `relative_time`, `ordinal`, `plural`, `count`, `format_tokens`, `shorten_path`, `truncate_words`, `plain_line` -- pure, colourless, cell-measured |
| `menu` | `ctx.term.menu` | grouped headers, badges, a metadata column, fuzzy query, multi-select marks |
| `genui` | `ctx.term.genui` | one streamed program: `Card`, `Slider`, `ProgressBar`, `Stat`, `Chart`, `Callout` -- `Tab` focuses the slider and the arrows move it |
| `graphics` | `ctx.term.graphics` | `logo.png` as half blocks, two pixels per cell; without Pillow the pane says which extra to install |

## Running from the test suite

`packages/term/tests/test_gallery.py` runs the demo in a subprocess, so the
fixture above and the page you are reading cannot drift from the code. It
takes about half a second.

