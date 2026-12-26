"""Rewind: /undo takes back the last prompt and its file changes, /redo restores them."""

from __future__ import annotations

from ctx.agent.session.entries import MessageEntry, RevertEntry
from ctx.agent.session.rewind import message_text, redo, stage_undo
from ctx.code.commands.base import CommandSupport
from ctx.git.snapshots import SnapshotStore, snapshots_enabled


class RewindCommands(CommandSupport):
    def _rewind_store(self) -> SnapshotStore:
        return SnapshotStore.for_workspace(self.cwd)

    def _redraw_conversation(self) -> None:
        self.viewport.clear()
        self._welcome()
        self._render_session_history()
        self._refresh_stats(force=True)

    def _restore_composer(self, text: str) -> None:
        self._input = text
        self._cursor = len(text)
        self._history_idx = None

    def _handle_undo_command(self) -> None:
        rt = self.runtime
        session = rt.session if rt is not None else None
        if session is None:
            self._warn("no active session to undo")
            return
        if not self._require_idle("undo"):
            return
        if not snapshots_enabled():
            self._warn("snapshots are off — turn them on in /settings → experimental")
            return
        try:
            plan = stage_undo(session, self._rewind_store())
        except Exception as exc:  # noqa: BLE001
            self._fail(f"undo failed: {exc}")
            return
        if plan is None:
            self._warn("nothing to undo")
            return
        self._redraw_conversation()
        self._restore_composer(plan.prompt)
        if plan.files:
            count = len(plan.files)
            files = ", ".join(sorted(plan.files)[:5])
            more = f" (+{count - 5})" if count > 5 else ""
            self._ok(f"rewound — restored {files}{more}", topic="rewind")
        else:
            self._ok("rewound — the prompt is back in the composer", topic="rewind")

    def _handle_redo_command(self) -> None:
        rt = self.runtime
        session = rt.session if rt is not None else None
        if session is None:
            self._warn("no active session to redo")
            return
        if not self._require_idle("redo"):
            return
        if not snapshots_enabled():
            self._warn("snapshots are off — turn them on in /settings → experimental")
            return
        try:
            reverted = redo(session, self._rewind_store())
        except Exception as exc:  # noqa: BLE001
            self._fail(f"redo failed: {exc}")
            return
        if not isinstance(reverted, RevertEntry):
            self._warn("nothing to redo")
            return
        target = session.get_entry(reverted.target_id)
        prompt = message_text(target.message) if isinstance(target, MessageEntry) else None
        if prompt is not None and self._input == prompt:
            self._input = ""
            self._cursor = 0
        self._redraw_conversation()
        self._ok("redone", topic="rewind")
