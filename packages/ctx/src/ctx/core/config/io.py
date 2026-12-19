"""Config IO: where it lives, migrations between schema versions, serialization."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import tempfile
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .capabilities import get_config_dir
from .schema import _DEFAULT_CONFIG_DATA, CURRENT_CONFIG_VERSION, Config, _load_default_config_yaml

log = logging.getLogger("ai.config")
_config_warnings: list[str] = []


def get_agents_dir() -> Path:
    from ctx.core.paths import get_agents_dir as _get_agents_dir

    return _get_agents_dir()


def _ensure_config_file() -> Path:
    config_dir = get_config_dir()
    config_file = config_dir / "config.yml"

    if not config_file.exists():
        config_dir.mkdir(parents=True, exist_ok=True)
        import yaml

        defaults = Config._apply_legacy_key_shims(_load_default_config_yaml())
        config_file.write_text(yaml.dump(defaults, default_flow_style=False), encoding="utf-8")

    return config_file


def _record_config_warning(message: str) -> None:
    _config_warnings.append(message)
    log.warning(message)


def consume_config_warnings() -> list[str]:
    warnings = _config_warnings.copy()
    _config_warnings.clear()
    return warnings


def _get_config_version(data: dict[str, Any]) -> int:
    meta = data.get("meta")
    if not isinstance(meta, dict):
        return 0
    version = meta.get("config_version")
    if isinstance(version, int) and version >= 0:
        return version
    return 0


def _migrate_v0_to_v1(data: dict[str, Any]) -> dict[str, Any]:
    migrated = Config._apply_legacy_key_shims(data)
    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 1}
    else:
        meta["config_version"] = 1
    return migrated


def _migrate_v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    migrated = Config._apply_legacy_key_shims(data)
    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 2}
    else:
        meta["config_version"] = 2
    return migrated


def _migrate_v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
    migrated = Config._apply_legacy_key_shims(data)
    ui = migrated.get("ui")
    if not isinstance(ui, dict):
        ui = {}
        migrated["ui"] = ui

    ui["theme"] = "gruvbox-dark"
    ui.pop("colors", None)

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 3}
    else:
        meta["config_version"] = 3
    return migrated


def _migrate_v3_to_v4(data: dict[str, Any]) -> dict[str, Any]:
    migrated = Config._apply_legacy_key_shims(data)
    llm = migrated.get("llm")
    if not isinstance(llm, dict):
        llm = {}
        migrated["llm"] = llm

    auth = llm.get("auth")
    if not isinstance(auth, dict):
        auth = {}
        llm["auth"] = auth

    auth.setdefault("openai_compat", "auto")
    auth.setdefault("anthropic_compat", "auto")

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 4}
    else:
        meta["config_version"] = 4
    return migrated


def _migrate_v4_to_v5(data: dict[str, Any]) -> dict[str, Any]:
    migrated = Config._apply_legacy_key_shims(data)
    notifications = migrated.get("notifications")
    if not isinstance(notifications, dict):
        notifications = {}
        migrated["notifications"] = notifications

    notifications.setdefault("volume", 0.5)

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 5}
    else:
        meta["config_version"] = 5
    return migrated


def _migrate_v5_to_v6(data: dict[str, Any]) -> dict[str, Any]:
    migrated = Config._apply_legacy_key_shims(data)
    llm = migrated.get("llm")
    if not isinstance(llm, dict):
        llm = {}
        migrated["llm"] = llm

    system_prompt = llm.get("system_prompt")
    if not isinstance(system_prompt, dict):
        system_prompt = {}
        llm["system_prompt"] = system_prompt

    system_prompt.pop("content", None)
    system_prompt["git_context"] = _DEFAULT_CONFIG_DATA["llm"]["system_prompt"]["git_context"]

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 6}
    else:
        meta["config_version"] = 6
    return migrated


def _migrate_v6_to_v7(data: dict[str, Any]) -> dict[str, Any]:
    """Add the ``agents:`` defaults. Pre-v7 users get an empty default."""
    migrated = Config._apply_legacy_key_shims(data)
    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 7}
    else:
        meta["config_version"] = 7
    return migrated


def _migrate_v7_to_v8(data: dict[str, Any]) -> dict[str, Any]:
    """Add the ``ui.model_provider_filter`` field. Pre-v8 users get an empty string."""
    migrated = Config._apply_legacy_key_shims(data)
    ui = migrated.get("ui")
    if not isinstance(ui, dict):
        ui = {}
        migrated["ui"] = ui

    if not isinstance(ui.get("model_provider_filter"), str):
        ui["model_provider_filter"] = ""

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 8}
    else:
        meta["config_version"] = 8
    return migrated


def _migrate_v8_to_v9(data: dict[str, Any]) -> dict[str, Any]:
    """Add the ``agents:`` block and ``last_selected.agent``.

    Pre-v9 users get an empty default (no agent active at session start).
    """
    migrated = Config._apply_legacy_key_shims(data)

    # Top-level agents block.
    agents = migrated.get("agents")
    if not isinstance(agents, dict):
        agents = {}
        migrated["agents"] = agents
    agents.setdefault("default", "")
    agents.setdefault("switch_mode", "lock")
    if not isinstance(agents.get("files"), list):
        agents["files"] = []

    # last_selected.agent (per-session agent name).
    last_selected = migrated.get("last_selected")
    if not isinstance(last_selected, dict):
        last_selected = {}
        migrated["last_selected"] = last_selected
    if "agent" not in last_selected:
        last_selected["agent"] = None

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 9}
    else:
        meta["config_version"] = 9
    return migrated


def _migrate_v9_to_v10(data: dict[str, Any]) -> dict[str, Any]:
    """No-op migration. Sub-agent presets removed."""
    migrated = Config._apply_legacy_key_shims(data)

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        meta = {"config_version": 10}
        migrated["meta"] = meta
    else:
        meta["config_version"] = 10
    return migrated


def _migrate_v10_to_v11(data: dict[str, Any]) -> dict[str, Any]:
    """No-op migration. Goal config removed."""
    migrated = Config._apply_legacy_key_shims(data)

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 11}
    else:
        meta["config_version"] = 11
    return migrated


def _migrate_v11_to_v12(data: dict[str, Any]) -> dict[str, Any]:
    """Add the ``recent_models`` block. Pre-v12 users get an empty list."""
    migrated = Config._apply_legacy_key_shims(data)

    recent = migrated.get("recent_models")
    if not isinstance(recent, dict):
        recent = {}
        migrated["recent_models"] = recent
    if not isinstance(recent.get("entries"), list):
        recent["entries"] = []

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 12}
    else:
        meta["config_version"] = 12
    return migrated


def _migrate_v12_to_v13(data: dict[str, Any]) -> dict[str, Any]:
    """Add the ``mode`` field. Pre-v13 users get ``tool_first``."""
    migrated = Config._apply_legacy_key_shims(data)

    mode = migrated.get("mode")
    if mode not in ("tool_first", "rlm"):
        migrated["mode"] = "tool_first"

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 13}
    else:
        meta["config_version"] = 13
    return migrated


def _migrate_v13_to_v14(data: dict[str, Any]) -> dict[str, Any]:
    """Retire the REPL-first mode.

    ``rlm`` became ``code_first`` in this step, and both are gone: the RLM kernel
    was replaced by :mod:`ctx.codemode`, a confined sandbox rather than
    a persistent one, and that left no runtime mode to select. The key is
    dropped rather than normalised, so a stale ``mode:`` line cannot sit in a
    config suggesting a choice that no longer exists.
    """
    migrated = dict(data)
    migrated.pop("mode", None)

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 14}
    else:
        meta["config_version"] = 14
    return migrated


def _migrate_v14_to_v15(data: dict[str, Any]) -> dict[str, Any]:
    """Drop ``task.subagent_presets`` and add ``task.max_concurrent``.

    Sub-agent profiles now come only from ``.ctx/agent/<name>.py``, so a
    config carrying the old preset list loses it — leaving it in place would
    suggest a knob that no longer exists.
    """
    migrated = dict(data)

    task = migrated.get("task")
    if not isinstance(task, dict):
        task = {}
        migrated["task"] = task
    task.pop("subagent_presets", None)
    if not isinstance(task.get("max_concurrent"), int) or task["max_concurrent"] < 0:
        task["max_concurrent"] = 4

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 15}
    else:
        meta["config_version"] = 15
    return migrated


def _migrate_v15_to_v16(data: dict[str, Any]) -> dict[str, Any]:
    """Drop the ``refine`` block.

    Continual-harness refinement went with the RLM kernel: the harness it wrote
    to, the ``refine`` tool, ``/refine``, and the auto-refine turn gate are all
    gone. The block is removed rather than ignored, for the same reason
    ``mode`` was in v14 -- a stale knob reads as a live one.
    """
    migrated = dict(data)
    migrated.pop("refine", None)

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 16}
    else:
        meta["config_version"] = 16
    return migrated


def _migrate_v16_to_v17(data: dict[str, Any]) -> dict[str, Any]:
    """Add the ``session_retention`` block.

    Old session logs now get pruned, and their token usage survives in
    the usage ledger; a pre-v17 config has no opinion on that yet, so it
    gets the documented defaults.
    """
    migrated = dict(data)

    retention = migrated.get("session_retention")
    if not isinstance(retention, dict):
        retention = {}
        migrated["session_retention"] = retention
    retention.setdefault("enabled", True)
    if not isinstance(retention.get("max_age_days"), int) or retention["max_age_days"] < 0:
        retention["max_age_days"] = 90
    if not isinstance(retention.get("keep_recent"), int) or retention["keep_recent"] < 0:
        retention["keep_recent"] = 20

    meta = migrated.get("meta")
    if not isinstance(meta, dict):
        migrated["meta"] = {"config_version": 17}
    else:
        meta["config_version"] = 17
    return migrated


def _migrate_config_data(data: dict[str, Any]) -> tuple[dict[str, Any], int, int, bool]:
    original = deepcopy(data)
    current_version = _get_config_version(original)
    migrated = deepcopy(original)

    while current_version < CURRENT_CONFIG_VERSION:
        if current_version == 0:
            migrated = _migrate_v0_to_v1(migrated)
            current_version = 1
            continue
        if current_version == 1:
            migrated = _migrate_v1_to_v2(migrated)
            current_version = 2
            continue
        if current_version == 2:
            migrated = _migrate_v2_to_v3(migrated)
            current_version = 3
            continue
        if current_version == 3:
            migrated = _migrate_v3_to_v4(migrated)
            current_version = 4
            continue
        if current_version == 4:
            migrated = _migrate_v4_to_v5(migrated)
            current_version = 5
            continue
        if current_version == 5:
            migrated = _migrate_v5_to_v6(migrated)
            current_version = 6
            continue
        if current_version == 6:
            migrated = _migrate_v6_to_v7(migrated)
            current_version = 7
            continue
        if current_version == 7:
            migrated = _migrate_v7_to_v8(migrated)
            current_version = 8
            continue
        if current_version == 8:
            migrated = _migrate_v8_to_v9(migrated)
            current_version = 9
            continue
        if current_version == 9:
            migrated = _migrate_v9_to_v10(migrated)
            current_version = 10
            continue
        if current_version == 10:
            migrated = _migrate_v10_to_v11(migrated)
            current_version = 11
            continue
        if current_version == 11:
            migrated = _migrate_v11_to_v12(migrated)
            current_version = 12
            continue
        if current_version == 12:
            migrated = _migrate_v12_to_v13(migrated)
            current_version = 13
            continue
        if current_version == 13:
            migrated = _migrate_v13_to_v14(migrated)
            current_version = 14
            continue
        if current_version == 14:
            migrated = _migrate_v14_to_v15(migrated)
            current_version = 15
            continue
        if current_version == 15:
            migrated = _migrate_v15_to_v16(migrated)
            current_version = 16
            continue
        if current_version == 16:
            migrated = _migrate_v16_to_v17(migrated)
            current_version = 17
            continue
        break

    migrated_version = _get_config_version(migrated)
    did_migrate = migrated != original
    return migrated, _get_config_version(original), migrated_version, did_migrate


def _serialize_config_yaml(data: dict[str, Any]) -> str:

    return yaml.dump(data, default_flow_style=False, allow_unicode=True, sort_keys=False) + "\n"


def _atomic_write_text(path: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            tmp_path.unlink()
        raise


def _backup_and_write_migrated_config(config_file: Path, data: dict[str, Any]) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    backup_path = config_file.with_name(f"{config_file.name}.bak.{timestamp}")
    shutil.copy2(config_file, backup_path)
    _atomic_write_text(config_file, _serialize_config_yaml(data))
    return backup_path


# =================================================================================================
# Runtime Environment Capabilities
# TODO: Consider moving runtime capability detection and caching to a dedicated runtime.py module.
# =================================================================================================
