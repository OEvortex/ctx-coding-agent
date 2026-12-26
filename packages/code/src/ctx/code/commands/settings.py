"""``/settings``, ``/permissions``, ``/mode``, ``/thinking``,
``/notifications`` — the settings surface, ported from ctx-code's settings
mixin, plus the vx-native /mode command."""

from __future__ import annotations

from typing import cast

from ctx.code import prefs
from ctx.code.commands.base import CommandSupport
from ctx.code.permissions import BUILTIN_MODES, mode_spec
from ctx.code.tui import footer
from ctx.core.config import (
    NOTIFICATION_MODES,
    THINKING_LINES_OPTIONS,
    ThinkingLinesOption,
    config,
    set_colored_tool_badge,
    set_git_context,
    set_notifications_enabled,
    set_permissions_mode,
    set_prompt_tier,
    set_recap_enabled,
    set_recap_idle_seconds,
    set_show_welcome_shortcuts,
    set_snapshots_enabled,
    set_thinking_lines,
)
from ctx.core.config import PermissionMode as CtxPermissionMode
from ctx.git.snapshots import snapshots_enabled

#: What each effort level buys, so the picker is a menu and not a wall of names.
THINKING_LEVEL_DESCRIPTIONS = {
    "none": "no reasoning, fastest",
    "minimal": "minimal reasoning",
    "low": "light reasoning",
    "medium": "balanced reasoning",
    "high": "deep reasoning",
    "xhigh": "very deep, slower",
    "max": "maximum effort, slowest",
    "default": "model decides",
}

PERMISSION_MODE_DESCRIPTIONS = {
    "prompt": "ask before mutating tool calls",
    "auto": "allow tool calls without approval prompts",
}

#: How long a session must sit quiet before the recap drafts itself. Seconds,
#: because that is what the config holds; the labels are how a reader says it.
RECAP_IDLE_CHOICES = ("15s", "30s", "1m", "2m", "5m")

RECAP_IDLE_DESCRIPTIONS = {
    "15s": "draft soon after you step away",
    "30s": "the default rhythm",
    "1m": "give a slow thought room to finish",
    "2m": "only for real breaks",
    "5m": "draft only if you are gone a while",
}


def recap_idle_label(seconds: float) -> str:
    """``60`` seconds reads as ``1m``: a duration, not a measurement."""
    if seconds < 60:
        return f"{seconds:.0f}s"
    if seconds % 60:
        return f"{seconds / 60:.1f}m"
    return f"{seconds / 60:.0f}m"


def recap_idle_seconds(label: str) -> float:
    """The label back to seconds; unknown text keeps the current value."""
    text = label.strip().lower()
    scale = 60.0 if text.endswith("m") else 1.0
    digits = "".join(ch for ch in text if ch.isdigit() or ch == ".")
    try:
        return max(5.0, float(digits) * scale)
    except ValueError:
        return 60.0


THINKING_LINES_DESCRIPTIONS = {
    "1": "show 1 line",
    "2": "show 2 lines",
    "3": "show 3 lines",
    "4": "show 4 lines",
    "5": "show 5 lines",
    "none": "no truncation",
}


