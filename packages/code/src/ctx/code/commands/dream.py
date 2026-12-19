"""``/dream``: review this folder's recent sessions and tighten AGENTS.md and skills.

The engine lives in ``ctx.core.dream``. This mixin owns the command surface:
collect the digests, ask the loaded provider for a JSON plan, validate it
locally, show the plan, and write only after the user picks "Yes".
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ctx.agent.session import Session
from ctx.code.commands.base import CommandSupport
from ctx.code.tui import footer
from ctx.core import dream
from ctx.core.paths import get_config_dir

DREAM_USAGE = "usage: /dream [--dry-run | --reset]"
DREAM_NOTICE_TOPIC = "dream"
#: How many correction rounds the model gets when its plan fails validation.
MAX_VALIDATION_ATTEMPTS = 2


def parse_dream_args(raw: str) -> str:
    """One of ``run``, ``dry_run``, ``reset`` or ``usage``."""
    arg = raw.strip().lower()
    if not arg:
        return "run"
    if arg in ("--dry-run", "dry-run", "preview"):
        return "dry_run"
    if arg in ("--reset", "reset"):
        return "reset"
    return "usage"


def _scope_label(scope: str) -> str:
    return "Global (~/.ctx/)" if scope == "global" else "Project (this repo)"


def plan_sections(
    proposal: dream.Proposal, sessions_count: int, autotriggered: dict[str, list[str]]
) -> list[tuple[str, list[tuple[str, str]]]]:
    """The plan as report sections: one row per change, verb and path first."""
    plural = "" if sessions_count == 1 else "s"
    headline = f"Reviewed {sessions_count} recent session{plural}."
    if proposal.summary:
        headline += f" {proposal.summary}"
    sections: list[tuple[str, list[tuple[str, str]]]] = [("Summary", [("", headline)])]
    for scope in ("project", "global"):
        items = [change for change in proposal.changes if change.get("scope") == scope]
        if not items:
            continue
        rows: list[tuple[str, str]] = []
        for item in items:
            verb = {"add": "Add", "remove": "Remove"}.get(str(item.get("action")), "Update")
            why = item.get("reason") or ""
            detail = str(item.get("summary") or "")
            if why:
                detail = f"{detail} · why: {why}" if detail else f"why: {why}"
            rows.append((_clip_cell(f"{verb} {item.get('path')}"), detail))
        sections.append((_scope_label(scope), rows))
    notes: list[str] = []
    if autotriggered.get("project"):
        notes.append("Project AGENTS.md now points to " + ", ".join(autotriggered["project"]))
    if autotriggered.get("global"):
        notes.append("Global AGENTS.md now points to " + ", ".join(autotriggered["global"]))
    if notes:
        sections.append(("Trigger lines added", [("", note) for note in notes]))
    return sections


def _clip_cell(text: str, limit: int = 60) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


class DreamCommands(CommandSupport):
    def _handle_dream_command(self, args: str) -> None:
        kind = parse_dream_args(args)
        if kind == "usage":
            self._warn(DREAM_USAGE)
            return
        if not self._require_idle("dream"):
            return
        if kind == "reset":
            dream.reset_state(self.cwd)
            self._ok(
                "cleared /dream history for this folder — run /dream to review recent sessions",
                topic=DREAM_NOTICE_TOPIC,
            )
            return
        self._spawn(self._do_dream(kind == "dry_run"))

    async def _do_dream(self, dry_run: bool) -> None:
        rt = self.runtime
        provider = getattr(rt, "provider", None)
        if provider is None:
            self._warn("no model is available to consolidate with", topic=DREAM_NOTICE_TOPIC)
            return
        self._activity = "dreaming…"
        try:
            await self._run_dream(provider, dry_run)
        except dream.DreamError as exc:
            self._fail(f"/dream could not reach the model: {exc}", topic=DREAM_NOTICE_TOPIC)
        except Exception as exc:  # noqa: BLE001 - a broken command must not kill the app
            self._fail(f"/dream failed: {exc}", topic=DREAM_NOTICE_TOPIC)
        finally:
            self._activity = ""

    async def _run_dream(self, provider: Any, dry_run: bool) -> None:
        rt = self.runtime
        now = datetime.now(UTC)
        state = await asyncio.to_thread(dream.load_state, self.cwd)
        current_id = rt.session.id if rt is not None and rt.session is not None else None
        digests = await asyncio.to_thread(
            dream.scan_sessions,
            Session.list(self.cwd),
            since_iso=state.get("lastDreamAt"),
            exclude_id=current_id,
        )
        if not digests:
            message = (
                "no new sessions in this folder since your last /dream — use /dream --reset "
                "to re-scan older sessions."
                if state.get("lastDreamAt")
                else "no completed sessions found in this folder yet (need at least one "
                "session with 4+ messages)."
            )
            self._notice(message, topic=DREAM_NOTICE_TOPIC)
            return

        project = dream.project_surface(self.cwd)
        glob = dream.global_surface()
        before_project, before_global = await asyncio.to_thread(self._read_trees, project, glob)

        proposal: dream.Proposal | None = None
        validation: dream.Validation | None = None
        feedback = ""
        for _ in range(MAX_VALIDATION_ATTEMPTS):
            user_msg = dream.build_user_message(
                self.cwd, before_project, before_global, digests, feedback
            )
            raw = await dream.generate_dream(user_msg, provider)
            parsed = dream.parse_proposal(raw)
            if parsed is None:
                feedback = "Your reply was not valid JSON matching the requested schema."
                continue
            if parsed.keep_base:
                if not dry_run:
                    await asyncio.to_thread(dream.mark_completed, self.cwd, now)
                self._ok(parsed.summary or "nothing worth changing", topic=DREAM_NOTICE_TOPIC)
                return
            check = dream.apply_and_validate(project, glob, before_project, before_global, parsed)
            if check.ok:
                proposal, validation = parsed, check
                break
            feedback = "\n".join(f"- {error}" for error in check.errors)

        if proposal is None or validation is None:
            self._warn(
                "couldn't produce a valid /dream update — nothing was changed",
                topic=DREAM_NOTICE_TOPIC,
            )
            return

        sections = plan_sections(proposal, len(digests), validation.autotriggered)
        if dry_run:
            self._report(
                "Dream plan",
                sections,
                detail="dry run — nothing was written. Run /dream to apply.",
            )
            return
        self._report("Dream plan", sections, detail="Nothing is written until you pick Yes.")
        self._open_menu(
            [
                footer.MenuItem(label="Yes — write these changes", value="yes"),
                footer.MenuItem(label="No — discard", value="no"),
            ],
            noun="Apply /dream changes?",
            on_select=lambda item: self._on_dream_choice(
                item.value, project, glob, before_project, before_global, validation, now
            ),
        )

    def _read_trees(
        self, project: dream.Surface, glob: dream.Surface
    ) -> tuple[dict[str, str], dict[str, str]]:
        return (
            dream.read_harness_tree(project.root, project),
            dream.read_harness_tree(glob.root, glob),
        )

    def _on_dream_choice(
        self,
        value: str | None,
        project: dream.Surface,
        glob: dream.Surface,
        before_project: dict[str, str],
        before_global: dict[str, str],
        validation: dream.Validation,
        now: datetime,
    ) -> None:
        if value != "yes":
            self._notice("discarded — nothing was written", topic=DREAM_NOTICE_TOPIC)
            return
        self._spawn(
            self._apply_dream(project, glob, before_project, before_global, validation, now)
        )

    async def _apply_dream(
        self,
        project: dream.Surface,
        glob: dream.Surface,
        before_project: dict[str, str],
        before_global: dict[str, str],
        validation: dream.Validation,
        now: datetime,
    ) -> None:
        project_changes = dream.tree_changes(
            project.root, before_project, validation.after_project
        )
        global_changes = dream.tree_changes(glob.root, before_global, validation.after_global)
        is_git = await asyncio.to_thread(lambda: (Path(self.cwd) / ".git").exists())
        backup_root = get_config_dir() / "dream-backups"
        groups: list[tuple[list[dream.FileChange], str | None]] = [
            (project_changes, None if is_git else f"project-{dream.repo_key(self.cwd)}"),
            (global_changes, "global"),
        ]
        try:
            await asyncio.to_thread(dream.save_harness_changes, backup_root, groups, now)
        except Exception as exc:  # noqa: BLE001 - rollback failures land here too
            self._fail(f"could not save /dream updates: {exc}", topic=DREAM_NOTICE_TOPIC)
            return
        await asyncio.to_thread(dream.mark_completed, self.cwd, now)

        parts: list[str] = []
        for label, changes in (("Project", project_changes), ("Global", global_changes)):
            if not changes:
                continue
            files = [f"removed {c.rel}" if c.after is None else c.rel for c in changes]
            parts.append(f"{label}: {', '.join(files)}")
        if project_changes and is_git:
            parts.append("inspect project changes with git diff and git status")
        backed_up = any(c.before is not None for c in global_changes) or (
            not is_git and any(c.before is not None for c in project_changes)
        )
        if backed_up:
            parts.append("backups saved under ~/.ctx/dream-backups/")
        result = "saved /dream updates — " + "; ".join(parts) if parts else "no files changed"
        added_skill = any(
            c.before is None and c.rel.endswith("/SKILL.md") for c in project_changes
        )
        if added_skill:
            result += "; new project skill under .agents/skills/ loads on the next session"
        self._ok(result, topic=DREAM_NOTICE_TOPIC)
