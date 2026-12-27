"""A neutral picker menu: items, groups, a scrolling window, and column rows.

A picker draws a header with a count and the visible range, then one row per
item: a label on the left, a description in the middle, and a metadata column
pinned to the right edge. The window scrolls to keep the selection on screen,
in the same edge style the composer pages.

:class:`Picker` holds the list, the selection and the fuzzy query, so a host can
render it with :func:`rows` and move it with a handful of key handlers. It can
also hold *groups* (headed sections whose headers the cursor never lands on),
a multi-select set, a badge column in front of each label, and an incremental
refresh that keeps the cursor on the same logical item.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from ctx.term import ansi, fuzzy
from ctx.term import theme as _theme
from ctx.term.mouse import MouseEvent, MouseRouter, parse_mouse


class PickerResult(StrEnum):
    """What a key or mouse event did to a picker."""

    MOVED = "moved"
    CHOOSE = "choose"
    TOGGLE = "toggle"
    CLOSE = "close"
    FILTER = "filter"


#: How many inline rows a picker shows by default.
MENU_MAX_ROWS = 6
#: Cells between the label column and the description.
MENU_LABEL_GAP = 3
#: Cells the description keeps before the metadata column may take the rest.
MENU_MIN_DESCRIPTION = 24
#: Cells the label keeps before the metadata column may push it.
MIN_LABEL = 14
#: Cells the badge/chosen column takes, and the gap after it.
MENU_BADGE_CELLS = 2
#: The glyph a multi-select row shows while it is chosen.
MENU_CHOSEN_MARK = "\u2713"


@dataclass
class _MenuItem:
    """One picker row: label, description, badge, and the right-hand column."""

    label: str
    detail: str = ""
    metadata: str = ""
    #: What a picker callback sees; defaults to the label when unset.
    value: str = ""
    #: Stable handle for :meth:`_Menu.update` / :meth:`_Menu.set_items`; falls
    #: back to ``value`` and then ``label``.
    id: str = ""
    #: A short glyph drawn in front of the label (an eye for images, a dot for
    #: state). Padded to one column so labels keep their left edge.
    badge: str = ""
    #: A note pinned to the right edge. Takes the right column over
    #: ``metadata`` while it is set.
    hint: str = ""

    def key(self) -> str:
        """The identity a refresh anchors on."""
        return self.id or self.value or self.label

    def right(self) -> str:
        """What the right-aligned column shows."""
        return self.hint or self.metadata


def window(count: int, selected: int, max_rows: int) -> tuple[int, int]:
    """``(start, end)`` of the visible window, scrolled in the edge style."""
    rows = max(1, min(max_rows, count))
    start = max(0, min(selected - rows + 1, count - rows))
    return start, start + rows


def header(
    *, noun: str, count: int, start: int, end: int, cols: int, type_hint: bool = False
) -> str:
    """A ``Results N`` header with the window range pushed right."""
    t = _theme.current()
    content_width = max(1, cols - 1)
    left = f"{noun} {count}"
    if type_hint:
        left += " · type to filter"
    right = f"{start + 1}\u2013{end}" if end - start < count else ""
    right_width = ansi.width(right)
    if right_width and content_width > right_width + 2:
        left_budget = content_width - right_width - 2
        row = ansi.pad(
            f"{t.dim_style}{ansi.clip_ellipsis(left, left_budget)}{ansi.RESET}",
            content_width - right_width,
        )
        return row + f"{t.dim_style}{right}{ansi.RESET}"
    return f"{t.dim_style}{ansi.clip_ellipsis(left, content_width)}{ansi.RESET}"


def column_widths(available: int, max_label: int, max_meta: int, reserved: int) -> tuple[int, int]:
    """Label and metadata column widths for ``available`` cells.

    The name goes first: it may take every cell it needs, the facts keep at most
    a third, and when both cannot fit whole the name keeps ``MIN_LABEL`` cells
    before the facts get the rest. ``reserved`` is a caller's own slot.
    """
    columns = available - reserved - 2 * MENU_LABEL_GAP
    metadata_col = min(max_meta, max(0, columns // 3))
    label_col = min(max_label, max(MIN_LABEL, columns - metadata_col))
    metadata_col = min(max_meta, max(0, columns - label_col))
    return max(1, label_col), metadata_col


def _mark(item: _MenuItem, chosen: Callable[[_MenuItem], bool] | None, cells: int) -> str:
    """The badge/chosen column in front of a label, padded to ``cells``."""
    if cells <= 0:
        return ""
    mark = MENU_CHOSEN_MARK if chosen is not None and chosen(item) else item.badge
    return ansi.pad(ansi.clip_ellipsis(mark, cells), cells) if mark else " " * cells


def list_rows(
    *,
    cols: int,
    entries: Sequence[tuple[str | None, _MenuItem | None]],
    selected: _MenuItem | None = None,
    chosen: Callable[[_MenuItem], bool] | None = None,
    noun: str = "Commands",
    type_hint: bool = False,
    max_rows: int = MENU_MAX_ROWS,
) -> list[str]:
    """Rows for headed sections: ``(header, None)`` and ``(None, item)`` entries.

    A header entry is drawn as a dim-titled section row and never goes into the
    window's item budget on its own: the window keeps the selected item's row
    and pulls in the group header directly above it rather than orphaning the
    header from its group. Every content row is exactly ``cols`` cells wide;
    long labels, details and headers clip with ellipses. ``chosen`` marks the
    multi-select column.
    """
    return _list_rows(
        cols=cols,
        entries=entries,
        selected=selected,
        chosen=chosen,
        noun=noun,
        type_hint=type_hint,
        max_rows=max_rows,
    )[0]


def _list_rows(
    *,
    cols: int,
    entries: Sequence[tuple[str | None, _MenuItem | None]],
    selected: _MenuItem | None = None,
    chosen: Callable[[_MenuItem], bool] | None = None,
    noun: str = "Commands",
    type_hint: bool = False,
    max_rows: int = MENU_MAX_ROWS,
) -> tuple[list[str], dict[int, int]]:
    """The rows and the ``row offset -> item ordinal`` map for mouse hits."""
    t = _theme.current()
    if not entries or cols <= 0:
        return [], {}
    content_width = max(1, cols - 1)
    indent = 2
    budget = max(1, max_rows)
    positions = [index for index, (_name, item) in enumerate(entries) if item is not None]
    if not positions:
        return [], {}
    selected_row = next(
        (
            index
            for index, (_name, item) in enumerate(entries)
            if item is not None and item is selected
        ),
        positions[0],
    )
    if len(entries) <= budget:
        start, end = 0, len(entries)
    else:
        start = max(0, min(selected_row - budget + 1, len(entries) - budget))
        end = start + budget
        if start > 0 and entries[start - 1][1] is None and end - 1 > selected_row:
            start, end = start - 1, end - 1
        while end - start > 1 and entries[end - 1][1] is None:
            end -= 1
    shown = entries[start:end]

    item_indices = [index for index in positions if start <= index < end]
    flat = {index: rank for rank, index in enumerate(positions)}
    first = flat[item_indices[0]] if item_indices else 0
    count = len(positions)
    shown_items = [item for _name, item in shown if item is not None]
    badge_col = (
        MENU_BADGE_CELLS
        if chosen is not None or any(item is not None and item.badge for _name, item in entries)
        else 0
    )
    labels = {id(item): _mark(item, chosen, badge_col) + item.label for item in shown_items}
    label_col = max((ansi.width(label) for label in labels.values()), default=0)
    metadata_col = max((ansi.width(item.right()) for item in shown_items), default=0)
    description_start = min(content_width, indent + label_col + MENU_LABEL_GAP)
    metadata_start = content_width - metadata_col

    title = header(
        noun=noun,
        count=count,
        start=first,
        end=first + len(item_indices),
        cols=cols,
        type_hint=type_hint,
    )
    out = [ansi.clip(ansi.pad(title, cols), cols), ""]
    hits: dict[int, int] = {}
    for entry_index in range(start, end):
        name, item = entries[entry_index]
        if item is None:
            title = ansi.clip_ellipsis(name or "", max(1, content_width - indent))
            row = f"{t.tag_style}{' ' * indent}{title}{ansi.RESET}"
            out.append(ansi.clip(ansi.pad(row, cols), cols))
            continue
        hits[len(out)] = flat[entry_index]
        label = labels[id(item)]
        label_width = ansi.width(label)
        style = t.selected_completion_style if item is selected else t.dim_style
        row = f"{style}{' ' * indent}{ansi.clip_ellipsis(label, max(1, content_width - indent))}"
        gap = max(description_start, indent + max(label_col, label_width) + MENU_LABEL_GAP)
        right = item.right()
        metadata_fits = (
            metadata_col > 0
            and right != ""
            and metadata_col <= content_width
            and metadata_start >= gap + MENU_LABEL_GAP
        )
        show_metadata = metadata_fits and (
            metadata_start >= gap + MENU_MIN_DESCRIPTION + MENU_LABEL_GAP
            if item.detail
            else metadata_start >= gap + MENU_LABEL_GAP
        )
        description_width = (
            metadata_start - gap - MENU_LABEL_GAP if show_metadata else content_width - gap
        )
        row = ansi.pad(row, min(content_width, description_start))
        if item.detail and description_width > 0:
            row += f"{t.dim_style}{ansi.clip_ellipsis(item.detail, description_width)}{ansi.RESET}"
        if show_metadata:
            row = ansi.pad(row, metadata_start)
            row += f"{t.dim_style}{ansi.clip(right, metadata_col)}{ansi.RESET}"
        out.append(ansi.clip(ansi.pad(row, cols), cols))
    return out, hits


def rows(
    *,
    cols: int,
    items: Sequence[_MenuItem],
    selected: int,
    noun: str = "Commands",
    type_hint: bool = False,
    max_rows: int = MENU_MAX_ROWS,
) -> list[str]:
    """A three-column picker: label, description, metadata at the right edge.

    The selection is brightness only (no caret), the label column is as wide as
    its widest row plus the gap, and the metadata column is left-aligned at
    ``width - 1 - metadata_width`` so every row lines up.
    """
    if not items or cols <= 0:
        return []
    selected = max(0, min(selected, len(items) - 1))
    entries: list[tuple[str | None, _MenuItem | None]] = [(None, item) for item in items]
    return list_rows(
        cols=cols,
        entries=entries,
        selected=items[selected],
        noun=noun,
        type_hint=type_hint,
        max_rows=max_rows,
    )


def hint(*, cols: int, variants: Sequence[str]) -> str:
    """The widest hint variant that fits ``cols``, else the shortest."""
    t = _theme.current()
    chosen = variants[-1] if variants else ""
    for candidate in variants:
        if ansi.width(candidate) <= cols:
            chosen = candidate
            break
    return f"{t.dim_style}{ansi.clip(chosen, cols)}{ansi.RESET}"


@dataclass
class _Menu:
    """A filterable, scrolling selection over :class:`_MenuItem` rows.

    The host owns key dispatch and painting. ``query`` narrows the list through
    the toolkit's fuzzy matcher; ``selected`` indexes the *filtered* items, so
    moving across a group header is ordinary index arithmetic and the header
    never becomes the cursor's target.

    ``groups=[("Models", items), ("Skills", items)]`` renders a titled section
    per group. ``multi=True`` turns the picker into a checkbox list: the host
    calls :meth:`toggle` and reads :meth:`chosen`. ``update`` / ``set_items``
    refresh rows in place and keep the cursor on the same logical item.
    """

    items: list[_MenuItem] = field(default_factory=list)
    selected: int = 0
    query: str = ""
    noun: str = "Commands"
    filterable: bool = True
    type_hint: bool = False
    max_rows: int = MENU_MAX_ROWS
    #: Checkbox behaviour; the check takes the badge column.
    multi: bool = False
    #: ``(title, items)`` sections in draw order; an empty title means "no
    #: header". Built from ``items`` as one untitled section when omitted.
    groups: list[tuple[str, list[_MenuItem]]] | None = None
    #: Chosen item keys, in the order they were chosen (multi-select only).
    chosen_keys: list[str] = field(default_factory=list)
    _hit_rows: dict[int, int] = field(default_factory=dict, init=False, repr=False)
    _hit_cols: int = field(default=0, init=False, repr=False)
    height: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.groups:
            self.groups = [(name, list(members)) for name, members in self.groups]
            self.items = [item for _name, members in self.groups for item in members]
        else:
            self.items = list(self.items)
            self.groups = [("", self.items)]

    # -- lookup ------------------------------------------------------------

    def find(self, item_id: str | _MenuItem) -> _MenuItem | None:
        """The item a key (or item) names, wherever it sits."""
        if isinstance(item_id, _MenuItem):
            return item_id if any(item is item_id for item in self.items) else None
        for item in self.items:
            if item.key() == item_id:
                return item
        return None

    def index_of(self, item: _MenuItem) -> int | None:
        """The item's index in the filtered list, or ``None`` when it is hidden."""
        for index, candidate in enumerate(self.filtered()):
            if candidate is item:
                return index
        return None

    def _select(self, item: _MenuItem | None) -> bool:
        """Put the cursor on ``item`` if it is visible; otherwise clamp."""
        visible = self.filtered()
        if item is not None:
            index = self.index_of(item)
            if index is not None:
                self.selected = index
                return True
        self.selected = max(0, min(self.selected, len(visible) - 1)) if visible else 0
        return False

    # -- content -----------------------------------------------------------

    def filtered(self) -> list[_MenuItem]:
        """The visible items, group by group; fuzzy ranking stays inside a group."""
        out: list[_MenuItem] = []
        for _name, members in self.groups or ():
            if not self.query or not self.filterable:
                out.extend(members)
            else:
                out.extend(
                    fuzzy.fuzzy_filter(
                        members, self.query, lambda item: f"{item.label} {item.detail}"
                    )
                )
        return out

    def entries(self) -> list[tuple[str | None, _MenuItem | None]]:
        """Draw order: a header entry before each visible group, then its items."""
        out: list[tuple[str | None, _MenuItem | None]] = []
        live = {id(item) for item in self.filtered()}
        for name, members in self.groups or ():
            shown = [item for item in members if id(item) in live]
            if not shown:
                continue
            if name:
                out.append((name, None))
            out.extend((None, item) for item in shown)
        return out

    def current(self) -> _MenuItem | None:
        visible = self.filtered()
        if not visible:
            return None
        return visible[max(0, min(self.selected, len(visible) - 1))]

    def move(self, delta: int) -> bool:
        visible = self.filtered()
        if not visible:
            self.selected = 0
            return False
        target = max(0, min(self.selected + delta, len(visible) - 1))
        moved = target != self.selected
        self.selected = target
        return moved

    def up(self) -> bool:
        return self.move(-1)

    def down(self) -> bool:
        return self.move(1)

    def set_query(self, query: str) -> None:
        """Filter, keeping the cursor on the same item while it survives."""
        anchor = self.current()
        self.query = query
        self._select(anchor)

    # -- refreshing --------------------------------------------------------

    def set_items(
        self,
        items: Sequence[_MenuItem],
        *,
        groups: Sequence[tuple[str, Sequence[_MenuItem]]] | None = None,
    ) -> None:
        """Swap the list, keeping the cursor on the item it was on.

        With ``groups`` the sections are replaced wholesale. Without it, items
        keep the section they were in (matched by key) and anything new lands
        in the last one, so a streamed refresh does not reshuffle the menu.
        """
        anchor = self.current()
        if groups is not None:
            self.groups = [(name, list(members)) for name, members in groups]
            self.items = [item for _name, members in self.groups for item in members]
        elif len(self.groups or ()) <= 1:
            title = self.groups[0][0] if self.groups else ""
            self.items = list(items)
            self.groups = [(title, self.items)]
        else:
            home = {
                member.key(): name for name, members in self.groups or () for member in members
            }
            sections: dict[str, list[_MenuItem]] = {name: [] for name, _ in self.groups or ()}
            fallback = (self.groups or [("", [])])[-1][0]
            for item in items:
                sections.setdefault(home.get(item.key(), fallback), []).append(item)
            self.items = list(items)
            self.groups = [(name, sections.get(name, [])) for name, _ in self.groups or ()]
        self._select(anchor)

    def update(
        self,
        item_id: str | _MenuItem,
        label: str | None = None,
        *,
        detail: str | None = None,
        badge: str | None = None,
        hint: str | None = None,
        metadata: str | None = None,
    ) -> bool:
        """Change one row in place; ``False`` when the key matches nothing."""
        anchor = self.current()
        item = self.find(item_id)
        if item is None:
            return False
        if label is not None:
            item.label = label
        if detail is not None:
            item.detail = detail
        if badge is not None:
            item.badge = badge
        if hint is not None:
            item.hint = hint
        if metadata is not None:
            item.metadata = metadata
        self._select(anchor or item)
        return True

    # -- multi-select ------------------------------------------------------

    def toggle(self, index: int | None = None) -> bool:
        """Flip the chosen state of an item (``selected`` by default).

        Returns whether it is chosen now; ``False`` when there is nothing to
        choose. Only meaningful with ``multi=True``.
        """
        visible = self.filtered()
        if not visible:
            return False
        position = self.selected if index is None else index
        item = visible[max(0, min(position, len(visible) - 1))]
        key = item.key()
        if key in self.chosen_keys:
            self.chosen_keys.remove(key)
            return False
        self.chosen_keys.append(key)
        return True

    def is_chosen(self, item: _MenuItem) -> bool:
        return item.key() in self.chosen_keys

    def chosen_items(self) -> list[_MenuItem]:
        """The chosen items, in the order they were chosen (dropped ones gone)."""
        by_key = {item.key(): item for item in self.items}
        return [by_key[key] for key in self.chosen_keys if key in by_key]

    def chosen(self) -> tuple[str, ...]:
        """The chosen values (a label when an item has no value), in order."""
        return tuple(item.value or item.label for item in self.chosen_items())

    def clear_chosen(self) -> None:
        self.chosen_keys.clear()

    # -- painting ----------------------------------------------------------

    def render(self, cols: int) -> list[str]:
        entries = self.entries()
        self._hit_rows = {}
        self._hit_cols = 0
        if not entries:
            self.height = 0
            return []
        noun = f"{self.noun} · {self.query}" if self.query else self.noun
        rows, hits = _list_rows(
            cols=cols,
            entries=entries,
            selected=self.current(),
            chosen=self.is_chosen if self.multi else None,
            noun=noun,
            type_hint=self.type_hint and not self.query,
            max_rows=self.max_rows,
        )
        self._hit_rows = hits
        self._hit_cols = cols
        self.height = len(rows)
        return rows

    def hit_row(self, row: int) -> int | None:
        """The filtered item index on a 0-based row of the last render, if any."""
        return self._hit_rows.get(row)

    def handle_mouse(
        self, event: MouseEvent | str, *, origin_row: int = 0, origin_col: int = 0
    ) -> str | None:
        """Apply one mouse report to the picker.

        ``origin_row``/``origin_col`` are where the last :meth:`render` output
        landed on screen, so a host painting the menu inside a larger frame can
        pass absolute event coordinates. Returns ``"choose"`` for a click that
        picked a row, ``"toggle"`` for a multi-select click, ``"moved"`` when the
        wheel moved the cursor, and ``None`` when the event missed.
        """
        parsed = parse_mouse(event) if isinstance(event, str) else event
        if parsed is None:
            return None
        if parsed.action in ("wheelup", "wheeldown"):
            changed = self.move(-1 if parsed.action == "wheelup" else 1)
            return "moved" if changed else None
        if parsed.action not in ("left", "click"):
            return None
        local_col = parsed.col - origin_col
        if local_col < 0 or (self._hit_cols and local_col >= self._hit_cols):
            return None
        index = self._hit_rows.get(parsed.row - origin_row)
        if index is None:
            return None
        visible = self.filtered()
        if not 0 <= index < len(visible):
            return None
        self.selected = index
        if self.multi:
            self.toggle(index)
            return "toggle"
        return "choose"


