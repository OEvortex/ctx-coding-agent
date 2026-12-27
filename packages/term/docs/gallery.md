# The gallery: eleven panes, one screen

`examples/gallery.py` is the toolkit made visible: one stdlib-only program,
eleven panes -- one per module -- and a tab strip to switch between them. It
paints itself with the library it demonstrates: the strip is `chrome.tabs`, a
pane with columns is `ctx.term.layout.split`, and the chrome pane floats a
card over its body with `layout.modal_layers` and `ctx.term.canvas.compose`.

Everything below is the demo's own output, captured with `--capture` -- not a
mock-up.

## Running it

```bash
uv run python packages/term/examples/gallery.py                        # live, at the terminal's size
uv run python packages/term/examples/gallery.py --cols 120 --rows 40   # a fixed frame
uv run python packages/term/examples/gallery.py --capture              # eleven plain frames, no tty
uv run python packages/term/examples/gallery.py --capture --styled     # keep SGR + OSC 8
```

| Option | Does |
|---|---|
| `--cols N` | frame width in cells (default 100, floor 24) |
| `--rows N` | frame height in rows (default 30, floor 10) |
| `--capture` | print one frame per pane as plain text and exit; needs no terminal |
| `--styled` | with `--capture`, keep SGR styling and OSC 8 links instead of stripping them |

The frames below are this command, verbatim, at 100 columns by 40 rows:

```bash
uv run python packages/term/examples/gallery.py --capture --cols 100 --rows 40
```

Re-run it and paste the output back here when a pane changes. At 100 columns
the tab strip is windowed -- eight labels and a `+3` note -- because the eleven
labels do not fit; `--cols 150` shows all eleven.

The stream pane starts from a seed rather than a clock, so two `--capture`
runs print the same bytes.

## Keys

| Key | Does |
|---|---|
| `1`..`9`, `0` | jump to one of the first ten panes |
| `n`, `]` / `p`, `[` | next / previous pane (wraps through all eleven, including the dashless eleventh tab) |
| `↑` `↓`, `PgUp` `PgDn`, `Home` `End` | scroll the pane |
| `↑` `↓` *(files)* | move the tree cursor; the pane scrolls to keep it visible |
| `enter` / `space` *(files)* | fold or open the node under the cursor |
| `PgUp` / `PgDn` *(stream)* | freeze the log / walk back to the tail and follow again |
| `↑` `↓` *(stream)* | one row; `Home` / `End` jump to the oldest line / the tail |
| `v` *(markdown)* | start a selection at the top-left of the window |
| arrows *(markdown)* | extend the selection; the pane scrolls to the moving corner |
| `y` *(markdown)* | copy the selection, print the count in the footer |
| `esc` *(markdown)* | clear the selection (a second `esc` quits) |
| letters, `backspace` *(menu)* | filter the list |
| `space` / `enter` *(menu)* | toggle the highlighted row |
| `tab` / `shift+tab` *(genui)* | focus the next widget; the arrows then change it |
| `q`, `esc`, `ctrl+c` | quit |

No collisions: a pane's own keys are dispatched before the frame's scroll keys,
and `esc` only stops quitting while a markdown selection is live.

## The eleven panes

| # | Pane | Modules it exercises |
|---|---|---|
| 1 | `markdown` | `ctx.term.markdown`, `ctx.term.viewport` (`Viewport`, `Selection`), `ctx.term.clipboard` |
| 2 | `mermaid` | `ctx.term.mermaid` (`render`), the `mermaid` fence hook in `ctx.term.markdown` |
| 3 | `diff` | `ctx.term.diff` (`render` card and unified, `render_patch` split) |
| 4 | `table` | `ctx.term.table` (wrap on/off, shrink) |
| 5 | `chrome` | `ctx.term.chrome` (`box`, `card`, `progress`, `spinner`, `tabs`, `status_line`, `chip_row`, `centered_pill`), `layout.modal_layers`, `canvas.compose` |
| 6 | `numbers` | `ctx.term.formatting`, `chrome.sparkline`, `chrome.digits`, `ctx.term.table` |
| 7 | `menu` | `ctx.term.menu` |
| 8 | `genui` | `ctx.term.genui` |
| 9 | `graphics` | `ctx.term.graphics` (blocks, png) |
| 10 | `files` | `chrome.Tree`, `chrome.box`, `layout.split` |
| 11 | `stream` | `chrome.Log`, `chrome.sparkline`, `chrome.digits`, `layout.split`, `layout.modal_layers` + `canvas.compose` |
| -- | the frame | `chrome.tabs` strip, `chrome.status_line` header and footer |

