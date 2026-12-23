"""Command-output reduction engine for the bash tool (ported from rtklite).

Three guarantees, in this order: a reducer that raises is ignored, output that grew
is discarded, and nothing is hidden — the caller decides where the full output went
(``bash`` writes it to a temp file and hands the model a pointer).

The engine is usable as a plain function (``reduce_output``); ``plugin`` mounts it on
``ctx`` as the ``ctx.reduce`` service and lets a profile configure it. It is enabled by
default so headless runs and tests reduce whether or not the plugin row is loaded; the
plugin's ``enabled`` config turns it off when the row is composed with one.
"""

from __future__ import annotations

from pathlib import Path

from . import dispatch, filters, ledger, reducers
from .filters import Registry
from .text import collapse_repeats, estimate_tokens, squeeze

#: A pointer is only worth writing when the cut is real: the raw output is not tiny
#: and the reduction saved a meaningful number of bytes.
POINTER_MIN_BYTES = 512
POINTER_MIN_SAVING = 200

_ENABLED = True
_USER_FILTERS = True
_LEDGER = False
_REGISTRIES: dict[str, Registry] = {}


def configure(
    *,
    enabled: bool | None = None,
    user_filters: bool | None = None,
    ledger_enabled: bool | None = None,
) -> None:
    """Adjust the runtime flags; the plugin calls this from its row config."""
    global _ENABLED, _USER_FILTERS, _LEDGER
    if enabled is not None:
        _ENABLED = enabled
    if user_filters is not None:
        _USER_FILTERS = user_filters
    if ledger_enabled is not None:
        _LEDGER = ledger_enabled


def reset() -> None:
    """Restore defaults and drop cached registries (plugin teardown)."""
    global _ENABLED, _USER_FILTERS, _LEDGER
    _ENABLED, _USER_FILTERS, _LEDGER = True, True, False
    _REGISTRIES.clear()


def enabled() -> bool:
    return _ENABLED


def _registry(cwd: Path) -> Registry:
    key = str(cwd)
    registry = _REGISTRIES.get(key)
    if registry is None:
        registry = Registry.load(cwd) if _USER_FILTERS else Registry(filters.builtin_filters())
        _REGISTRIES[key] = registry
    return registry


def _generic(text: str) -> str:
    """Fold repeated lines and normalise blank runs, without dropping content.

    Deliberately gentler than rtklite's head/tail: blank lines and short output are
    preserved (a ``cat`` of a document must survive), and the bash tool still owns the
    final size cap in ``_agy_body``.
    """
    return "\n".join(squeeze(collapse_repeats(text.splitlines())))


def _deliver(raw: str, reduced: str) -> str:
    """Never worse: a reduction that is not smaller is thrown away."""
    if not reduced.strip():
        return raw
    # A difference that vanishes once trailing whitespace is stripped (a lost final
    # newline) is not a reduction worth making: hand the original back untouched.
    if reduced.rstrip() == raw.rstrip():
        return raw
    return reduced if len(reduced) < len(raw) else raw


def reduce_detail(command: str, output: str) -> tuple[str, str]:
    """Reduce ``output`` for ``command``; return ``(text, kind)``.

    ``kind`` is the reducer name, the filter name, ``"generic"``, or ``"passthrough"``
    (reduction disabled or a reducer raised, so the raw text is returned untouched).
    """
    if not output:
        return output, "passthrough"
    if not _ENABLED:
        return output, "passthrough"

    reducer_name = dispatch.choose(command)
    if reducer_name:
        reducer = reducers.REDUCERS.get(reducer_name)
        if reducer is not None:
            try:
                return _deliver(output, reducer(output)), reducer_name
            except Exception:  # noqa: BLE001 — a reducer must never break the command
                return output, "passthrough"

    try:
        matched = _registry(Path.cwd()).find(command)
    except Exception:  # noqa: BLE001 — a bad user filter must not break the command
        matched = None
    if matched is not None:
        try:
            return _deliver(output, matched.apply(output)), matched.name
        except Exception:  # noqa: BLE001
            return output, "passthrough"

    return _deliver(output, _generic(output)), "generic"


def reduce_output(command: str, output: str) -> str:
    """The public entry: the reduced text, or ``output`` unchanged if not smaller."""
    return reduce_detail(command, output)[0]


def recall_needed(raw: str, reduced: str) -> bool:
    """Whether the model should be told where the full output still lives."""
    return len(raw) >= POINTER_MIN_BYTES and len(raw) - len(reduced) >= POINTER_MIN_SAVING


def note(
    command: str, kind: str, raw_bytes: int, out_bytes: int, exit_code: int, duration_ms: float
) -> None:
    """Record one run in the savings ledger, when the ledger is enabled."""
    if not _LEDGER:
        return
    try:
        ledger.record(
            ledger.Entry(
                command=command,
                kind=kind,
                raw_bytes=raw_bytes,
                out_bytes=out_bytes,
                exit_code=exit_code,
                duration_ms=int(duration_ms),
                cwd=str(Path.cwd()),
            )
        )
    except Exception:  # noqa: BLE001 — accounting must never break a command
        return


def filter_names() -> list[str]:
    """Every filter name that can match, plus the structured reducers."""
    names = _registry(Path.cwd()).names()
    return [*names, *(f"smart:{name}" for name in reducers.REDUCERS)]


def gain(*, graph: bool = False, daily: bool = False, days: int | None = 1) -> str:
    """The savings summary over the recorded ledger."""
    return ledger.render_summary(ledger.load(days), graph=graph, daily=daily)


__all__ = [
    "Registry",
    "configure",
    "enabled",
    "estimate_tokens",
    "filter_names",
    "gain",
    "note",
    "recall_needed",
    "reduce_detail",
    "reduce_output",
    "reset",
]
