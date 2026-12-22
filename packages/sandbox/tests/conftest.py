"""Shared fixtures, mirroring the reference Monty suite without its optional deps."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol

import pytest
from sandbox import Monty, MontySession


class RunMonty(Protocol):
    def __call__(
        self,
        code: str,
        *,
        inputs: dict[str, Any] | None = None,
        external_lookup: dict[str, Any] | None = None,
        print_callback: Any = None,
    ) -> Any: ...


@pytest.fixture(scope="session")
def pool() -> Iterator[Monty]:
    """One pool shared by the whole session, like the reference suite."""
    with Monty() as p:
        yield p


@pytest.fixture
def session(pool: Monty) -> Iterator[MontySession]:
    with pool.checkout() as s:
        yield s


@pytest.fixture
def monty_run(pool: Monty) -> RunMonty:
    """Runs one snippet in a fresh session and returns its result."""

    def run(
        code: str,
        *,
        inputs: dict[str, Any] | None = None,
        external_lookup: dict[str, Any] | None = None,
        print_callback: Any = None,
    ) -> Any:
        with pool.checkout() as s:
            return s.feed_run(
                code, inputs=inputs, external_lookup=external_lookup, print_callback=print_callback
            )

    return run
