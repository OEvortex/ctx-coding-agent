"""``/share``: publish redacted sessions to a Hugging Face dataset.

The engine lives in ``ctx.code.tools.share``. This mixin owns the command
surface: a picker of the six actions, then the one-line prompt each action
needs. Nothing here reimplements the pipeline -- every action calls the same
function a script would.
"""

from __future__ import annotations

import asyncio
import time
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
            items,
            noun="Share",
            on_select=lambda item: self._on_share_pick(item.value or ""),
            filterable=True,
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
        items: list[tuple[str, str, str]] = []
        for row in rows:
            mark = "✓" if row["uploadable"] else "○"
            tone = "ok" if row["uploadable"] else ("warn" if row["shareable"] != "yes" else "dim")
            items.append(
                (
                    f"{mark} {row['file']}",
                    f"{row['shareable']} · {row['about_project']} · {row['entries']} entries",
                    tone,
                )
            )
        uploadable = sum(1 for row in rows if row["uploadable"])
        self._share_card(
            "share · sessions",
            subtitle=f"{uploadable}/{len(rows)} uploadable",
            items=items,
            foot=f"{uploadable} of {len(rows)} session(s) uploadable",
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
        items = [(f"{name}:{line}", text, "") for name, line, text in hits[:50]]
        self._share_card(
            "share · grep", subtitle=f"{len(hits)} match(es)", items=items, foot=pattern
        )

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

    def _share_card(
        self, title: str, *, subtitle: str = "", items: list[tuple[str, str, str]], foot: str = ""
    ) -> None:
        self.viewport.add(blocks.ShareCard(title=title, subtitle=subtitle, items=items, foot=foot))
        self.viewport.touch()
        self._draw()

    def _summary_items(self, summary: str) -> list[tuple[str, str, str]]:
        items: list[tuple[str, str, str]] = []
        for line in summary.splitlines():
            if not line.strip():
                continue
            label, sep, value = line.partition(":")
            if not sep:
                items.append((line.strip(), "", ""))
                continue
            key = label.strip()
            tone = ""
            if any(word in key for word in ("blocked", "rejected", "missing")):
                tone = "warn"
            elif key == "approved":
                tone = "ok"
            items.append((key, value.strip(), tone))
        return items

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
        progress = blocks.ShareProgress(action=action, started=time.monotonic())
        self.viewport.add(progress)
        self.viewport.touch()

        last_draw = 0.0

        def on_progress(update: Any) -> None:
            nonlocal last_draw
            if getattr(update, "action", ""):
                progress.action = update.action
            if getattr(update, "current", 0):
                progress.current = update.current
            if getattr(update, "total", 0):
                progress.total = update.total
            progress.detail = getattr(update, "detail", "")
            if progress.total:
                self._activity = f"share {progress.action} {progress.current}/{progress.total}"
            else:
                self._activity = f"share {progress.action}…"
            now = time.monotonic()
            if now - last_draw < 0.25 and progress.current != progress.total:
                return
            last_draw = now
            self.viewport.touch()
            self._draw()

        async def ticker() -> None:
            while True:
                await asyncio.sleep(0.25)
                self.viewport.touch()
                self._draw()

        tick_task = asyncio.create_task(ticker())
        try:
            if action == "collect":
                stats = await service.collect(**live, on_progress=on_progress)
                items = [
                    ("sessions found", str(stats.found), ""),
                    (
                        "processed",
                        f"{stats.processed} ({stats.new} new · {stats.changed} changed)",
                        "ok" if stats.processed else "dim",
                    ),
                    ("cached", str(stats.reused), "dim"),
                    ("already on hub", str(stats.skipped_remote), "dim"),
                    ("denied", str(stats.denied), "warn" if stats.denied else "dim"),
                    (
                        "secret redactions",
                        str(stats.with_secret_redactions),
                        "warn" if stats.with_secret_redactions else "dim",
                    ),
                    (
                        "scan findings",
                        str(stats.with_findings),
                        "warn" if stats.with_findings else "dim",
                    ),
                    (
                        "blocked by scan",
                        str(stats.blocked_by_scan),
                        "bad" if stats.blocked_by_scan else "dim",
                    ),
                    (
                        "secret scan",
                        "available" if not stats.scan_unavailable else "unavailable",
                        "ok" if not stats.scan_unavailable else "warn",
                    ),
                ]
                if stats.review_error:
                    items.append(("review skipped", stats.review_error, "warn"))
                self._share_card(
                    "share · collect",
                    subtitle=f"{stats.processed} processed",
                    items=items,
                    foot=f"{stats.found} session(s) found",
                )
            elif action == "review":
                ran = await service.review(**live, on_progress=on_progress)
                self._ok(f"reviewed {ran} session(s)", topic=SHARE_NOTICE_TOPIC)
            elif action == "upload":
                loop = asyncio.get_running_loop()
                summary = await asyncio.to_thread(
                    service.upload,
                    on_progress=lambda update: loop.call_soon_threadsafe(on_progress, update),
                )
                self._share_card(
                    "share · upload", subtitle="dataset pushed", items=self._summary_items(summary)
                )
        except Exception as exc:  # noqa: BLE001 - a broken command must not kill the app
            self._fail(f"/share {action} failed: {exc}", topic=SHARE_NOTICE_TOPIC)
        finally:
            tick_task.cancel()
            with suppress(asyncio.CancelledError):
                await tick_task
            with suppress(Exception):
                self.viewport.remove(progress)
            self.viewport.touch()
            self._draw()
            self._activity = ""


__all__ = ["SHARE_ACTIONS", "SHARE_PROMPTS", "SHARE_USAGE", "ShareCommands", "parse_share_args"]