# -- decorator-friendly picker ------------------------------------------------


@dataclass
class Option:
    """One row in a :class:`Picker`, with a handler attached by decorator."""

    label: str
    description: str = ""
    value: str = ""
    tag: str = ""
    badge: str = ""
    group: str = ""
    disabled: bool = False
    handler: Callable[[Option], None] | None = field(default=None, repr=False, compare=False)


class Picker:
    """A decorator-friendly menu widget over :class:`_Menu`."""

    def __init__(
        self,
        title: str = "Menu",
        options: Sequence[Option] | None = None,
        *,
        selected: int = 0,
        filterable: bool = True,
        multi: bool = False,
        max_rows: int = MENU_MAX_ROWS,
        close_on_select: bool = True,
        type_hint: bool = False,
        dynamic: bool = False,
        refresh_on_open: bool = True,
    ) -> None:
        self.title = title
        self.options: list[Option] = list(options or [])
        self.filterable = filterable
        self.multi = multi
        self.max_rows = max_rows
        self.close_on_select = close_on_select
        self.type_hint = type_hint
        self.dynamic = dynamic
        self.refresh_on_open = refresh_on_open
        self.provider: Callable[[], Sequence[Option] | None] | None = None
        self.closed = False
        self._registered_options: list[Option] = []
        self._on_select: Callable[[Option], None] | None = None
        self._on_move: Callable[[Option | None], None] | None = None
        self._on_close: Callable[[], None] | None = None
        self._on_filter: Callable[[str, list[Option]], None] | None = None
        self._on_open: Callable[[], None] | None = None
        self._on_refresh: Callable[[list[Option]], None] | None = None
        self._option_by_item: dict[int, Option] = {}
        self._height = 0
        self._origin = (0, 0)
        self._menu = _Menu(
            noun=title, filterable=filterable, multi=multi, max_rows=max_rows, type_hint=type_hint
        )
        self._rebuild()
        self.selected = selected

    # -- decorators --------------------------------------------------------

    def option(
        self,
        label: str,
        description: str = "",
        *,
        value: str = "",
        tag: str = "",
        badge: str = "",
        group: str = "",
        disabled: bool = False,
    ) -> Callable[[Callable[[Option], None]], Callable[[Option], None]]:
        """Register one option and use the decorated function as its handler."""

        def decorate(fn: Callable[[Option], None]) -> Callable[[Option], None]:
            option = Option(
                label=label,
                description=description,
                value=value,
                tag=tag,
                badge=badge,
                group=group,
                disabled=disabled,
                handler=fn,
            )
            self._registered_options.append(option)
            self.options.append(option)
            self._rebuild()
            return fn

        return decorate

    def on_select(self, fn: Callable[[Option], None]) -> Callable[[Option], None]:
        self._on_select = fn
        return fn

    def on_move(self, fn: Callable[[Option | None], None]) -> Callable[[Option | None], None]:
        self._on_move = fn
        return fn

    def on_close(self, fn: Callable[[], None]) -> Callable[[], None]:
        self._on_close = fn
        return fn

    def on_filter(self, fn: Callable[[str, list[Option]], None]) -> Callable[..., None]:
        self._on_filter = fn
        return fn

    def on_open(self, fn: Callable[[], None]) -> Callable[[], None]:
        self._on_open = fn
        return fn

    def on_refresh(self, fn: Callable[[list[Option]], None]) -> Callable[[list[Option]], None]:
        self._on_refresh = fn
        return fn

    # -- menu state --------------------------------------------------------

    def _rebuild(self) -> None:
        previous = self._menu.current() if hasattr(self, "_menu") else None
        previous_key = previous.key() if previous is not None else None
        previous_selected = self._menu.selected if hasattr(self, "_menu") else 0
        previous_query = self._menu.query if hasattr(self, "_menu") else ""
        chosen = list(self._menu.chosen_keys) if hasattr(self, "_menu") else []
        groups: list[tuple[str, list[_MenuItem]]] = []
        group_index: dict[str, int] = {}
        by_item: dict[int, Option] = {}
        for option in self.options:
            if option.group not in group_index:
                group_index[option.group] = len(groups)
                groups.append((option.group, []))
            item = _MenuItem(
                label=option.label,
                detail=option.description,
                metadata=option.tag,
                value=option.value or option.label,
                badge=option.badge,
            )
            groups[group_index[option.group]][1].append(item)
            by_item[id(item)] = option
        if not groups:
            groups = [("", [])]
        self._menu = _Menu(
            groups=groups,
            selected=previous_selected,
            query=previous_query,
            noun=self.title,
            filterable=self.filterable,
            max_rows=self.max_rows,
            type_hint=self.type_hint,
            multi=self.multi,
            chosen_keys=chosen,
        )
        self._option_by_item = by_item
        if previous_key is not None:
            for index, item in enumerate(self._menu.filtered()):
                if item.key() == previous_key:
                    self._menu.selected = index
                    break

    @property
    def selected(self) -> int:
        return self._menu.selected

    @selected.setter
    def selected(self, index: int) -> None:
        visible = self._menu.filtered()
        self._menu.selected = max(0, min(int(index), len(visible) - 1)) if visible else 0

    @property
    def height(self) -> int:
        return self._height

    def _option_for_item(self, item: _MenuItem | None) -> Option | None:
        return self._option_by_item.get(id(item)) if item is not None else None

    def current(self) -> Option | None:
        return self._option_for_item(self._menu.current())

    def filtered(self) -> list[Option]:
        return [
            option
            for item in self._menu.filtered()
            if (option := self._option_for_item(item)) is not None
        ]

    def chosen(self) -> list[Option]:
        options = [
            self._option_for_item(item) for item in self._menu.items if self._menu.is_chosen(item)
        ]
        return [option for option in options if option is not None]

    def set_options(self, options: Sequence[Option]) -> None:
        anchor = self.current()
        anchor_key = (anchor.value or anchor.label) if anchor is not None else None
        self.options = list(options)
        self._rebuild()
        if anchor_key is not None:
            for index, option in enumerate(self.filtered()):
                if (option.value or option.label) == anchor_key:
                    self._menu.selected = index
                    break

    @property
    def query(self) -> str:
        return self._menu.query

    def set_query(self, query: str) -> None:
        if query == self._menu.query:
            return
        self._menu.set_query(query)
        if self._on_filter is not None:
            self._on_filter(query, self.filtered())

    def move(self, delta: int) -> bool:
        visible = self._menu.filtered()
        if not visible:
            return False
        count = len(visible)
        position = max(0, min(self._menu.selected, count - 1))
        start = position
        for _ in range(count):
            position = (position + delta) % count
            option = self._option_for_item(visible[position])
            if option is not None and not option.disabled:
                break
        else:
            return False
        moved = position != start
        self._menu.selected = position
        if moved:
            self._notify_move()
        return moved

    def _notify_move(self) -> None:
        if self._on_move is not None:
            self._on_move(self.current())

    def up(self) -> bool:
        return self.move(-1)

    def down(self) -> bool:
        return self.move(1)

    def choose(self, index: int | None = None) -> Option | None:
        if index is not None:
            self.selected = index
        option = self.current()
        if option is None or option.disabled:
            return None
        if self.multi:
            self.toggle()
            return option
        if option.handler is not None:
            option.handler(option)
        if self._on_select is not None:
            self._on_select(option)
        if self.close_on_select:
            self.close()
        return option

    def toggle(self, index: int | None = None) -> bool:
        if index is not None:
            self.selected = index
        option = self.current()
        if option is None or option.disabled:
            return False
        changed = self._menu.toggle()
        if option.handler is not None:
            option.handler(option)
        if self._on_select is not None:
            self._on_select(option)
        return changed

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._on_close is not None:
            self._on_close()

    def clear(self) -> None:
        self.options = []
        self._rebuild()

    def refresh(self) -> Picker:
        if self.provider is not None:
            fresh = self.provider()
            options = list(fresh or ()) + list(self._registered_options)
            self.set_options(options)
        if self._on_refresh is not None:
            self._on_refresh(list(self.options))
        return self

    def open(self) -> Picker:
        self.closed = False
        if self.dynamic and self.refresh_on_open:
            self.refresh()
        if self._on_open is not None:
            self._on_open()
        return self

    # -- input -------------------------------------------------------------

    def key(self, key: str) -> PickerResult | None:
        if key in ("esc", "ctrl+c"):
            self.close()
            return PickerResult.CLOSE
        if key == "up":
            return PickerResult.MOVED if self.move(-1) else None
        if key == "down":
            return PickerResult.MOVED if self.move(1) else None
        if key in ("enter", "right"):
            option = self.current()
            if option is None or option.disabled:
                return None
            if self.multi:
                self.toggle()
                return PickerResult.TOGGLE
            return PickerResult.CHOOSE if self.choose() is not None else None
        if self.multi and key == " ":
            option = self.current()
            if option is None or option.disabled:
                return None
            self.toggle()
            return PickerResult.TOGGLE
        if key == "backspace" and self.filterable:
            self.set_query(self._menu.query[:-1])
            return PickerResult.FILTER
        if len(key) == 1 and ord(key) >= 32 and self.filterable:
            self.set_query(self._menu.query + key)
            return PickerResult.FILTER
        return None

    def handle_mouse(
        self, event: MouseEvent | str, *, origin_row: int = 0, origin_col: int = 0
    ) -> PickerResult | None:
        before = self._menu.selected
        result = self._menu.handle_mouse(event, origin_row=origin_row, origin_col=origin_col)
        if result is None:
            return None
        option = self.current()
        if option is None or option.disabled:
            self._menu.selected = before
            return None
        if result == "moved":
            self._notify_move()
            return PickerResult.MOVED
        if result == "toggle":
            if option.handler is not None:
                option.handler(option)
            if self._on_select is not None:
                self._on_select(option)
            return PickerResult.TOGGLE
        if result == "choose":
            return PickerResult.CHOOSE if self.choose() is not None else None
        return None

    def mouse(self, event: MouseEvent | str) -> PickerResult | None:
        return self.handle_mouse(event, origin_row=self._origin[0], origin_col=self._origin[1])

    # -- painting ----------------------------------------------------------

    def render(self, cols: int) -> list[str]:
        rows = self._menu.render(cols)
        self._height = len(rows)
        return rows

    def _mouse_handler(self, row: int, col: int) -> Callable[[MouseEvent], bool]:
        def handler(event: MouseEvent) -> bool:
            self.handle_mouse(event, origin_row=row, origin_col=col)
            return True

        return handler

    def mount(self, router: MouseRouter, *, row: int, cols: int, col: int = 0) -> object:
        if self._height <= 0:
            self.render(cols)

        self._origin = (row, col)
        region = router.add(
            col, row, cols, self._height, self._mouse_handler(row, col), name=f"menu:{self.title}"
        )
        self._height = max(self._height, 1)
        return region


def picker(
    title: str = "Menu",
    *,
    filterable: bool = True,
    multi: bool = False,
    max_rows: int = MENU_MAX_ROWS,
    close_on_select: bool = True,
    type_hint: bool = False,
    dynamic: bool = False,
    refresh_on_open: bool = True,
) -> Callable[[Callable[[], Sequence[Option] | None]], Picker]:
    """Build a :class:`Picker` from a function returning initial options.

    With ``dynamic=True`` the decorated function becomes a provider, called by
    :meth:`Picker.open` (when ``refresh_on_open`` is set) and :meth:`Picker.refresh`.
    """

    def decorate(fn: Callable[[], Sequence[Option] | None]) -> Picker:
        widget = Picker(
            title=title,
            filterable=filterable,
            multi=multi,
            max_rows=max_rows,
            close_on_select=close_on_select,
            type_hint=type_hint,
            dynamic=dynamic,
            refresh_on_open=refresh_on_open,
        )
        if dynamic:
            widget.provider = fn
        else:
            result = fn()
            if result is not None:
                widget.set_options(list(result))
        return widget

    return decorate
