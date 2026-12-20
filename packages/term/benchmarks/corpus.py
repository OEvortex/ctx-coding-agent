"""Deterministic inputs for the ctx.term benchmark suite.

Every fixture is generated from a fixed seed so two runs on two machines
measure the same work. Nothing here imports pytest: the benchmark has to run on
a bare checkout, which is the point of the suite.

The shapes are sized to what an agent TUI actually paints: a ~50 KB markdown
reply, a 50x100 frame, a 200-row tool table, a 400-line diff, and a real genui
program.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

#: Bytes the generated markdown document aims for.
DOC_BYTES = 50_000

_WORDS = [
    "terminal",
    "row",
    "cell",
    "width",
    "render",
    "viewport",
    "transcript",
    "block",
    "stream",
    "frame",
    "buffer",
    "gutter",
    "heading",
    "paragraph",
    "inline",
    "fence",
    "table",
    "quote",
    "list",
    "token",
    "layout",
    "column",
    "measure",
    "paint",
    "caret",
    "escape",
    "sequence",
    "style",
    "theme",
    "palette",
    "glyph",
    "cluster",
    "wrap",
    "clip",
    "truncate",
    "ellipsis",
    "align",
    "centre",
    "scroll",
    "selection",
    "clipboard",
    "key",
    "binding",
    "input",
    "focus",
    "widget",
    "slider",
    "chart",
    "button",
]

_SNIPPETS = (
    "def render(rows: list[str], cols: int) -> list[str]:\n"
    "    return [row for row in rows if row]\n",
    "for index, row in enumerate(rows):\n"
    "    cells = ansi.width(row)\n"
    "    if cells > cols:\n"
    "        rows[index] = ansi.clip_ellipsis(row, cols)\n",
    "class Painter:\n"
    "    def paint(self, rows, cols, cursor=None):\n"
    "        return ''.join(self._row(row, cols) for row in rows)\n",
    "with open(path) as handle:\n"
    "    for line in handle:\n"
    "        if line.startswith('#'):\n"
    "            yield line.lstrip('# ').strip()\n",
)


def _sentence(rng: random.Random, words: int) -> str:
    body = " ".join(rng.choice(_WORDS) for _ in range(words))
    return body[0].upper() + body[1:] + "."


def _paragraph(rng: random.Random) -> str:
    return " ".join(_sentence(rng, rng.randint(8, 18)) for _ in range(rng.randint(2, 4)))


def markdown_doc(seed: int = 1234, target: int = DOC_BYTES) -> str:
    """A ~50 KB mixed markdown document: prose, lists, code, tables, quotes."""
    rng = random.Random(seed)
    out: list[str] = ["# Streaming a transcript", ""]
    section = 0
    while sum(len(part) + 1 for part in out) < target:
        section += 1
        out.append(f"## Section {section}: {rng.choice(_WORDS)} {rng.choice(_WORDS)}")
        out.append("")
        out.append(_paragraph(rng))
        out.append("")
        out.append(f"* **{rng.choice(_WORDS)}** — {_sentence(rng, 9)}")
        out.append(f"* `{rng.choice(_WORDS)}` {_sentence(rng, 7)}")
        out.append(f"* [{rng.choice(_WORDS)}](https://example.test/{section}) {_sentence(rng, 5)}")
        out.append("")
        if section % 3 == 0:
            out.append("```python")
            out.append(rng.choice(_SNIPPETS).rstrip("\n"))
            out.append("```")
            out.append("")
        if section % 4 == 0:
            out.append("| column | cells | notes |")
            out.append("| --- | ---: | :--- |")
            for _ in range(4):
                out.append(
                    f"| {rng.choice(_WORDS)} | {rng.randint(1, 999)} | {_sentence(rng, 4)} |"
                )
            out.append("")
        if section % 5 == 0:
            out.append(f"> {_paragraph(rng)}")
            out.append("")
        out.append(
            f"Costs $${rng.randint(2, 40)} per ${rng.randint(1, 9)}k tokens, i.e. "
            f"$O(n \\log n)$ at {rng.randint(2, 90)}% utilisation."
        )
        out.append("")
    return "\n".join(out)


@dataclass(frozen=True)
class CanvasFrames:
    """The three frame shapes a painter sees, plus the row it dirties."""

    width: int
    rows: tuple[str, ...]
    #: Rows that differ from ``rows`` in exactly one index: ``dirty_index``.
    dirty_index: int = 12
    dirty_row: str = ""


def canvas_frames(seed: int = 77) -> CanvasFrames:
    """50 rows x 100 cells of styled text, as the transcript area holds."""
    rng = random.Random(seed)
    rows: list[str] = []
    for index in range(50):
        body = " ".join(rng.choice(_WORDS) for _ in range(rng.randint(3, 8)))
        if index % 7 == 0:
            rows.append(f"\x1b[38;2;120;160;200m{index:>2}\x1b[0m \x1b[1m{body}\x1b[0m")
        elif index % 3 == 0:
            rows.append(f"\x1b[2m┃ {body}\x1b[0m")
        else:
            rows.append(body)
    word_run = " ".join(rng.choice(_WORDS) for _ in range(6))
    dirty = f"\x1b[38;2;120;160;200m12\x1b[0m \x1b[1m{word_run}\x1b[0m"
    return CanvasFrames(width=100, rows=tuple(rows), dirty_index=12, dirty_row=dirty)


def table_cells(seed: int = 31, rows: int = 200, cols: int = 8) -> list[list[str]]:
    """A 200x8 tool listing: names, numbers, one long cell per row."""
    rng = random.Random(seed)
    header = ["name", "status", "cpu", "mem", "uptime", "image", "ports", "created"]
    out = [header]
    for _ in range(rows - 1):
        out.append(
            [
                f"{rng.choice(_WORDS)}-{rng.randint(1000, 9999)}",
                rng.choice(("running", "exited", "restarting")),
                f"{rng.uniform(0, 400):.1f}%",
                f"{rng.randint(8, 4096)}MiB",
                f"{rng.randint(1, 96)}d {rng.randint(0, 23)}h",
                f"ctx/{rng.choice(_WORDS)}:v{rng.randint(1, 9)}.{rng.randint(0, 9)}",
                f"{rng.randint(1024, 65535)}/tcp",
                f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            ][:cols]
        )
    return out


def diff_texts(seed: int = 5, changed: int = 400) -> tuple[str, str]:
    """Two files whose diff is a 400-line change with surrounding context."""
    rng = random.Random(seed)
    base = [f"line {index}: {_sentence(rng, 6)}" for index in range(changed * 2)]
    updated = list(base)
    for offset in range(0, changed * 2, 2):
        updated[offset] = f"line {offset}: {_sentence(rng, 7)} (revised)"
    return "\n".join(base) + "\n", "\n".join(updated) + "\n"


LATEX = r"""# Markov chains

