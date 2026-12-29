"""HTML parsing into the element tree."""

from __future__ import annotations

from html.parser import HTMLParser

from ctx.term import ansi

from .model import _SKIP_TAGS, _VOID_TAGS, _Node


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self._stack = [self.root]
        self._skip = 0
        self.styles: list[str] = []
        self._style_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "style" and self._style_parts is None:
            self._style_parts = []
            return
        if self._style_parts is not None:
            return
        if self._skip or tag in _SKIP_TAGS:
            self._skip += int(tag in _SKIP_TAGS)
            return
        attrs_dict = {k: ansi.sanitize_text(v or "") for k, v in attrs}
        if "hidden" in attrs_dict:
            prior = attrs_dict.get("style", "")
            attrs_dict["style"] = f"{prior};display:none" if prior else "display:none"
        node = _Node(tag, attrs_dict, parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self._skip and self._style_parts is None:
            attrs_dict = {k: ansi.sanitize_text(v or "") for k, v in attrs}
            if "hidden" in attrs_dict:
                prior = attrs_dict.get("style", "")
                attrs_dict["style"] = f"{prior};display:none" if prior else "display:none"
            self._stack[-1].children.append(_Node(tag, attrs_dict, parent=self._stack[-1]))

    def handle_endtag(self, tag: str) -> None:
        if tag == "style" and self._style_parts is not None:
            self.styles.append("".join(self._style_parts))
            self._style_parts = None
            return
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if self._style_parts is not None:
            self._style_parts.append(data)
            return
        if not self._skip:
            self._stack[-1].children.append(
                _Node(text=ansi.sanitize_text(data), parent=self._stack[-1])
            )
