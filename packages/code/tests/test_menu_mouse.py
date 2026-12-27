"""Pointer input inside the code TUI pickers, through term.Menu."""

import asyncio
from typing import Any, cast

from ctx.code.app import VxApp, _graft_commands
from ctx.code.commands import CommandsMixin
from ctx.code.tui import blocks, footer
from ctx.term import ansi
from ctx.term.menu import MenuItem


class StubTerminal:
    _fd = -1

    def __init__(self) -> None:
        self.cols, self.rows = 100, 26

    def size(self) -> tuple[int, int]:
        return self.rows, self.cols

    def write(self, data: str) -> None:
        pass

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass


def make_app() -> VxApp:
    _graft_commands(VxApp, CommandsMixin)
    app = VxApp(cwd="/tmp", terminal=cast(Any, StubTerminal()))
    app._ready = asyncio.Event()
    app._ready.set()
    return app


def _row_of(app: VxApp, text: str) -> int:
    for index, row in enumerate(app._frame):
        if text in ansi.strip_ansi(row):
            return index
    raise AssertionError(f"{text!r} not in frame")


def test_clicking_a_picker_row_chooses_it():
    app = make_app()
    picked: list[str] = []
    items = [MenuItem("one"), MenuItem("two"), MenuItem("three")]
    app._menu = {
        "kind": "choice",
        "items": items,
        "selected": 0,
        "noun": "Items",
        "filterable": False,
        "query": "",
        "on_select": lambda item: picked.append(item.value or item.label),
    }
    app._draw(force=True)
    app._mouse_key(f"mouse:left:10:{_row_of(app, 'two') + 1}")

    assert picked == ["two"]
    assert app._menu is None


def test_wheel_moves_the_picker_highlight():
    app = make_app()
    app._menu = {
        "kind": "choice",
        "items": [MenuItem("one"), MenuItem("two")],
        "selected": 0,
        "noun": "Items",
        "filterable": False,
        "query": "",
    }
    app._draw(force=True)
    menu_y = _row_of(app, "one") + 1
    app._mouse_key(f"mouse:wheeldown:10:{menu_y}")
    assert app._menu is not None
    assert app._menu["selected"] == 1
    app._mouse_key(f"mouse:wheelup:10:{menu_y}")
    assert app._menu is not None
    assert app._menu["selected"] == 0


def test_clicking_a_model_picker_row_selects_that_model():
    app = make_app()
    picked: list[str] = []
    items = [
        MenuItem("claude-x", "", "", "anthropic::claude-x"),
        MenuItem("gpt-y", "", "", "openai::gpt-y"),
    ]
    app._menu = {
        "kind": "model",
        "items": items,
        "selected": 0,
        "noun": "Models",
        "type_hint": False,
        "filterable": False,
        "query": "",
        "efforts": {},
        "on_select": lambda item: picked.append(item.value or ""),
    }
    app._draw(force=True)
    app._mouse_key(f"mouse:left:10:{_row_of(app, 'gpt-y') + 1}")

    assert picked == ["openai::gpt-y"]
    assert app._menu is None


def test_clicking_a_mode_picker_row_switches_mode(monkeypatch):
    app = make_app()

    class Perm:
        mode = "ask"

        def __init__(self) -> None:
            self.modes: list[str] = []

        def set_mode(self, mode: str) -> None:
            self.mode = mode
            self.modes.append(mode)

    perm = Perm()
    monkeypatch.setattr("ctx.code.commands.settings._sync_mode_to_config", lambda mode: None)
    modes = [MenuItem("Ask", "", "", "ask"), MenuItem("Auto", "", "", "auto")]
    view = footer.ModePickerView(modes=modes, selected=0, current_mode="ask")
    app._menu = {"kind": "mode", "view": view, "selected": 0, "perm_runtime": perm}
    app._draw(force=True)
    app._mouse_key(f"mouse:left:10:{_row_of(app, 'Auto') + 1}")

    assert perm.mode == "auto"
    assert app._menu is None


class StubBlock(blocks.Block):
    def __init__(self, text: str) -> None:
        self.text = text

    def rows(self, width: int) -> list[str]:
        return [self.text]


def _open_menu(app: VxApp) -> None:
    app._menu = {
        "kind": "choice",
        "items": [MenuItem("one"), MenuItem("two")],
        "selected": 0,
        "noun": "Items",
        "filterable": False,
        "query": "",
    }


def test_wheel_over_transcript_scrolls_even_when_menu_is_open():
    app = make_app()
    for index in range(40):
        app.viewport.add(StubBlock(f"row{index}"))
    _open_menu(app)
    app._draw(force=True)
    app._mouse_key("mouse:wheelup:10:1")
    assert app.viewport.scroll > 0
    assert app._menu is not None
    assert app._menu["selected"] == 0


def test_clicking_transcript_link_works_when_menu_is_open():
    app = make_app()
    opened: list[str] = []
    app._open_link = lambda uri: opened.append(uri)
    app.viewport.add(StubBlock(ansi.osc8("https://example.com", "docs")))
    _open_menu(app)
    app._draw(force=True)
    row = _row_of(app, "docs")
    col = ansi.strip_ansi(app._frame[row]).index("docs") + 1
    app._mouse_key(f"mouse:left:{col}:{row + 1}")
    assert opened == ["https://example.com"]
    assert app._menu is not None
