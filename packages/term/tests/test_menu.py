"""The neutral picker menu: window scrolling, headers, rows and filtering."""

from __future__ import annotations

from ctx.term import ansi
from ctx.term.menu import _header as header
from ctx.term.menu import _hint as hint
from ctx.term.menu import _list_rows as list_rows
from ctx.term.menu import _Menu as Menu
from ctx.term.menu import _MenuItem as MenuItem
from ctx.term.menu import _rows as rows
from ctx.term.menu import _window as window


def plain(text: str) -> str:
    return ansi.strip_ansi(text)


def current(menu: Menu) -> MenuItem:
    """The item under the cursor, for the menus here that are never empty."""
    item = menu.current()
    assert item is not None
    return item


def _items(count: int = 3) -> list[MenuItem]:
    return [MenuItem(f"item-{i}", f"detail {i}", f"meta-{i}", f"v{i}") for i in range(count)]


class TestWindow:
    def test_small_list_no_scroll(self):
        assert window(3, 0, 6) == (0, 3)

    def test_selected_scrolls(self):
        start, end = window(20, 15, 6)
        assert start <= 15 < end
        assert end - start == 6

    def test_end_clamped(self):
        _start, end = window(20, 19, 6)
        assert end == 20


class TestHeader:
    def test_count_and_type_hint(self):
        text = plain(header(noun="Commands", count=3, start=0, end=3, cols=40, type_hint=True))
        assert text.startswith("Commands 3")
        assert "type to filter" in text

    def test_range_when_scrolled(self):
        text = plain(header(noun="Commands", count=20, start=6, end=12, cols=40))
        assert text.rstrip().endswith("7\u201312")

    def test_no_type_hint_when_not_requested(self):
        text = plain(header(noun="Commands", count=3, start=0, end=3, cols=40))
        assert "type to filter" not in text


class TestRows:
    def test_header_blank_then_items(self):
        out = rows(cols=60, items=_items(2), selected=0)
        assert len(out) == 2 + 2
        assert plain(out[1]) == ""
        assert any("item-0" in plain(row) for row in out[2:])

    def test_empty_list(self):
        assert rows(cols=60, items=[], selected=0) == []

    def test_rows_clip_to_width(self):
        out = rows(cols=20, items=_items(2), selected=0)
        assert all(ansi.width(row) <= 20 for row in out)

    def test_window_keeps_the_row_budget(self):
        out = rows(cols=80, items=_items(20), selected=10, max_rows=6)
        assert len(out) == 2 + 6

    def test_noun_renders(self):
        out = rows(cols=60, items=_items(2), selected=0, noun="Models")
        assert plain(out[0]).startswith("Models 2")


class TestHint:
    def test_widest_that_fits(self):
        variants = ("↑↓ navigate     enter use     esc close", "↑↓ move  enter  esc")
        assert "navigate" in plain(hint(cols=80, variants=variants))
        narrow = plain(hint(cols=12, variants=variants))
        assert narrow.startswith("↑↓ move")
        assert ansi.width(narrow) <= 12

    def test_empty_variants(self):
        assert plain(hint(cols=20, variants=())) == ""


class TestMenuState:
    def test_move_clamps(self):
        m = Menu(items=_items(3))
        assert m.move(-1) is False
        assert m.down() is True and m.selected == 1
        m.selected = 2
        assert m.down() is False

    def test_current_selected(self):
        m = Menu(items=_items(3))
        current = m.current()
        assert current is not None and current.value == "v0"

    def test_filter_narrows_and_resets_selection(self):
        m = Menu(items=_items(10), selected=5)
        m.set_query("item-7")
        visible = m.filtered()
        assert len(visible) == 1 and visible[0].value == "v7"
        assert m.selected == 0
        assert m.current() is visible[0]

    def test_filter_not_applied_when_not_filterable(self):
        m = Menu(items=_items(10), filterable=False)
        m.set_query("item-7")
        assert len(m.filtered()) == 10

    def test_render_empty(self):
        assert Menu(items=[]).render(60) == []

    def test_render_uses_query_in_noun(self):
        m = Menu(items=_items(3))
        m.set_query("item-1")
        out = m.render(60)
        assert out and "item-1" in plain(out[0])


