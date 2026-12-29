"""Interactive LaTeX showcase: advanced symbols, matrices, and display layout.

    uv run python packages/term/examples/latex_demo.py
    uv run python packages/term/examples/latex_demo.py --capture
    uv run python packages/term/examples/latex_demo.py --cols 120

The live view uses the alternate screen, a tab strip, full-row repainting and a
scrollbar. Keys: ``j``/``k`` or arrows scroll, PgUp/PgDn page, Home/End jump,
``n``/``p`` or left/right switch pages, and ``q``/``esc`` quit.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ctx.term import ansi, chrome, keys, latex, terminal
from ctx.term.utility import Escape


@dataclass(frozen=True)
class Page:
    name: str
    title: str
    description: str
    source: str


PAGES: tuple[Page, ...] = (
    Page(
        name="ml",
        title="Deep learning",
        description="Softmax probabilities, cross-entropy, and attention-style fractions.",
        source=r"""The softmax distribution:

$$\frac{e^{z_i}}{\sum_{j=1}^{n} e^{z_j}}$$

A mean cross-entropy loss:

$$\mathcal{L} = -\frac{1}{m}\ell(y_i, \hat{y}_i)$$

Scaled dot-product attention:

$$\operatorname{Attention}(Q,K,V) = \mathrm{softmax}\left(\frac{QK^{T}}{\sqrt{d_k}}\right)V$$
""",
    ),
    Page(
        name="linalg",
        title="Matrix algebra",
        description="Display matrices, determinants, eigenvalues, and linear systems.",
        source=r"""A two-by-two matrix:

$$A = \begin{pmatrix} a & b \\ c & d \end{pmatrix}$$

Its determinant:

$$\det(A) = ad - bc$$

Its inverse:

$$A^{-1} = \frac{1}{ad-bc}\begin{pmatrix} d & -b \\ -c & a \end{pmatrix}$$
""",
    ),
    Page(
        name="aligned",
        title="Aligned derivations",
        description="Multi-line aligned environments for calculus and algebra.",
        source=r"""A binomial identity:

$$\begin{aligned}
(a+b)^2 &= (a+b)(a+b) \\
&= a^2 + ab + ba + b^2 \\
&= a^2 + 2ab + b^2
\end{aligned}$$

A three-line linear system:

$$\begin{aligned}
x &= a + b \\
y &= c + d \\
z &= x + y
\end{aligned}$$
""",
    ),
    Page(
        name="cases",
        title="Piecewise functions",
        description="Cases with alignment, text labels, and inequalities.",
        source=r"""A smooth piecewise activation:

$$f(x) = \begin{cases}
x^2 & \text{if } x \ge 0 \\
-x & \text{if } x < 0 \\
0 & \text{otherwise}
\end{cases}$$

A norm-like branch rule:

$$\|x\| = \begin{cases}
x & \text{if } x \ge 0 \\
-x & \text{if } x < 0
\end{cases}$$
""",
    ),
    Page(
        name="calculus",
        title="Analysis and calculus",
        description="Euler-Lagrange, Fourier transform, and Taylor series.",
        source=r"""Euler-Lagrange equation:

$$\frac{\partial \mathcal{L}}{\partial q}
- \frac{d}{dt}\left(\frac{\partial \mathcal{L}}{\partial \dot{q}}\right) = 0$$

Fourier transform:

$$\hat{f}(\xi) = \int_{-\infty}^{\infty} f(x)e^{-2\pi i x \xi}\,dx$$

Taylor expansion:

$$e^x = \sum_{n=0}^{\infty} \frac{x^n}{n!} = 1 + x + \frac{x^2}{2!} + \frac{x^3}{3!} + \cdots$$
""",
    ),
    Page(
        name="physics",
        title="Quantum mechanics",
        description="Schrödinger, bra-ket notation, and the uncertainty principle.",
        source=r"""Time-dependent Schrödinger equation:

$$i\hbar\frac{\partial}{\partial t}\Psi(\mathbf{r},t) = \hat{H}\Psi(\mathbf{r},t)$$

Dirac bra-ket inner product:

$$\langle \psi \mid \phi \rangle = \int \psi^{*}(x)\phi(x)\,dx$$

Heisenberg uncertainty:

$$\Delta x \Delta p \ge \frac{\hbar}{2}$$
""",
    ),
    Page(
        name="radicals",
        title="Radicals and combinatorics",
        description="Stacked roots, binomial coefficients, and symbols beyond basic fractions.",
        source=r"""Quadratic formula:

$$x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$$

A nested radical:

$$\sqrt[3]{\frac{x^4 + y^4}{1 + \sqrt{1 + x^2}}}$$

The binomial theorem:

$$(x+y)^n = \binom{n}{0}x^n + \binom{n}{1}x^{n-1}y + \cdots + \binom{n}{n}y^n$$

