"""The decorator-friendly Picker and Option API."""

from __future__ import annotations

from typing import Any

from ctx.term import menu
from ctx.term.menu import Option, Picker, PickerResult
from ctx.term.mouse import MouseRouter


def _current_value(picker: Picker) -> str:
    current = picker.current()
    assert current is not None
    return current.value


def test_decorator_returns_options_and_renders():
    @menu.picker("Commands")
    def commands():
        return [
            Option("model", "choose the model", value="model", tag="Model"),
            Option("login", "sign in", value="login", tag="Account"),
        ]

    rows = commands.render(60)
    text = "\n".join(rows)
    assert "Commands" in text
    assert "model" in text and "choose the model" in text
    assert commands.height == len(rows)
    assert commands.current() is not None
    assert _current_value(commands) == "model"


def test_option_decorator_attaches_handler_and_select_callback():
    picked: list[str] = []
    selected: list[str] = []

    @menu.picker("Commands")
    def commands():
        return []

    @commands.option("model", "choose", value="model")
    def _(option: Option) -> None:
        picked.append(option.value)

    @commands.on_select
    def _(option: Option) -> None:
        selected.append(option.value)

    commands.render(60)
    assert _current_value(commands) == "model"
    assert commands.choose() is not None
    assert picked == ["model"]
    assert selected == ["model"]
    assert commands.closed


def test_keyboard_navigation_calls_move_and_filter():
    moved: list[str | None] = []
    filtered: list[tuple[str, list[Option]]] = []

    @menu.picker("Commands", filterable=True)
    def commands():
        return [Option("alpha", "first", value="a"), Option("beta", "second", value="b")]

    @commands.on_move
    def _(option: Option | None) -> None:
        moved.append(option.value if option else None)

    @commands.on_filter
    def _(query: str, options: list[Option]) -> None:
        filtered.append((query, options))

    result = commands.key("down")
    assert result is PickerResult.MOVED
    assert result == "moved"
    assert _current_value(commands) == "b"
    assert moved == ["b"]
    assert commands.key("b") == "filter"
    assert filtered == [("b", [commands.current()])]
    assert commands.key("backspace") == "filter"


def test_disabled_options_are_skipped_by_move_and_click():
    picked: list[str] = []

    @menu.picker("Commands", multi=False)
    def commands():
        return [
            Option("one", value="1"),
            Option("two", value="2", disabled=True),
            Option("three", value="3"),
        ]

    @commands.on_select
    def _(option: Option) -> None:
        picked.append(option.value)

    commands.render(60)
    assert commands.key("down") == "moved"
    assert _current_value(commands) == "3"
    assert commands.key("down") == "moved"
    assert _current_value(commands) == "1"
    commands.selected = 1
    assert commands.choose() is None
    assert picked == []


def test_multi_select_toggles_from_keyboard_and_mouse():
    @menu.picker("Items", multi=True)
    def items():
        return [Option("one", value="1"), Option("two", value="2")]

    items.render(60)
    assert items.key(" ") == "toggle"
    assert [option.value for option in items.chosen()] == ["1"]
    assert items.key("down") == "moved"
    assert items.key(" ") == "toggle"
    assert [option.value for option in items.chosen()] == ["1", "2"]


def test_render_with_router_handles_mouse_click_and_wheel():
    picked: list[str] = []

    @menu.picker("Commands")
    def commands():
        return [
            Option("one", "first", value="1"),
            Option("two", "second", value="2"),
            Option("three", "third", value="3"),
        ]

    @commands.on_select
    def _(option: Option) -> None:
        picked.append(option.value)

    router = MouseRouter()
    rows = commands.render(60)
    commands.mount(router, row=10, cols=60)
    assert commands.height == len(rows)
    assert router.dispatch("mouse:wheeldown:4:12") is True
    assert _current_value(commands) == "2"
    assert router.dispatch("mouse:left:4:15") is True
    assert picked == ["3"]
    assert commands.closed


def test_groups_keep_group_headers_non_selectable():
    @menu.picker("Commands")
    def commands():
        return [Option("one", group="Models", value="1"), Option("two", group="Skills", value="2")]

    rows = commands.render(60)
    text = "\n".join(rows)
    assert "Models" in text and "Skills" in text
    commands.selected = 0
    assert commands.move(1) is True
    assert _current_value(commands) == "2"


def test_clear_and_set_options_keep_menu_usable():
    picker = Picker("Items", [Option("one", value="1")])
    picker.render(60)
    picker.clear()
    assert picker.render(60) == []
    picker.set_options([Option("two", value="2")])
    assert _current_value(picker) == "2"


def test_dynamic_picker_refreshes_on_open_and_preserves_selection():
    state: dict[str, Any] = {"calls": 0, "versions": [1, 2]}

    @menu.picker("Models", dynamic=True)
    def models():
        state["calls"] += 1
        version = state["versions"][min(state["calls"] - 1, 1)]
        return [Option("new", value="new"), Option(f"model-{version}", value="model")]

    assert state["calls"] == 0
    models.open()
    assert state["calls"] == 1
    models.selected = 1
    assert _current_value(models) == "model"
    models.refresh()
    assert state["calls"] == 2
    assert [option.value for option in models.filtered()] == ["new", "model"]
    assert _current_value(models) == "model"


def test_dynamic_picker_without_refresh_on_open_waits_for_refresh():
    calls = {"count": 0}

    @menu.picker("Models", dynamic=True, refresh_on_open=False)
    def models():
        calls["count"] += 1
        return [Option("one", value="1")]

    models.open()
    assert calls["count"] == 0
    models.refresh()
    assert calls["count"] == 1
    assert _current_value(models) == "1"


def test_dynamic_picker_callbacks_and_registered_options():
    events: list[str] = []

    @menu.picker("Models", dynamic=True)
    def models():
        return [Option("one", value="1")]

    @models.on_open
    def _() -> None:
        events.append("open")

    @models.on_refresh
    def _(options: list[Option]) -> None:
        events.append(f"refresh:{len(options)}")

    @models.option("static", value="static")
    def _(option: Option) -> None:
        events.append(f"select:{option.value}")

    models.open()
    assert [option.value for option in models.filtered()] == ["1", "static"]
    assert events == ["refresh:2", "open"] or events == ["refresh:1", "open"]
    models.close()
    models.open()
    assert models.closed is False
