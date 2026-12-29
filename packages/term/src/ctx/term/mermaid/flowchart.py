"""Mermaid flowcharts as text: layered boxes joined by box-drawing routes.

Supported: ``flowchart``/``graph`` with ``TD``/``TB`` (top-down) and
``LR``/``RL`` (left-right); nodes in the common bracket shapes; edges with
solid/dotted/thick styles, arrow/circle/cross heads, labels both inline
(``-- yes -->``) and piped (``-->|yes|``); chains ``A --> B --> C``,
``A & B --> C``, self-loops, cycles and skipping edges.

The layout is a Sugiyama pipeline: longest-path ranking, barycentre ordering
with a transpose pass, a monotone median placement along the cross axis, and
orthogonal routing where every box in a rank shares one band, arrows meet box
centres, long edges get a waypoint in every rank they pass, and back edges
run up dedicated channels beside the diagram. Output is centred in *cols* and
deterministic for a given input.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from itertools import pairwise

from ctx.term import ansi
from ctx.term.utility import Escape

from .grid import D, Grid, L, R, U

_ID_RE = re.compile(r"[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*")
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HEADER_RE = re.compile(r"^\s*(?:flowchart|graph)\s*(?:([A-Za-z]{2}))?\b(.*)$")
_DIRECTIVE_RE = re.compile(
    r"^\s*(?:subgraph\b|end\b|classDef\b|class\b|style\b|linkStyle\b|click\b|direction\b)"
)

_SHAPES = {
    "rect": ("┌", "┐", "└", "┘", "─", "│", "│"),
    "round": ("╭", "╮", "╰", "╯", "─", "│", "│"),
    "diamond": ("╱", "╲", "╲", "╱", "─", "│", "│"),
    "stadium": ("╭", "╮", "╰", "╯", "─", "(", ")"),
    "circle": ("╭", "╮", "╰", "╯", "─", "(", ")"),
    "subroutine": ("┌", "┐", "└", "┘", "─", "║", "║"),
    "hexagon": ("╱", "╲", "╲", "╱", "─", "<", ">"),
    "cylinder": ("╭", "╮", "╰", "╯", "─", "│", "│"),
    "asymmetric": ("┌", "┐", "└", "┘", "─", "│", "│"),
}

_SHAPE_OPENS = (
    ("(((", ")))", "circle"),
    ("((", "))", "circle"),
    ("([", "])", "stadium"),
    ("[[", "]]", "subroutine"),
    ("[(", ")]", "cylinder"),
    ("{{", "}}", "hexagon"),
    ("[/", "/]", "rect"),
    ("[\\", "\\]", "rect"),
    ("[", "]", "rect"),
    ("(", ")", "round"),
    ("{", "}", "diamond"),
    (">", "]", "asymmetric"),
)

_SHAPE_BY_CHAR: dict[str, tuple[tuple[str, str, str], ...]] = {}
for _entry in _SHAPE_OPENS:
    _bucket = _SHAPE_BY_CHAR.setdefault(_entry[0][0], ())
    _SHAPE_BY_CHAR[_entry[0][0]] = (*_bucket, _entry)

_INLINE_EDGES = (
    (re.compile(r"--\s+(?P<label>[^-][^>]*?)\s+-->"), "solid", "arrow"),
    (re.compile(r"--\s+(?P<label>[^-][^>]*?)\s+---"), "solid", "none"),
    (re.compile(r"==\s+(?P<label>[^=][^>]*?)\s+==>"), "thick", "arrow"),
    (re.compile(r"==\s+(?P<label>[^=][^>]*?)\s+==="), "thick", "none"),
    (re.compile(r"-\.\s*(?P<label>[^.]+?)\s*\.->"), "dotted", "arrow"),
    (re.compile(r"-\.\s*(?P<label>[^.]+?)\s*\.-"), "dotted", "none"),
)

_OP_RE = re.compile(r"(?P<op>---->|--->|-->|---|--x|--o|===>|==>|===|-\.->|-\.-|~~~|<-->)")

_HEAD = {"arrow": "arrow", "none": "none", "circle": "circle", "cross": "cross"}

#: A diagram narrower than this cannot show a box with a readable label.
_MIN_COLS = 5

#: Sort key for edges that leave or enter away from the cross ordering.
_FAR = 1e9


@dataclass
class Node:
    id: str
    label: str
    shape: str = "rect"
    lines: list[str] = field(default_factory=list)
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0


@dataclass
class Edge:
    src: str
    dst: str
    label: str = ""
    style: str = "solid"
    head: str = "arrow"


# -- parsing -----------------------------------------------------------------


def _clean(text: str) -> str:
    if Escape.ESC in text:
        text = ansi.strip_ansi(text).replace(Escape.ESC, "")
    if "<" in text:
        text = _BR_RE.sub(" ", text)
    if not text.isprintable():
        text = "".join(ch for ch in text if ch >= " ")
    return " ".join(text.split())


def _split_statements(line: str) -> list[str]:
    """Split on ``;`` outside quotes and brackets."""
    if ";" not in line:
        return [line]
    out: list[str] = []
    buf: list[str] = []
    depth = 0
    quoted = False
    for ch in line:
        if ch == '"':
            quoted = not quoted
        elif not quoted:
            if ch in "([{>":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
            elif ch == ";" and depth == 0:
                out.append("".join(buf))
                buf = []
                continue
        buf.append(ch)
    out.append("".join(buf))
    return [stmt.strip() for stmt in out if stmt.strip()]


def _skip_space(s: str, i: int) -> int:
    while i < len(s) and s[i] in " \t":
        i += 1
    return i


def _parse_shape(s: str, i: int) -> tuple[str, str, int]:
    if i >= len(s):
        return "", "rect", i
    for opener, closer, shape in _SHAPE_BY_CHAR.get(s[i], ()):
        if not s.startswith(opener, i):
            continue
        j = i + len(opener)
        if j < len(s) and s[j] == '"':
            end = s.find('"', j + 1)
            if end != -1:
                k = end + 1
                while k < len(s) and s[k] in " \t":
                    k += 1
                if s.startswith(closer, k):
                    return _clean(s[j + 1 : end]), shape, k + len(closer)
        k = s.find(closer, j)
        if k != -1:
            return _clean(s[j:k]), shape, k + len(closer)
    return "", "rect", i


def _op_style(op: str) -> tuple[str, str]:
    if op == "--x":
        return "solid", "cross"
    if op == "--o":
        return "solid", "circle"
    if op in ("---", "===", "-.-", "~~~"):
        return ("thick" if op.startswith("=") else "solid"), "none"
    style = "thick" if op.startswith("=") else ("dotted" if op.startswith("-.") else "solid")
    return style, "arrow"


def _parse_edge(s: str, i: int) -> tuple[str, str, str, int] | None:
    for pattern, style, head in _INLINE_EDGES:
        m = pattern.match(s, i)
        if m:
            return _clean(m.group("label")), style, _HEAD[head], m.end()
    m = _OP_RE.match(s, i)
    if not m:
        return None
    op = m.group("op")
    style, head = _op_style(op)
    i = m.end()
    label = ""
    j = _skip_space(s, i)
    if j < len(s) and s[j] == "|":
        end = s.find("|", j + 1)
        if end != -1:
            label = _clean(s[j + 1 : end])
            i = end + 1
    return label, style, head, i


def _parse_group(s: str, i: int, nodes: dict[str, Node]) -> tuple[list[str], int] | None:
    ids: list[str] = []
    while True:
        i = _skip_space(s, i)
        m = _ID_RE.match(s, i)
        if not m:
            break
        nid = m.group(0)
        i = m.end()
        label, shape, i = _parse_shape(s, i)
        node = nodes.get(nid)
        if node is None:
            nodes[nid] = Node(nid, label or nid, shape)
        elif label:
            node.label = label
            node.shape = shape
        ids.append(nid)
        j = _skip_space(s, i)
        if j < len(s) and s[j] == "&":
            i = j + 1
            continue
        break
    return (ids, i) if ids else None


def _parse_statement(s: str, nodes: dict[str, Node], edges: list[Edge]) -> None:
    first = _parse_group(s, 0, nodes)
    if first is None:
        return
    prev, i = first
    while True:
        i = _skip_space(s, i)
        if i >= len(s):
            return
        op = _parse_edge(s, i)
        if op is None:
            return
        label, style, head, i = op
        group = _parse_group(s, i, nodes)
        if group is None:
            return
        ids, i = group
        for src in prev:
            for dst in ids:
                edges.append(Edge(src, dst, label, style, head))
        prev = ids


def parse(source: str) -> tuple[list[Node], list[Edge], str] | None:
    lines = source.splitlines()
    direction = "TD"
    started = False
    nodes: dict[str, Node] = {}
    edges: list[Edge] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("%%"):
            continue
        if not started:
            m = _HEADER_RE.match(line)
            if not m:
                return None
            direction = (m.group(1) or "TD").upper()
            started = True
            line = m.group(2).strip().lstrip(";").strip()
            if not line:
                continue
        if _DIRECTIVE_RE.match(line):
            continue
        for stmt in _split_statements(line):
            _parse_statement(stmt, nodes, edges)
    if not nodes:
        return None
    return list(nodes.values()), edges, direction


# -- layout graph ------------------------------------------------------------


class _V:
    """A layout vertex: a node box, or a waypoint on an edge that skips ranks."""

    __slots__ = (
        "c",
        "f",
        "h",
        "key",
        "lines",
        "node",
        "pad",
        "pred",
        "rank",
        "shape",
        "succ",
        "u",
        "v",
        "w",
    )

    def __init__(self, key: str, rank: int, node: Node | None = None) -> None:
        self.key = key
        self.rank = rank
        self.w = 1
        self.h = 1
        self.f = 1
        self.c = 1
        self.pad = 0
        self.lines: list[str] = []
        self.shape = node.shape if node is not None else "rect"
        self.node = node
        self.v = 0
        self.u = 0
        self.succ: list[_V] = []
        self.pred: list[_V] = []

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{self.key}@{self.rank}>"


@dataclass
class _Hop:
    edge: int
    gap: int
    a: _V
    b: _V
    va: int
    vb: int
    last: bool
    track: int = -1


@dataclass
class _Graph:
    vs: dict[str, _V]
    groups: dict[int, list[_V]]
    ranks: list[int]
    all_v: list[_V]
    chains: dict[int, list[_V]]
    edges: list[Edge]
    back: dict[int, tuple[_V, _V]]
    loops: dict[str, list[int]]
    loop_edges: list[int]


def _rank(nodes: list[Node], edges: list[Edge]) -> tuple[dict[str, int], set[int]]:
    """Longest-path ranks with cycle edges (and self loops) marked back."""
    ids = [n.id for n in nodes]
    adj: dict[str, list[tuple[int, str]]] = {nid: [] for nid in ids}
    for idx, e in enumerate(edges):
        if e.src != e.dst:
            adj.setdefault(e.src, []).append((idx, e.dst))
    back: set[int] = {idx for idx, e in enumerate(edges) if e.src == e.dst}
    state: dict[str, int] = {}
    for start in ids:
        if state.get(start):
            continue
        state[start] = 1
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            v, k = stack[-1]
            kids = adj.get(v, [])
            if k < len(kids):
                stack[-1] = (v, k + 1)
                ei, w = kids[k]
                seen = state.get(w, 0)
                if seen == 1:
                    back.add(ei)
                elif seen == 0:
                    state[w] = 1
                    stack.append((w, 0))
            else:
                state[v] = 2
                stack.pop()
    succ: dict[str, list[str]] = {nid: [] for nid in ids}
    deg: dict[str, int] = {nid: 0 for nid in ids}
    for idx, e in enumerate(edges):
        if idx in back or e.src == e.dst:
            continue
        succ[e.src].append(e.dst)
        deg[e.dst] += 1
    queue = deque(nid for nid in ids if deg[nid] == 0)
    rank = {nid: 0 for nid in ids}
    while queue:
        u = queue.popleft()
        for v in succ[u]:
            if rank[v] < rank[u] + 1:
                rank[v] = rank[u] + 1
            deg[v] -= 1
            if deg[v] == 0:
                queue.append(v)
    return rank, back


def _build(nodes: list[Node], edges: list[Edge]) -> _Graph:
    rank, back_idx = _rank(nodes, edges)
    vs = {n.id: _V(n.id, rank[n.id], n) for n in nodes}
    groups: dict[int, list[_V]] = {}
    for n in nodes:
        groups.setdefault(rank[n.id], []).append(vs[n.id])
    chains: dict[int, list[_V]] = {}
    back: dict[int, tuple[_V, _V]] = {}
    loops: dict[str, list[int]] = {}
    loop_edges: list[int] = []
    for idx, e in enumerate(edges):
        if e.src == e.dst:
            loops.setdefault(e.src, []).append(idx)
            loop_edges.append(idx)
            continue
        if idx in back_idx:
            back[idx] = (vs[e.src], vs[e.dst])
            continue
        a, b = vs[e.src], vs[e.dst]
        path = [a]
        for r in range(a.rank + 1, b.rank):
            way = _V(f"{idx}.{r}", r)
            groups.setdefault(r, []).append(way)
            path.append(way)
        path.append(b)
        chains[idx] = path
        for x, y in pairwise(path):
            x.succ.append(y)
            y.pred.append(x)
    ranks = sorted(groups)
    return _Graph(
        vs=vs,
        groups=groups,
        ranks=ranks,
        all_v=[v for r in ranks for v in groups[r]],
        chains=chains,
        edges=edges,
        back=back,
        loops=loops,
        loop_edges=loop_edges,
    )


# -- ordering ----------------------------------------------------------------


def _bary(links: list[_V], pos: dict[_V, int], fallback: int) -> float:
    seen = [pos[n] for n in links if n in pos]
    return sum(seen) / len(seen) if seen else float(fallback)


def _crossings(upper: list[_V], lower: list[_V]) -> int:
    pos = {v: i for i, v in enumerate(lower)}
    pts: list[tuple[int, int]] = []
    for i, v in enumerate(upper):
        for w in v.succ:
            if w in pos:
                pts.append((i, pos[w]))
    pts.sort()
    total = 0
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            if pts[i][1] > pts[j][1]:
                total += 1
    return total


def _order(g: _Graph) -> None:
    ranks = g.ranks
    for r in ranks[1:]:
        pos = {v: i for i, v in enumerate(g.groups[r - 1])}
        g.groups[r].sort(key=lambda v: (_bary(v.pred, pos, 0), v.node is None, v.key))
    for sweep in range(6):
        down = sweep % 2 == 0
        seq = ranks[1:] if down else ranks[-2::-1]
        for r in seq:
            ref = g.groups[r - 1] if down else g.groups[r + 1]
            pos = {v: i for i, v in enumerate(ref)}
            links = (lambda v: v.pred) if down else (lambda v: v.succ)
            current = {v: i for i, v in enumerate(g.groups[r])}
            g.groups[r].sort(
                key=lambda v, f=links, p=pos, c=current: (
                    _bary(f(v), p, c[v]),
                    v.node is None,
                    c[v],
                )
            )
    _transpose(g)


def _transpose(g: _Graph) -> None:
    ranks = g.ranks
    for _ in range(3):
        moved = False
        for r in ranks:
            seq = g.groups[r]
            for i in range(len(seq) - 1):
                before = 0
                if r > 0:
                    before += _crossings(g.groups[r - 1], seq)
                if r + 1 < len(ranks):
                    before += _crossings(seq, g.groups[r + 1])
                seq[i], seq[i + 1] = seq[i + 1], seq[i]
                after = 0
                if r > 0:
                    after += _crossings(g.groups[r - 1], seq)
                if r + 1 < len(ranks):
                    after += _crossings(seq, g.groups[r + 1])
                if after < before:
                    moved = True
                else:
                    seq[i], seq[i + 1] = seq[i + 1], seq[i]
        if not moved:
            break


# -- placement ---------------------------------------------------------------


def _pava(values: list[float]) -> list[float]:
    """Least-squares non-decreasing fit (pool adjacent violators)."""
    blocks: list[list[float]] = []
    for value in values:
        blocks.append([value, 1.0])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            total, count = blocks.pop()
            blocks[-1][0] += total
            blocks[-1][1] += count
    out: list[float] = []
    for total, count in blocks:
        out.extend([total / count] * int(count))
    return out


def _settle(seq: list[_V], gap: int, pred: bool) -> None:
    desired: list[float] = []
    for v in seq:
        links = v.pred if pred else v.succ
        centres = [n.v + n.c / 2 for n in links]
        desired.append(sum(centres) / len(centres) if centres else v.v + v.c / 2)
    offsets: list[float] = []
    acc = 0.0
    for v in seq:
        offsets.append(acc + v.c / 2)
        acc += v.c + v.pad + gap
    fitted = _pava([d - o for d, o in zip(desired, offsets, strict=True)])
    floor: int | None = None
    for v, o, y in zip(seq, offsets, fitted, strict=True):
        v.v = round(y + o - v.c / 2)
        if floor is not None and v.v < floor:
            v.v = floor
        floor = v.v + v.c + v.pad + gap


def _place(g: _Graph, gap: int) -> None:
    for r in g.ranks:
        x = 0
        for v in g.groups[r]:
            v.v = x
            x += v.c + v.pad + gap
    for _ in range(4):
        for r in g.ranks[1:]:
            _settle(g.groups[r], gap, True)
        for r in reversed(g.ranks[:-1]):
            _settle(g.groups[r], gap, False)
    low = min(v.v for v in g.all_v)
    if low:
        for v in g.all_v:
            v.v -= low


def _size(g: _Graph, wrap: int, pad: int, td: bool) -> None:
    for v in g.all_v:
        if v.node is None:
            v.w = v.h = v.f = v.c = 1
            v.lines = []
            continue
        label = v.node.label or v.node.id
        lines = ansi.wrap(label, wrap) if ansi.width(label) > wrap else [label]
        v.lines = [line.strip() or " " for line in lines] or [" "]
        v.w = max(ansi.width(line) for line in v.lines) + 2 + 2 * pad
        v.h = len(v.lines) + 2
        v.f, v.c = (v.h, v.w) if td else (v.w, v.h)
        v.node.w = v.w
        v.node.h = v.h
        v.node.lines = v.lines


def _spread(v: _V, items: list[tuple[float, int, int | None]]) -> list[int]:
    """Port columns inside the box, one per edge, left to right.

    A single edge lands on the centre line. Longer edges arrive with a waypoint
    column to snap to, so their run stays straight instead of jogging a cell.
    """
    count = len(items)
    lo, hi = v.v + 1, v.v + v.c - 2
    if count == 1 and items[0][2] is None:
        return [v.v + v.c // 2]
    span = max(0, hi - lo)
    if span >= count - 1:
        cols = [lo + (i * span) // (count - 1) for i in range(count)]
    elif span > 0:
        cols = [lo + (i % (span + 1)) for i in range(count)]
    else:
        cols = [lo] * count
    taken: set[int] = set()
    out: list[int] = []
    for (_, _, snap), col in zip(items, cols, strict=True):
        if snap is not None and lo <= snap <= hi and snap not in taken:
            col = snap
        step = 1 if col < hi else -1
        while col in taken and lo <= col + step <= hi:
            col += step
        taken.add(col)
        out.append(col)
    return out


# -- routing helpers ---------------------------------------------------------


def _column_free(g: _Graph, way: _V, want: int) -> bool:
    """Would *way* sit at *want* without hitting a box or breaking the order?"""
    seq = g.groups[way.rank]
    i = seq.index(way)
    for v in seq:
        if v is not way and v.v <= want <= v.v + v.c - 1:
            return False
    if i and seq[i - 1].v + seq[i - 1].c + 1 > want:
        return False
    return not (i + 1 < len(seq) and seq[i + 1].v <= want + 1)


def _alloc(rows: list[list[tuple[int, int]]], span: tuple[int, int], bottom: bool = False) -> int:
    """First row whose taken spans clear *span*, else a fresh row."""
    order = range(len(rows) - 1, -1, -1) if bottom else range(len(rows))
    for i in order:
        if all(span[1] < a or span[0] > b for a, b in rows[i]):
            rows[i].append(span)
            return i
    rows.append([span])
    return len(rows) - 1


def _label_start(va: int, vb: int, w: int) -> int:
    lo, hi = (va, vb) if va <= vb else (vb, va)
    if hi - lo - 2 >= w:
        return lo + 1 + (hi - lo - 1 - w) // 2
    return hi + 2


def _label_slot(
    rows: list[list[tuple[int, int]]], blocked: set[int], pref: int, w: int, limit: int
) -> tuple[int, int] | None:
    """A row and start column for label *w* wide that breaks no line."""
    top = max(0, limit - w)
    start = min(max(0, pref), top)
    candidates = list(range(start, top + 1)) + list(range(start - 1, -1, -1))
    for x in candidates:
        hi = x + w - 1
        if any(x <= c <= hi for c in blocked):
            continue
        for i, spans in enumerate(rows):
            if all(hi < a or x > b for a, b in spans):
                rows[i].append((x, hi))
                return i, x
    return None


class _Pen:
    """Paints layout coordinates -- ``u`` along the flow axis, ``v`` across it."""

    __slots__ = ("grid", "td")

    def __init__(self, grid: Grid, td: bool) -> None:
        self.grid = grid
        self.td = td

    def point(self, u: int, v: int) -> tuple[int, int]:
        return (v, u) if self.td else (u, v)

    def put(self, u: int, v: int, ch: str) -> None:
        x, y = self.point(u, v)
        self.grid.put(x, y, ch)

    def text(self, u: int, v: int, text: str) -> None:
        x, y = self.point(u, v)
        self.grid.put_text(x, y, text)

    def along(self, v: int, u0: int, u1: int) -> None:
        if self.td:
            self.grid.vline(v, u0, u1)
        else:
            self.grid.hline(v, u0, u1)

    def across(self, u: int, v0: int, v1: int) -> None:
        if self.td:
            self.grid.hline(u, v0, v1)
        else:
            self.grid.vline(u, v0, v1)

    def border(self, u: int, v0: int, v1: int, ch: str) -> None:
        """A box border running across the cross axis."""
        if self.td:
            self.grid.put_run(u, v0, v1, ch)
        else:
            self.grid.put_column(u, v0, v1, ch)

    def side(self, v: int, u0: int, u1: int, ch: str) -> None:
        """A box border running along the flow axis."""
        if self.td:
            self.grid.put_column(v, u0, u1, ch)
        else:
            self.grid.put_run(v, u0, u1, ch)

    def head(self, u: int, v: int, back: bool, glyph: str | None) -> None:
        x, y = self.point(u, v)
        self.grid.arrow(x, y, (U if back else D) if self.td else (L if back else R), glyph)

    def side_head(self, u: int, v: int, leading: bool, glyph: str | None) -> None:
        """An arrowhead entering along the cross axis (toward smaller v)."""
        x, y = self.point(u, v)
        self.grid.arrow(x, y, (L if leading else R) if self.td else (U if leading else D), glyph)

    def join(self, u: int, v: int, back: bool) -> None:
        x, y = self.point(u, v)
        self.grid.connect(x, y, (U if back else D) if self.td else (L if back else R))


def _head_glyph(head: str) -> str | None:
    if head == "circle":
        return "○"
    if head == "cross":
        return "✕"
    return None


def _draw_node(pen: _Pen, v: _V) -> None:
    tl, tr, bl, br, dash, lead, trail = _SHAPES.get(v.shape, _SHAPES["rect"])
    u, col, fu, cv = v.u, v.v, v.f, v.c
    far = u + fu - 1
    edge = col + cv - 1
    if pen.td:
        across = (dash, dash)
        along = (lead, trail)
        corners = ((u, col, tl), (u, edge, tr), (far, col, bl), (far, edge, br))
    else:
        across = (lead, trail)
        along = (dash, dash)
        corners = ((u, col, tl), (u, edge, bl), (far, col, tr), (far, edge, br))
    for pu, pv, glyph in corners:
        pen.put(pu, pv, glyph)
    if cv > 2:
        pen.border(u, col + 1, edge - 1, across[0])
        pen.border(far, col + 1, edge - 1, across[1])
    if fu > 2:
        pen.side(col, u + 1, far - 1, along[0])
        pen.side(edge, u + 1, far - 1, along[1])
    inner = v.w - 2
    for k, line in enumerate(v.lines):
        off = max(0, inner - ansi.width(line)) // 2
        if pen.td:
            pen.text(u + 1 + k, col + 1 + off, line)
        else:
            pen.text(u + 1 + off, col + 1 + k, line)


# -- painting ----------------------------------------------------------------


#: (inner pad, cross gap) from roomy to compact.
_GAPS = ((1, 2), (1, 1), (0, 1))

#: Compact padding is the last resort, so it only retries the tightest wraps.
_COMPACT_MAX_WRAP = 6

#: Widest-first probes between a fitting rung and the one above it that
#: overflowed. Every rung gap is at most 4 wide, so three reach all of them.
_REFINE = 3


def _rungs(ideal: int) -> list[int]:
    """Label widths to try, roomy to tight."""
    rungs = (ideal, ideal - 4, 12, 8, 6, 4, 2, 1)
    return sorted({max(1, min(ideal, w)) for w in rungs}, reverse=True)


def _paint(
    g: _Graph, td: bool, pad: int, gap: int, wrap: int, cols: int, force: bool
) -> list[str] | None:
    _size(g, wrap, pad, td)
    for v in g.all_v:
        v.pad = 2 * len(g.loops.get(v.key, ()))
    band = {r: max(v.f for v in g.groups[r]) for r in g.ranks}
    _place(g, gap)
    content = max(v.v + v.c for v in g.all_v)

    loop_chan: dict[int, int] = {}
    for key, idxs in g.loops.items():
        node = g.vs[key]
        for k, idx in enumerate(idxs):
            loop_chan[idx] = node.v + node.w + 1 + 2 * k
    back_chan: dict[int, int] = {idx: content + 1 + 2 * k for k, idx in enumerate(sorted(g.back))}

    exits: dict[_V, list[tuple[float, int, int | None]]] = {}
    entries: dict[_V, list[tuple[float, int, int | None]]] = {}
    for idx, path in g.chains.items():
        for a, b in pairwise(path):
            if a.node is not None:
                exits.setdefault(a, []).append((b.v + b.w / 2, idx, None))
            if b.node is not None:
                snap = a.v if a.node is None else None
                entries.setdefault(b, []).append((a.v + a.w / 2, idx, snap))
    for idx, (a, b) in g.back.items():
        exits.setdefault(a, []).append((_FAR, idx, None))
        entries.setdefault(b, []).append((_FAR, idx, None))
    for idx in g.loop_edges:
        a = g.vs[g.edges[idx].src]
        exits.setdefault(a, []).append((_FAR, idx, None))

    # Edges leave a box on its centre line, so a fan-out reads as one trunk
    # that branches; they enter on their own column so converging arrows stay
    # apart.
    exit_col: dict[int, int] = {}
    entry_col: dict[int, int] = {}
    for v, items in exits.items():
        for _, idx, _ in items:
            exit_col[idx] = v.v + v.c // 2
    for v, items in entries.items():
        items.sort(key=lambda item: item[0])
        centre = v.v + v.c // 2
        lo, hi = v.v + 1, v.v + v.c - 2
        for (pref, idx, snap), col in zip(items, _spread(v, items), strict=True):
            if snap is None and len(items) == 1 and abs(round(pref) - centre) <= 2:
                snap = round(pref)
            entry_col[idx] = col if snap is None or not lo <= snap <= hi else snap

    for idx, path in g.chains.items():
        dummies = path[1:-1]
        if not dummies:
            continue
        want = entry_col[idx]
        if all(_column_free(g, d, want) for d in dummies):
            for d in dummies:
                d.v = want

    hops: list[_Hop] = []
    for idx, path in g.chains.items():
        for a, b in pairwise(path):
            va = exit_col[idx] if a.node is not None else a.v
            vb = entry_col[idx] if b.node is not None else b.v
            hops.append(_Hop(idx, a.rank, a, b, va, vb, b.node is not None))

    rows: dict[int, list[list[tuple[int, int]]]] = {r: [] for r in g.ranks}
    rows[-1] = []
    for hop in sorted(hops, key=lambda h: (min(h.va, h.vb), max(h.va, h.vb))):
        if hop.va != hop.vb:
            hop.track = _alloc(rows[hop.gap], (min(hop.va, hop.vb), max(hop.va, hop.vb)))

    blocked: dict[int, set[int]] = {r: set() for r in g.ranks}
    blocked[-1] = set()
    for hop in hops:
        blocked[hop.gap].update((hop.va, hop.vb))
    for idx, chan in loop_chan.items():
        blocked[g.vs[g.edges[idx].src].rank].add(chan)
    for idx, chan in back_chan.items():
        a, b = g.back[idx]
        for r in g.ranks:
            if b.rank <= r <= a.rank:
                blocked[r].add(chan)

    labels: dict[int, tuple[int, int, int, str]] = {}
    lr_labels: dict[int, tuple[int, int, str]] = {}
    edge_label = 0
    lr_rows: dict[int, set[int]] = {}
    for hop in hops:
        edge = g.edges[hop.edge]
        if not edge.label or hop.edge in labels or hop.edge in lr_labels:
            continue
        text = ansi.ellipsis(edge.label, max(1, cols - 1))
        width = ansi.width(text)
        if td:
            pref = _label_start(hop.va, hop.vb, width)
            slot = _label_slot(rows[hop.gap], blocked[hop.gap], pref, width, cols)
            if slot is None:
                slot = (len(rows[hop.gap]), 0)
                rows[hop.gap].append([(0, width - 1)])
            row, x = slot
            labels[hop.edge] = (hop.gap, row, x, text)
            edge_label = max(edge_label, x + width)
        else:
            # A left-to-right label needs columns of its own inside the rank
            # gap, so the gap widens to fit the widest one.
            used = lr_rows.setdefault(hop.gap, set())
            row = hop.va + 1 if hop.va == hop.vb else (hop.va + hop.vb) // 2
            while row in used:
                row += 1
            used.add(row)
            lr_labels[hop.edge] = (hop.gap, row, text)

    loop_track: dict[int, int] = {}
    for idx in g.loop_edges:
        v = g.vs[g.edges[idx].src]
        vx = exit_col[idx]
        span = (min(vx, loop_chan[idx]), max(vx, loop_chan[idx]))
        loop_track[idx] = _alloc(rows[v.rank], span)
        if g.edges[idx].label:
            edge_label = max(edge_label, loop_chan[idx] + 2 + ansi.width(g.edges[idx].label))

    back_track: dict[int, int] = {}
    for idx in sorted(g.back):
        a, b = g.back[idx]
        want = rows[b.rank - 1] if b.rank > 0 else rows[-1]
        span = (min(back_chan[idx], entry_col[idx]), max(back_chan[idx], entry_col[idx]))
        back_track[idx] = _alloc(want, span, True)

    head = len(rows[-1]) + 2
    u_top = {g.ranks[0]: head}
    widest: dict[int, int] = {}
    for gap, _, text in lr_labels.values():
        widest[gap] = max(widest.get(gap, 0), ansi.width(text))
    for k in range(1, len(g.ranks)):
        prev, cur = g.ranks[k - 1], g.ranks[k]
        room = len(rows[prev]) + widest.get(prev, 0)
        u_top[cur] = u_top[prev] + band[prev] + room + 2
    for v in g.all_v:
        v.u = u_top[v.rank] + (band[v.rank] - v.f) // 2

    def track_row(gap: int, index: int) -> int:
        if gap < 0:
            return head - 1 - len(rows[-1]) + index
        return u_top[gap] + band[gap] + 1 + index

    flow = max(v.u + v.f for v in g.all_v)
    for idx in g.loop_edges:
        v = g.vs[g.edges[idx].src]
        flow = max(flow, track_row(v.rank, loop_track[idx]) + 1)
    cross = content
    if td:
        cross = max(cross, edge_label)
    else:
        for _, row, _ in lr_labels.values():
            cross = max(cross, row + 1)
    for chan in back_chan.values():
        cross = max(cross, chan + 1)
    width = cross if td else flow
    if width > cols and not force:
        return None

    grid = Grid()
    grid.reserve(min(width, cols) + 2, (flow if td else cross) + 2)
    pen = _Pen(grid, td)

    for hop in hops:
        a_exit = hop.a.u + hop.a.f if hop.a.node is not None else hop.a.u
        b_entry = hop.b.u - 1 if hop.b.node is not None else hop.b.u
        if hop.va == hop.vb:
            pen.along(hop.va, a_exit, b_entry)
        else:
            row = track_row(hop.gap, hop.track)
            pen.along(hop.va, a_exit, row)
            pen.across(row, hop.va, hop.vb)
            pen.along(hop.vb, row, b_entry)
        if hop.last:
            edge = g.edges[hop.edge]
            if edge.head == "none":
                pen.join(b_entry, hop.vb, False)
            else:
                pen.head(b_entry, hop.vb, False, _head_glyph(edge.head))

    for gap, row, x, text in labels.values():
        pen.text(track_row(gap, row), x, text)
    for gap, row, text in lr_labels.values():
        pen.text(u_top[gap] + band[gap] + len(rows[gap]) + 1, row, text)

    for idx, chan in back_chan.items():
        a, b = g.back[idx]
        va, vb = exit_col[idx], entry_col[idx]
        out_row = track_row(a.rank, back_track[idx])
        ret_row = track_row(b.rank - 1, back_track[idx])
        pen.along(va, a.u + a.f, out_row)
        pen.across(out_row, va, chan)
        pen.along(chan, ret_row, out_row)
        pen.across(ret_row, chan, vb)
        pen.along(vb, ret_row, b.u - 1)
        edge = g.edges[idx]
        if edge.head == "none":
            pen.join(b.u - 1, vb, False)
        else:
            pen.head(b.u - 1, vb, False, _head_glyph(edge.head))
        if edge.label:
            pen.text(out_row, chan + 2, edge.label)

    for idx in g.loop_edges:
        v = g.vs[g.edges[idx].src]
        vx, chan = exit_col[idx], loop_chan[idx]
        row = track_row(v.rank, loop_track[idx])
        mid = v.u + v.f // 2
        pen.along(vx, v.u + v.f, row)
        pen.across(row, vx, chan)
        pen.along(chan, mid, row)
        pen.across(mid, v.v + v.c, chan)
        edge = g.edges[idx]
        if edge.head == "none":
            pen.join(mid, v.v + v.c, True)
        else:
            pen.side_head(mid, v.v + v.c, True, _head_glyph(edge.head))
        if edge.label:
            pen.text(row, chan + 2, edge.label)

    for v in g.all_v:
        if v.node is None:
            continue
        _draw_node(pen, v)
        v.node.x = v.v
        v.node.y = v.u
    result = grid.render(min(width, cols))
    block = max((ansi.width(row) for row in result), default=0)
    left = max(0, (cols - block) // 2)
    if left:
        return [" " * left + row if row else "" for row in result]
    return result


def render(source: str, cols: int = 80) -> list[str] | None:
    parsed = parse(source)
    if parsed is None or cols < _MIN_COLS:
        return None
    nodes, edges, direction = parsed
    g = _build(nodes, edges)
    _order(g)
    td = not direction.startswith("L")
    longest = max((ansi.width(n.label or n.id) for n in nodes), default=1)
    ideal = max(6, min(18, longest))
    rungs = _rungs(ideal)
    for pad, gap in _GAPS:
        tail = rungs if pad else [w for w in rungs if w <= _COMPACT_MAX_WRAP]
        failed: int | None = None
        for wrap in tail:
            rows = _paint(g, td, pad, gap, wrap, cols, False)
            if rows is None:
                failed = wrap
                continue
            # The rungs are coarse: the widest wrap that still fits may sit
            # between this one and the last that overflowed, so widen back up
            # in single steps and take the first fit -- whole words where a
            # fitting wrap keeps them whole.
            if failed is None:
                return rows
            for finer in list(range(failed - 1, wrap, -1))[:_REFINE]:
                wider = _paint(g, td, pad, gap, finer, cols, False)
                if wider is not None:
                    return wider
            return rows
    return _paint(g, td, 0, 1, 1, cols, True)
