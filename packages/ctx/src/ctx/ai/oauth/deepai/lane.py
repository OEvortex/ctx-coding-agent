"""Lane detection.

The lane gate is a server-side window, so the client probes ``/models`` with
candidate lanes on startup and remembers the first one that answers 2xx. The
lane the upstream actually bills on is only observable from ``/theos``
``lane_version`` (recorded by :mod:`ctx.ai.oauth.deepai.checkin`).
"""

from __future__ import annotations

from .constants import LANE_VERSION, MODELS_TIMEOUT, PATH_MODELS
from .credentials import DeepAICredentials
from .http import _request, set_active_lane

#: ``lane_version`` observed on the last ``/theos`` response (server-side
#: current lane — the only drift signal once old lanes are accepted).
_UPSTREAM_LANE_VERSION: int = 0


def _lane_candidates() -> list[str]:
    """Probe order: compiled lane first, then newer guesses, then older ones.

    Must start at the compiled lane — probing old lanes first pins the client
    to a stale lane (the 0.3.37-era ``/models`` accepted everything).
    """
    try:
        base = int(LANE_VERSION)
    except ValueError:
        return [LANE_VERSION]
    out = [str(lane) for lane in range(base, base + 7)]
    out += [str(lane) for lane in range(base - 1, 1, -1)]
    return out


def detect_lane(creds: DeepAICredentials, timeout: float = MODELS_TIMEOUT) -> str:
    """Probe ``/models`` with candidate lanes; first 2xx wins.

    Since 2026-11-19 the upstream accepts every lane ≤ current, so this answers
    "which lane works", not "which lane is current" — the latter is only
    observable via ``/theos`` ``lane_version`` (:func:`upstream_lane_version`).
    """
    last_err: Exception | None = None
    for lane in _lane_candidates():
        try:
            status, _ = _request(
                creds, "GET", PATH_MODELS, timeout=timeout, op="lane probe", lane_version=lane
            )
            if 200 <= status < 300:
                set_active_lane(lane)
                return lane
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    if last_err is not None:
        raise last_err
    return LANE_VERSION


def note_upstream_lane(version: int) -> None:
    """Record the ``lane_version`` the upstream reported on ``/theos``."""
    global _UPSTREAM_LANE_VERSION
    if version > 0:
        _UPSTREAM_LANE_VERSION = version


def upstream_lane_version() -> int:
    """The ``lane_version`` the upstream last reported on ``/theos`` (0 = unknown)."""
    return _UPSTREAM_LANE_VERSION