def _groups() -> tuple[list[tuple[str, list[MenuItem]]], list[MenuItem], list[MenuItem]]:
    models = [
        MenuItem("gpt-5.1", "frontier", "OpenAI", "gpt"),
        MenuItem("opus", "long form", "", "opus"),
    ]
    skills = [
        MenuItem("python-tests", "run pytest", "local", "py"),
        MenuItem("docs", "write docs", "", "docs"),
    ]
    return [("Models", models), ("Skills", skills)], models, skills


class TestGroups:
    def test_headers_appear_once_per_group_and_before_its_items(self):
        m = Menu(groups=_groups()[0])
        out = [plain(row) for row in m.render(60)]
        assert [
            name for name in ("Models", "Skills") if any(row.strip() == name for row in out)
        ] == ["Models", "Skills"]
        assert out[2].strip() == "Models"
        assert "gpt-5.1" in out[3]

    def test_cursor_never_lands_on_a_header(self):
        m = Menu(groups=_groups()[0])
        seen = []
        for _ in range(3):
            m.down()
            seen.append(current(m).label)
        assert seen == ["opus", "python-tests", "docs"]

    def test_down_past_a_header_and_back_up(self):
        m = Menu(groups=_groups()[0])
        m.selected = 1  # last item of the first group
        assert m.down() is True
        assert current(m).label == "python-tests"
        assert m.selected == 2
        assert m.up() is True
        assert current(m).label == "opus"

    def test_header_is_pulled_in_with_its_first_item(self):
        last = MenuItem("last")
        entries = (
            [("A", None)] + [(None, item) for item in _items(3)] + [("B", None), (None, last)]
        )
        out = [
            plain(row).strip()
            for row in list_rows(cols=40, entries=entries, selected=last, max_rows=2)
        ]
        assert out[2:] == ["B", "last"]

    def test_group_header_clips_to_the_width(self):
        long_name = "A group name far too long for the column"
        m = Menu(groups=[(long_name, _items(2))])
        out = m.render(24)
        assert all(ansi.width(row) <= 24 for row in out)
        assert "\u2026" in plain(out[2])

    def test_ungrouped_menu_has_no_headers(self):
        out = [plain(row) for row in Menu(items=_items(2)).render(60)]
        assert len(out) == 4
        assert out[2].lstrip().startswith("item-0")


class TestMultiSelect:
    def test_toggle_across_groups(self):
        m = Menu(groups=_groups()[0], multi=True)
        assert m.toggle() is True
        assert m.chosen() == ("gpt",)
        m.selected = 2
        assert m.toggle() is True
        assert m.chosen() == ("gpt", "py")

    def test_toggle_off(self):
        m = Menu(groups=_groups()[0], multi=True)
        m.toggle(0)
        assert m.toggle(0) is False
        assert m.chosen() == ()

    def test_chosen_marks_render_in_the_badge_column(self):
        m = Menu(groups=_groups()[0], multi=True)
        m.toggle(0)
        out = [plain(row) for row in m.render(60)]
        assert "✓ gpt-5.1" in out[3]

    def test_chosen_survives_a_refresh(self):
        m = Menu(groups=_groups()[0], multi=True)
        m.toggle(0)
        models, skills = _groups()[1:]
        m.set_items([models[0]], groups=[("Models", [models[0]]), ("Skills", [])])
        m.set_items([*models, *skills], groups=[("Models", models), ("Skills", skills)])
        assert m.chosen() == ("gpt",)
        assert "✓" in plain(m.render(60)[3])

    def test_a_dropped_item_leaves_the_chosen_set(self):
        m = Menu(groups=_groups()[0], multi=True)
        m.toggle(0)
        m.set_items([], groups=[("Models", [])])
        assert m.chosen() == ()


class TestBadgesAndHints:
    def test_badge_sits_in_front_of_the_label(self):
        m = Menu(items=[MenuItem("name", "d", "", badge="◈")])
        out = [plain(row) for row in m.render(40)]
        assert out[2].startswith("  ◈ name")

    def test_hint_takes_the_right_column_over_metadata(self):
        item = MenuItem("name", "", "meta", "v", hint="hint")
        out = [plain(row) for row in Menu(items=[item]).render(60)]
        assert "hint" in out[2]
        assert "meta" not in out[2]

    def test_rows_are_exactly_the_width(self):
        m = Menu(groups=_groups()[0], multi=True)
        for cols in (20, 33, 60):
            assert all(ansi.width(row) == cols for row in m.render(cols) if row)


