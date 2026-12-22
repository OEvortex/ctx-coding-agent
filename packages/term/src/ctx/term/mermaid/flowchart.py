"""Mermaid flowcharts as text: layered boxes joined by box-drawing routes.

Supported: ``flowchart``/``graph`` with ``TD``/``TB`` (top-down) and
``LR``/``RL`` (left-right); nodes in the common bracket shapes; edges with
solid/dotted/thick styles, arrow/circle/cross heads, labels both inline
(``-- yes -->``) and piped (``-->|yes|``); chains ``A --> B --> C``,
``A & B --> C``, self-loops, cycles and skipping edges (routed through a lane
beside the diagram). Anything else (subgraphs, styling classes) is ignored
rather than rejected.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

from ctx.term import ansi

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
_HEAD_GLYPH = {"none": None, "circle": "○", "cross": "✕"}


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
    if "\x1b" in text:
        text = ansi.strip_ansi(text).replace("\x1b", "")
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


# -- ranking and placement ---------------------------------------------------


def _rank(nodes: list[Node], edges: list[Edge]) -> tuple[dict[str, int], set[int]]:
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


def _order(
    nodes: list[Node], edges: list[Edge], rank: dict[str, int], back: set[int]
) -> dict[int, list[str]]:
    ranks = sorted(set(rank.values()))
    groups: dict[int, list[str]] = {r: [n.id for n in nodes if rank[n.id] == r] for r in ranks}
    preds: dict[str, list[str]] = {}
    for idx, e in enumerate(edges):
        if idx in back or e.src == e.dst or rank[e.src] == rank[e.dst]:
            continue
        preds.setdefault(e.dst, []).append(e.src)
    for _ in range(2):
        for r in ranks[1:]:
            pos = {nid: k for k, nid in enumerate(groups[r - 1])}

            def bary(nid: str, pos: dict[str, int] = pos) -> float:
                ps = [pos[p] for p in preds.get(nid, []) if p in pos]
                return sum(ps) / len(ps) if ps else float("inf")

            groups[r] = sorted(groups[r], key=bary)
    return groups


def _size_nodes(nodes: list[Node], label_w: int) -> None:
    for node in nodes:
        label = node.label or node.id
        lines = ansi.wrap(label, label_w) if ansi.width(label) > label_w else [label]
        node.lines = [line.strip() or " " for line in lines] or [" "]
        node.w = max(ansi.width(line) for line in node.lines) + 4
        node.h = len(node.lines) + 2


@dataclass
class _Plan:
    td: bool
    start: dict[int, int]
    band: dict[int, int]
    gap: dict[int, int]
    lanes: dict[int, int]
    label_slot: dict[int, int]
    bus_labels: dict[int, int]
    content_flow: int
    content_cross: int


def _label_x(x0: int, x1: int, w: int) -> int:
    lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
    if hi - lo - 2 >= w:
        return lo + 1 + (hi - lo - 1 - w) // 2
    if x1 >= x0:
        return x1 + 2
    left = x1 - 1 - w
    return left if left >= 0 else x1 + 2


def _plan(
    nodes: list[Node],
    edges: list[Edge],
    rank: dict[str, int],
    back: set[int],
    order: dict[int, list[str]],
    td: bool,
    cols: int,
) -> _Plan | None:
    by_id = {n.id: n for n in nodes}
    ranks = sorted(order)
    inner = 3 if td else 1
    band: dict[int, int] = {}
    cross: dict[int, int] = {}
    for r in ranks:
        group = [by_id[i] for i in order[r]]
        if td:
            band[r] = max(n.h for n in group)
            cross[r] = sum(n.w for n in group) + inner * max(0, len(group) - 1)
        else:
            band[r] = max(n.w for n in group)
            cross[r] = sum(n.h for n in group) + inner * max(0, len(group) - 1)
    content_cross = max(cross.values())
    # Place nodes on the cross axis (gaps only affect the flow axis).
    for r in ranks:
        group = [by_id[i] for i in order[r]]
        if td:
            x = (content_cross - cross[r]) // 2
            for node in group:
                node.x = x
                x += node.w + inner
        else:
            y = (content_cross - cross[r]) // 2
            for node in group:
                node.y = y
                y += node.h + inner
    # Lane coordinates on the cross axis for TD are fixed already; LR needs
    # the flow size, so collect the lane index first.
    lane_index: dict[int, int] = {}
    for idx, e in enumerate(edges):
        if e.src == e.dst:
            continue
        dr, sr = rank[e.dst], rank[e.src]
        if idx in back or dr != sr + 1:
            lane_index[idx] = len(lane_index)
    lanes: dict[int, int] = {}
    if td:
        for idx, k in lane_index.items():
            lanes[idx] = content_cross + 3 + 2 * k
    # Labels: on a TD gap a label rides the horizontal run when it fits,
    # otherwise it gets a dedicated row (overlapping ones take extra rows).
    # LR labels sit in the gap beside the vertical run, picked in routing.
    label_slot: dict[int, int] = {}
    bus_labels: dict[int, int] = {}
    gaps: dict[int, int] = {}
    for r in ranks:
        mine = [
            idx for idx, e in enumerate(edges) if e.label and e.src != e.dst and rank[e.src] == r
        ]
        if td:
            side: list[tuple[int, int, int]] = []
            for idx in mine:
                e = edges[idx]
                src, dst = by_id[e.src], by_id[e.dst]
                x0 = src.x + src.w // 2
                x1 = lanes.get(idx, dst.x + dst.w // 2)
                w = ansi.width(e.label)
                lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
                if hi - lo >= w + 3:
                    bus_labels[idx] = lo + 1 + (hi - lo - 1 - w) // 2
                else:
                    side.append((_label_x(x0, x1, w), w, idx))
            side.sort()
            row_ends: list[int] = []
            for start_x, w, idx in side:
                for row, end in enumerate(row_ends):
                    if start_x >= end + 1:
                        label_slot[idx] = row
                        row_ends[row] = start_x + w
                        break
                else:
                    label_slot[idx] = len(row_ends)
                    row_ends.append(start_x + w)
            gaps[r] = 2 + 2 * len(row_ends)
        else:
            widest = max((ansi.width(edges[idx].label) for idx in mine), default=0)
            gaps[r] = max(2, widest + 4) if widest else 2
    start: dict[int, int] = {}
    cur = 2  # margin before the first band (row for TD, column for LR)
    for r in ranks:
        start[r] = cur
        cur += band[r] + gaps[r]
    content_flow = cur - gaps[ranks[-1]] if gaps else cur
    if not td:
        for idx, k in lane_index.items():
            lanes[idx] = content_flow + 3 + 2 * k
    plan = _Plan(td, start, band, gaps, lanes, label_slot, bus_labels, content_flow, content_cross)
    for r in ranks:
        group = [by_id[i] for i in order[r]]
        if td:
            for node in group:
                node.y = start[r] + (band[r] - node.h) // 2
        else:
            for node in group:
                node.x = start[r] + (band[r] - node.w) // 2
    width = (content_cross + 4 + 2 * len(lane_index)) if td else (content_flow + 3)
    if width > cols and cols > 0:
        return None
    return plan


def _end(grid: Grid, x: int, y: int, direction: int, head: str) -> None:
    if head == "arrow":
        grid.arrow(x, y, direction)
    elif head == "circle":
        grid.arrow(x, y, direction, "○")
    elif head == "cross":
        grid.arrow(x, y, direction, "✕")
    else:
        grid.connect(x, y, direction)


def _route_td(
    grid: Grid, plan: _Plan, edges: list[Edge], rank: dict[str, int], by_id: dict[str, Node]
) -> None:
    for idx, edge in enumerate(edges):
        src, dst = by_id[edge.src], by_id[edge.dst]
        head = _HEAD_GLYPH.get(edge.head, "")
        glyph = head or None
        if edge.src == edge.dst:
            # out of the bottom, right, up and back into the right side
            yb = src.y + src.h
            x = src.x + src.w
            cx = src.x + max(1, src.w - 2)
            mid = src.y + 1
            grid.connect(cx, yb, U | D)
            grid.hline(yb + 1, cx, x + 1)
            grid.connect(cx, yb + 1, U)
            grid.vline(x + 1, mid, yb + 1)
            grid.hline(mid, x, x + 1)
            grid.arrow(x, mid, L, glyph)
            if edge.label:
                grid.put_text(x + 3, mid, edge.label)
            continue
        sr, dr = rank[edge.src], rank[edge.dst]
        x0 = src.x + src.w // 2
        x1 = dst.x + dst.w // 2
        src_bottom = src.y + src.h - 1
        bus = plan.start[sr] + plan.band[sr]
        label_row = bus + 1 + 2 * plan.label_slot.get(idx, 0)
        arrow_row = dst.y - 1
        if idx in plan.lanes:
            lx = plan.lanes[idx]
            grid.vline(x0, src_bottom + 1, bus)
            grid.connect(x0, src_bottom + 1, U)
            grid.hline(bus, x0, lx)
            if dr > sr:
                mrow = plan.start[dr] - plan.gap[dr - 1]
            else:
                mrow = 0 if dr == 0 else plan.start[dr] - 1
            grid.vline(lx, bus, mrow)
            grid.hline(mrow, lx, x1)
            grid.vline(x1, mrow, arrow_row)
            _end(grid, x1, arrow_row, D, edge.head)
            if edge.label:
                if idx in plan.bus_labels:
                    grid.put_text(plan.bus_labels[idx], bus, edge.label)
                else:
                    grid.put_text(_label_x(x0, lx, ansi.width(edge.label)), label_row, edge.label)
            continue
        # adjacent forward edge (or same-rank without a lane: never happens)
        grid.vline(x0, src_bottom + 1, bus)
        grid.connect(x0, src_bottom + 1, U)
        if x0 != x1:
            grid.hline(bus, x0, x1)
        grid.vline(x1, bus, arrow_row)
        _end(grid, x1, arrow_row, D, edge.head)
        if edge.label:
            if idx in plan.bus_labels:
                grid.put_text(plan.bus_labels[idx], bus, edge.label)
            else:
                grid.put_text(_label_x(x0, x1, ansi.width(edge.label)), label_row, edge.label)


def _lr_label_row(y0: int, y1: int, used: set[int]) -> int:
    mid = y0 + (y1 - y0) // 2
    for row in (mid, y0, y1 - 1, y0 - 1, y1 + 1, mid - 1, mid + 1):
        if row >= 0 and row != y1 and row not in used:
            used.add(row)
            return row
    row = 0
    while row == y1 or row in used:
        row += 1
    used.add(row)
    return row


def _route_lr(
    grid: Grid, plan: _Plan, edges: list[Edge], rank: dict[str, int], by_id: dict[str, Node]
) -> None:
    used_rows: dict[int, set[int]] = {}
    for idx, edge in enumerate(edges):
        src, dst = by_id[edge.src], by_id[edge.dst]
        glyph = _HEAD_GLYPH.get(edge.head, "") or None
        if edge.src == edge.dst:
            yb = src.y + src.h
            c1 = src.x + max(1, src.w // 2 - 1)
            c2 = min(src.x + src.w - 2, c1 + 2)
            if c2 <= c1:
                c1, c2 = src.x + 1, src.x + max(1, src.w - 2)
            grid.connect(c1, yb, U | D)
            grid.hline(yb + 1, c1, c2)
            grid.connect(c1, yb + 1, U)
            grid.connect(c2, yb + 1, U)
            grid.arrow(c2, yb, U, glyph)
            if edge.label:
                grid.put_text(c2 + 2, yb + 1, edge.label)
            continue
        sr, dr = rank[edge.src], rank[edge.dst]
        y0 = src.y + src.h // 2
        y1 = dst.y + dst.h // 2
        sx = src.x + src.w
        bus = plan.start[sr] + plan.band[sr]
        label_x = bus + 2
        if idx in plan.lanes:
            ly = plan.lanes[idx]
            grid.hline(y0, sx, bus)
            grid.connect(sx, y0, L)
            grid.vline(bus, y0, ly)
            if dr > sr:
                mcol = plan.start[dr] - plan.gap[dr - 1]
            else:
                mcol = 0 if dr == 0 else plan.start[dr] - 1
            grid.hline(ly, bus, mcol)
            grid.vline(mcol, y1, ly)
            grid.hline(y1, mcol, dst.x - 1)
            _end(grid, dst.x - 1, y1, R, edge.head)
            if edge.label:
                used = used_rows.setdefault(sr, set())
                row = _lr_label_row(y0, y1, used)
                grid.put_text(label_x, row, edge.label)
            continue
        grid.hline(y0, sx, bus)
        grid.connect(sx, y0, L)
        if y0 != y1:
            grid.vline(bus, y0, y1)
        grid.hline(y1, bus, dst.x - 1)
        _end(grid, dst.x - 1, y1, R, edge.head)
        if edge.label:
            used = used_rows.setdefault(sr, set())
            row = _lr_label_row(y0, y1, used)
            grid.put_text(label_x, row, edge.label)


def _draw_node(grid: Grid, node: Node) -> None:
    tl, tr, bl, br, h, vl, vr = _SHAPES.get(node.shape, _SHAPES["rect"])
    x, y, w, height = node.x, node.y, node.w, node.h
    bottom = y + height - 1
    grid.put(x, y, tl)
    grid.put(x + w - 1, y, tr)
    grid.put(x, bottom, bl)
    grid.put(x + w - 1, bottom, br)
    if w > 2:
        grid.put_run(y, x + 1, x + w - 2, h)
        grid.put_run(bottom, x + 1, x + w - 2, h)
    if height > 2:
        grid.put_column(x, y + 1, bottom - 1, vl)
        grid.put_column(x + w - 1, y + 1, bottom - 1, vr)
    inner = w - 2
    for k, line in enumerate(node.lines):
        pad = max(0, inner - ansi.width(line))
        grid.put_text(x + 1 + pad // 2, y + 1 + k, line)


def render(source: str, cols: int = 80) -> list[str] | None:
    parsed = parse(source)
    if parsed is None:
        return None
    nodes, edges, direction = parsed
    td = not direction.startswith("L")
    rank, back = _rank(nodes, edges)
    order = _order(nodes, edges, rank, back)
    by_id = {n.id: n for n in nodes}
    longest = max((ansi.width(n.label) for n in nodes), default=1)
    ideal = max(6, min(18, longest))
    _size_nodes(nodes, ideal)
    plan = _plan(nodes, edges, rank, back, order, td, cols)
    if plan is None:
        # Width shrinks as the wrap width shrinks: binary-search the widest
        # wrap that fits instead of walking down one cell at a time.
        best: int | None = None
        lo, hi = 4, ideal - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            _size_nodes(nodes, mid)
            if _plan(nodes, edges, rank, back, order, td, cols) is not None:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if best is None:
            return None
        _size_nodes(nodes, best)
        plan = _plan(nodes, edges, rank, back, order, td, cols)
        if plan is None:  # pragma: no cover - the fit check is deterministic
            return None
    grid = Grid()
    lanes = len(plan.lanes)
    if td:
        grid.reserve(cols, plan.content_flow + 4 + 2 * lanes)
    else:
        grid.reserve(cols, plan.content_cross + 8 + 2 * lanes)
    if td:
        _route_td(grid, plan, edges, rank, by_id)
    else:
        _route_lr(grid, plan, edges, rank, by_id)
    for node in nodes:
        _draw_node(grid, node)
    return grid.render(cols)
