"""``/share``: publish redacted sessions to a Hugging Face dataset.

The engine lives in ``ctx.code.tools.share``. This mixin owns the command
surface: a picker of the six actions, then the one-line prompt each action
needs. Nothing here reimplements the pipeline -- every action calls the same
function a script would.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Any

from ctx.code.commands.base import CommandSupport
from ctx.code.tui import blocks, footer

SHARE_USAGE = "usage: /share [init|collect|review|list|upload|reject|grep]"
SHARE_NOTICE_TOPIC = "share"

#: The picker's rows: value, label, and the one-line description.
SHARE_ACTIONS: tuple[tuple[str, str, str], ...] = (
    ("collect", "Collect", "redact, scan and review changed sessions"),
    ("list", "List", "show the sessions and whether they are uploadable"),
    ("upload", "Upload", "push the approved sessions to the dataset"),
    ("review", "Review", "re-run the LLM review on redacted sessions"),
    ("reject", "Reject", "mark a session as never uploadable"),
    ("grep", "Grep", "search only the uploadable sessions"),
    ("init", "Init", "create the workspace and bind it to a dataset repo"),
)

#: Actions that need a line of text before they can run.
SHARE_PROMPTS: dict[str, str] = {
    "reject": "session file to reject",
    "grep": "pattern to search for",
    "init": "dataset repo (user/name)",
}


def parse_share_args(raw: str) -> tuple[str, str]:
    """``(action, rest)``; an empty action means "open the picker"."""
    parts = raw.strip().split(None, 1)
    if not parts:
        return "", ""
    return parts[0].lower(), parts[1].strip() if len(parts) > 1 else ""


class ShareCommands(CommandSupport):
    def _handle_share_command(self, args: str) -> None:
        action, rest = parse_share_args(args)
        if not action:
            self._open_share_menu()
            return
        if action not in {value for value, _label, _detail in SHARE_ACTIONS}:
            self._warn(SHARE_USAGE)
            return
        if action in SHARE_PROMPTS and not rest:
            self._prompt_input(
                SHARE_PROMPTS[action],
                lambda text, chosen=action: self._run_share_action(chosen, text),
            )
            return
        self._run_share_action(action, rest)

    def _open_share_menu(self) -> None:
        items = [
            footer.MenuItem(label=label, detail=detail, value=value)
            for value, label, detail in SHARE_ACTIONS
        ]
        self._open_menu(
            items, noun="Share", on_select=lambda item: self._on_share_pick(item.value or "")
        )

    def _on_share_pick(self, action: str) -> None:
        if not action:
            return
        if action in SHARE_PROMPTS:
            self._prompt_input(
                SHARE_PROMPTS[action],
                lambda text, chosen=action: self._run_share_action(chosen, text),
            )
            return
        self._run_share_action(action, "")

    def _run_share_action(self, action: str, arg: str) -> None:
        if action == "list":
            self._share_list()
            return
        if action == "reject":
            self._share_reject(arg)
            return
        if action == "grep":
            self._share_grep(arg)
            return
        if action == "init":
            self._share_init(arg)
            return
        if not self._require_idle(f"share {action}"):
            return
        self._spawn(self._share_async(action))

    # -- synchronous actions ---------------------------------------------

    def _share_service(self) -> Any:
        """The mounted service, or ``None`` when the plugin row is not composed."""
        rt = self.runtime
        context = getattr(rt, "plugin_ctx", None) if rt is not None else None
        service = context.get("share") if context is not None else None
        if service is None:
            self._warn(
                "/share: the share plugin is not loaded — add the `share` row to your profile",
                topic=SHARE_NOTICE_TOPIC,
            )
        return service

    def _share_list(self) -> None:
        service = self._share_service()
        if service is None:
            return
        try:
            rows = service.list()
        except Exception as exc:  # noqa: BLE001 - a broken command must not kill the app
            self._fail(f"/share list failed: {exc}", topic=SHARE_NOTICE_TOPIC)
            return
        if not rows:
            self._notice(
                "no sessions in the workspace yet — run /share collect", topic=SHARE_NOTICE_TOPIC
            )
            return
        sections: list[tuple[str, list[tuple[str, str]]]] = [
            (
                "Sessions",
                [
                    (
                        f"{'✓' if row['uploadable'] else '·'} {row['file']}",
                        f"{row['shareable']} · {row['about_project']} · {row['entries']} entries",
                    )
                    for row in rows
                ],
            )
        ]
        uploadable = sum(1 for row in rows if row["uploadable"])
        self._report(
            "Share workspace",
            sections,
            detail=f"{uploadable} of {len(rows)} session(s) uploadable",
        )

    def _share_reject(self, target: str) -> None:
        service = self._share_service()
        if service is None:
            return
        if not target.strip():
            self._warn("usage: /share reject <session.jsonl>", topic=SHARE_NOTICE_TOPIC)
            return
        try:
            name = service.reject(target.strip())
        except Exception as exc:  # noqa: BLE001
            self._fail(f"/share reject failed: {exc}", topic=SHARE_NOTICE_TOPIC)
            return
        self._ok(f"rejected {name} — it will never be uploaded", topic=SHARE_NOTICE_TOPIC)

    def _share_grep(self, pattern: str) -> None:
        service = self._share_service()
        if service is None:
            return
        if not pattern.strip():
            self._warn("usage: /share grep <pattern>", topic=SHARE_NOTICE_TOPIC)
            return
        try:
            hits = service.grep(pattern.strip())
        except Exception as exc:  # noqa: BLE001
            self._fail(f"/share grep failed: {exc}", topic=SHARE_NOTICE_TOPIC)
            return
        if not hits:
            self._notice(
                f"no matches in the uploadable set for {pattern!r}", topic=SHARE_NOTICE_TOPIC
            )
            return
        sections: list[tuple[str, list[tuple[str, str]]]] = [
            ("Matches", [(f"{name}:{line}", text) for name, line, text in hits[:50]])
        ]
        self._report("Share grep", sections, detail=f"{len(hits)} match(es)")

    def _share_init(self, repo: str) -> None:
        service = self._share_service()
        if service is None:
            return
        if not repo.strip():
            self._warn("usage: /share init <user/dataset>", topic=SHARE_NOTICE_TOPIC)
            return
        try:
            config = service.init(cwd=self.cwd, repo=repo.strip())
        except Exception as exc:  # noqa: BLE001
            self._fail(f"/share init failed: {exc}", topic=SHARE_NOTICE_TOPIC)
            return
        self._ok(f"workspace bound to {config.repo} for {config.cwd}", topic=SHARE_NOTICE_TOPIC)

    # -- long-running actions --------------------------------------------

    async def _share_async(self, action: str) -> None:
        service = self._share_service()
        if service is None:
            return
        rt = self.runtime
        live = {
            "provider_obj": getattr(rt, "provider", None) if rt is not None else None,
            "provider": getattr(rt, "model_provider", "") or "",
            "model": getattr(rt, "model", "") or "",
            "thinking": getattr(rt, "thinking_level", "") or "",
        }
        self._activity = f"share {action}…"
        progress: Any = None

        def on_progress(text: str) -> None:
            nonlocal progress
            self._activity = text
            if progress is None:
                progress = blocks.Notice(topic=SHARE_NOTICE_TOPIC, body=text, tone="information")
                self.viewport.add(progress)
            else:
                progress.body = text
            self.viewport.touch()
            self._draw()

        try:
            if action == "collect":
                stats = await service.collect(**live, on_progress=on_progress)
                self._report("Share collect", [("Result", [(line, "") for line in stats.lines()])])
            elif action == "review":
                ran = await service.review(**live, on_progress=on_progress)
                self._ok(f"reviewed {ran} session(s)", topic=SHARE_NOTICE_TOPIC)
            elif action == "upload":
                summary = await asyncio.to_thread(service.upload)
                self._report(
                    "Share upload", [("Result", [(line, "") for line in summary.splitlines()])]
                )
        except Exception as exc:  # noqa: BLE001 - a broken command must not kill the app
            self._fail(f"/share {action} failed: {exc}", topic=SHARE_NOTICE_TOPIC)
        finally:
            if progress is not None:
                with suppress(Exception):
                    self.viewport.remove(progress)
                self.viewport.touch()
                self._draw()
            self._activity = ""


__all__ = ["SHARE_ACTIONS", "SHARE_PROMPTS", "SHARE_USAGE", "ShareCommands", "parse_share_args"]
