"""The /login OAuth provider picker filters like the API-key provider menu."""

from __future__ import annotations

import asyncio
from typing import Any, cast

from ctx.code.app import VxApp, _graft_commands
from ctx.code.commands import CommandsMixin
from ctx.code.tui import footer


class StubTerminal:
    _fd = -1

    def __init__(self) -> None:
        self.writes: list[str] = []

    def size(self) -> tuple[int, int]:
        return 24, 80

    def write(self, data: str) -> None:
        self.writes.append(data)

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass


def make_app() -> VxApp:
    _graft_commands(VxApp, CommandsMixin)
    app = VxApp(cwd="/tmp", terminal=cast(Any, StubTerminal()))
    app._ready = asyncio.Event()
    app._ready.set()
    app._draw = lambda *args, **kwargs: None
    return app


def test_oauth_provider_menu_filters_as_you_type(monkeypatch):
    from ctx.code.commands import auth

    monkeypatch.setattr(
        auth,
        "_oauth_providers",
        lambda: [("github-copilot", "GitHub Copilot", False), ("codex", "OpenAI Codex", True)],
    )
    app = make_app()
    app._on_login_method(footer.MenuItem("OAuth", "browser login", value="oauth"))
    menu = app._menu
    assert menu is not None
    assert menu["filterable"] is True
    assert [item.value for item in app._menu_view()] == ["github-copilot", "codex"]

    app._menu["query"] = "codex"
    assert [item.value for item in app._menu_view()] == ["codex"]
