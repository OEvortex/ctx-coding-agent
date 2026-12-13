"""Open URLs without letting the browser launcher scribble on the TUI.

The implementation lives in :mod:`ctx.core.openurl` so provider login flows in
``ctx.ai`` can use it too (``ctx.ai`` must not import ``ctx.code``). This module
stays as the TUI-facing name.
"""

from __future__ import annotations

from ctx.core.openurl import browser_candidates as _browser_candidates
from ctx.core.openurl import open_url_detached

__all__ = ["_browser_candidates", "open_url_detached"]
