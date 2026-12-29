"""Markup-free builders: raw fragments, inline helpers, CSS and HTML documents."""

from __future__ import annotations

from html import escape as _escape

from .view import render

# -- high-level, markup-free builders ----------------------------------------


class _Raw(str):
    """Markup that must not be escaped again when nested."""


def raw(fragment: object) -> str:
    """Insert trusted markup verbatim, e.g. ``p(markup=f"{b('x')} ...")``."""
    return _Raw(str(fragment))


def _esc(value: object) -> str:
    if isinstance(value, _Raw):
        return str(value)
    return _escape(str(value), quote=False)


def _tag(name: str, content: object, **attrs: object) -> str:
    parts = []
    for key, value in attrs.items():
        if value is None or value is False:
            continue
        attr = "class" if key in ("cls", "class_") else key.rstrip("_").replace("_", "-")
        parts.append(f' {attr}="{_escape(str(value), quote=True)}"')
    open_tag = f"<{name}{''.join(parts)}>"
    if name in ("img", "hr", "br", "input", "meta", "link"):
        return open_tag
    return f"{open_tag}{_esc(content)}</{name}>"


def _inline(name: str, text: object, attrs: str = "") -> str:
    return _Raw(f"<{name}{attrs}>{_esc(text)}</{name}>")


def _b(text: object) -> str:
    return _inline("b", text)


def _i(text: object) -> str:
    return _inline("i", text)


def _u(text: object) -> str:
    return _inline("u", text)


def _s(text: object) -> str:
    return _inline("s", text)


def _mark(text: object) -> str:
    return _inline("mark", text)


def _small(text: object) -> str:
    return _inline("small", text)


def _code(text: object) -> str:
    return _inline("code", text)


def _span(text: object, style: str = "", cls: str | None = None) -> str:
    attrs = f' class="{_escape(cls, quote=True)}"' if cls else ""
    if style:
        attrs += f' style="{_escape(style, quote=True)}"'
    return _inline("span", text, attrs)


def _link(label: object, url: str, cls: str | None = None) -> str:
    attrs = f' class="{_escape(cls, quote=True)}"' if cls else ""
    return _Raw(f'<a href="{_escape(url, quote=True)}"{attrs}>{_esc(label)}</a>')


def _list_markup(tag: str, items: object, cls: str | None = None) -> str:
    def item_markup(item: object) -> str:
        if isinstance(item, dict):
            text = _esc(item.get("text", ""))
            children = item.get("children") or item.get("items") or []
            nested = _list_markup(tag, children) if children else ""
            return _tag("li", raw(text + nested), cls=item.get("cls"))
        if isinstance(item, (list, tuple)):
            return _tag("li", raw(_esc(str(item[0])) + _list_markup(tag, item[1:])))
        return _tag("li", item)

    attrs = f' class="{_escape(cls, quote=True)}"' if cls else ""
    items = items if isinstance(items, (list, tuple)) else [items]
    body = "".join(item_markup(item) for item in items)
    return f"<{tag}{attrs}>{body}</{tag}>"


b, i, u, s = _b, _i, _u, _s
mark, small, code, span, link = _mark, _small, _code, _span, _link


class CSS:
    """Attachable stylesheet: ``CSS().add(".warn", color="red")``.

    Python keyword names map to CSS properties by turning ``_`` into ``-``.
    Only the properties the renderer understands have any effect.
    """

    def __init__(self, **variables: object) -> None:
        self.variables: dict[str, str] = {}
        self.rules: dict[str, dict[str, str]] = {}
        for name, value in variables.items():
            self.var(name, value)

    def var(self, name: str, value: object) -> CSS:
        key = name if name.startswith("--") else f"--{name}"
        self.variables[key] = str(value)
        return self

    def add(self, selector: str, **properties: object) -> CSS:
        rule = self.rules.setdefault(selector, {})
        for name, value in properties.items():
            rule[name.rstrip("_").replace("_", "-")] = str(value)
        return self

    def to_css(self) -> str:
        root = ""
        if self.variables:
            body = " ".join(f"{name}: {value};" for name, value in self.variables.items())
            root = f":root {{ {body} }}"
        rules = [
            f"{selector} {{ {' '.join(f'{k}: {v};' for k, v in props.items())} }}"
            for selector, props in self.rules.items()
        ]
        return "\n".join([root, *rules])

    def attach(self, html: HTML) -> HTML:
        return html.css(self)


