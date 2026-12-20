"""Make the benchmark suite runnable under pytest, without making it depend on it.

``pytest packages/term/benchmarks`` runs each case once with a tiny budget and
asserts it produced something; ``pytest packages/term/benchmarks --bench``
runs the real measurement and prints the table. The plain script
(``python benchmarks/bench.py``) needs neither pytest nor a marker.
"""

from __future__ import annotations

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--bench",
        action="store_true",
        default=False,
        help="run the full benchmark suite instead of the smoke checks",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "bench: real benchmark measurement (needs --bench)")
