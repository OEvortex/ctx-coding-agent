"""vx's own preferences, stored in ``ctx.db``.

ctx's config file holds what every front end shares; this holds what only vx
cares about, so a setting here cannot surprise ctx. They live in the database's
``meta`` table under one key (``vx_prefs``) rather than a JSON file beside it:
one store, one writer, no parse cost that grows with the file.

Today that is the transcript scrollback: how many rows vx keeps before it
drops the oldest ones, the way tmux's ``history-limit`` bounds a pane's
scrollback. Zero means keep everything, which is the default: a transcript is
the record of a session and dropping it should be a choice, not an accident.

The terminal's measured glyph width is here because it is a fact about *this*
machine's terminal, measured once by asking it and then reused: see
``ctx.code.tui.width_policy``.

The sidebar is here for the same reason. Its *shape* -- which sections are
folded -- is a habit. Its *presence* is not a setting at all: the panel belongs
to the work, so it opens when the agent has a plan or terminals and closes when
it has neither.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from typing import Any

#: Rows of transcript to keep. 0 disables pruning entirely.
DEFAULT_HISTORY_ROWS = 0

#: What ``/settings`` offers, smallest first. 0 reads as "unlimited".
HISTORY_CHOICES: tuple[int, ...] = (0, 20_000, 10_000, 5_000, 2_000, 500)

#: How long a terminal's measured glyph width is trusted. Asking is cheap for a
#: terminal that answers, but an emulator setting can change under us, so the
#: answer is refreshed now and then rather than kept forever.
AMBIGUOUS_TTL_SECONDS = 30 * 24 * 60 * 60

#: How many terminals to remember; a machine sees a handful, not hundreds.
AMBIGUOUS_CACHE_LIMIT = 24


#: One ``meta`` row holds the whole preference map, as JSON.
_PREF_KEY = "vx_prefs"

#: The legacy file beside the database is imported once per process.
_LEGACY_CHECKED = False


def _read_db() -> dict[str, Any]:
    from ctx.core import store

    try:
        raw = store.get_meta(_PREF_KEY)
    except Exception:  # noqa: BLE001 - preferences must never crash the UI
        return {}
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except Exception:  # noqa: BLE001
        return {}
    return value if isinstance(value, dict) else {}


def _write_db(data: dict[str, Any]) -> None:
    from ctx.core import store

    try:
        store.set_meta(_PREF_KEY, json.dumps(data))
    except Exception:  # noqa: BLE001
        return


def _migrate_legacy() -> None:
    """Fold the old ``vx-prefs.json`` (beside the DB) in once, then delete it."""
    global _LEGACY_CHECKED
    if _LEGACY_CHECKED:
        return
    _LEGACY_CHECKED = True
    try:
        from ctx.core import store

        legacy = store.db_path().parent / "vx-prefs.json"
        if not legacy.exists():
            return
        data = json.loads(legacy.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data:
            _write_db({**data, **_read_db()})  # the database wins on conflicts
        legacy.unlink()
    except Exception:  # noqa: BLE001 - a broken legacy file is left in place
        return


def _read() -> dict[str, Any]:
    _migrate_legacy()
    return _read_db()


def _write(data: dict[str, Any]) -> None:
    _migrate_legacy()
    _write_db(data)


def _flag(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def sidebar_folds() -> tuple[bool, bool, bool]:
    """``(plan_open, jobs_open, stats_open)``: a folded section stays folded."""
    data = _read()
    # The files section is gone, replaced by the terminals; a prefs file from
    # before that keeps its fold, since the section sits in the same place.
    jobs_open = data.get("sidebar_jobs_open", data.get("sidebar_files_open"))
    return (
        _flag(data.get("sidebar_plan_open"), True),
        _flag(jobs_open, True),
        _flag(data.get("sidebar_stats_open"), True),
    )


def set_sidebar_folds(plan_open: bool, jobs_open: bool, stats_open: bool = True) -> None:
    data = _read()
    data["sidebar_plan_open"] = bool(plan_open)
    data["sidebar_jobs_open"] = bool(jobs_open)
    data["sidebar_stats_open"] = bool(stats_open)
    _write(data)


def history_rows() -> int:
    """How many transcript rows to keep; 0 means all of them."""
    value = _read().get("history_rows", DEFAULT_HISTORY_ROWS)
    try:
        rows = int(value)
    except (TypeError, ValueError):
        return DEFAULT_HISTORY_ROWS
    return max(0, rows)


def set_history_rows(rows: int) -> None:
    data = _read()
    data["history_rows"] = max(0, int(rows))
    _write(data)


def history_label(rows: int | None = None) -> str:
    """``unlimited`` or ``5,000 rows``, as the settings picker prints it."""
    value = history_rows() if rows is None else rows
    return "unlimited" if value <= 0 else f"{value:,} rows"


def attribution_enabled() -> bool:
    """Whether agent commits get the ``Co-Authored-By`` trailer (default on)."""
    return _flag(_read().get("attribution"), True)


def set_attribution_enabled(enabled: bool) -> None:
    data = _read()
    data["attribution"] = bool(enabled)
    _write(data)


def terminal_identity(environ: Mapping[str, str] | None = None) -> str:
    """A name for "this terminal as configured", for remembering a measurement.

    ``TERM`` alone is too coarse -- ``xterm-256color`` is everywhere -- so the
    program name and version are added where they exist. The locale belongs in
    the key as well: several terminals choose ambiguous=double from the C
    locale, so the same window answers differently after a language change.
    """
    env = os.environ if environ is None else environ
    term = env.get("TERM", "").strip() or "unknown"
    program = env.get("TERM_PROGRAM", "").strip()
    version = env.get("TERM_PROGRAM_VERSION", "").strip()
    locale = env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG") or ""
    language = locale.split(".")[0].split("_")[0].lower() or "c"
    parts = [term]
    if program:
        parts.append(f"{program}/{version}" if version else program)
    parts.append(language)
    return " ".join(parts)


def ambiguous_width(ident: str) -> int | None:
    """The remembered answer for ``ident``: 1, 2, 0 (never answers), or None.

    0 is remembered too, on purpose: it records that the terminal does not reply
    to a cursor-position report, which is the case that would otherwise pay the
    probe's timeout on every single start.
    """
    entry = _read().get("ambiguous_width", {})
    if not isinstance(entry, dict):
        return None
    record = entry.get(ident)
    if not isinstance(record, dict):
        return None
    cells = record.get("cells")
    checked = record.get("checked")
    if cells not in (0, 1, 2) or not isinstance(cells, int):
        return None
    if isinstance(checked, bool) or not isinstance(checked, (int, float)):
        return None
    if time.time() - checked > AMBIGUOUS_TTL_SECONDS:
        return None
    return cells


def set_ambiguous_width(ident: str, cells: int) -> None:
    """Remember what this terminal answered (0 when it answered nothing)."""
    data = _read()
    entry = data.get("ambiguous_width")
    if not isinstance(entry, dict):
        entry = {}
    # Re-insert so the file's key order is recency order: pruning then needs no
    # tie-break, and two terminals measured in the same second cannot argue.
    entry.pop(ident, None)
    entry[ident] = {"cells": int(cells), "checked": int(time.time())}
    while len(entry) > AMBIGUOUS_CACHE_LIMIT:
        entry.pop(next(iter(entry)))
    data["ambiguous_width"] = entry
    _write(data)


def forget_ambiguous_widths() -> None:
    """Drop every remembered measurement, so the next start asks again."""
    data = _read()
    if data.pop("ambiguous_width", None) is not None:
        _write(data)
