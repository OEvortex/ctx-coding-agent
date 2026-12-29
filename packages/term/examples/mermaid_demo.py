"""Interactive Mermaid renderer showcase: every supported diagram form.

    uv run python packages/term/examples/mermaid_demo.py
    uv run python packages/term/examples/mermaid_demo.py --capture
    uv run python packages/term/examples/mermaid_demo.py --cols 120

The live view uses the alternate screen, a tab strip, full-row repainting and a
scrollbar. Keys: ``j``/``k`` or arrows scroll, PgUp/PgDn page, Home/End jump,
``n``/``p`` or left/right switch diagrams, and ``q``/``esc`` quit.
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

from ctx.term import ansi, chrome, keys, mermaid, terminal
from ctx.term.utility import Escape


@dataclass(frozen=True)
class Page:
    name: str
    title: str
    description: str
    source: str


PAGES: tuple[Page, ...] = (
    Page(
        name="transformer",
        title="Transformer architecture",
        description="Decoder-only Transformer block with residual paths and next-token head.",
        source="""\
flowchart TD
  X[Input tokens] --> E[Token embedding]
  E --> P[Add positional encoding]
  P --> A[Multi-head attention]
  A --> N1[Add & norm]
  P --> N1
  N1 --> F[Feed-forward network]
  F --> N2[Add & norm]
  N1 --> N2
  N2 --> L[Linear head]
  L --> S[Softmax]
  S --> O[Next-token probabilities]
""",
    ),
    Page(
        name="flow-td",
        title="Request architecture",
        description="Top-down flowchart with shapes, decisions, a cycle, and a skip edge.",
        source="""\
flowchart TD
  U([User]) --> API{{HTTP API}}
  API --> AUTH{Authorized?}
  AUTH -->|no| ERR[[401]]
  AUTH -->|yes| CACHE[(Cache)]
  CACHE --> HIT[Cache hit]
  CACHE --> MISS[Cache miss]
  MISS --> DB[(Database)]
  DB --> CACHE
  HIT --> RESP(Response)
  MISS --> RESP
  RESP --> U
""",
    ),
    Page(
        name="flow-lr",
        title="Render pipeline",
        description=(
            "Left-to-right flow with labelled branches, dotted fallback, and thick publish."
        ),
        source="""\
flowchart LR
  IN[ingest] --> PARSE[parse]
  PARSE --> VALID{valid?}
  VALID -->|yes| ENRICH[enrich]
  VALID -->|no| QUAR[quarantine]
  ENRICH --> RENDER[render]
  RENDER -.->|fallback| PLAIN[plain]
  PLAIN --> QUAR
  RENDER ==> PUBLISH[publish]
""",
    ),
    Page(
        name="graph-tb",
        title="Shape and arrow cookbook",
        description="Every supported node shape and edge head in a top-bottom graph.",
        source="""\
graph TB
  A[rectangle] --> B(round)
  B --> C{diamond}
  C --> D([stadium])
  D --> E[[subroutine]]
  E --> F((circle))
  F --> G{{hexagon}}
  G --> H[(cylinder)]
  H --> I>asymmetric]
  I -->|yes| J[arrow head]
  I --o O[circle head]
  I --x X[cross head]
  I --- N[no head]
""",
    ),
    Page(
        name="flow-rl",
        title="Reverse render path",
        description="Right-to-left flowchart showing the rendering stack in reverse order.",
        source="""\
flowchart RL
  P[paint] --> C[compose]
  C --> L[layout]
  L --> T[theme]
  T --> A[ansi]
  A --> P
""",
    ),
    Page(
        name="sequence",
        title="Checkout transaction",
        description=(
            "Numbered messages, a self-call, a dashed reply, and a note over two participants."
        ),
        source="""\
sequenceDiagram
  autonumber
  participant C as Client
  participant A as API
  participant D as Database
  C->>A: POST /checkout
  A->>A: validate cart
  A->>D: INSERT order
  D-->>A: order id
  A-->>C: 201 Created
  Note over A,D: transaction committed
""",
    ),
    Page(
        name="arrows",
        title="Sequence arrow styles",
        description="Solid, dashed, open, lost, and fork arrows in one sequence diagram.",
        source="""\
sequenceDiagram
  participant C as Caller
  participant W as Worker
  C->>W: request
  W->>W: compute
  W-->>C: response
  C->W: cancel notification
  C-xW: lost request
  W--)C: fork reply
  Note over C,W: supported arrow forms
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
    rendered = mermaid.render(page.source, cols)
    if rendered is None:
        rendered = [
            f"{Escape.FG_256.format(196)}Mermaid source could not be rendered.{Escape.RESET}"
        ]
    rows = [
        f"{Escape.BOLD}{page.title}{Escape.RESET}",
        f"{Escape.FG_256.format(245)}{page.description}{Escape.RESET}",
        "",
        *rendered,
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
        term.set_title("ctx.term mermaid demo")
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
                if dirty and (event in ("home", "end")):
                    offset = 0 if event == "home" else 10**6
            if term.eof:
                return 0
            time.sleep(0.02)
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mermaid-demo", description="Render ctx.term Mermaid diagrams in a terminal."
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
        help="print every diagram as plain text and exit (no tty needed)",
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
        print(f"mermaid-demo: {exc}", file=sys.stderr)
        return 1
    try:
        return run_live(term, cols, rows)
    finally:
        term.exit()


if __name__ == "__main__":
    raise SystemExit(main())
