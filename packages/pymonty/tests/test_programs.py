"""Whole programs: the kind of code an LLM writes, run end to end."""

from __future__ import annotations

import contextlib

import pytest
from conftest import RunMonty
from pymonty import CollectString, Monty, MontyRuntimeError

REPORT_PROGRAM = """
from dataclasses import dataclass


@dataclass(frozen=True)
class Sale:
    item: str
    quantity: int
    price: float

    @property
    def total(self):
        return self.quantity * self.price


def parse_rows(rows):
    for row in rows:
        parts = [part.strip() for part in row.split(",")]
        if len(parts) != 3:
            raise ValueError(f"bad row: {row!r}")
        yield Sale(parts[0], int(parts[1]), float(parts[2]))


class Report:
    def __init__(self, sales):
        self.sales = list(sales)

    def by_item(self):
        totals = {}
        for sale in self.sales:
            totals[sale.item] = totals.get(sale.item, 0.0) + sale.total
        return totals

    def ranking(self):
        ranked = sorted(self.by_item().items(), key=lambda pair: pair[1], reverse=True)
        return [(name, round(value, 2)) for name, value in ranked]

    def classify(self, value):
        match value:
            case 0:
                return "none"
            case _ if value < 10:
                return "small"
            case _:
                return "large"


rows = fetch()
report = Report(parse_rows(rows))
print(f"{len(report.sales)} sales")
for name, total in report.ranking():
    print(f"  {name:<8} {total:>8.2f}")
names = sorted({sale.item for sale in report.sales if report.classify(sale.total) == "large"})
print("large:", ", ".join(names) or "none")
report.ranking()
"""

ROWS = ["widget, 3, 2.50", "gadget, 1, 20.00", "widget, 2, 2.50", "gizmo, 4, 5.00"]


def test_report_program_end_to_end():
    output = CollectString()
    with Monty() as pool, pool.checkout() as session:
        result = session.feed_run(
            REPORT_PROGRAM, external_lookup={"fetch": lambda: ROWS}, print_callback=output
        )
    assert output.output == (
        "4 sales\n"
        "  gadget      20.00\n"
        "  gizmo       20.00\n"
        "  widget      12.50\n"
        "large: gadget, gizmo\n"
    )
    assert result == [("gadget", 20.0), ("gizmo", 20.0), ("widget", 12.5)]


def test_readme_chocolate_example():
    output = CollectString()
    code = """
kcal = nutrition('chocolate bar')['kcal']
hours = kcal * 4184 / (bulb_watts * 3600)
print(f'a chocolate bar powers a {bulb_watts} W bulb for {hours:.1f} hours')
"""
    with Monty() as pool, pool.checkout() as session:
        session.feed_run(
            code,
            inputs={"bulb_watts": 10},
            external_lookup={"nutrition": lambda food: {"kcal": 230}},
            print_callback=output,
        )
    assert output.output == "a chocolate bar powers a 10 W bulb for 26.7 hours\n"


def test_state_survives_across_feeds():
    with Monty().checkout() as session:
        session.feed_run(
            """
class Account:
    def __init__(self, owner):
        self.owner = owner
        self.balance = 0

    def deposit(self, amount):
        if amount <= 0:
            raise ValueError("amount must be positive")
        self.balance += amount
        return self.balance
"""
        )
        session.feed_run('account = Account("ada")')
        assert session.feed_run("account.deposit(50)") == 50
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("account.deposit(-1)")
        assert str(exc_info.value) == "ValueError: amount must be positive"
        assert session.feed_run("account.balance") == 50


def test_failed_feed_leaves_the_session_usable():
    with Monty().checkout() as session:
        session.feed_run("value = 1")
        with contextlib.suppress(MontyRuntimeError):
            session.feed_run("1 / 0")
        assert session.feed_run("value + 1") == 2


def test_abandoned_generator_threads_are_released():
    """A session closes its live generators, so their hand-off threads exit."""
    import gc
    import threading
    import time

    before = threading.active_count()
    with Monty().checkout() as session:
        session.feed_run(
            "def gen():\n    for i in range(100):\n        yield i\ng = gen()\nnext(g)"
        )
    gc.collect()
    deadline = time.monotonic() + 2.0
    while threading.active_count() > before and time.monotonic() < deadline:
        time.sleep(0.02)
    assert threading.active_count() == before


def test_a_program_can_be_exhaustive_about_the_subset(monty_run: RunMonty):
    """One snippet exercising statements, expressions, classes and exceptions together."""
    code = """
def classify(value):
    match value:
        case int() | float() if value < 0:
            return "negative"
        case int() | float():
            return "non-negative"
        case str() as text if text:
            return f"text:{len(text)}"
        case [*items]:
            return f"list:{sum(items)}"
        case _:
            return "other"


class Accumulator:
    def __init__(self):
        self.results = []

    def add(self, value):
        self.results.append(classify(value))
        return self

    def summary(self):
        return {name: self.results.count(name) for name in set(self.results)}


acc = Accumulator()
for value in [-1, 2, "abc", [1, 2, 3], None]:
    acc.add(value)
summary = acc.summary()
(summary["negative"], summary["non-negative"], summary["text:3"], summary["list:6"])
"""
    assert monty_run(code) == (1, 1, 1, 1)
