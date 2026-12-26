"""Configuration: the schema (see :mod:`.schema`), its IO (see :mod:`.io`)
and the runtime cache and setters below.

``config`` is a proxy over the live :class:`Config`, so ``from ctx.core.config
import config`` works regardless of package initialization order.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import ValidationError

from ctx.core.harness_config import apply_harness_settings

from .capabilities import AVAILABLE_BINARIES
from .io import (
    _atomic_write_text,
    _backup_and_write_migrated_config,
    _ensure_config_file,
    _migrate_config_data,
    _record_config_warning,
    _serialize_config_yaml,
    consume_config_warnings,
    get_agents_dir,
    get_config_dir,
)
from .schema import (  # noqa: F401 (re-exports)
    _DEFAULT_CONFIG_DATA,
    CONFIG_DIR_NAME,
    CURRENT_CONFIG_VERSION,
    NOTIFICATION_MODES,
    PERMISSION_MODES,
    THINKING_LINES_OPTIONS,
    AgentConfig,
    AgentsConfig,
    AuthConfig,
    AuthMode,
    CompactionConfig,
    Config,
    ConfigSchema,
    ExperimentalConfig,
    LastSelectedConfig,
    LLMConfig,
    MetaConfig,
    NotificationMode,
    NotificationsConfig,
    OnOverflowMode,
    PermissionMode,
    PermissionsConfig,
    RecapConfig,
    RecentModelsConfig,
    RecentModelsEntry,
    SessionRetentionConfig,
    SystemPromptConfig,
    ThinkingLinesOption,
    TLSConfig,
    ToolExecConfig,
    UIConfig,
    _load_default_config_yaml,
)

log = logging.getLogger("ai.config")
_config_warnings: list[str] = []
_config_var: ContextVar[Config | None] = ContextVar("ctx_config", default=None)


# =================================================================================================
# Persisted Config Loading and Runtime Cache
# =================================================================================================


def _read_config_data(config_file: Path) -> dict[str, Any]:
    try:
        with open(config_file, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError) as exc:
        _record_config_warning(
            f"Invalid config at {config_file}: {exc}. Falling back to built-in defaults."
        )
        return {}


def _load_config() -> Config:
    config_file = _ensure_config_file()
    data = _read_config_data(config_file)

    try:
        migrated_data, from_version, to_version, did_migrate = _migrate_config_data(data)
        if did_migrate and data:
            try:
                backup = _backup_and_write_migrated_config(config_file, migrated_data)
                _record_config_warning(
                    f"Migrated config at {config_file} from v{from_version} to v{to_version}. "
                    f"Backup saved to {backup}."
                )
            except Exception as exc:  # noqa: BLE001
                _record_config_warning(
                    f"Failed to persist migrated config at {config_file}: {exc}. "
                    "Continuing with in-memory migrated config."
                )
        return Config(migrated_data)
    except ValidationError as exc:
        _record_config_warning(
            f"Invalid config values at {config_file}: {exc}. Falling back to built-in defaults."
        )
        return Config({})


def get_config() -> Config:
    """
    Get the current config instance.

    Returns the config from context variable if set, otherwise loads from file.
    The loaded config is cached in the context variable.
    """
    cfg = _config_var.get()
    if cfg is None:
        cfg = _load_config()
        _config_var.set(cfg)
        _sync_harness_settings(cfg)
    return cfg


def set_config(config: Config) -> None:
    """Set the config instance (useful for testing)."""
    _config_var.set(config)
    _sync_harness_settings(config)


def reload_config() -> Config:
    """Reload config from file and update the context variable."""
    cfg = _load_config()
    _config_var.set(cfg)
    _sync_harness_settings(cfg)
    return cfg


def _sync_harness_settings(cfg: Config) -> None:
    """Mirror user-facing knobs into the product-neutral harness engine."""
    apply_harness_settings(
        max_turns=cfg.agent.max_turns,
        default_context_window=cfg.agent.default_context_window,
        compaction_threshold_percent=cfg.compaction.threshold_percent,
        compaction_on_overflow=cfg.compaction.on_overflow,
        compaction_summary_max_tokens=cfg.compaction.summary_max_tokens,
        compaction_keep_recent_tokens=cfg.compaction.keep_recent_tokens,
        compaction_keep_max_tokens=cfg.compaction.keep_max_tokens,
        compaction_min_text_messages=cfg.compaction.min_text_messages,
        compaction_prune_tool_results=cfg.compaction.prune_tool_results,
        compaction_tool_results_to_keep=cfg.compaction.tool_results_to_keep,
        tool_call_idle_timeout_seconds=cfg.llm.tool_call_idle_timeout_seconds,
        request_timeout_seconds=cfg.llm.request_timeout_seconds,
    )


def _set_config_version(data: dict[str, Any]) -> None:
    meta = data.get("meta")
    if not isinstance(meta, dict):
        data["meta"] = {"config_version": CURRENT_CONFIG_VERSION}
    else:
        meta["config_version"] = CURRENT_CONFIG_VERSION


def _update_config_value(value: Any, *path: str) -> Config:
    """Write one nested config value and reload.

    ``path`` is the dotted key split up; the last element is the value's own
    key and every section before it is created when missing.
    """
    if len(path) < 2:
        raise ValueError("config path needs a section and a key")
    config_file = _ensure_config_file()
    data = _read_config_data(config_file)

    node = data
    for part in path[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child

    node[path[-1]] = value
    _set_config_version(data)
    _atomic_write_text(config_file, _serialize_config_yaml(data))
    return reload_config()


def set_show_welcome_shortcuts(enabled: bool) -> Config:
    return _update_config_value(enabled, "ui", "show_welcome_shortcuts")


def set_permissions_mode(mode: PermissionMode) -> Config:
    return _update_config_value(mode, "permissions", "mode")


def set_thinking_lines(lines: ThinkingLinesOption) -> Config:
    return _update_config_value(lines, "ui", "thinking_lines")


def set_git_context(enabled: bool) -> Config:
    return _update_config_value(enabled, "llm", "system_prompt", "git_context")


def set_prompt_tier(tier: Literal["full", "lite"]) -> Config:
    return _update_config_value(tier, "llm", "system_prompt", "prompt_tier")


def set_colored_tool_badge(enabled: bool) -> Config:
    return _update_config_value(enabled, "ui", "colored_tool_badge")


def set_notifications_enabled(enabled: bool) -> Config:
    return _update_config_value(enabled, "notifications", "enabled")


def set_recap_enabled(enabled: bool) -> Config:
    """Turn the idle session recap on or off."""
    return _update_config_value(enabled, "recap", "enabled")


def set_recap_idle_seconds(seconds: float) -> Config:
    """How long a session sits quiet before a recap is drafted.

    Clamped to the model's own floor: a recap faster than a few seconds would
    fire between two thoughts of the same turn.
    """
    return _update_config_value(max(5.0, float(seconds)), "recap", "idle_seconds")


def set_snapshots_enabled(enabled: bool) -> Config:
    """Turn workspace snapshots (and with them /undo and /redo) on or off."""
    return _update_config_value(enabled, "experimental", "snapshots")


def set_model_provider_filter(provider: str) -> Config:
    """Set the single provider slug shown in the /model picker.

    Pass ``""`` to clear the filter (show every provider). Unknown slugs
    are dropped so a typo never persists.
    """
    from ctx.ai.provider_catalog import _load as _load_providers

    cleaned = provider.strip()
    if cleaned and cleaned not in _load_providers():
        cleaned = ""

    return _update_config_value(cleaned, "ui", "model_provider_filter")


def config_dump() -> dict[str, Any]:
    """The raw persisted config as a plain dict (for ``ctx config list``)."""
    return _read_config_data(_ensure_config_file())


def reset_config() -> None:
    """Reset config to uninitialized state (next get_config() will reload from file)."""
    _config_var.set(None)
    _config_warnings.clear()


def set_last_selected(
    model_id: str | None,
    provider: str | None,
    thinking_level: str | None,
    agent: str | None = None,
) -> None:
    """Save the last selected model, provider, thinking level, and agent."""
    config_file = _ensure_config_file()
    data = _read_config_data(config_file)

    last_selected = data.get("last_selected", {})
    if not isinstance(last_selected, dict):
        last_selected = {}

    last_selected["model_id"] = model_id
    last_selected["provider"] = provider
    last_selected["thinking_level"] = thinking_level
    last_selected["agent"] = agent

    data["last_selected"] = last_selected
    _set_config_version(data)
    _atomic_write_text(config_file, _serialize_config_yaml(data))


def get_last_selected() -> LastSelectedConfig:
    """Get the last selected model, provider, thinking level, and agent."""
    config_file = _ensure_config_file()
    data = _read_config_data(config_file)

    last_selected = data.get("last_selected", {})
    if not isinstance(last_selected, dict):
        last_selected = {}

    return LastSelectedConfig(
        model_id=last_selected.get("model_id"),
        provider=last_selected.get("provider"),
        thinking_level=last_selected.get("thinking_level"),
        agent=last_selected.get("agent"),
    )


def add_recent_model(provider: str, model_id: str) -> None:
    """Record a model as recently selected (deduped, at front, max 10 entries)."""
    config_file = _ensure_config_file()
    data = _read_config_data(config_file)

    # Read existing recent_models entries
    recent = data.get("recent_models", {})
    if not isinstance(recent, dict):
        recent = {}
    entries = recent.get("entries", [])
    if not isinstance(entries, list):
        entries = []

    # Remove any existing entry for this model
    entries = [
        e
        for e in entries
        if not (
            isinstance(e, dict) and e.get("provider") == provider and e.get("model_id") == model_id
        )
    ]

    # Insert at front
    entries.insert(0, {"provider": provider, "model_id": model_id})

    # Trim to 10
    entries = entries[:10]

    recent["entries"] = entries
    data["recent_models"] = recent
    _set_config_version(data)
    _atomic_write_text(config_file, _serialize_config_yaml(data))


def get_recent_models() -> list[tuple[str, str]]:
    """Return the list of recently selected (provider, model_id) pairs, most recent first."""
    config_file = _ensure_config_file()
    data = _read_config_data(config_file)

    recent = data.get("recent_models", {})
    if not isinstance(recent, dict):
        return []
    entries = recent.get("entries", [])
    if not isinstance(entries, list):
        return []

    return [
        (e["provider"], e["model_id"])
        for e in entries
        if isinstance(e, dict) and "provider" in e and "model_id" in e
    ]


class _ConfigProxy:
    """Proxy that delegates to get_config() for runtime reloading."""

    def __getattr__(self, name):
        return getattr(get_config(), name)


# Lives in this module (not the package __init__) so that cross-package
# imports (`from ctx.core.config import config`) resolve identically
# regardless of package initialization order.
config = _ConfigProxy()

__all__ = [
    "AVAILABLE_BINARIES",
    "CONFIG_DIR_NAME",
    "CURRENT_CONFIG_VERSION",
    "NOTIFICATION_MODES",
    "PERMISSION_MODES",
    "_DEFAULT_CONFIG_DATA",
    "config",
    "consume_config_warnings",
    "get_agents_dir",
    "get_config",
    "get_config_dir",
    "set_config",
]
