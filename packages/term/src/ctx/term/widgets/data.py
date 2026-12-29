"""Data-rich widgets: tables, trees, and logs."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .. import chrome as _chrome
from .. import table
from ..events import Message
from ..reactive import reactive
from ..widget import Widget
from .basic import _fit

__all__ = ["DataTable", "DirectoryTree", "Log", "RichLog", "Tree"]


class DataTable(Widget):
    can_focus = True
    selected = reactive(0)

    def __init__(
        self,
        rows: Sequence[Sequence[str]] = (),
        *,
        headers: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.rows = [list(row) for row in rows]
        self.headers = list(headers) if headers is not None else None
        self._top = 0

    def render(self, cols: int, rows: int) -> list[str]:
        selected = min(max(0, self.selected), max(0, len(self.rows) - 1))
        data: list[list[str]] = []
        if self.headers is not None:
            data.append([" ", *[str(cell) for cell in self.headers]])
        for index, row in enumerate(self.rows):
            marker = "›" if index == selected else " "
            data.append([marker, *[str(cell) for cell in row]])
        blocks = table._blocks(data, cols, headers=self.headers is not None)
        head_blocks = blocks[:2] if self.headers is not None else []
        body = blocks[len(head_blocks) :]
        head = [line for block in head_blocks for line in block]
        budget = max(0, rows - len(head))
        if not body or budget <= 0:
            return _fit(head, cols, rows)
        selected = min(selected, len(body) - 1)
        heights = [len(block) for block in body]
        if selected < self._top:
            self._top = selected
        while self._top < selected and sum(heights[self._top : selected + 1]) > budget:
            self._top += 1
        self._top = max(0, min(self._top, len(body) - 1))
        out = list(head)
        used = 0
        for index in range(self._top, len(body)):
            out.extend(body[index])
            used += heights[index]
            if used >= budget and index >= selected:
                break
        return _fit(out, cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key in ("up", "k"):
            self.selected = max(0, self.selected - 1)
        elif key in ("down", "j"):
            self.selected = min(max(0, len(self.rows) - 1), self.selected + 1)
        elif key == "home":
            self.selected = 0
        elif key == "end":
            self.selected = max(0, len(self.rows) - 1)
        else:
            return
        message.stop()


class Tree(Widget):
    can_focus = True

    def __init__(
        self, nodes: Sequence[object], *, cursor: int = 0, guides: str = "unicode", **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.tree = _chrome.Tree(nodes)
        self.cursor = max(0, min(int(cursor), max(0, len(self.tree) - 1)))
        self.guides = guides
        self._top = 0

    def _visible(self) -> list[int]:
        out: list[int] = []
        row = 0
        while (index := self.tree.index_at(row)) is not None:
            out.append(index)
            row += 1
        return out

    def render(self, cols: int, rows: int) -> list[str]:
        visible = self._visible()
        limit = max(0, rows)
        if not visible or limit == 0:
            return _fit([], cols, rows)
        if self.cursor in visible:
            position = visible.index(self.cursor)
        else:
            position = max((i for i, node in enumerate(visible) if node <= self.cursor), default=0)
            self.cursor = visible[position]
        if position < self._top:
            self._top = position
        elif position >= self._top + limit:
            self._top = position - limit + 1
        self._top = max(0, min(self._top, max(0, len(visible) - limit)))
        out = self.tree.rows(cols, cursor=self.cursor, guides=self.guides)
        return _fit(out[self._top : self._top + limit], cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        visible = self._visible()
        if not visible:
            return
        if key in ("up", "k"):
            position = visible.index(self.cursor) if self.cursor in visible else 0
            self.cursor = visible[max(0, position - 1)]
        elif key in ("down", "j"):
            position = visible.index(self.cursor) if self.cursor in visible else 0
            self.cursor = visible[min(len(visible) - 1, position + 1)]
        elif key in ("left", "h", "enter", " ", "space"):
            self.tree.toggle(self.cursor)
        elif key == "home":
            self.cursor = visible[0]
        elif key == "end":
            self.cursor = visible[-1]
        else:
            return
        self.refresh()
        message.stop()


class DirectoryTree(Tree):
    """A tree built from a filesystem directory."""

    def __init__(self, path: str | Path = ".", *, max_depth: int = 2, **kwargs: Any) -> None:
        root = Path(path)

        def build(directory: Path, depth: int) -> list[tuple[str, list[Any]]]:
            if depth >= max_depth:
                return []
            try:
                entries = sorted(
                    directory.iterdir(), key=lambda item: (item.is_file(), item.name.lower())
                )
            except OSError:
                return []
            children = []
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                label = f"{entry.name}/" if entry.is_dir() else entry.name
                children.append((label, build(entry, depth + 1) if entry.is_dir() else []))
            return children

        nodes = [(root.name or str(root), build(root, 0), True)]
        super().__init__(nodes, **kwargs)


class RichLog(Widget):
    can_focus = True

    def __init__(self, *, rows: int = 10, max_lines: int = 1000, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.log = _chrome.Log(rows=rows, max_lines=max_lines)

    def append(self, text: str) -> None:
        self.log.append(text)
        self.refresh()

    def render(self, cols: int, rows: int) -> list[str]:
        self.log.height = max(1, rows)
        return _fit(self.log.rows(cols), cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key in ("up", "k"):
            self.log.scroll_up(1)
        elif key in ("down", "j"):
            self.log.scroll_down(1)
        elif key == "pageup":
            self.log.scroll_up(max(1, self.log.height - 1))
        elif key == "pagedown":
            self.log.scroll_down(max(1, self.log.height - 1))
        elif key == "home":
            self.log.scroll_up(10**6)
            self.refresh()
            message.stop()
            return
        elif key == "end":
            self.log.to_bottom()
            self.refresh()
            message.stop()
            return
        else:
            return
        self.refresh()
        message.stop()


class Log(RichLog):
    """A rolling log pane."""