class SettingsCommands(CommandSupport):
    # -- /permissions ----------------------------------------------------

    def _handle_permissions_command(self, args: str) -> None:
        requested = args.strip().lower()
        if requested:
            mode = {"prompt": "ask"}.get(requested, requested)
            if mode not in {spec.id for spec in BUILTIN_MODES}:
                modes = ", ".join(spec.id for spec in BUILTIN_MODES)
                self._fail(f"invalid permission mode: {requested}. use one of: {modes}")
                return
            self._select_permission_mode(mode)
            return

        perm_runtime = self._get_permission_runtime()
        if perm_runtime is None:
            self._fail("permission runtime not available", topic="permissions")
            return
        open_panel = getattr(self, "open_permissions_panel", None)
        if callable(open_panel):
            open_panel()
            return
        self._open_mode_picker(
            footer.ModePickerView(
                modes=[
                    footer.MenuItem(label=spec.name, detail=spec.description, value=spec.id)
                    for spec in BUILTIN_MODES
                ],
                selected=next(
                    (i for i, spec in enumerate(BUILTIN_MODES) if spec.id == perm_runtime.mode), 0
                ),
                current_mode=perm_runtime.mode,
            ),
            perm_runtime,
        )

    def _select_permission_mode(self, mode: str) -> None:
        perm_runtime = self._get_permission_runtime()
        if perm_runtime is None:
            self._fail("permission runtime not available", topic="permissions")
            return
        perm_runtime.set_mode(mode)
        _sync_mode_to_config(mode)

    # -- /mode -----------------------------------------------------------

    def _handle_mode_command(self, args: str) -> None:
        """Switch vx's permission mode: ask or auto."""
        perm_runtime = self._get_permission_runtime()
        if perm_runtime is None:
            self._fail("permission runtime not available", topic="mode")
            return

        requested = args.strip().lower()
        if requested:
            if mode_spec(requested) is None:
                valid = ", ".join(m.id for m in BUILTIN_MODES)
                self._fail(f"invalid mode: {requested}. use one of: {valid}")
                return
            perm_runtime.set_mode(requested)
            # Also sync the ctx config so the hint row picks it up
            _sync_mode_to_config(requested)
            return

        # Show picker
        current = perm_runtime.mode
        items = [
            footer.MenuItem(label=spec.name, detail=spec.description, value=spec.id)
            for spec in BUILTIN_MODES
        ]
        index = next((i for i, s in enumerate(BUILTIN_MODES) if s.id == current), 0)

        view = footer.ModePickerView(modes=items, selected=index, current_mode=current)
        self._open_mode_picker(view, perm_runtime)

    def _open_mode_picker(self, view: footer.ModePickerView, perm_runtime) -> None:
        """Open the mode picker overlay."""
        self._menu = {
            "kind": "mode",
            "view": view,
            "selected": view.selected,
            "perm_runtime": perm_runtime,
            "filterable": False,
            "noun": "Modes",
            "type_hint": False,
            "variants": (
                "↑↓ navigate     enter select     esc close",
                "↑↓ move  enter  esc",
                "enter select  esc close",
            ),
        }

    # -- /thinking and /effort -------------------------------------------

    def _thinking_levels(self) -> list[str]:
        rt = self.runtime
        if rt is None:
            return []
        try:
            return list(rt.effective_thinking_levels)
        except Exception:  # noqa: BLE001
            return []

    def _handle_thinking_command(self, args: str) -> None:
        rt = self._require_runtime()
        if rt is None:
            return
        if rt.provider is None:
            self._fail("agent not initialized", topic="thinking")
            return
        levels = self._thinking_levels()
        if not levels:
            self._fail("thinking is not available for this model", topic="thinking")
            return

        requested = args.strip()
        if requested:
            if requested not in levels:
                self._fail(f"invalid thinking level: {requested}. use one of: {', '.join(levels)}")
                return
            self._select_thinking_level(requested)
            return

        current = rt.thinking_level or ""
        items = [
            footer.MenuItem(
                label=f"{level} ✓" if level == current else level,
                detail=THINKING_LEVEL_DESCRIPTIONS.get(level, ""),
                value=level,
            )
            for level in levels
        ]
        index = next((i for i, level in enumerate(levels) if level == current), 0)
        self._open_menu(
            items,
            noun="Effort",
            on_select=lambda item: self._select_thinking_level(item.value or item.label),
            selected=index,
        )

    def _select_thinking_level(self, level: str) -> None:
        rt = self.runtime
        if rt is None or rt.provider is None:
            return
        rt.set_thinking_level(level)

    # -- /diff -----------------------------------------------------------

    def _current_diff_style(self) -> str:
        from ctx.code.tui.blocks import diff as diff_block

        return diff_block.diff_style()

    def _handle_diff_command(self, args: str) -> None:
        from ctx.code.tui.blocks import diff as diff_block

        requested = args.strip().lower()
        if requested:
            self._select_diff_style(requested)
            return
        current = diff_block.diff_style()
        items = [
            footer.MenuItem(
                label=f"{name} ✓" if name == current else name,
                detail=diff_block.DIFF_STYLE_LABELS.get(name, ""),
                metadata="current" if name == current else "",
                value=name,
            )
            for name in diff_block.DIFF_STYLES
        ]
        index = next((i for i, name in enumerate(diff_block.DIFF_STYLES) if name == current), 0)
        self._open_menu(
            items,
            noun="Diff UI",
            on_select=lambda item: self._select_diff_style(item.value or item.label),
            selected=index,
            filterable=False,
        )

    def _select_diff_style(self, name: str) -> None:
        from ctx.code.tui.blocks import diff as diff_block

        try:
            applied = diff_block.set_diff_style(name)
        except ValueError as exc:
            self._fail(str(exc))
            return
        self._ok(f"diff style changed to {applied}", topic="diff")
        self._draw(force=True)

    # -- /notifications --------------------------------------------------

    def _handle_notifications_command(self, args: str) -> None:
        current = "on" if config.notifications.enabled else "off"
        requested = args.strip()
        if requested:
            if requested not in NOTIFICATION_MODES:
                self._fail(f"invalid mode: {requested}. use on or off")
                return
            self._select_notifications(requested)
            return
        self._pick_choice(
            "Notifications",
            NOTIFICATION_MODES,
            current,
            self._select_notifications,
            {"on": "play notification sounds", "off": "disable notification sounds"},
        )

    def _select_notifications(self, mode: str) -> None:
        set_notifications_enabled(mode == "on")
        self._ok(f"notifications turned {mode}", topic="notifications")

    # -- /settings -------------------------------------------------------

    def _settings_rows(self) -> list[footer.MenuItem]:
        rt = self.runtime
        thinking = "-"
        try:
            thinking = (rt.thinking_level if rt else None) or "off"
        except Exception:  # noqa: BLE001
            thinking = "off"
        return [
            footer.MenuItem(
                label="colored-tool-badge",
                detail="on" if config.ui.colored_tool_badge else "off",
                value="colored-tool-badge",
            ),
            footer.MenuItem(
                label="git-context",
                detail="on" if config.llm.system_prompt.git_context else "off",
                value="git-context",
            ),
            footer.MenuItem(
                label="prompt-tier",
                detail=config.llm.system_prompt.prompt_tier,
                value="prompt-tier",
            ),
            footer.MenuItem(
                label="attribution",
                detail="on" if prefs.attribution_enabled() else "off",
                value="attribution",
            ),
            footer.MenuItem(label="history", detail=prefs.history_label(), value="history"),
            footer.MenuItem(
                label="notifications",
                detail="on" if config.notifications.enabled else "off",
                value="notifications",
            ),
            footer.MenuItem(
                label="recap", detail="on" if config.recap.enabled else "off", value="recap"
            ),
            footer.MenuItem(
                label="recap-idle",
                detail=recap_idle_label(config.recap.idle_seconds),
                value="recap-idle",
            ),
            footer.MenuItem(
                label="show-shortcuts",
                detail="on" if config.ui.show_welcome_shortcuts else "off",
                value="show-shortcuts",
            ),
            footer.MenuItem(
                label="permissions", detail=config.permissions.mode, value="permissions"
            ),
            footer.MenuItem(label="diff-ui", detail=self._current_diff_style(), value="diff-ui"),
            footer.MenuItem(label="thinking", detail=thinking, value="thinking"),
            footer.MenuItem(
                label="thinking-lines",
                detail=str(config.ui.thinking_lines),
                value="thinking-lines",
            ),
            footer.MenuItem(
                label="experimental",
                detail=f"snapshots {'on' if snapshots_enabled() else 'off'}",
                value="experimental",
            ),
        ]

    def _handle_settings_command(self, args: str = "") -> None:
        if args.strip():
            self._warn("usage: /settings")
            return
        self._show_settings_picker()

    def _show_settings_picker(self, selected_value: str | None = None) -> None:
        items = self._settings_rows()
        index = next((i for i, item in enumerate(items) if item.value == selected_value), 0)
        self._open_menu(
            items,
            noun="Settings",
            on_select=self._handle_settings_select,
            selected=index,
            filterable=True,
        )

    def _handle_settings_select(self, item: footer.MenuItem) -> None:
        value = item.value or item.label
        if value == "notifications":
            self._select_notifications("off" if config.notifications.enabled else "on")
        elif value == "show-shortcuts":
            enabled = not config.ui.show_welcome_shortcuts
            set_show_welcome_shortcuts(enabled)
            self._ok(f"welcome shortcuts turned {'on' if enabled else 'off'}", topic="settings")
        elif value == "permissions":
            mode = "auto" if config.permissions.mode == "prompt" else "prompt"
            self._select_permission_mode(mode)
        elif value == "colored-tool-badge":
            enabled = not config.ui.colored_tool_badge
            set_colored_tool_badge(enabled)
            self.viewport.invalidate()
            self._ok(f"colored tool badge turned {'on' if enabled else 'off'}", topic="settings")
        elif value == "recap":
            enabled = not config.recap.enabled
            set_recap_enabled(enabled)
            self._ok(f"recap turned {'on' if enabled else 'off'}", topic="settings")
        elif value == "recap-idle":
            self._pick_choice(
                "Recap after",
                list(RECAP_IDLE_CHOICES),
                recap_idle_label(config.recap.idle_seconds),
                self._select_recap_idle,
                RECAP_IDLE_DESCRIPTIONS,
            )
            return
        elif value == "attribution":
            enabled = not prefs.attribution_enabled()
            prefs.set_attribution_enabled(enabled)
            from ctx.code.commands.attribution import apply_preference

            problem = apply_preference(enabled)
            self._ok(f"commit attribution turned {'on' if enabled else 'off'}", topic="settings")
            if problem:
                self._warn(problem, topic="settings")
        elif value == "history":
            self._select_history_rows()
            return
        elif value == "git-context":
            enabled = not config.llm.system_prompt.git_context
            set_git_context(enabled)
            self._ok(f"git context turned {'on' if enabled else 'off'}", topic="settings")
            self._warn("git context applies to new conversations (/new) or after a restart")
        elif value == "prompt-tier":
            tier = "lite" if config.llm.system_prompt.prompt_tier == "full" else "full"
            set_prompt_tier(tier)
            self._ok(f"prompt tier set to {tier}", topic="settings")
            self._warn("prompt tier applies to new conversations (/new) or after a restart")
        elif value == "diff-ui":
            self._handle_diff_command("")
            return
        elif value == "thinking":
            self._handle_thinking_command("")
            return
        elif value == "thinking-lines":
            self._pick_choice(
                "Thinking lines",
                THINKING_LINES_OPTIONS,
                config.ui.thinking_lines,
                self._select_thinking_lines,
                THINKING_LINES_DESCRIPTIONS,
            )
            return
        elif value == "experimental":
            self._show_experimental_picker()
            return
        self._show_settings_picker(selected_value=value)

    def _show_experimental_picker(self) -> None:
        self._open_menu(
            [
                footer.MenuItem(
                    label="snapshots",
                    detail="on" if snapshots_enabled() else "off",
                    value="snapshots",
                )
            ],
            noun="Experimental",
            on_select=self._handle_experimental_select,
        )

    def _handle_experimental_select(self, item: footer.MenuItem) -> None:
        value = item.value or item.label
        if value == "snapshots":
            enabled = not snapshots_enabled()
            set_snapshots_enabled(enabled)
            self._ok(f"snapshots turned {'on' if enabled else 'off'}", topic="settings")
            if enabled:
                self._warn(
                    "snapshot capture starts on the next turn; /undo and /redo are now available"
                )
            else:
                self._warn("snapshots are off; /undo and /redo are no longer available")
        self._show_experimental_picker()

    def _select_recap_idle(self, label: str) -> None:
        seconds = recap_idle_seconds(label)
        set_recap_idle_seconds(seconds)
        self._ok(f"recap after {recap_idle_label(seconds)} quiet", topic="settings")

    def _select_history_rows(self) -> None:
        """The scrollback limit, offered the way tmux's ``history-limit`` is."""
        current = prefs.history_rows()
        choices = [prefs.history_label(rows) for rows in prefs.HISTORY_CHOICES]
        self._pick_choice(
            "Scrollback",
            choices,
            prefs.history_label(current),
            self._set_history_rows,
            {
                "unlimited": "keep every row (default)",
                "500 rows": "keep the tail of the conversation only",
            },
        )

    def _set_history_rows(self, label: str) -> None:
        # The picker hands back its label, so read the number out of it.
        digits = "".join(ch for ch in label if ch.isdigit())
        rows = int(digits) if digits else 0
        prefs.set_history_rows(rows)
        self.viewport.limit_history(rows)
        self.viewport.touch()
        self._ok(f"scrollback set to {prefs.history_label(rows)}", topic="settings")

    def _select_thinking_lines(self, lines: str) -> None:
        set_thinking_lines(cast(ThinkingLinesOption, lines))
        # Finished thoughts fold to this budget, so their cached rows are stale.
        self.viewport.invalidate()
        label = (
            "no truncation" if lines == "none" else f"{lines} line{'s' if lines != '1' else ''}"
        )
        self._ok(f"thinking lines changed to {label}", topic="settings")


def _sync_mode_to_config(mode_id: str) -> None:
    """Sync vx's mode to the ctx config so the hint row picks it up."""
    import contextlib

    # Map vx modes to ctx permission modes
    mapping = {"ask": "prompt", "auto": "auto"}
    ctx_mode = mapping.get(mode_id, "prompt")
    with contextlib.suppress(Exception):
        set_permissions_mode(cast(CtxPermissionMode, ctx_mode))
