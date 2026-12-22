"""The ``pydantic`` module: ``TypeAdapter`` validation with pydantic's own messages.

The reference implements this module in Rust against its own heap, and that source is the only
contract (there is no ``docs/limitations`` page for it), so the pins here are its behaviour: the
error catalogue's exact ``type``/``msg`` pairs, the lax coercion rules of ``input/shared.rs``, and
``str(exc)``'s layout. The reference's own case files run whole at the end of the module.
"""

from __future__ import annotations

import pathlib

import pytest
from conftest import RunMonty
from pymonty import Monty

CASE_DIR = pathlib.Path(__file__).resolve().parents[3] / "reff" / "crates" / "monty" / "test_cases"


def _errors(monty_run: RunMonty, hint: str, value: str, **kwargs: str) -> list[dict]:
    """``TypeAdapter(hint).validate_python(value)``'s reported errors, url-free."""
    extra = "".join(f", {key}={item}" for key, item in kwargs.items())
    code = f"""\
from decimal import Decimal
from pydantic import TypeAdapter, ValidationError
adapter = TypeAdapter({hint})
try:
    adapter.validate_python({value}{extra})
except ValidationError as exc:
    failed = exc.errors(include_url=False)
else:
    failed = None
failed
"""
    return monty_run(code)


def test_the_module_reports_its_version(monty_run: RunMonty) -> None:
    assert monty_run("import pydantic\n(pydantic.VERSION, pydantic.__version__)") == (
        "2.14.4",
        "2.14.4",
    )


def test_an_exact_value_passes_through_unconverted(monty_run: RunMonty) -> None:
    assert monty_run("from pydantic import TypeAdapter\nTypeAdapter(int).validate_python(7)") == 7
    code = """\
from pydantic import TypeAdapter
text = 'abc'
TypeAdapter(str).validate_python(text) is text
"""
    assert monty_run(code) is True


def test_lax_int_coercion_follows_pydantic(monty_run: RunMonty) -> None:
    code = """\
from decimal import Decimal
from pydantic import TypeAdapter
adapter = TypeAdapter(int)
[
    adapter.validate_python('1_000'),
    adapter.validate_python(' 12 '),
    adapter.validate_python('+5'),
    adapter.validate_python('007'),
    adapter.validate_python('1.0'),
    adapter.validate_python(b'7'),
    adapter.validate_python(Decimal('1E+3')),
    adapter.validate_python(True),
]
"""
    assert monty_run(code) == [1000, 12, 5, 7, 1, 7, 1000, 1]


def test_a_fractional_input_reports_int_from_float(monty_run: RunMonty) -> None:
    assert _errors(monty_run, "int", "2.5") == [
        {
            "type": "int_from_float",
            "loc": (),
            "msg": "Input should be a valid integer, got a number with a fractional part",
            "input": 2.5,
        }
    ]


def test_strict_mode_refuses_every_coercion(monty_run: RunMonty) -> None:
    assert _errors(monty_run, "int", "'1'", strict="True")[0]["type"] == "int_type"
    assert _errors(monty_run, "int", "True", strict="True")[0]["type"] == "int_type"
    assert _errors(monty_run, "bool", "'yes'", strict="True")[0]["type"] == "bool_type"
    assert _errors(monty_run, "str", "b'bytes'", strict="True")[0]["type"] == "string_type"


def test_text_over_4300_digits_is_refused_by_size(monty_run: RunMonty) -> None:
    code = """\
from pydantic import TypeAdapter, ValidationError
adapter = TypeAdapter(int)
try:
    adapter.validate_python('1' * 4301)
except ValidationError as exc:
    error = exc.errors(include_url=False)[0]
(error['type'], error['msg'])
"""
    assert monty_run(code) == (
        "int_parsing_size",
        "Unable to parse input string as an integer, exceeded maximum size",
    )


def test_bool_accepts_pydantic_s_words(monty_run: RunMonty) -> None:
    code = """\
from pydantic import TypeAdapter
adapter = TypeAdapter(bool)
[adapter.validate_python(value) for value in ('yes', 'ON', 't', 1, 1.0, b'true')]
"""
    assert monty_run(code) == [True] * 6
    code = """\
from pydantic import TypeAdapter
adapter = TypeAdapter(bool)
[adapter.validate_python(value) for value in ('no', 'OFF', 'f', 0, 0.0, b'0')]
"""
    assert monty_run(code) == [False] * 6


def test_a_number_that_is_not_a_boolean_reports_parsing(monty_run: RunMonty) -> None:
    assert _errors(monty_run, "bool", "2")[0]["type"] == "bool_parsing"
    assert _errors(monty_run, "bool", "10**30")[0]["type"] == "bool_type"


def test_bytes_decode_failure_is_a_unicode_error(monty_run: RunMonty) -> None:
    assert _errors(monty_run, "str", "b'\\xff'")[0]["type"] == "string_unicode"


def test_decimal_strict_mode_names_the_class(monty_run: RunMonty) -> None:
    assert _errors(monty_run, "Decimal", "'1'", strict="True") == [
        {
            "type": "is_instance_of",
            "loc": (),
            "msg": "Input should be an instance of Decimal",
            "input": "1",
            "ctx": {"class": "Decimal"},
        }
    ]


def test_a_non_finite_decimal_is_refused(monty_run: RunMonty) -> None:
    assert _errors(monty_run, "Decimal", "Decimal('nan')")[0]["type"] == "finite_number"


def test_any_returns_the_same_object(monty_run: RunMonty) -> None:
    code = """\
from typing import Any
from pydantic import TypeAdapter
shared = [1, 2]
TypeAdapter(Any).validate_python(shared) is shared
"""
    assert monty_run(code) is True


def test_the_exception_renders_pydantic_s_layout(monty_run: RunMonty) -> None:
    code = """\
from pydantic import TypeAdapter, ValidationError
try:
    TypeAdapter(int).validate_python(2.5)
except ValidationError as exc:
    seen = (exc.error_count(), exc.title, str(exc))
else:
    seen = None
seen
"""
    count, title, text = monty_run(code)
    assert (count, title) == (1, "int")
    assert text.splitlines()[0] == "1 validation error for int"
    assert text.splitlines()[1] == (
        "  Input should be a valid integer, got a number with a fractional part "
        "[type=int_from_float, input_value=2.5, input_type=float]"
    )
    assert text.splitlines()[2].strip() == (
        "For further information visit https://errors.pydantic.dev/2.14/v/int_from_float"
    )


#: The families this module implements so far. `containers`, `dataclass`, `dump`, `dump_depth`,
#: `errors`, `json` and `type_adapter` are the remaining slices; each joins this tuple with the
#: commit that implements it, so the suite never claims behaviour it does not have.
_IMPLEMENTED = ("pydantic__scalars", "pydantic__temporal", "pydantic__dump_depth")

Pydantic_CASES = (
    [name for name in _IMPLEMENTED if (CASE_DIR / f"{name}.py").exists()]
    if CASE_DIR.exists()
    else []
)


@pytest.mark.skipif(not Pydantic_CASES, reason="the reference case files are not checked out")
@pytest.mark.parametrize("name", Pydantic_CASES)
def test_reference_pydantic_case_file_runs_whole(pool: Monty, name: str) -> None:
    """Monty's own fixture, run as one feed."""
    source = (CASE_DIR / f"{name}.py").read_text(encoding="utf-8")
    with pool.checkout() as session:
        session.feed_run(source)
