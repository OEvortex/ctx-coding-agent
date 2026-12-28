"""HTMLView: render an element tree into styled terminal rows."""

from __future__ import annotations

import re
from dataclasses import replace

from ctx.term import ansi, layout, theme

from .model import (
    _HEADINGS,
    _INLINE_TAGS,
    _NAMED_COLORS,
    _align_cell,
    _apply,
    _cell_align,
    _LayoutItem,
    _Node,
    _Overrides,
    _paint,
    _Style,
)
from .parser import _Tree
from .properties import _length_px
from .selectors import _Stylesheet

#: Distinct (matched rules, inline declarations) shapes one render remembers.
#: Past it the memo starts over, which only costs the merges again.
_RESOLVED_MAX = 2048


class HTMLView:
    """Render an HTML fragment into styled terminal rows.

    ``css`` is an optional stylesheet applied after any ``<style>`` tags in
    the fragment; useful when the CSS lives in Python rather than HTML.
    """

    def __init__(self, cols: int, css: str = "") -> None:
        self.cols = max(1, cols)
        self._extra_css = css
        self._sheet = _Stylesheet(cols=self.cols)
        self._computed: dict[int, _Overrides] = {}
        self._pseudo: dict[int, tuple[str, str]] = {}
        self._resolved: dict[tuple, tuple[_Overrides, tuple[str, str], _Style]] = {}
        self._base_style = _Style(fg=theme.current().hint_style)

    def render(self, html: str) -> list[str]:
        tree = _Tree()
        tree.feed(html)
        tree.close()
        self._sheet = _Stylesheet("\n".join([*tree.styles, self._extra_css]), cols=self.cols)
        self._computed = {}
        self._pseudo = {}
        self._resolved = {}
        self._base_style = _Style(fg=theme.current().hint_style)
        self._resolve_styles(tree.root.children)
        rows: list[str] = []
        self._blocks(tree.root.children, rows, self._base(), 0)
        return self._tidy(rows)

    def _resolve_styles(self, nodes: list[_Node]) -> None:
        for node in nodes:
            key = self._style_key(node)
            resolved = self._resolved.get(key)
            if resolved is None:
                resolved = self._resolve_node(node, key)
            merged, pseudo, style = resolved
            self._computed[id(node)] = merged
            self._pseudo[id(node)] = pseudo
            if style.hidden:
                continue  # display:none / visibility:hidden prune the subtree
            self._resolve_styles(node.children)

    def _style_key(self, node: _Node) -> tuple:
        """What a node's computed style depends on: the rules it matches and its
        inline declarations. Two nodes sharing a key resolve identically, so the
        second reuses the first one's merged overrides and computed style."""
        matched = tuple(
            index for index, rule in enumerate(self._sheet.rules) if rule[0].matches(node)
        )
        return (matched, node.attrs.get("style", ""))

    def _resolve_node(self, node: _Node, key: tuple) -> tuple[_Overrides, tuple[str, str], _Style]:
        sheet = self._sheet
        css_normal, css_urgent = sheet.overrides_for(node)
        inline_normal, inline_urgent = sheet.declarations(node.attrs.get("style", ""))
        merged = css_normal.merge(inline_normal).merge(css_urgent).merge(inline_urgent)
        pseudo = sheet.pseudo_for(node)
        resolved = (
            merged,
            (ansi.sanitize_text(pseudo.before or ""), ansi.sanitize_text(pseudo.after or "")),
            _apply(self._base(), merged),
        )
        if len(self._resolved) >= _RESOLVED_MAX:
            self._resolved.clear()
        self._resolved[key] = resolved
        return resolved

    # -- inline -------------------------------------------------------------

    def _base(self) -> _Style:
        return self._base_style

    @staticmethod
    def _transform(text: str, style: _Style) -> str:
        if style.transform == "uppercase":
            return text.upper()
        if style.transform == "lowercase":
            return text.lower()
        if style.transform == "capitalize":
            return text.title()
        return text

    def _add_pseudo(self, node: _Node, text: str, style: _Style) -> str:
        """Wrap ``text`` with the node's ``::before``/``::after`` content."""
        before, after = self._pseudo.get(id(node), ("", ""))
        if not before and not after:
            return text
        head = style.wrap(self._transform(before, style)) if before else ""
        tail = style.wrap(self._transform(after, style)) if after else ""
        return head + text + tail

    def _inline(self, node: _Node, style: _Style) -> str:
        if node.tag is None:
            text = self._transform(re.sub(r"\s+", " ", node.text), style)
            return style.wrap(text) if text and style.open() else text

        t = node.tag
        child = style
        if t in ("b", "strong"):
            child = style.with_(bold=True)
        elif t in ("i", "em", "cite"):
            child = style.with_(italic=True)
        elif t == "u":
            child = style.with_(underline=True)
        elif t in ("s", "del", "strike"):
            child = style.with_(strike=True)
        elif t == "small":
            child = style.with_(dim=True)
        elif t == "mark":
            child = style.with_(fg="#1a1a1a", bg=_NAMED_COLORS["yellow"])
        elif t in ("code", "kbd", "samp"):
            child = style.with_(fg="#ff9e9e", bg="#262a33")
        elif t == "a":
            child = style.with_(fg=theme.current().link_style, underline=True)
        child = _apply(child, self._computed.get(id(node)))
        if child.hidden:
            return ""

        if t == "br":
            return "\n"

        if t == "img":
            alt = node.attrs.get("alt", "image")
            return f"{theme.current().dim_style}[image: {alt}]{ansi.RESET}"

        body = "".join(self._inline(c, child) for c in node.children)
        body = self._add_pseudo(node, body, child)
        if child.pl or child.pr:
            body = child.wrap(" " * child.pl) + body + child.wrap(" " * child.pr)
        if t == "a" and node.attrs.get("href"):
            return ansi.osc8(ansi.sanitize_line(node.attrs["href"]), body)
        return body

    def _inline_children(self, node: _Node, style: _Style) -> str:
        return "".join(self._inline(c, style) for c in node.children)

    @staticmethod
    def _is_block_tag(tag: str | None) -> bool:
        return tag is not None and tag not in _INLINE_TAGS and tag not in ("br", "img")

    @classmethod
    def _has_block_child(cls, node: _Node) -> bool:
        return any(cls._is_block_tag(child.tag) for child in node.children)

    def _child_blocks(self, nodes: list[_Node], style: _Style, width: int) -> list[str]:
        rows: list[str] = []
        self._blocks(nodes, rows, style, 0, width=width)
        while rows and not ansi.strip_ansi(rows[-1]).strip():
            rows.pop()
        return rows

    # -- blocks -------------------------------------------------------------

    @staticmethod
    def _aligned(rows: list[str], width: int, align: str) -> list[str]:
        if align == "left":
            return rows
        out = []
        for row in rows:
            pad = max(0, width - ansi.width(row))
            left = pad if align == "right" else pad // 2
            out.append(" " * left + row)
        return out

    @staticmethod
    def _fill_bg(row: str, target: int, style: _Style) -> str:
        """Pad ``row`` to ``target`` cells with the style's background color."""
        missing = target - ansi.width(row)
        if missing <= 0 or not style.bg:
            return row
        return row + style.wrap(" " * missing)

    @staticmethod
    def _bgrow(count: int, width: int, style: _Style) -> list[str]:
        """Blank rows painted with ``style``'s background (padding rows)."""
        if count <= 0:
            return []
        cell = style.wrap(" " * max(1, width))
        return [cell] * count

    @staticmethod
    def _hline(width: int, style: _Style) -> str:
        """A horizontal rule, ``─`` repeated, in the border color if set."""
        color = _paint(style.border_color, bg=bool(style.bg)) if style.border_color else ""
        bg = _paint(style.bg, bg=True)
        return f"{color}{bg}{ansi.repeat('─', max(0, width))}{ansi.RESET}"

    def _blocks(
        self,
        nodes: list[_Node],
        rows: list[str],
        style: _Style,
        indent: int,
        width: int | None = None,
    ) -> None:
        # `width` is the total available cells from the left edge; flex/grid
        # items pass their allocated width so their contents wrap to it.
        # An allocated width is honoured exactly (no 8-cell floor) — the
        # floor only guards the top-level view against degenerate indents.
        total_width = self.cols if width is None else width
        floor = 1
        width = max(floor, total_width - indent)
        prev_mb = 0  # collapsed bottom margin of the previous emitted block
        pending_mt = 0  # top margin of the next block, collapsed with prev_mb

        def flush() -> None:
            nonlocal prev_mb, pending_mt
            gap = max(pending_mt, prev_mb, 1 if rows and rows[-1] else 0)
            for _ in range(min(gap, 3)):
                rows.append("")
            pending_mt = 0

        for node in nodes:
            if node.tag is None:
                own = _apply(style, None)
                text = self._transform(re.sub(r"\s+", " ", node.text).strip(), own)
                if text:
                    flush()
                    rows.extend(
                        self._aligned(
                            [
                                self._fill_bg(r, width, own)
                                for r in ansi.wrap(own.wrap(text), width)
                            ],
                            width,
                            own.align,
                        )
                    )
                continue

            t = node.tag
            base = style.with_(bold=True) if t in _HEADINGS else style
            own = _apply(base, self._computed.get(id(node)))
            if own.hidden:
                continue
            if own.display == "inline":
                # display:inline on a block-level tag: render children inline.
                text = self._add_pseudo(node, self._inline_children(node, own).strip(), own)
                if text:
                    flush()
                    rows.extend(ansi.wrap(text, width))
                continue

            # A border costs ``│ `` and `` │`` at emit time, so a framed block
            # has 4 fewer cells inside than its outer width. Drop decoration
            # from the outside in when the caller's width cannot hold it, so
            # the text always keeps at least one cell and the row never grows
            # past ``width``.
            ml = min(own.ml, max(0, width - 1))
            mr = min(own.mr, max(0, width - ml - 1))
            box_width = max(floor, width - ml - mr)
            frame = 4 if own.border else 0
            while box_width - own.pl - own.pr - frame < 1:
                if own.border:
                    own, frame = own.with_(border=0), 0
                elif own.pl or own.pr:
                    own = own.with_(pl=0, pr=0)
                else:
                    break
            content: list[str] = []
            inner_width = max(floor, box_width - own.pl - own.pr - frame)

            def emit(inner: list[str], own: _Style = own, ml: int = ml) -> None:
                nonlocal prev_mb, pending_mt
                if not inner:
                    return
                flush()
                if own.border:
                    bar = _paint(own.border_color) or ansi.dim()
                    edge = f"{bar}│{ansi.RESET}"
                    inner = [" " * (indent + ml) + edge + " " + r + " " + edge for r in inner]
                else:
                    inner = [" " * (indent + ml) + r for r in inner]
                rows.extend(inner)
                prev_mb = own.mb

            if own.display in ("flex", "grid"):
                content.extend(self._layout_rows(node, own, inner_width))
            elif t in _HEADINGS:
                level = int(t[1])
                head = self._add_pseudo(node, self._inline_children(node, own), own)
                if level == 1:
                    head = f"{ansi.UNDERLINE}{head}{ansi.UNDERLINE_OFF}"
                wrapped = self._aligned(ansi.wrap(head, inner_width), inner_width, own.align)
                content.extend(self._fill_bg(r, inner_width, own) for r in wrapped)
                if level <= 2:
                    content.append(self._hline(inner_width, own.with_(border_color="")))
            elif t in ("p", "span") or (
                t in ("div", "section", "article", "header", "footer", "main")
                and not self._has_block_child(node)
            ):
                text = self._add_pseudo(node, self._inline_children(node, own).strip(), own)
                if text:
                    wrapped = self._aligned(ansi.wrap(text, inner_width), inner_width, own.align)
                    content.extend(self._fill_bg(r, inner_width, own) for r in wrapped)
            elif t in ("ul", "ol"):
                self._list(node, content, own, 0, t == "ol", width=inner_width)
            elif t == "li":
                self._item(node, content, own, 0, "•", width=inner_width)
            elif t == "blockquote":
                rail = f"{ansi.dim()}│ {ansi.RESET}"
                quote_style = self._clean_parent(own.with_(dim=True))
                if inner_width >= 3:
                    inner_rows = self._child_blocks(node.children, quote_style, inner_width - 2)
                    for line in inner_rows:
                        content.append(rail + line if line else rail.rstrip())
                else:
                    content.extend(self._child_blocks(node.children, quote_style, inner_width))
            elif t == "pre":
                self._pre(node, content, own, 0, inner_width)
            elif t == "table":
                self._table(node, content, own, inner_width)
            elif t == "hr":
                content.append(self._hline(inner_width, own))
            elif t == "br":
                content.append("")
            elif t == "img":
                image = f"{ansi.dim()}[image: {node.attrs.get('alt', 'image')}]{ansi.RESET}"
                content.extend(ansi.wrap(image, inner_width))
            elif t in _INLINE_TAGS:
                text = self._inline(node, own).strip()
                if text:
                    content.extend(ansi.wrap(text, inner_width))
            else:
                content.extend(
                    self._child_blocks(node.children, self._clean_parent(own), inner_width)
                )

            # Vertical padding rows (styled bg), then content, then bottom pad.
            padded = (
                self._bgrow(own.pt, inner_width, own)
                + content
                + self._bgrow(own.pb, inner_width, own)
            )
            if own.border:
                padded = [
                    self._fill_bg(row, inner_width, own)
                    if own.bg
                    else row + " " * max(0, inner_width - ansi.width(row))
                    for row in padded
                ]
            if own.pl or own.pr:
                pad_left = " " * own.pl
                pad_right = " " * own.pr
                if own.bg:
                    pad_left = own.wrap(pad_left)
                    pad_right = own.wrap(pad_right)
                padded = [pad_left + r + pad_right for r in padded]
            pending_mt = own.mt
            emit(padded)

        flush()

    # -- flex/grid layout ----------------------------------------------------
    #
    # Items are measured, allocated cells with ctx.term.layout, then
    # re-rendered at their allocated width (so text wraps for real) and
    # composed back into rows. Row heights are rebuilt from the re-rendered
    # items, since a narrower item can be taller than its measurement was.

    @staticmethod
    def _align_offset(mode: str, total: int, size: int) -> int:
        if mode == "center":
            return max(0, (total - size) // 2)
        if mode == "flex-end":
            return max(0, total - size)
        return 0

    @staticmethod
    def _compose_segments(
        segments: dict[int, list[tuple[int, str, int]]], total_rows: int
    ) -> list[str]:
        out: list[str] = []
        for y in range(total_rows):
            row = ""
            for x, line, w in sorted(segments.get(y, [])):
                if ansi.width(row) < x:
                    row += " " * (x - ansi.width(row))
                row += ansi.pad(ansi.clip(line, w), w)
            out.append(row.rstrip(" "))
        return out

    @staticmethod
    def _clean_parent(container: _Style) -> _Style:
        """The container style an item inherits: text styles yes, layout no.

        ``display`` and the flex/grid/box fields are not inherited in CSS;
        passing the container's own straight down would make every item a
        flex/grid container of its children (indefinitely).
        """
        return replace(
            container,
            display="",
            flex_direction="",
            flex_wrap="",
            justify_content="",
            align_items="",
            align_self="",
            order=0,
            flex_grow=0.0,
            flex_shrink=1.0,
            flex_basis=None,
            width=None,
            min_width=None,
            max_width=None,
            col_gap=0,
            row_gap=0,
            grid_cols="",
            grid_rows="",
            grid_col_start=None,
            grid_col_end=None,
            grid_col_span=1,
            grid_row_start=None,
            grid_row_end=None,
            grid_row_span=1,
            before="",
            after="",
            mt=0,
            mr=0,
            mb=0,
            ml=0,
            pt=0,
            pr=0,
            pb=0,
            pl=0,
            border=0,
            bt=0,
            br=0,
            bb=0,
            bl=0,
            border_color="",
        )

    def _layout_records(self, node: _Node, container: _Style) -> list[_LayoutItem]:
        clean = self._clean_parent(container)
        records: list[_LayoutItem] = []
        for child in node.children:
            if child.tag is None:
                if child.text.strip():
                    records.append(_LayoutItem(child, clean, clean, len(records)))
                continue
            own = _apply(clean, self._computed.get(id(child)))
            if own.hidden:
                continue
            records.append(_LayoutItem(child, clean, own, len(records)))
        return records

    @staticmethod
    def _trim_item_rows(rows: list[str]) -> list[str]:
        rows = list(rows)
        while rows and not ansi.strip_ansi(rows[0]).strip():
            rows.pop(0)
        while rows and not ansi.strip_ansi(rows[-1]).strip():
            rows.pop()
        return rows

    def _render_item(self, record: _LayoutItem, width: int) -> list[str]:
        width = max(1, width)
        node = record.node
        if node.tag is None:
            text = self._transform(re.sub(r"\s+", " ", node.text).strip(), record.parent_style)
            if not text:
                return []
            return [record.parent_style.wrap(row) for row in ansi.wrap(text, width)]
        rows: list[str] = []
        self._blocks([node], rows, record.parent_style, 0, width=width)
        return self._trim_item_rows(rows)

    def _inline_width(self, record: _LayoutItem) -> int | None:
        node = record.node
        if node.tag is not None and record.style.display in ("flex", "grid"):
            return None
        if node.tag is None:
            text = self._transform(re.sub(r"\s+", " ", node.text).strip(), record.parent_style)
            return ansi.width(text) if text else None

        def inline_only(current: _Node) -> bool:
            return all(
                child.tag is None or child.tag in _INLINE_TAGS or inline_only(child)
                for child in current.children
            )

        if not inline_only(node):
            return None
        text = self._add_pseudo(node, self._inline_children(node, record.style), record.style)
        if not text.strip():
            return None
        box = record.style.pl + record.style.pr + (4 if record.style.border else 0)
        return ansi.width(text.strip()) + box

    def _natural_width(self, record: _LayoutItem, container_width: int) -> int:
        inline = self._inline_width(record)
        if inline is not None:
            return max(1, inline)
        rows = self._render_item(record, container_width)
        return max((ansi.width(row) for row in rows), default=1)

    def _layout_rows(self, node: _Node, container: _Style, width: int) -> list[str]:
        records = self._layout_records(node, container)
        if not records:
            return []
        if container.display == "grid":
            return self._grid_rows(records, container, width)
        return self._flex_rows(records, container, width)

    def _flex_rows(self, records: list[_LayoutItem], container: _Style, width: int) -> list[str]:
        direction = container.flex_direction or "row"
        ordered = sorted(records, key=lambda r: (r.style.order, r.index))
        align_mode = container.align_items or "stretch"
        if direction.startswith("column"):
            seq = list(reversed(ordered)) if direction == "column-reverse" else ordered
            items: list[layout.Item] = []
            for record in seq:
                per_align = record.style.align_self or align_mode
                cross = (
                    width
                    if per_align == "stretch"
                    else (record.style.width or self._natural_width(record, width))
                )
                cross = max(1, min(width, cross))
                height = max(1, len(self._render_item(record, cross)))
                items.append(
                    layout.Item(
                        width=cross,
                        height=height,
                        grow=record.style.flex_grow,
                        shrink=record.style.flex_shrink,
                    )
                )
            rects = layout.column(
                items,
                width,
                gap=container.row_gap,
                justify=container.justify_content or "flex-start",
                align=align_mode,
            )
            segments: dict[int, list[tuple[int, str, int]]] = {}
            total = 0
            for record, rect in zip(seq, rects, strict=True):
                per_align = record.style.align_self or align_mode
                x = self._align_offset(per_align, width, rect.width)
                rendered = self._render_item(record, rect.width)
                for r, line in enumerate(rendered):
                    segments.setdefault(rect.y + r, []).append((x, line, rect.width))
                total = max(total, rect.y + max(1, len(rendered)))
            return self._compose_segments(segments, total)

        seq = list(reversed(ordered)) if direction == "row-reverse" else ordered
        items = []
        for record in seq:
            style = record.style
            base = style.flex_basis
            if base is None:
                base = (
                    style.width if style.width is not None else self._natural_width(record, width)
                )
            base = max(1, base)
            height = max(1, len(self._render_item(record, min(base, width))))
            items.append(
                layout.Item(
                    width=base,
                    height=height,
                    grow=style.flex_grow,
                    shrink=style.flex_shrink,
                    min_width=style.min_width or 0,
                    max_width=style.max_width,
                )
            )
        # Items shrink to fit (CSS default), but a row whose items cannot each
        # keep one cell in ``width`` would be drawn past the right edge, so that
        # degenerate case wraps instead of overflowing the caller's width.
        min_total = sum(max(1, record.style.min_width or 1) for record in seq)
        min_total += max(0, len(seq) - 1) * (container.col_gap or 0)
        rects = layout.row(
            items,
            width,
            gap=container.col_gap,
            row_gap=container.row_gap,
            justify=container.justify_content or "flex-start",
            align=align_mode,
            wrap=container.flex_wrap == "wrap" or min_total > width,
        )
        rendered = [
            self._render_item(record, max(1, rect.width))
            for record, rect in zip(seq, rects, strict=True)
        ]
        groups: list[list[int]] = []
        for index, rect in enumerate(rects):
            if not groups or rect.y != rects[groups[-1][0]].y:
                groups.append([])
            groups[-1].append(index)
        segments: dict[int, list[tuple[int, str, int]]] = {}
        y_cursor = 0
        for group_index, group in enumerate(groups):
            line_h = max((len(rendered[i]) for i in group), default=1)
            line_h = max(1, line_h)
            for i in group:
                record, rect, rows = seq[i], rects[i], rendered[i]
                per_align = record.style.align_self or align_mode
                offset = (
                    0
                    if per_align == "stretch"
                    else self._align_offset(per_align, line_h, len(rows))
                )
                for r, line in enumerate(rows):
                    segments.setdefault(y_cursor + offset + r, []).append(
                        (rect.x, line, rect.width)
                    )
            y_cursor += line_h
            if group_index < len(groups) - 1:
                y_cursor += container.row_gap
        return self._compose_segments(segments, y_cursor)

    def _fixed_grid_rows(self, template: str, width: int) -> list[int | None]:
        if not template.strip():
            return []
        tokens = layout._expand_tracks(layout._split_top(template), width, 0)
        rows: list[int | None] = []
        for token in tokens:
            low = token.strip().lower()
            if low in ("auto",) or low.endswith("fr") or "%" in low:
                rows.append(None)
            else:
                rows.append(_length_px(low, width, vertical=True))
        return rows

    def _grid_rows(self, records: list[_LayoutItem], container: _Style, width: int) -> list[str]:
        ordered = sorted(records, key=lambda r: (r.style.order, r.index))
        items: list[layout.Item] = []
        for record in ordered:
            style = record.style
            natural = self._natural_width(record, width)
            height = max(1, len(self._render_item(record, min(natural, width))))
            items.append(
                layout.Item(
                    width=natural,
                    height=height,
                    col_start=style.grid_col_start,
                    col_end=style.grid_col_end,
                    col_span=style.grid_col_span,
                    row_start=style.grid_row_start,
                    row_end=style.grid_row_end,
                    row_span=style.grid_row_span,
                )
            )
        rects = layout.grid(
            items,
            width,
            columns=container.grid_cols or "1fr",
            column_gap=container.col_gap,
            row_gap=container.row_gap,
            align_items=container.align_items or "stretch",
        )
        rendered = [
            self._render_item(record, max(1, rect.width))
            for record, rect in zip(ordered, rects, strict=True)
        ]
        align_mode = container.align_items or "stretch"
        segments: dict[int, list[tuple[int, str, int]]] = {}
        spans_rows = any(
            item.row_span > 1
            or (
                item.row_end is not None
                and item.row_start is not None
                and item.row_end - item.row_start > 1
            )
            for item in items
        )
        if spans_rows:
            # A spanning item's height crosses rows, so its layout rectangle
            # is the placement contract; compose absolutely by it.
            total = 0
            for record, rect, rows in zip(ordered, rects, rendered, strict=True):
                per_align = record.style.align_self or align_mode
                offset = (
                    0
                    if per_align == "stretch"
                    else self._align_offset(per_align, rect.height, len(rows))
                )
                for r, line in enumerate(rows):
                    segments.setdefault(rect.y + offset + r, []).append((rect.x, line, rect.width))
                total = max(total, rect.y + offset + max(1, len(rows)))
            return self._compose_segments(segments, total)

        groups: dict[int, list[int]] = {}
        for index, rect in enumerate(rects):
            groups.setdefault(rect.y, []).append(index)
        fixed_rows = self._fixed_grid_rows(container.grid_rows, width)
        y_cursor = 0
        ordered_groups = [groups[y] for y in sorted(groups)]
        for group_index, group in enumerate(ordered_groups):
            actual = max((len(rendered[i]) for i in group), default=1)
            fixed = fixed_rows[group_index] if group_index < len(fixed_rows) else None
            row_h = max(1, actual, fixed or 0)
            for i in group:
                record, rect, rows = ordered[i], rects[i], rendered[i]
                per_align = record.style.align_self or align_mode
                offset = (
                    0
                    if per_align == "stretch"
                    else self._align_offset(per_align, row_h, len(rows))
                )
                for r, line in enumerate(rows):
                    segments.setdefault(y_cursor + offset + r, []).append(
                        (rect.x, line, rect.width)
                    )
            y_cursor += row_h
            if group_index < len(ordered_groups) - 1:
                y_cursor += container.row_gap
        return self._compose_segments(segments, y_cursor)

    def _list(
        self,
        node: _Node,
        rows: list[str],
        style: _Style,
        indent: int,
        ordered: bool,
        width: int | None = None,
    ) -> None:
        items = [c for c in node.children if c.tag == "li"]
        for index, item in enumerate(items, 1):
            self._item(item, rows, style, indent, f"{index}." if ordered else "•", width=width)

    def _item(
        self,
        node: _Node,
        rows: list[str],
        style: _Style,
        indent: int,
        marker: str,
        width: int | None = None,
    ) -> None:
        style = _apply(style, self._computed.get(id(node)))
        lead = " " * indent
        bullet = f"{theme.current().dim_style}{marker}{ansi.RESET} "
        nested = [c for c in node.children if c.tag in ("ul", "ol")]
        blocks = [c for c in node.children if not any(c is sub for sub in nested)]
        prefix_w = indent + ansi.width(marker) + 1
        available = self.cols if width is None else width
        if available <= prefix_w:
            # Narrower than the marker: the text gets the whole row rather
            # than the row growing past the caller's width.
            lead, bullet, prefix_w = "", "", 0
        if any(self._is_block_tag(child.tag) for child in blocks):
            block_rows = self._child_blocks(
                blocks, self._clean_parent(style), max(1, available - prefix_w)
            )
            while block_rows and not ansi.strip_ansi(block_rows[0]).strip():
                block_rows.pop(0)
            for index, line in enumerate(block_rows):
                if index == 0:
                    rows.append(lead + bullet + line)
                elif line:
                    rows.append(" " * prefix_w + line)
                else:
                    rows.append("")
        else:
            inline_text = self._add_pseudo(
                node, self._inline_children(_Node(children=blocks), style).strip(), style
            )
            if inline_text:
                lines = ansi.wrap(inline_text, max(1, available - prefix_w))
                rows.append(lead + bullet + lines[0])
                rows.extend(" " * prefix_w + line for line in lines[1:])
        for sub in nested:
            self._list(sub, rows, style, indent + 2, sub.tag == "ol", width=width)

    def _pre(self, node: _Node, rows: list[str], style: _Style, indent: int, width: int) -> None:
        classes = node.attrs.get("class", "").split()
        lang = classes[-1].removeprefix("language-")[:16] if classes else ""
        label = ansi.clip(f"─ {lang} " if lang else "─ code ", width)
        fill = ansi.repeat("─", max(0, min(width, 60) - ansi.width(label)))
        rows.append(f"{ansi.dim()}{label}{fill}{ansi.RESET}")
        code_style = style.with_(fg="#d6deeb")
        for line in node.content().splitlines() or [""]:
            for chunk in ansi.hard_wrap(line.expandtabs(4), max(1, width - indent)):
                rows.append(code_style.wrap(chunk))
        rows.append(f"{ansi.dim()}{ansi.repeat('─', max(0, min(width, 60)))}{ansi.RESET}")

    def _table(self, node: _Node, rows: list[str], style: _Style, width: int) -> None:
        """Draw tables like ``markdown.render``: no outer rails, a bold header."""
        table_rows: list[list[tuple[str, bool, str]]] = []
        table_align = _cell_align(node)
        for tr in (c for c in node.children if c.tag == "tr"):
            row_align = _cell_align(tr, table_align)
            cells: list[tuple[str, bool, str]] = []
            for cell in (c for c in tr.children if c.tag in ("td", "th")):
                overrides = self._computed.get(id(cell))
                align = (
                    overrides.align
                    if overrides and overrides.align
                    else _cell_align(cell, row_align)
                )
                text = re.sub(r"\s+", " ", self._inline_children(cell, style)).strip(" ")
                cells.append((text, cell.tag == "th", align))
            if cells:
                table_rows.append(cells)
        if not table_rows:
            return

        columns = max(len(row) for row in table_rows)
        for row in table_rows:
            row.extend([("", False, "left")] * (columns - len(row)))

        width = max(1, width)
        widths = [1] * columns
        for row in table_rows:
            for index, (text, _, _) in enumerate(row):
                widths[index] = max(widths[index], ansi.width(text))
        # Same layout contract as the markdown table: shrink columns to
        # fit (3-cell floor) and wrap cell text; tighten, then stack.
        sep_wide = f" {ansi.dim()}│{ansi.RESET} "
        sep_tight = f"{ansi.dim()}│{ansi.RESET}"
        avail_wide = width - ansi.width(sep_wide) * (columns - 1)
        fit = ansi.fit(widths, avail_wide, minimum=3)
        wrap = fit is None
        tight = False
        if wrap:
            if avail_wide >= columns:
                fit = ansi.fit(widths, avail_wide, minimum=1)
            else:
                tight = True
                avail = width - (columns - 1)
                fit = ansi.fit(widths, avail, minimum=1) if avail >= columns else None
        sep = sep_tight if tight else sep_wide

        header = next((i for i, row in enumerate(table_rows) if any(h for _, h, _ in row)), 0)
        if fit is None:
            rule = f"{ansi.dim()}{ansi.repeat('─', width)}{ansi.RESET}"
            for index, row in enumerate(table_rows):
                for text, _, align in row:
                    for line in ansi.wrap_cached(text, width) or [""]:
                        cell = _align_cell(line, width, align)
                        if index == header:
                            cell = f"{ansi.BOLD}{cell}{ansi.DIM_OFF}"
                        rows.append(cell)
                if index == header or index < len(table_rows) - 1:
                    rows.append(rule)
            return
        widths = fit
        joiner = "┼" if tight else "─┼─"
        for index, row in enumerate(table_rows):
            lines_per_cell: list[list[str]] = []
            for col, (text, _, _) in enumerate(row):
                # Like the markdown table: shrink columns to fit, then
                # wrap cell text instead of clipping it with an ellipsis.
                lines_per_cell.append(list(ansi.wrap_cached(text, widths[col]) or [""]))
            height = max((len(lines) for lines in lines_per_cell), default=1)
            for line_no in range(height):
                parts = []
                for col, (_, _, align) in enumerate(row):
                    lines = lines_per_cell[col]
                    text = lines[line_no] if line_no < len(lines) else ""
                    cell = _align_cell(text, widths[col], align)
                    if index == header:
                        cell = f"{ansi.BOLD}{cell}{ansi.DIM_OFF}"
                    parts.append(cell)
                rows.append(sep.join(parts))
            if index == header:
                rule = f"{ansi.dim()}{joiner}{ansi.RESET}".join(
                    ansi.repeat("─", w) for w in widths
                )
                rows.append(rule)

    def _tidy(self, rows: list[str]) -> list[str]:
        out: list[str] = []
        for row in rows:
            if not row and (not out or not out[-1]):
                continue
            out.append(row)
        while out and not out[-1]:
            out.pop()
        return out


def render(html: str, cols: int, css: str = "") -> list[str]:
    """Render an HTML fragment to styled rows, like ``markdown.render``."""
    return HTMLView(cols, css=css).render(html)