## Frames

Each block starts with the header `--capture` prints for it, so a frame on
this page can be found in a fresh run by its first line.

### 1. markdown

`ctx.term.markdown` turns a reply into rows: headings, nested lists and
tasks, a table that shrinks, a highlighted fence and a footnote block. The
pane is painted through a `ctx.term.viewport.Viewport`, so `v` starts a real
`viewport.Selection`, the arrows extend it, `y` copies `selected_text()`
through `ctx.term.clipboard` and `esc` clears it. The last line before the
footnotes is untrusted tool output: its escapes are stripped, its colour
survives.

```text
--- frame 1/11: markdown 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
 1 markdown    2 mermaid    3 diff    4 table    5 chrome    6 numbers    7 menu    8 genui   +3    
━━━━━━━━━━━━────────────────────────────────────────────────────────────────────────────────────────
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
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
v selects · y copies · untrusted output keeps its colour · 1-9 0 / n p panes · q quits      all rows
```

### 2. mermaid

`ctx.term.mermaid` draws Mermaid diagrams as box-drawing text with no
browser and no network: a top-down flowchart (shapes, labelled branches, a
cycle routed up a lane), a sequence diagram (numbered messages, a dashed
reply, a note) and the same kind of diagram arriving through a ` ```mermaid `
fence in `ctx.term.markdown`, which frames it like a code panel and falls
back to one when the source is not understood.

```text
--- frame 2/11: mermaid 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+1   2 mermaid    3 diff    4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics   +2
────━━━━━━━━━━━─────────────────────────────────────────────────────────────────────────────────────
— ctx.term.mermaid · render(source, cols) · flowchart with a cycle and labels                       
          ┌────────────┐                                                                            
          ▼            │                                                                            
     ┌────────┐        │                                                                            
     │ Prompt │        │                                                                            
     └────────┘        │                                                                            
         ┌┘            │                                                                            
         ▼             │                                                                            
     ╱───────╲         │                                                                            
     │ Route │         │                                                                            
     ╲───────╱         │                                                                            
    ┌────┴─────┐       │                                                                            
    │ code     │       │                                                                            
    │          │       │                                                                            
    │     chat │       │                                                                            
    │          │       │                                                                            
    ▼          ▼       │                                                                            
┌──────┐   ┌───────┐   │                                                                            
│ Edit │   │ Reply │   │                                                                            
└──────┘   └───────┘   │                                                                            
               └───────┘                                                                            
                                                                                                    
— sequenceDiagram · autonumber, dashed reply, a note                                                
  ┌────┐              ┌──────┐                                                                      
  │User│              │Server│                                                                      
  └────┘              └──────┘                                                                      
     │                    │                                                                         
     │     1. request     │                                                                         
     │───────────────────▶│                                                                         
     │                    │                                                                         
     │     2. stream      │                                                                         
     │◀┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄│                                                                         
     │                    │                                                                         
     │ ┌────────────────┐ │                                                                         
     │ │ one connection │ │                                                                         
     │ └────────────────┘ │                                                                         
flowcharts and sequence diagrams, drawn as text · 1-9 0 / n p panes · q quits              ↓ 11 more
```

### 3. diff

`ctx.term.diff` draws one patch three ways: `render(..., style='card')` for a
changed function, `render_patch(..., style='split')` for a real commit on this
branch, and the default `unified` -- all folding, wrapping and emphasis
decisions made inside the module.

```text
--- frame 3/11: diff 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+2   3 diff    4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files   +1  
────━━━━━━━━────────────────────────────────────────────────────────────────────────────────────────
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
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
card, split and unified from one module · 1-9 0 / n p panes · q quits                       all rows
```

### 4. table

`ctx.term.table` on mixed-width data: CJK, an unbroken identifier and numbers
right-aligned. The first table wraps cells, the second cuts them with `…`, and
the third is the same data at 72 cells so the columns give up cells in
proportion.

```text
--- frame 4/11: table 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
────━━━━━━━━━───────────────────────────────────────────────────────────────────────────────────────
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
columns shrink in proportion, cells wrap · 1-9 0 / n p panes · q quits                      ↓ 4 more
```

### 5. chrome

`ctx.term.chrome`: `box`, `card`, `progress`, `spinner`, `tabs`,
`status_line`, `chip_row` and `centered_pill`. The card is floated over the
body with `ctx.term.layout.modal_layers` and `ctx.term.canvas.compose` instead of
splicing rows, and the spinner advances on the host's clock.

```text
--- frame 5/11: chrome 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
───────────────━━━━━━━━━━───────────────────────────────────────────────────────────────────────────
— ctx.term.chrome · box / card / progress               — chrome.tabs · style='line'                
╭─ chrome.box ───────────────────────────────── 2/3 ─╮   1 markdown    2 diff    3 table            
│title and right note share the top rule,            │  ──────────────━━━━━━━━──────────────────────
│foot and foot_right the bottom one,                 │                                              
│and every row is exactly cols cells.                │  — style='box' adds a frame                  
╰─ three body rows ────────────────────────── round ─╯  ╭──────────────────────────────────────────╮
                                                        │ outline    card    split                 │
