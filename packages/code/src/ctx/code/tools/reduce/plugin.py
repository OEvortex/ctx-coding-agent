"""``reduce`` — the built-in plugin that mounts command-output reduction on ctx.

Reduction also works as a plain import (``bash`` calls :func:`reduce_output` directly),
so headless runs and tests never depend on this row. Composing the row is what makes
it addressable as ``ctx.reduce`` and what applies the profile's ``enabled`` /
``ledger`` / ``user_filters`` settings to the running process.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from ctx.plugins.plugin import plugin

from . import configure, reset
from .service import ReduceService


class Config(BaseModel):
    enabled: bool = True
    ledger: bool = False
    user_filters: bool = True


@plugin(name="reduce", config=Config)
def apply(ctx: Any, config: Config) -> None:
    configure(
        enabled=config.enabled, user_filters=config.user_filters, ledger_enabled=config.ledger
    )
    ctx.provide("reduce", ReduceService())
    ctx.effect(reset)


PLUGIN = apply

#: vx contributes this row to the ``base`` bundle: reduction helps headless runs too.
CONTRIBUTED_ROWS: tuple[tuple[str, str], ...] = (
    ("reduce", "ctx.code.tools.reduce.plugin:PLUGIN"),
)


def contribute_rows() -> None:
    """Add vx's reduce row to the ``base`` bundle, once, before the profile is composed."""
    from ctx.plugins.builtins import BUNDLES
    from ctx.plugins.loader import Row

    rows = BUNDLES.setdefault("base", [])
    present = {getattr(row, "id", None) for row in rows}
    for row_id, name in CONTRIBUTED_ROWS:
        if row_id not in present:
            rows.append(Row(id=row_id, name=name))
            present.add(row_id)


contribute_row = contribute_rows


__all__ = ["CONTRIBUTED_ROWS", "PLUGIN", "Config", "contribute_row", "contribute_rows"]
