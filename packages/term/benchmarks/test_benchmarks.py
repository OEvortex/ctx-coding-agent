"""The benchmark suite under pytest: smoke by default, measurement with --bench."""

from __future__ import annotations

import pytest

from benchmarks import bench
from benchmarks.harness import run_case


@pytest.mark.parametrize("case", bench.cases(), ids=lambda case: case.name)
def test_case_produces_output(case: bench.Case) -> None:
    """Every case runs and renders something; a broken fixture would render nothing."""
    bench.pin_environment()
    output = case.fn()
    assert output is not None
    if not case.may_be_empty:
        assert output


def test_benchmark_report(pytestconfig: pytest.Config) -> None:
    if not pytestconfig.getoption("--bench"):
        pytest.skip("pass --bench to measure")
    bench.pin_environment()
    stats = [
        run_case(case.name, case.fn, budget_s=0.1, warmup=1, max_iters=case.max_iters)
        for case in bench.cases()
    ]
    print()
    for item in stats:
        print(item.line())
