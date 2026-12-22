# Markdown renderer

Source: `markdown/` in `packages/term/src/ctx/term/`. Public surface:
`render(text, cols, *, streaming=False, images=None)`, `code_panel(body,
language, cols)`, `highlight_line(line, t=None, *, language="")`,
`register_language`, `unregister_language`, `languages`, `set_highlighter`,
`pygments_highlighter`, `Grammar`, `Highlighter`, `ImageRenderer`,
`register_fence`, `unregister_fence`, `fence_renderers`, `FenceRenderer`,
`RULE_WIDTH = 60`.

```python
from ctx.term import ansi, markdown

rows = markdown.render("# Title\n\n- one\n- two\n\n| A | B |\n|---|---|\n| 1 | 2 |", 40)
[ansi.strip_ansi(r) for r in rows]
# ['Title', '', '• one', '• two', '', 'A│B', '─┼─', '1│2']
```

`render` normalizes line endings, runs LaTeX preprocessing first (see
[latex.md](latex.md)), then lays out block by block. No gutter, no trailing
blank rows. Inline styling is cached per paint generation, so streaming
only re-renders changed paragraphs.

## Blocks

| Construct | Rendering |
|---|---|
| `#`–`######` headings (space after the `#`s required, closing `#`s stripped) | H1 bold+underlined, the rest bold. |
| Setext (`===`/`---` under a paragraph) | Level 1/2 heading. A `---` with no paragraph above it is a rule. |
| Paragraphs | Lines joined with single spaces, wrapped. |
| `- * + •` bullets | `•` marker, dim. Indent from leading whitespace, capped at 8. |
| `1.` / `1)` ordered (1–3 digits) | Marker shown as `N)`, padded to at least 4 wide. Your number is kept. |
| `- [ ]` / `- [x]` tasks | `☐`/`☑`, done items dimmed. |
| `>` quotes | Consecutive lines plus lazy continuations, rendered recursively at `cols - 2` behind a `│ ` rail. Stops at a blank line or a fence/heading/rule/list start. |
| ` ``` ` / `~~~` fences | Code panel below. First word of the info string is the language, painted by the language registry — or, if a fence renderer is registered for it (such as `mermaid`, see [mermaid.md](mermaid.md)), the renderer's rows inside the same `─ lang ─` panel; a renderer returning `None` declines and the code panel shows the source. A longer fence is closed only by a marker at least as long, so a ```` ```` ```` block can hold a ` ``` ` line. Unclosed fences still render what's been collected. |
| 4-space indented code | Code panel, no language. Only when no paragraph is open. |
| `---`, `***`, `___`, `<hr>` | `─` rule, `min(cols, RULE_WIDTH)` wide. Narrower than the transcript on purpose. |
| Tables | See below. |
| `<br>` outside code spans | Hard break. A lone `<br>` line gives you a blank row. |

Lists are one line at a time. A continuation line under a bullet is a new
paragraph row with no indent — nesting only works because each line
carries its own indent.

## Tables

Needs a header row plus a delimiter row with a matching cell count. No
delimiter, or counts that disagree, and the lines are just prose, pipes
included. Orphan delimiters are prose too.

Cells are styled inline first (code spans, bold, links, footnotes all
survive) and laid out by [`ctx.term.table`](table.md):

- Splitting skips escaped `\|` and pipes inside code spans, links,
  emphasis, autolinks, raw HTML, and inline math (`$a|b$`).
- Extra cells get merged into the last column with `" | "`. Missing cells
  pad out empty.
- Column alignment comes from the delimiter row's colons: `:---` left,
  `:---:` centre, `---:` right.
- The header row is painted in `tag_style` (bold by default) over a dim
  `─┼─` rule.
- Columns keep their natural width, so a narrow table stays narrow. A
  table wider than the pane shrinks every column in proportion to its
  width and a shrunk cell **wraps** its text over as many rows as it needs,
  its neighbours padded at the top: no content is lost and every row stays
  inside `cols`. Only a glyph that cannot fit a one-cell column falls back
  to a `…` cut. Below one cell per column the trailing columns are
  dropped.
- `<br>` in a cell is a hard line break; tabs expand in-cell.
- `streaming=True` is accepted for callers re-rendering a half-arrived
  reply; widths follow what has arrived, and every row still fits.
- Indented tables keep their indent (max 3). Back-to-back tables split at
  each new header+delimiter pair; a separator-shaped row in the body is
  data.

## Inline