Let $\pi$ be a stationary distribution. Then $\sum_i \pi_i P_{ij} = \pi_j$
for each state $j$, and the matrix
$$\begin{pmatrix} a & b \\ c & d \end{pmatrix}$$
is invertible when $\alpha \neq \beta$ and $\det A = \frac{a+d}{bc}$.

$$\begin{cases}
    x^2 & \text{if } x \geq 0 \\
    -x  & \text{otherwise}
\end{cases}$$

We have $\sqrt{x^2 + y^2} \leq \frac{1}{\gamma}(\alpha + \beta)$,
$e^{i\pi} + 1 = 0$, and $\int_0^1 x^2\,dx = \frac{1}{3}$.
"""


GENUI = """\
```genui
root = Card([head, body, actions], "outline", 1, 2)
$years = 20
$monthly = 500
$rate = 7
$risk = "balanced"
$mode = "compounded"
head = Row([
  Title("A " + @Plural($years, "year") + " plan", "lg"),
  Badge("live", "success")
], 2, "center", "between")
body = Col([slider, monthly, risk_row, mode_select, stats, growth, table_rows], 1)
slider = Slider($years, 1, 40, 1, "Years", " yr")
monthly = Slider($monthly, 50, 3000, 50, "Monthly deposit", " $")
risk_row = SegmentedControl($risk, [
  {value: "cautious", label: "Cautious"},
  {value: "balanced", label: "Balanced"},
  {value: "bold", label: "Bold"}
])
mode_select = Select($mode, [
  {value: "compounded", label: "With compounding"},
  {value: "deposit", label: "Deposits only"}
], "Projection")
deposited = $monthly * 12 * $years
compounded = @Round(deposited * @Pow(1 + $rate / 100, $years))
projected = $mode == "compounded" ? compounded : deposited
stats = Row([
  Stat("Deposited", @Format(deposited, "currency", 0)),
  Stat("Projected", @Format(projected, "currency", 0),
    @Round(projected / @Max(1, deposited) * 100 - 100)),
  Stat("Risk", @Capitalize($risk))
], 2, "center", "between")
growth = Chart("line", @Each(@Range(0, 6), "i", {
  year: $years * i / 5,
  balance: @Round(deposited * i / 5 * @Pow(1 + $rate / 100, $years * (1 - i / 5)))
}), "year", ["balance"], "currency", false, 5)
table_rows = Table(["At year", "Deposited", "Projected"], @Each(@Range(1, 4), "k", [
  @Round($years * k / 3),
  @Format(deposited * k / 3, "currency", 0),
  @Format(@Round(deposited * k / 3 * @Pow(1 + $rate / 100, $years * k / 3)), "currency", 0)
]))
summary = @Concat([
  "Saving ", @Format($monthly, "currency", 0), " a month for ",
  @Plural($years, "year"), " projects ", @Format(compounded, "currency", 0)
])
actions = Row([
  Button("Ask for a plan", @ToAssistant("Build me a plan", {years: $years}), "solid", "primary"),
  Button("Copy summary", @CopyToClipboard(summary), "outline", null, "sm", "copy")
], 2)
```
"""


@dataclass
class Block:
    """A viewport block whose rows are fixed at construction, like a reply."""

    lines: list[str]
    kind: str = "text"

    def rows(self, width: int) -> list[str]:
        return self.lines

    def parts(self) -> tuple:
        return (self.kind, len(self.lines))

    def cacheable(self) -> bool:
        return True

    def signature(self) -> tuple:
        return (len(self.lines), self.lines[0] if self.lines else "")


class ViewportFixture:
    """A scrollback of rendered replies, sized to overflow a 100x40 window."""

    def __init__(self, seed: int = 9, blocks: int = 120, width: int = 100, height: int = 40):
        from ctx.term.viewport import Viewport

        rng = random.Random(seed)
        self.width = width
        self.height = height
        self.blocks: list[Block] = []
        self.viewport = Viewport()
        for index in range(blocks):
            rows = [_sentence(rng, rng.randint(5, 12)) for _ in range(rng.randint(1, 6))]
            block = Block([f"\x1b[1m{index:>3}\x1b[0m {row}" for row in rows])
            self.blocks.append(block)
            self.viewport.add(block)
        self.viewport.visible(width, height)


def viewport_fixture(seed: int = 9, blocks: int = 120) -> ViewportFixture:
    return ViewportFixture(seed=seed, blocks=blocks)
