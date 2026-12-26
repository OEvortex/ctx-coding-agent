from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from ctx.agent.session import Session
from ctx.code.commands import CommandsMixin
from ctx.protocol.types import AssistantMessage, TextContent, UserMessage


class StubViewport:
    def __init__(self) -> None:
        self.cleared = 0

    def add(self, _block) -> None:
        pass

    def clear(self) -> None:
        self.cleared += 1


class StubStore:
    def __init__(self) -> None:
        self.captures = 0
        self.restored: list[dict[str, str]] = []

    def capture(self) -> str:
        self.captures += 1
        return f"tree-{self.captures}"

    def restore(self, files):
        self.restored.append(dict(files))
        return sorted(files)


def _app(session: Session | None) -> Any:
    app: Any = CommandsMixin()
    app.warnings = []
    app.cwd = "/tmp"
    app.runtime = SimpleNamespace(session=session) if session is not None else None
    app.viewport = StubViewport()
    app._input = ""
    app._cursor = 0
    app._history_idx = None
    app._is_running = False
    app._menu = None
    app._warn = lambda body, **_: app.warnings.append(body)
    return app


def _session_with_turn() -> Session:
    session = Session("undo-test", "/tmp", persist=False)
    session.append_message(UserMessage(content="edit a file"))
    session.append_message(AssistantMessage(content=[TextContent(text="done")]))
    session.append_snapshot("tree-start", "tree-end", ["a.py"])
    return session


@pytest.fixture
def snapshots_on(monkeypatch):
    monkeypatch.setattr("ctx.code.commands.snapshots_enabled", lambda: True)
    monkeypatch.setattr("ctx.code.commands.rewind.snapshots_enabled", lambda: True)


def test_undo_rewinds_the_branch_and_restores_the_prompt(monkeypatch, snapshots_on):
    session = _session_with_turn()
    store = StubStore()
    monkeypatch.setattr("ctx.code.commands.rewind.SnapshotStore.for_workspace", lambda cwd: store)
    app = _app(session)

    assert app.handle_slash("/undo") is True

    assert store.restored == [{"a.py": "tree-start"}]
    assert app._input == "edit a file"
    assert app._cursor == len("edit a file")
    assert app.viewport.cleared == 1
    assert all(
        getattr(getattr(e, "message", None), "role", None) != "user"
        for e in session.active_entries
    )


def test_redo_after_undo_returns_the_conversation(monkeypatch, snapshots_on):
    session = _session_with_turn()
    store = StubStore()
    monkeypatch.setattr("ctx.code.commands.rewind.SnapshotStore.for_workspace", lambda cwd: store)
    app = _app(session)
    app.handle_slash("/undo")
    app._input = ""

    app.handle_slash("/redo")

    assert store.restored[-1] == {"a.py": "tree-1"}
    assert any(
        getattr(getattr(e, "message", None), "role", None) == "user"
        for e in session.active_entries
    )


def test_redo_without_undo_keeps_the_input(monkeypatch, snapshots_on):
    session = _session_with_turn()
    monkeypatch.setattr(
        "ctx.code.commands.rewind.SnapshotStore.for_workspace", lambda cwd: StubStore()
    )
    app = _app(session)
    app._input = "draft"

    app.handle_slash("/redo")

    assert app._input == "draft"


def test_undo_is_unknown_when_snapshots_are_off(monkeypatch):
    session = _session_with_turn()
    store = StubStore()
    monkeypatch.setattr("ctx.code.commands.rewind.SnapshotStore.for_workspace", lambda cwd: store)
    monkeypatch.setattr("ctx.code.commands.snapshots_enabled", lambda: False)
    monkeypatch.setattr("ctx.code.commands.rewind.snapshots_enabled", lambda: False)
    app = _app(session)

    app.handle_slash("/undo")

    assert store.restored == []
    assert app.warnings == ["unknown command: /undo"]
    assert any(
        getattr(getattr(e, "message", None), "role", None) == "user"
        for e in session.active_entries
    )


def test_settings_has_experimental_snapshots_toggle(monkeypatch):
    from ctx.code.tui import footer

    monkeypatch.setattr("ctx.code.commands.settings.snapshots_enabled", lambda: False)
    selected: list[bool] = []
    monkeypatch.setattr(
        "ctx.code.commands.settings.set_snapshots_enabled",
        lambda enabled: selected.append(enabled),
    )
    app = _app(None)

    rows = app._settings_rows()
    experimental = next(row for row in rows if row.value == "experimental")
    assert experimental.detail == "snapshots off"

    app._handle_experimental_select(footer.MenuItem(label="snapshots", value="snapshots"))

    assert selected == [True]
    assert app._menu is not None
    assert app._menu["noun"] == "Experimental"