| Construct | Rendering |
|---|---|
| `` `code` `` (multi-backtick ok) | theme inline-code slots. One space stripped from each end if both are there. |
| `**x**`, `__x__` | bold. Closes at the next same marker — no delimiter stack. |
| `*x*`, `_x_` | italic. `_` won't open mid-word, so `snake_case` is safe. |
| `~~x~~` | strikethrough. |
| `[label](dest)` | OSC 8 link, `link_style` + underline. Dest can be bare (balanced parens ok) or `<angle bracketed>`; a `"title"` is eaten and ignored. |
| `![alt](dest)` | See [Images](#images). Dest isn't fetched by the renderer. |
| `[text][ref]`, `[text][]` | Resolved through `[ref]: dest` definitions into the link text, OSC 8 link intact. Labels match case-insensitively; an undefined reference is left exactly as written. |
| `[^label]` | See [Footnotes](#footnotes). |
| `[ref]: dest` | A definition line: taken out of the prose, kept for reference links. Inside a fence it is code. |
| `<https://…>`, `<user@example.com>` | Autolink; the angle brackets are dropped and the URL/address is the link (mailto: for the address). |
| Bare `http://`/`https://`/`www.` | OSC 8 link, trailing punctuation trimmed, balanced `)` kept. `www.` links to `https://`. Not after a word char, `_`, `[`, or `(`. |
| `&amp;`, `&#65;`, `&#x41;` | decoded. |
| `\` escapes | before ``\ ` * _ { } [ ] ( ) # + - . ! \| > ~`` you get the literal char. |
| Raw HTML | tags dropped, inner text kept. Comments dropped. `<https://…>` is not a tag. |
| ESC bytes in source | dropped. Source text can't style itself. |
| `<br>` | hard break. |

Spans don't cross blank lines. Bracket matching is one stack pass and
dead emphasis markers are remembered, so star-heavy paragraphs don't go
quadratic (there are perf tests for this in `test_latex_perf.py`'s
siblings).

## Images

`![alt](src)` never vanishes silently and never prints a raw protocol.

```python
markdown.render("![chart](chart.png)", 40)
# ['\x1b[38;5;245m[image: chart]\x1b[0m']

markdown.render("![chart](chart.png)", 40, images="hide")
# []

markdown.render("![chart](chart.png)", 40, images=my_hook)
# my_hook(src="chart.png", alt="chart", width=40) -> rows, used verbatim
```

- `images=None` (default): a dim `[image: alt]` placeholder, clipped with
  `…` to the width. No alt → the source is shown; no alt and no source →
  `[image: image]`.
- `images="hide"`: the image renders as nothing.
- `images=callable`: `(src, alt, width) -> rows`, the place to call
  [`ctx.term.graphics`](graphics.md). The hook is asked **only when the
  image stands alone in its paragraph**, where it owns a width (the full
  `cols`); the rows it returns are painted as-is. Inline — in a sentence,
  a list item or a table cell — an image reads as the placeholder text,
  because those columns are not known until the row is wrapped.
- `![alt]()` and `![alt]( )` are images with an empty source, not literal
  text.

## Footnotes

`[^label]` references collect into a numbered block at the end of the
document, numbered in order of first reference and wrapped under a
hanging indent:

```python
markdown.render("Note[^a].\n\n[^a]: The note.", 40)
# ['Note[1].', '', '[1] The note.']
```

- The marker is dim; `[^a]: …` definition lines are taken out of the
  prose (a blank line keeps the paragraphs apart) and are never rendered
  inline.
- A definition that is never referenced is dropped. A reference with no
  definition stays literal (`[^nope]`).
- A definition line inside a fence is code, not a definition.

## `code_panel(body, language, cols)` (`markdown/code.py`)

`` ─ zig ─── `` header, code, bottom rule. Panel width is
`min(cols, max(6, widest code line, label + 4))`. Code is tab-expanded,
hard-wrapped at `cols - 2`, highlighted by `language`. A `"\x00lang:…"`
first line (the fence carrier) is stripped. `cols <= 0` → `[]`.

## Highlighting

`highlight_line(line, t=None, *, language="")` paints one line. The
language registry picks the grammar:

```python
markdown.languages()          # ('bash', 'c', 'cpp', 'go', 'java', 'js', ...)
markdown.register_language("zig", keywords={"fn", "pub", "const"},
                           line_comments=("//",))
markdown.unregister_language("zig")
```

- Built in: python, zig, rust, sql, js/ts, go, bash/sh/zsh, json, yaml,
  toml, c/cpp, java, ruby, lua and their short aliases. A `Grammar` is
  keywords, line-comment prefixes, quote characters, numbers on/off and
  an SQL-style `case_insensitive` flag.
- One grammar line is painted token by token from the theme's `syntax`
  palette: keywords, strings, numbers, comments, function names (an
  identifier directly before `(`) and runs of operators
  (`+-*/%=<>!&|^~`). `*` starts a comment only at the beginning of a line
  (a block-comment continuation), so `a * b` in C stays an operator; an
  inline `/* … */` is coloured just through its closing marker.
- A language the registry does not know keeps the default highlight:
  whole-line comments (`#`, `//`, `/*`, `*`, `--`, `;;`) in `comment_style`,
  plus strings, a union keyword set, numbers, function names and operators
  in their slots.
- `set_highlighter(fn)` installs a hook `fn(line, language) -> str | None`
  that is offered every code line first; `None` declines and lets the
  built-in grammar paint it. `set_highlighter(None)` removes it.
- `pygments_highlighter(style="monokai")` returns such a hook backed by
  Pygments. Pygments is imported inside the callable, on the first line
  painted: an install without it falls back to the built-in highlight, and
  `ctx-term` itself stays stdlib-only.

```python
markdown.set_highlighter(markdown.pygments_highlighter())
```

## Fence renderers

A fenced block can be laid out by a renderer instead of a code panel. The
hook is `(body_lines, cols) -> rows | None`; `None` declines and falls back to
`code_panel`. `mermaid` is registered out of the box; a host can register its
own:

```python
markdown.fence_renderers()   # ('mermaid',)
markdown.register_fence("csv", lambda body, cols: [" | ".join(line.split(",")) for line in body])
markdown.unregister_fence("csv")
```

The returned rows are framed with the same `─ <language> ─` header and dim
bottom rule as a code panel, sized to the widest row (clipped to `cols`).
Framed panels are cached by `(language, body, cols, theme dim style, rule
glyph width)` in a 512-entry LRU, so re-rendering an unchanged fence costs one
lookup; registering or unregistering a fence renderer clears that cache.