class TestRefresh:
    def test_update_keeps_the_cursor(self):
        m = Menu(groups=_groups()[0])
        m.selected = 2
        assert m.update("py", "pytest", detail="run the suite") is True
        assert current(m).label == "pytest"
        assert current(m).detail == "run the suite"

    def test_update_unknown_key(self):
        assert Menu(items=_items(2)).update("nope", "x") is False

    def test_set_items_keeps_the_cursor_by_key(self):
        m = Menu(groups=_groups()[0])
        m.selected = 2
        models = [MenuItem("gpt-5.1", "frontier", "OpenAI", "gpt")]
        skills = [
            MenuItem("brand-new", "fresh", "", "new"),
            MenuItem("python-tests", "run pytest", "local", "py"),
        ]
        m.set_items(models + skills, groups=[("Models", models), ("Skills", skills)])
        assert current(m).value == "py"
        assert m.selected == 2

    def test_set_items_without_groups_keeps_sections(self):
        m = Menu(groups=_groups()[0])
        first, second = _groups()[1], _groups()[2]
        m.set_items([*first, *second, MenuItem("extra", "", "", "extra")])
        groups = m.groups
        assert groups is not None
        assert [name for name, members in groups if members] == ["Models", "Skills"]
        assert groups[-1][1][-1].value == "extra"


class TestFiltering:
    def test_shrinking_then_restoring_keeps_the_item(self):
        m = Menu(items=_items(10), filterable=True)
        m.selected = 7
        m.set_query("item-7")
        assert [item.value for item in m.filtered()] == ["v7"]
        assert current(m).value == "v7"
        m.set_query("")
        assert current(m).value == "v7"
        assert m.selected == 7

    def test_filtering_inside_groups_keeps_group_order(self):
        m = Menu(groups=_groups()[0])
        m.set_query("doc")
        assert [item.value for item in m.filtered()] == ["docs"]
        assert [name for name, item in m.entries() if item is None] == ["Skills"]


class TestCJK:
    def test_wide_labels_keep_the_description_column_aligned(self):
        items = [MenuItem("模型调试", "描述", "", "a"), MenuItem("ascii-name", "desc", "", "b")]
        out = [plain(row) for row in rows(cols=40, items=items, selected=0)]
        first = ansi.width(out[2][: out[2].index("描述")])
        second = ansi.width(out[3][: out[3].index("desc")])
        assert first == second

    def test_wide_group_header_and_labels_fit_the_width(self):
        m = Menu(groups=[("分组", [MenuItem("模型调试", "描述中文", "", "a")])])
        assert all(ansi.width(row) <= 24 for row in m.render(24))


class TestMouse:
    def test_click_selects_a_row(self):
        m = Menu(items=_items(3))
        m.render(60)
        assert m.hit_row(0) is None
        assert m.hit_row(2) == 0
        assert m.hit_row(3) == 1
        assert m.handle_mouse("mouse:left:4:4") == "choose"
        assert m.selected == 1

    def test_click_uses_screen_origin(self):
        m = Menu(items=_items(3))
        m.render(60)
        assert m.handle_mouse("mouse:left:7:14", origin_row=10, origin_col=2) == "choose"
        assert m.selected == 1

    def test_click_outside_the_menu_columns_is_ignored(self):
        m = Menu(items=_items(3))
        m.render(20)
        assert m.handle_mouse("mouse:left:25:3") is None
        assert m.selected == 0

    def test_wheel_moves_the_cursor(self):
        m = Menu(items=_items(3))
        m.render(60)
        assert m.handle_mouse("mouse:wheeldown:4:1") == "moved"
        assert m.selected == 1
        assert m.handle_mouse("mouse:wheelup:4:1") == "moved"
        assert m.selected == 0
        assert m.handle_mouse("mouse:wheelup:4:1") is None

    def test_click_on_group_header_does_nothing(self):
        m = Menu(groups=_groups()[0])
        rows_out = m.render(70)
        header_row = next(index for index, row in enumerate(rows_out) if "Models" in plain(row))
        assert m.hit_row(header_row) is None
        assert m.handle_mouse(f"mouse:left:4:{header_row + 1}") is None

    def test_multi_select_click_toggles_the_row(self):
        m = Menu(items=_items(3), multi=True)
        m.render(60)
        assert m.handle_mouse("mouse:left:4:4") == "toggle"
        assert m.chosen() == ("v1",)
        assert m.handle_mouse("mouse:left:4:4") == "toggle"
        assert m.chosen() == ()