╭─ chrome.card ────────────────────────────── inset ─╮  ╰──────────────────────────────────────────╯
│                                                    │                                              
│ 1,565 tests green in packages/term                 │  — layout.modal_layers → canvas.compose      
│ card() adds room box() leaves out                  │  ············································
│                                                    │  ··╭─ canvas.compose ───────────────╮········
╰─ one blank row each edge ──────────────────────────╯  ··│                                │········
                                                        ··│ a card on top                  │········
build  ██████████████░░░░░░  72%                        ··│ placed at x=2, y=1             │········
tests  ████████████████████  98%                                                                    
docs   ██████░░░░░░░░░░░░░░  31%                        chrome.status_line                right note
spinner ⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏                               ⧉ tree  ⧉ log  ⧉ tabs   chrome.chip_row   
                                                              chrome.centered_pill — clickable      
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
the spinner advances by itself · 1-9 0 / n p panes · q quits                                all rows
```

### 6. numbers

`ctx.term.formatting`'s humanisers -- `duration`, `bytes`, `percent`,
`relative_time`, `ordinal`, `plural`, `count`, `format_tokens`, `shorten_path`,
`truncate_words`, `plain_line` -- beside `chrome.sparkline` (blocks and ascii)
and `chrome.digits` (seven-segment and plain). Pure functions, no colour, no
I/O.

```text
--- frame 6/11: numbers 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
───────────────────────────━━━━━━━━━━━──────────────────────────────────────────────────────────────
— ctx.term.formatting · one home for the humanisers             — chrome.sparkline · blocks         
helper     │input                        │output                              ▁▁▁▄▃▂▁▁▆█▅▂▂▁▁▁▃▃▁▁  
───────────┼─────────────────────────────┼────────────────────  — chrome.sparkline · ascii          
duration   │0.42                         │0.4s                                .:.=+-:-*+=#@+==*#+-  
duration   │95                           │1m 35s                                                    
duration   │3725                         │1h 02m                — chrome.digits · seven             
bytes      │1536                         │1.5 KB                       _  _  _                      
bytes      │41828352                     │39.9 MB                 |   |_ |_ |_                      
percent    │0.734                        │73%                     | ,  _||_| _|                     
relative_t…│now - 210 s                  │3m ago                                                    
ordinal    │3                            │3rd                   — chrome.digits · plain             
plural     │1 file                       │file                  41,828.5                            
plural     │2 file                       │files                                                     
count      │12 rows                      │12 rows                                                   
format_tok…│1536                         │1.5k                                                      
shorten_pa…│/home/vortex/…/term/examples…│…/term/examples/gal…                                      
truncate_w…│the rows wrap at a word boun…│the rows wrap at a…                                       
plain_line │**bold** and `code`          │bold and code                                             
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
pure helpers, no colour, no I/O · 1-9 0 / n p panes · q quits                               all rows
```

### 7. menu

`ctx.term.menu`: grouped headers, badges, a metadata column, multi-select
marks and a fuzzy filter. Letters narrow the list, `space` toggles the
highlighted row, and the footer counts what is chosen.

```text
--- frame 7/11: menu 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
────────────────────────────────────────━━━━━━━━────────────────────────────────────────────────────
— ctx.term.menu · groups, badges, multi-select, fuzzy filter                                        
Tools 7 · type to filter                                                                            
                                                                                                    
  Models                                                                                            
  ● claude-sonnet         fast, 200k ctx                                                    default 
    claude-opus           deepest reasoning, slower                                         1/3     
    gpt-5                 balanced generalist                                               2/3     
    grok-4                long context, cheap                                               3/3     
  Skills                                                                                            
    ctx-release-publish   tag, PyPI, GitHub release                                                 
    ctx-tmux-test         drive ctx through tmux                                                    
    gh-stack              stacked pull requests                                                     
                                                                                                    
