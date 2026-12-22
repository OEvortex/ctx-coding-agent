"""The recorded parity corpus for ``math``, ``decimal``, ``random`` and ``statistics``.

``data/maths_parity.jsonl`` holds 1491 snippets, each with the answer CPython 3.14 gave when the
corpus was recorded: the module, the code (without the ``decimal`` import prologue) and the
expected ``repr``. The sandbox must reproduce every recorded answer, including the exception
text, so the check is version-independent — the live host comparison that produced the corpus
stays outside the package, because host wording moves between Python versions.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from sandbox import Monty

CORPUS = Path(__file__).with_name("data") / "maths_parity.jsonl"
DECIMAL_PROLOGUE = "from decimal import *\nfrom decimal import Decimal, getcontext\n"
SIGNAL = re.compile(r"\[<class 'decimal\.(\w+)'>\]")
RUNTIME_PREFIX = "MontyRuntimeError: "


def load() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with CORPUS.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


CASES = load()


def normalise(text: str) -> str:
    match = SIGNAL.search(text)
    return f"error:{match.group(1)}" if match else text


def label(case: dict[str, str]) -> str:
    return f"{case['module']}: {case['code'].splitlines()[-1][:60]}"


def run(pool: Monty, module: str, code: str) -> str:
    source = DECIMAL_PROLOGUE + code if module == "decimal" else f"import {module}\n{code}"
    with pool.checkout() as session:
        try:
            answer = normalise(repr(session.feed_run(source)))
        except Exception as exc:
            answer = normalise(f"{type(exc).__name__}: {exc}").removeprefix(RUNTIME_PREFIX)
    return answer


@pytest.mark.parametrize("case", CASES, ids=[label(case) for case in CASES])
def test_recorded_answer(pool: Monty, case: dict[str, Any]) -> None:
    assert run(pool, case["module"], case["code"]) == case["expect"]


def test_corpus_is_whole_and_balanced() -> None:
    counts = {module: 0 for module in ("decimal", "math", "random", "statistics")}
    for case in CASES:
        counts[case["module"]] += 1
    assert counts == {"decimal": 1343, "math": 93, "random": 32, "statistics": 23}
    assert all(case["expect"] for case in CASES)
