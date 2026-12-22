"""Timing for ``get_tool_definitions`` over the real toolset. Not collected by pytest.

    uv run python packages/ctx/tests/bench_tool_definitions.py

Reports the cold (cache-empty) and warm cost, and how much of the cold cost is
``model_json_schema()`` — the part the schema cache removes per request.
"""

from __future__ import annotations

import statistics
import time
from typing import cast

from ctx.agent.tools import BaseTool, clear_tool_schema_cache, define_tool, get_tool_definitions
from pydantic import BaseModel

REPEATS = 100


def toolset() -> list[BaseTool]:
    try:
        from ctx.code.tools import get_tools
    except ImportError:  # ctx-code is not installed alongside ctx
        return [
            define_tool(
                "search",
                "Search the workspace.",
                {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "What to look for."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                    },
                    "required": ["query"],
                },
                execute=lambda args, ctx: "",
            )
        ]
    return get_tools()


def timed(tools: list[BaseTool]) -> float:
    started = time.perf_counter()
    get_tool_definitions(tools)
    return (time.perf_counter() - started) * 1000


def main() -> None:
    tools = toolset()
    print(f"toolset: {len(tools)} tools — {', '.join(t.name for t in tools)}")

    clear_tool_schema_cache()
    print(f"cold (cache empty):  {timed(tools):.2f} ms")

    samples = [timed(tools) for _ in range(REPEATS)]
    samples.sort()
    print(
        f"warm ({REPEATS} calls):   median {statistics.median(samples):.2f} ms, "
        f"p95 {samples[int(0.95 * len(samples)) - 1]:.2f} ms"
    )

    models = {cast("type[BaseModel]", t.params) for t in tools if not hasattr(t, "parameters")}
    started = time.perf_counter()
    for model in models:
        model.model_json_schema()
    elapsed = (time.perf_counter() - started) * 1000
    print(f"model_json_schema x{len(models)} (uncached): {elapsed:.2f} ms")


if __name__ == "__main__":
    main()