query  —                                                                                            
chosen nothing yet                                                                                  
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
letters filter · space toggles · 1-9 0 / n p panes · q quits                                all rows
```

### 8. genui

`ctx.term.genui` renders a streamed program -- `Card`, `Stat`, `Slider`,
`ProgressBar`, `Chart`, `Callout` -- into rows. `tab` focuses the next widget
and the arrows then change it.

```text
--- frame 8/11: genui 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
──────────────────────────────────────────────────━━━━━━━━━─────────────────────────────────────────
╭──────────────────────────────────────────────────────────────────────────────────────────────────╮
│  Release readiness                                                                      [live]   │
│                                                                                                  │
│  Commits landed: 14                                                                              │
│  ▸ ━━━━━━━━━━━━━●──────────────────────────                                                      │
│                                                                                                  │
│  Test pass rate                                                                                  │
│  ███████████████████████████████░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ 35%  │
│                                                                                                  │
│  Suite                                      Skipped                           Changed            │
│  1565 green                                 1                                 files: 14          │
│                                                                                                  │
│  W1 ███████████████████████████████████████████████████████████████ 1,180                        │
│  W2 ██████████████████████████████████████████████████████████████████████ 1,302                 │
│  W3 █████████████████████████████████████████████████████████████████████████████ 1,441          │
│  W4 ████████████████████████████████████████████████████████████████████████████████████ 1,565   │
│                                                                                                  │
│  │ i Try it                                                                                      │
│  │ Tab moves focus, arrows change the slider.                                                    │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
tab focuses a widget · arrows change it · 1-9 0 / n p panes · q quits                       all rows
```

### 9. graphics

`ctx.term.graphics` paints `logo.png` as half blocks, two pixels per cell.
A plain capture strips the colours, so the logo reads as a block wall here;
`--styled` shows it as the terminal does. Without Pillow the pane says which
extra to install instead.

```text
--- frame 9/11: graphics 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
─────────────────────────────────────────────────────────────━━━━━━━━━━━━───────────────────────────
— ctx.term.graphics · logo.png on the blocks backend                                                
512x512 px · half blocks · 256 colour                                                               
                                                                                                    
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀                                                        
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
half blocks, two pixels per cell · 1-9 0 / n p panes · q quits                              all rows
```

### 10. files

`ctx.term.chrome.Tree` over a nested repo sample with `docs` folded and a CJK
filename, beside a `chrome.box` preview of the node under the cursor, the two
columns laid out by `ctx.term.layout.split`. The arrows move the cursor,
`enter`/`space` folds, and the preview reads `Tree.node` and `Tree.children`,
so it can describe a folded branch without opening it.

```text
--- frame 10/11: files 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
───────────────────────────────────────────────────────────────────────────━━━━━━━━━────────────────
— ctx.term.chrome.Tree · one folded node         — the node under the cursor                        
├─ ▾ packages                                    ╭─ viewport.py ──────────────────────────── 9/22 ─╮
│  ├─ ▾ term                                     │viewport.py                                      │
│  │  ├─ ▾ src                                   │                                                 │
│  │  │  └─ ▾ ctx                                │depth      5                                     │
│  │  │     └─ ▾ term                            │fold       —                                     │
│  │  │        ├─   ansi.py                      │tree       25 nodes                              │
│  │  │        ├─   chrome.py                    │visible    22 rows                               │
│  │  │        ├─   layout.py                    ╰─ chrome.box ────────────────────────────────────╯
│  │  │        └─   viewport.py                                                                     
│  │  ├─ ▾ tests                                                                                    
│  │  │  ├─   test_chrome.py                                                                        
│  │  │  ├─   test_gallery.py                                                                       
│  │  │  └─   test_selection.py                                                                     
│  │  ├─ ▾ examples                                                                                 
│  │  │  ├─   gallery.py                                                                            
│  │  │  └─   genui_demo.py                                                                         
│  │  └─   pyproject.toml                                                                           
│  └─ ▾ code                                                                                        
│     ├─   app.py                                                                                   
│     └─   tui                                                                                      
├─ ▸ docs                                                                                           
└─   README.md                                                                                      
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
                                                                                                    
