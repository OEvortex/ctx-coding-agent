"""``repl`` — the vx plugin that draws live ``run_python`` names above the composer.

Mounted through the ``tui`` bundle like every vx UI addition: the plugin never
touches ``app.py``, it reads the data :mod:`ctx.code.tools.repl` publishes after
each program and contributes a status segment plus a few compact frame rows.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from ctx.code.tools import repl
from ctx.plugins.plugin import plugin


class Config(BaseModel):
    enabled: bool = True
    rows: int = 3
    segment: bool = True


def frame_rows(config: Config):
    def render(frame: Any) -> list[str]:
        if not config.enabled or config.rows <= 0:
            return []
        state = repl.snapshot()
        if not state.entries:
            return []
        from ctx.term import ansi, theme

        style = theme.current().dim_style
        shown = min(config.rows, max(1, frame.height // 8))
        width = max(20, frame.cols - 2)
        header = (
            "REPL" + (f" · {state.cell}" if state.cell else "") + f" · {len(state.entries)} names"
        )
        lines = [f" {style}{ansi.clip_ellipsis(header, width)}{ansi.RESET}"]
        for entry in state.entries[:shown]:
            lines.append(f" {style}{entry.row(width)}{ansi.RESET}")
        return lines

    return render


def status_segment(config: Config):
    def render(_frame: Any) -> str:
        if not config.enabled or not config.segment:
            return ""
        state = repl.snapshot()
        if not state.entries:
            return ""
        return f"REPL {len(state.entries)}"

    return render


@plugin(name="repl", config=Config)
def apply(ctx: Any, config: Config) -> None:
    tui = getattr(ctx, "tui", None)
    if tui is not None:
        ctx.effect(tui.frame_rows(frame_rows(config)))
        ctx.effect(tui.status_segment(status_segment(config)))
    ctx.effect(repl.clear)


PLUGIN = apply

#: vx contributes this row to the ``tui`` bundle so any profile can inject ``ctx.tui``.
CONTRIBUTED_ROWS: tuple[tuple[str, str], ...] = (("repl", "ctx.code.tools.repl.plugin:PLUGIN"),)


def contribute_rows() -> None:
    """Add vx's REPL row to the ``tui`` bundle, once, before the profile is composed."""
    from ctx.plugins.builtins import BUNDLES
    from ctx.plugins.loader import Row

    rows = BUNDLES.setdefault("tui", [])
    present = {getattr(row, "id", None) for row in rows}
    for row_id, name in CONTRIBUTED_ROWS:
        if row_id not in present:
            rows.append(Row(id=row_id, name=name))
            present.add(row_id)


contribute_row = contribute_rows

__all__ = ["CONTRIBUTED_ROWS", "PLUGIN", "Config", "apply", "contribute_row", "contribute_rows"]
