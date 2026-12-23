"""``ctx.reduce`` — the reduction surface other plugins and commands can address."""

from __future__ import annotations

from . import filter_names, gain, reduce_detail, reduce_output


class ReduceService:
    """Reduce captured command output, inspect the filters, read the savings ledger.

    A plugin written against this service never imports the reduce package's
    internals, which keeps the row list the only thing that decides whether
    reduction is mounted.
    """

    def reduce(self, command: str, output: str) -> str:
        return reduce_output(command, output)

    def detail(self, command: str, output: str) -> tuple[str, str]:
        return reduce_detail(command, output)

    def filters(self) -> list[str]:
        return filter_names()

    def gain(self, *, graph: bool = False, daily: bool = False, days: int | None = 1) -> str:
        return gain(graph=graph, daily=daily, days=days)