↑↓ move · enter/space fold · the preview follows · 1-9 0 / n p panes · q quits              all rows
```

### 11. stream

`ctx.term.chrome.Log` fed a simulated pytest/ruff/ty run, one line every
80 ms in follow mode. `PgUp` freezes it and a composed `follow` badge is
overlaid on the pane; `PgDn` walks back onto the tail. The right column is
`chrome.sparkline` and `chrome.digits`, split by `layout.split`.

```text
--- frame 11/11: stream 100x40 ---
ctx.term gallery                                               100x40 · alternate screen · mouse off
+3   4 table    5 chrome    6 numbers    7 menu    8 genui    9 graphics    0 files    · stream     
──────────────────────────────────────────────────────────────────────────────────────━━━━━━━━━━────
— ctx.term.chrome.log · follow on                                       — rows/s                    
… 10 earlier lines                                                            ▁▂▁▄▅▃▂▃▆▅▄▇█▅▄▄▆▇▅▃  
packages/term/tests/test_table.py .....                  [ 40%]                                     
packages/term/tests/test_viewport.py ............        [ 45%]         — lines in the ring         
packages/term/tests/test_gallery.py ....                 [ 48%]                                     
  · canvas.compose: 12 layers, 0 ghost rows                             |_||_|                      
packages/term/tests/test_genui.py ..........             [ 53%]           |  |                      
packages/term/tests/test_terminal.py .......             [ 56%]                                     
  · full_screen=True · alternate screen restored on exit                dropped  0                  
packages/term/tests/test_clipboard.py ...                [ 59%]         follow   on                 
packages/term/tests/test_fuzzy.py ........               [ 63%]                                     
packages/term/tests/test_keys.py .................       [ 68%]                                     
packages/term/tests/test_latex.py .......                [ 71%]                                     
packages/term/tests/test_theme.py .....                  [ 74%]                                     
packages/term/tests/test_formatting.py ......            [ 78%]                                     
packages/term/tests/test_layout.py ..........            [ 82%]                                     
packages/term/tests/test_perf.py ...                     [ 84%]                                     
packages/term/tests/test_public_api.py ......            [ 87%]                                     
packages/term/tests/test_gallery.py ....                 [ 90%]                                     
  · 1,697 passed · 0 failed · 0.94 s                                                                
$ ctx run 'uv run ruff check .'                                                                     
All checks passed!                                                                                  
$ ctx run 'uv run ty check .'                                                                       
All checks passed!                                                                                  
$ ctx run 'uv run python packages/term/examples/gallery.py'                                         
gallery: alternate screen · 90x26 · 10 panes                                                        
  · repaint 41 µs · 0 dirty rows · canvas.compose hit                                               
  · drain   1 · 137 rows · 207 µs                                                                   
  · drain   2 · 174 rows · 205 µs                                                                   
  · drain   3 · 211 rows · 203 µs                                                                   
  · drain   4 · 248 rows · 201 µs                                                                   
  · drain   5 · 285 rows · 208 µs                                                                   
  · drain   6 · 322 rows · 206 µs                                                                   
  · drain   7 · 359 rows · 204 µs                                                                   
  · drain   8 · 396 rows · 202 µs                                                                   
  · drain   9 · 433 rows · 200 µs                                                                   
a line every 80 ms · PgUp freezes · PgDn follows · 1-9 0 / n p panes · q quits              all rows
```

## Which screen, and why

The demo takes the **alternate screen** and leaves **mouse reporting off**.
The frame is a fixed grid (the terminal's size, or `--cols`/`--rows`), so it
needs a screen it owns; mouse reporting stays off because this is a reading
demo first -- with it off, the terminal's own drag-select still copies the
markdown straight out of the frame -- and every pane is keyboard-driven
anyway. `Terminal.exit()` runs in a `finally`, so `q`, `esc`, `ctrl+c`, a
closed stdin and an exception all restore the tty, mouse mode, bracketed paste
and the cursor.

Without a tty (or with `TERM=dumb`) the demo paints one plain frame and exits,
so piping it into a file or a log is safe.

## Running from the test suite

`tests/test_gallery.py` runs the demo in a subprocess and checks the promises
this page makes: one frame per pane in tab order, every row exactly `--cols`
cells, byte-identical output across two runs, one plain frame without a tty,
and -- from the `--styled` run -- that no escape but SGR and OSC 8 ever reaches
the output, though the markdown and table panes are fed a hostile tool string
on purpose. It also pins the first three frame headers on this page, so
renaming a pane breaks the suite instead of the page. The file takes about a
second.