Calligraphic, fraktur, and blackboard alphabets:
$\mathbb{R}, \mathcal{L}, \mathfrak{g}, \mathscr{H}, \mathbf{x}$.
""",
    ),
)

QUIT_KEYS = frozenset({"q", "esc", "ctrl+c"})
SCROLL_KEYS = {
    "up": -1,
    "k": -1,
    "down": 1,
    "j": 1,
    "pageup": -(10**3),
    "pagedown": 10**3,
    "home": -(10**6),
    "end": 10**6,
}


def page_rows(page: Page, cols: int) -> list[str]:
    rows = [
        f"{Escape.BOLD}{page.title}{Escape.RESET}",
        f"{Escape.FG_256.format(245)}{page.description}{Escape.RESET}",
        "",
        *latex.render(page.source, cols, unicode=True),
    ]
    return [ansi.clip(row, cols) for row in rows]


def _scrollbar(total: int, visible: int, offset: int) -> list[str]:
    if total <= visible:
        return [" "] * visible
    thumb = max(1, round(visible * visible / total))
    start = round(offset / max(1, total - visible) * (visible - thumb))
    return ["█" if start <= row < start + thumb else "│" for row in range(visible)]


def _frame(index: int, offset: int, cols: int, rows: int) -> tuple[list[str], int]:
    tabs = chrome.tabs([page.name for page in PAGES], index, cols)
    body_rows = max(1, rows - len(tabs) - 1)
    content_cols = max(1, cols - 1)
    content = page_rows(PAGES[index], content_cols)
    offset = max(0, min(offset, max(0, len(content) - body_rows)))
    visible = content[offset : offset + body_rows]
    scrollbar = _scrollbar(len(content), body_rows, offset)
    body = [
        ansi.pad(ansi.clip(visible[row] if row < len(visible) else "", content_cols), content_cols)
        + scrollbar[row]
        for row in range(body_rows)
    ]
    bottom = (
        f"{Escape.FG_256.format(240)}"
        f"j/k scroll · PgUp/PgDn page · n/p switch · q quit · "
        f"{offset + 1}-{min(len(content), offset + body_rows)}/{len(content)}"
        f"{Escape.RESET}"
    )
    return [*tabs, *body, ansi.clip(bottom, cols)], offset


def _paint(rows: list[str]) -> str:
    return "".join(
        Escape.CURSOR_ROW.format(index + 1) + Escape.ERASE_LINE + row
        for index, row in enumerate(rows)
    )


def capture_text(cols: int) -> str:
    out: list[str] = []
    for index, page in enumerate(PAGES, start=1):
        out.append(f"--- {index}/{len(PAGES)}: {page.name} ---")
        out.extend(ansi.strip_ansi(row) for row in page_rows(page, cols))
        out.append("")
    return "\n".join(out)


def run_live(term: Any, cols: int, rows: int) -> int:
    decoder = keys.Decoder()
    index = 0
    offset = 0
    last_size = (0, 0)
    dirty = True
    try:
        term.write(Escape.CLEAR_AND_HOME)
        term.set_title("ctx.term latex demo")
        while True:
            height, width = term.size() or (rows, cols)
            width, height = max(24, width), max(8, height)
            if (width, height) != last_size:
                last_size = (width, height)
                dirty = True
            if dirty:
                frame, offset = _frame(index, offset, width, height)
                term.write(_paint(frame))
                dirty = False
            for event in decoder.feed(term.read_available()):
                if event in QUIT_KEYS:
                    return 0
                if event in ("n", "right", "]"):
                    index = (index + 1) % len(PAGES)
                    offset = 0
                    dirty = True
                elif event in ("p", "left", "["):
                    index = (index - 1) % len(PAGES)
                    offset = 0
                    dirty = True
                elif event in SCROLL_KEYS:
                    step = SCROLL_KEYS[event]
                    if event in ("pageup", "pagedown"):
                        step = max(1, height - 4) * (-1 if event == "pageup" else 1)
                    offset += step
                    dirty = True
                if dirty and event in ("home", "end"):
                    offset = 0 if event == "home" else 10**6
            if term.eof:
                return 0
            time.sleep(0.02)
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="latex-demo", description="Render advanced LaTeX math in a terminal."
    )
    parser.add_argument(
        "--cols", type=int, default=None, help="explicit width override (default: terminal width)"
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=None,
        help="explicit height override (default: terminal height)",
    )
    parser.add_argument(
        "--capture",
        action="store_true",
        help="print every page as plain text and exit (no tty needed)",
    )
    args = parser.parse_args(argv)
    fallback = shutil.get_terminal_size((100, 30))
    cols = max(24, args.cols if args.cols is not None else fallback.columns)
    rows = max(8, args.rows if args.rows is not None else fallback.lines)
    if args.capture or not sys.stdout.isatty():
        print(capture_text(cols))
        return 0

    term = terminal.Terminal(alternate_screen=True, mouse=False)
    try:
        term.enter()
    except terminal.TerminalError as exc:
        print(f"latex-demo: {exc}", file=sys.stderr)
        return 1
    try:
        return run_live(term, cols, rows)
    finally:
        term.exit()


if __name__ == "__main__":
    raise SystemExit(main())