class HTML:
    """Build a document from pieces; no raw HTML required.

    ``HTML(width=80).h1("Title").p("Hello", bold="world").ul(["one", "two"])``

    Sections can also be passed to the constructor (applied in the order
    given): ``HTML(width=80, h1="Title", p=["a", "b"], ul=["x"])``.
    Every builder returns ``self`` so calls can be chained.
    """

    def __init__(self, width: int = 80, css: CSS | str | None = None, **sections: object) -> None:
        self.width = width
        self._css: CSS | str | None = css
        self._parts: list[str] = []
        builders = {
            "h1": lambda value: self.h1(value),
            "h2": lambda value: self.h2(value),
            "h3": lambda value: self.h3(value),
            "p": lambda value: self.paragraphs(value),
            "ul": lambda value: self.ul(value),
            "ol": lambda value: self.ol(value),
            "table": lambda value: self.table(**value),
            "code": lambda value: self.code(value),
            "quote": lambda value: self.quote(value),
        }
        for name, value in sections.items():
            if name not in builders:
                raise ValueError(f"unknown section: {name}")
            builders[name](value)

    # -- document -----------------------------------------------------------

    def css(self, css: CSS | str) -> HTML:
        self._css = css
        return self

    def add(self, fragment: str) -> HTML:
        self._parts.append(fragment)
        return self

    def raw(self, fragment: str) -> HTML:
        return self.add(fragment)

    def to_html(self) -> str:
        return "\n".join(self._parts)

    def render(self) -> list[str]:
        stylesheet = self._css.to_css() if isinstance(self._css, CSS) else (self._css or "")
        return render(self.to_html(), self.width, css=stylesheet)

    def text(self) -> str:
        return "\n".join(self.render())

    # -- blocks -------------------------------------------------------------

    def heading(self, text: object, level: int = 1, cls: str | None = None) -> HTML:
        self._parts.append(_tag(f"h{level}", text, cls=cls))
        return self

    def h1(self, text: object, cls: str | None = None) -> HTML:
        return self.heading(text, 1, cls)

    def h2(self, text: object, cls: str | None = None) -> HTML:
        return self.heading(text, 2, cls)

    def h3(self, text: object, cls: str | None = None) -> HTML:
        return self.heading(text, 3, cls)

    def h4(self, text: object, cls: str | None = None) -> HTML:
        return self.heading(text, 4, cls)

    def h5(self, text: object, cls: str | None = None) -> HTML:
        return self.heading(text, 5, cls)

    def h6(self, text: object, cls: str | None = None) -> HTML:
        return self.heading(text, 6, cls)

    def p(
        self,
        text: object = "",
        *,
        bold: object = None,
        italic: object = None,
        code: object = None,
        link: tuple[object, str] | None = None,
        cls: str | None = None,
        style: str | None = None,
        markup: object = None,
    ) -> HTML:
        body = _esc(text)
        if bold is not None:
            body += " " + _b(bold)
        if italic is not None:
            body += " " + _i(italic)
        if code is not None:
            body += " " + _code(code)
        if link is not None:
            body += " " + _link(link[0], link[1])
        if markup:
            body += " " + str(markup)
        self._parts.append(_tag("p", raw(body), cls=cls, style=style))
        return self

    def paragraphs(self, items: object) -> HTML:
        for item in items if isinstance(items, (list, tuple)) else [items]:
            if isinstance(item, dict):
                self.p(**item)
            else:
                self.p(item)
        return self

    def _list(self, tag: str, items: object, cls: str | None = None) -> HTML:
        self._parts.append(_list_markup(tag, items, cls))
        return self

    def ul(self, items: object, cls: str | None = None) -> HTML:
        return self._list("ul", items, cls)

    def ol(self, items: object, cls: str | None = None) -> HTML:
        return self._list("ol", items, cls)

    def table(
        self,
        headers: list[object],
        rows: list[list[object]],
        cls: str | None = None,
        align: dict[object, str] | None = None,
    ) -> HTML:
        alignment = align or {}
        head = "".join(
            _tag("th", name, align=alignment.get(index, alignment.get(str(name), "left")))
            for index, name in enumerate(headers)
        )
        body = "".join(
            "<tr>"
            + "".join(
                _tag(
                    "td",
                    value,
                    align=alignment.get(
                        index,
                        alignment.get(str(headers[index]) if index < len(headers) else "", "left"),
                    ),
                )
                for index, value in enumerate(row)
            )
            + "</tr>"
            for row in rows
        )
        self._parts.append(_tag("table", raw(f"<tr>{head}</tr>{body}"), cls=cls))
        return self

    def code(self, text: object, lang: str | None = None) -> HTML:
        cls = f"language-{lang}" if lang else None
        self._parts.append(_tag("pre", text, cls=cls))
        return self

    def quote(self, text: object, cls: str | None = None) -> HTML:
        self._parts.append(_tag("blockquote", text, cls=cls))
        return self

    def hr(self) -> HTML:
        self._parts.append("<hr>")
        return self

    def br(self) -> HTML:
        self._parts.append("<br>")
        return self

    def img(self, alt: str, width: int | None = None) -> HTML:
        self._parts.append(_tag("img", "", alt=alt, width=width))
        return self

    def link(self, label: object, url: str, cls: str | None = None) -> HTML:
        self._parts.append(_tag("p", raw(link(label, url, cls))))
        return self
