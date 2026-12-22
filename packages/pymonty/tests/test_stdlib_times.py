"""The ``times`` seam: ``datetime``, ``time``, ``errno``, ``stat``, ``token``, ``types``, ``ast``.

Each case names the reference page it follows. ``datetime`` is sandbox-native, so the cases also
check that no host ``date``/``datetime``/``timedelta`` instance is reachable from a snippet.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError


def run(monty_run: RunMonty, code: str) -> object:
    return monty_run(code)


def error(monty_run: RunMonty, code: str) -> tuple[str, str]:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    return exc_info.value.exc_type, str(exc_info.value)


# --- datetime: values, repr and str ---------------------------------------------------------


def test_datetime_module_surface(monty_run: RunMonty):
    """datetime.md: five classes and ``UTC``; ``tzinfo``/``MINYEAR``/``MAXYEAR`` are absent."""
    code = """
import datetime
names = (
    'date', 'datetime', 'time', 'timedelta', 'timezone', 'UTC',
    'tzinfo', 'MINYEAR', 'MAXYEAR',
)
sorted(name for name in names if hasattr(datetime, name))
"""
    assert monty_run(code) == ["UTC", "date", "datetime", "time", "timedelta", "timezone"]


def test_datetime_repr_and_str(monty_run: RunMonty):
    """datetime.md: CPython's repr and str, with the module prefix inside ``repr``."""
    code = """
import datetime
(
    repr(datetime.date(2024, 1, 15)),
    str(datetime.date(2024, 1, 15)),
    repr(datetime.datetime(2024, 1, 15, 10, 30)),
    str(datetime.datetime(2024, 1, 15, 10, 30)),
    repr(datetime.timedelta(days=1, seconds=3600)),
    str(datetime.timedelta(days=1, seconds=3600)),
    repr(datetime.time(10, 30)),
    str(datetime.time(10, 30)),
)
"""
    assert monty_run(code) == (
        "datetime.date(2024, 1, 15)",
        "2024-01-15",
        "datetime.datetime(2024, 1, 15, 10, 30)",
        "2024-01-15 10:30:00",
        "datetime.timedelta(days=1, seconds=3600)",
        "1 day, 1:00:00",
        "datetime.time(10, 30)",
        "10:30:00",
    )


def test_timedelta_str_negatives(monty_run: RunMonty):
    """datetime.md: the C layout, where a negative duration keeps its normalized fields."""
    code = """
import datetime
(
    str(datetime.timedelta(days=-1)),
    str(datetime.timedelta(seconds=-1)),
    str(datetime.timedelta(microseconds=-1)),
    str(datetime.timedelta(0)),
)
"""
    assert monty_run(code) == (
        "-1 day, 0:00:00",
        "-1 day, 23:59:59",
        "-1 day, 23:59:59.999999",
        "0:00:00",
    )


def test_timezone_repr_and_identity(monty_run: RunMonty):
    """datetime.md: ``timezone.utc`` is a singleton; other constants allocate on each access."""
    code = """
import datetime
(
    repr(datetime.timezone.utc),
    str(datetime.timezone(datetime.timedelta(seconds=61))),
    datetime.timezone.utc is datetime.timezone(datetime.timedelta(0)),
    datetime.date.min is datetime.date.min,
    datetime.timezone.utc is datetime.timezone.utc,
    datetime.timezone(datetime.timedelta(hours=1), 'A') == datetime.timezone(
        datetime.timedelta(hours=1), 'B'
    ),
)
"""
    assert monty_run(code) == ("datetime.timezone.utc", "UTC+00:01:01", True, False, True, True)


def test_tzinfo_identity_is_kept(monty_run: RunMonty):
    """datetime.md: an aware value keeps the ``tzinfo`` object it was built with."""
    code = """
import datetime
zone = datetime.timezone(datetime.timedelta(hours=1), 'IDENTITY')
value = datetime.datetime(2024, 1, 1, tzinfo=zone)
(value.tzinfo is zone, (value + datetime.timedelta(seconds=1)).tzinfo is zone)
"""
    assert monty_run(code) == (True, True)


def test_no_host_datetime_objects_are_reachable(monty_run: RunMonty):
    """The sandbox owns its values: a snippet cannot reach a host ``datetime`` instance."""
    code = """
import datetime
value = datetime.datetime(2024, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)
(
    isinstance(value, datetime.datetime),
    isinstance(value, datetime.date),
    hasattr(value, '__reduce__'),
    hasattr(value, '__dict__'),
    hasattr(value, '__globals__'),
    isinstance(datetime.datetime.now(), datetime.date),
)
"""
    assert monty_run(code) == (True, True, False, False, False, True)


def test_datetime_arithmetic(monty_run: RunMonty):
    """datetime.md: arithmetic between dates, datetimes and timedeltas."""
    code = """
import datetime
(
    str(datetime.date(2024, 1, 10) + datetime.timedelta(days=5)),
    str(datetime.date(2024, 1, 10) - datetime.date(2024, 1, 1)),
    str(datetime.datetime(2024, 1, 10, 12) - datetime.datetime(2024, 1, 10, 11)),
    str(-datetime.timedelta(days=1, seconds=30)),
    datetime.timedelta(hours=1, minutes=30).total_seconds(),
    str(datetime.timedelta(days=1) * 3),
    str(datetime.timedelta(days=1) / 4),
)
"""
    assert monty_run(code) == (
        "2024-01-15",
        "9 days, 0:00:00",
        "1:00:00",
        "-2 days, 23:59:30",
        5400.0,
        "3 days, 0:00:00",
        "6:00:00",
    )


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("datetime.date(9999, 12, 31) + datetime.timedelta(days=1)", "date value out of range"),
        (
            "datetime.datetime(9999, 12, 31, 23, 59, 59, 999999)"
            " + datetime.timedelta(microseconds=1)",
            "date value out of range",
        ),
        (
            "datetime.timedelta.max + datetime.timedelta(microseconds=1)",
            "days=1000000000; must have magnitude <= 999999999",
        ),
        ("datetime.date(10000, 1, 1)", "year must be in 1..9999, not 10000"),
        ("datetime.date(2024, 13, 1)", "month must be in 1..12, not 13"),
        ("datetime.date(2024, 2, 30)", "day 30 must be in range 1..29 for month 2 in year 2024"),
        ("datetime.time(24)", "hour must be in 0..23, not 24"),
        ("datetime.time(None)", "'None' object cannot be interpreted as an integer"),
        ("datetime.datetime(2024, 1, 1, fold=2)", "fold must be either 0 or 1, not 2"),
        (
            "datetime.time(0, tzinfo=datetime.timedelta(hours=1))",
            "tzinfo argument must be None or of a tzinfo subclass, not type 'timedelta'",
        ),
        (
            "datetime.date(2024, 1, 1).replace(hour=1)",
            "replace() got an unexpected keyword argument 'hour'",
        ),
    ],
)
def test_datetime_errors(monty_run: RunMonty, expression: str, message: str):
    """datetime.md: Monty's own wordings, which name the class without its module."""
    exc_type, text = error(monty_run, f"import datetime\n{expression}")
    assert text == f"{exc_type}: {message}"


def test_aware_and_naive_do_not_compare(monty_run: RunMonty):
    """datetime.md: comparing or subtracting across the aware/naive boundary raises."""
    code = """
import datetime
aware = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
naive = datetime.datetime(2024, 1, 1)
(aware == naive, aware - naive)
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert str(exc_info.value) == (
        "TypeError: can't subtract offset-naive and offset-aware datetimes"
    )
    assert (
        monty_run(
            "import datetime\n"
            "datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc) == "
            "datetime.datetime(2024, 1, 1)"
        )
        is False
    )


def test_astimezone_between_fixed_offsets(monty_run: RunMonty):
    """datetime.md: aware conversions need no local zone; the UTC intermediate is range-checked."""
    code = """
import datetime
eet = datetime.timezone(datetime.timedelta(hours=2), 'EET')
value = datetime.datetime(2024, 6, 15, 12, 30, tzinfo=eet)
(
    repr(value.astimezone(datetime.timezone.utc)),
    repr(datetime.datetime(2024, 1, 1, 1, 0, tzinfo=eet).astimezone(datetime.timezone.utc)),
    value.astimezone(datetime.timezone(datetime.timedelta(hours=1), 'X')).tzname(),
)
"""
    assert monty_run(code) == (
        "datetime.datetime(2024, 6, 15, 10, 30, tzinfo=datetime.timezone.utc)",
        "datetime.datetime(2023, 12, 31, 23, 0, tzinfo=datetime.timezone.utc)",
        "X",
    )
    _, text = error(
        monty_run,
        "import datetime\n"
        "eet = datetime.timezone(datetime.timedelta(hours=2))\n"
        "datetime.datetime(1, 1, 1, tzinfo=eet).astimezone("
        "datetime.timezone(datetime.timedelta(hours=3)))",
    )
    assert text == "OverflowError: date value out of range"


def test_isoformat_and_timespec(monty_run: RunMonty):
    """datetime.md: ``sep``/``timespec`` shape the ISO rendering."""
    code = """
import datetime
value = datetime.datetime(2020, 1, 2, 3, 4, 5, 678901,
                          tzinfo=datetime.timezone(datetime.timedelta(hours=1)))
(
    value.isoformat(),
    value.isoformat(' '),
    value.isoformat('T', 'hours'),
    value.isoformat('T', 'milliseconds'),
    value.isoformat(sep='_', timespec='minutes'),
    datetime.datetime(2024, 1, 1).isoformat('T'),
)
"""
    assert monty_run(code) == (
        "2020-01-02T03:04:05.678901+01:00",
        "2020-01-02 03:04:05.678901+01:00",
        "2020-01-02T03+01:00",
        "2020-01-02T03:04:05.678+01:00",
        "2020-01-02_03:04+01:00",
        "2024-01-01T00:00:00",
    )
    _, text = error(
        monty_run, "import datetime\ndatetime.datetime(2020, 1, 1).isoformat('T', 'bogus')"
    )
    assert text == "ValueError: Unknown timespec value"


def test_fromisoformat_accepts_week_dates(monty_run: RunMonty):
    """datetime.md: the extended ISO week forms parse; the compact forms never do."""
    code = """
import datetime
(str(datetime.date.fromisoformat('2024-W01-1')), str(datetime.date.fromisoformat('2024-W01')))
"""
    assert monty_run(code) == ("2024-01-01", "2024-01-01")


@pytest.mark.parametrize(
    "bad", ["20200101", "T12:30", "12:30:05+01:00:30", "12:30:05.1234567", "25:00"]
)
def test_fromisoformat_refusals(monty_run: RunMonty, bad: str):
    """datetime.md: speedate's narrower grammar, all reported as an invalid isoformat string."""
    _, text = error(monty_run, f"import datetime\ndatetime.time.fromisoformat({bad!r})")
    assert text == f"ValueError: Invalid isoformat string: '{bad}'"


def test_fold_is_not_readable_on_datetime(monty_run: RunMonty):
    """datetime.md: ``fold`` is validated but not stored on ``datetime``; ``time`` keeps it."""
    exc_type, _ = error(monty_run, "import datetime\ndatetime.datetime(2020, 1, 1, fold=1).fold")
    assert exc_type == "AttributeError"
    assert monty_run("import datetime\ndatetime.time(1, fold=1).fold") == 1


def test_clock_reads_and_methods(monty_run: RunMonty):
    """datetime.md: ``today``/``now`` read the clock; ``combine`` drops the time's fold."""
    code = """
import datetime
zone = datetime.timezone(datetime.timedelta(hours=2))
(
    str(datetime.date.today()) == str(datetime.datetime.now())[:10],
    datetime.datetime.now(zone).tzinfo is zone,
    datetime.datetime.now().tzinfo is None,
    str(datetime.datetime.combine(datetime.date(2024, 1, 1), datetime.time(5, 6, fold=1))),
    datetime.date(2024, 6, 15).isocalendar().weekday,
    datetime.date(2024, 6, 15).weekday(),
    datetime.date(2024, 2, 29).toordinal() - datetime.date(2024, 2, 1).toordinal(),
)
"""
    assert monty_run(code) == (True, True, True, "2024-01-01 05:06:00", 6, 5, 28)


def test_strftime_directives(monty_run: RunMonty):
    """datetime.md: glibc's directive set, unknown directives passed through verbatim."""
    code = """
import datetime
value = datetime.datetime(2024, 6, 5, 13, 45, 7, 123456,
                          tzinfo=datetime.timezone(datetime.timedelta(hours=-5), 'EST'))
(
    value.strftime('%Y-%m-%d %H:%M:%S'),
    value.strftime('%B|%b|%A|%a'),
    value.strftime('%I %p|%j|%s'),
    value.strftime('%z|%:z|%Z'),
    value.strftime('%Q'),
    f'{value:%Y-%m-%d}',
    datetime.date(2024, 6, 15).strftime('%H:%M'),
)
"""
    assert monty_run(code) == (
        "2024-06-05 13:45:07",
        "June|Jun|Wednesday|Wed",
        "01 PM|157|1717613107",
        "-0500|-05:00|EST",
        "%Q",
        "2024-06-05",
        "00:00",
    )


def test_strptime_rules(monty_run: RunMonty):
    """datetime.md: ``%Y`` takes one to four digits and format whitespace is optional."""
    code = """
import datetime
(
    str(datetime.datetime.strptime('99', '%Y')),
    str(datetime.datetime.strptime('2024', ' %Y')),
    str(datetime.datetime.strptime('2024-06-15 10:30:45.1', '%Y-%m-%d %H:%M:%S.%f')),
    str(datetime.datetime.strptime('2024-06-15 12:30 +0100', '%Y-%m-%d %H:%M %z').utcoffset()),
)
"""
    assert monty_run(code) == (
        "0099-01-01 00:00:00",
        "2024-01-01 00:00:00",
        "2024-06-15 10:30:45.100000",
        "1:00:00",
    )


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ("'2024-06-15', '%d/%m/%Y'", "time data '2024-06-15' does not match format '%d/%m/%Y'"),
        # `%z` is optional, so a fractional offset is refused as unconsumed text rather than
        # as a format mismatch (datetime.md: the fractional form is rejected outright).
        ("'2024-06-15 10 +010203.5', '%Y-%m-%d %H %z'", "unconverted data remains: +010203.5"),
        ("'2024-06-15 10 +0102:03', '%Y-%m-%d %H %z'", "Inconsistent use of : in +0102:03"),
    ],
)
def test_strptime_refusals(monty_run: RunMonty, arguments: str, message: str):
    """datetime.md: the documented ``strptime`` refusals and wordings."""
    exc_type, text = error(monty_run, f"import datetime\ndatetime.datetime.strptime({arguments})")
    assert exc_type == "ValueError"
    assert message in text


def test_date_strptime_is_absent(monty_run: RunMonty):
    """datetime.md: ``date.strptime`` (added in CPython 3.14) is not implemented."""
    exc_type, _ = error(monty_run, "import datetime\ndatetime.date.strptime('2024', '%Y')")
    assert exc_type == "AttributeError"


# --- time ----------------------------------------------------------------------------------


def test_time_struct_time_shape(monty_run: RunMonty):
    """time.md: eleven items, named fields, and no ``struct_time`` name in the module."""
    code = """
import time
stamp = time.gmtime(0)
(
    stamp[:6],
    len(stamp),
    (stamp.tm_wday, stamp.tm_yday, stamp.tm_isdst),
    (stamp.tm_gmtoff, stamp.tm_zone),
    type(stamp).__name__,
    hasattr(time, 'struct_time'),
)
"""
    assert monty_run(code) == (
        (1970, 1, 1, 0, 0, 0),
        11,
        (3, 1, 0),
        (0, "UTC"),
        "namedtuple",
        False,
    )


def test_time_conversions(monty_run: RunMonty):
    """time.md: UTC conversion functions, ``asctime``/``ctime`` and ``mktime``."""
    code = """
import time
mid = time.gmtime(1718451000)
(
    (mid.tm_year, mid.tm_mon, mid.tm_mday, mid.tm_hour, mid.tm_min),
    time.gmtime(-1.9).tm_sec,
    time.asctime(time.gmtime(0)),
    time.ctime(0),
    time.mktime(time.localtime(1718451000)),
    time.localtime(0).tm_zone,
)
"""
    assert monty_run(code) == (
        (2024, 6, 15, 11, 30),
        58,
        "Thu Jan  1 00:00:00 1970",
        "Thu Jan  1 00:00:00 1970",
        1718451000.0,
        "UTC",
    )


def test_time_zone_constants_and_process_clocks(monty_run: RunMonty):
    """time.md: the default session zone is UTC and the process clocks are zero."""
    code = """
import time
(time.timezone, time.altzone, time.daylight, time.tzname,
 time.process_time(), time.thread_time_ns())
"""
    assert monty_run(code) == (0, 0, 0, ("UTC", "UTC"), 0.0, 0)


def test_time_wall_clocks_read_the_clock(monty_run: RunMonty):
    """time.md: every wall clock is the epoch clock, so ``monotonic`` is not small."""
    code = """
import time
start = time.time()
(time.monotonic() >= start, abs(time.time_ns() / 1e9 - start) < 60, time.sleep(0))
"""
    assert monty_run(code) == (True, True, None)


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("time.gmtime(0, 1)", "gmtime() takes at most 1 argument (2 given)"),
        ("time.gmtime(seconds=0)", "gmtime() takes no keyword arguments"),
        ("time.time(1)", "time.time() takes no arguments (1 given)"),
        ("time.sleep()", "time.sleep() takes exactly one argument (0 given)"),
        ("time.sleep('a')", "must be real number, not str"),
        ("time.sleep(-1)", "sleep length must be non-negative"),
        ("time.sleep(float('nan'))", "Invalid value NaN (not a number)"),
        ("time.sleep(1e18)", "timestamp out of range for C PyTime_t"),
        ("time.asctime(None)", "Tuple or struct_time argument required"),
        ("time.mktime((1, 2))", "mktime(): illegal time tuple argument"),
        ("time.strftime('%Y', (2024, 13, 15, 12, 30, 0, 0, 1, 0))", "month out of range"),
        ("time.strftime('%a', (2024, 1, 1, 0, 0, 0, -2, 1, -1))", "day of week out of range"),
        ("time.strftime('%j', (2024, 1, 1, 0, 0, 0, 0, 367, -1))", "day of year out of range"),
    ],
)
def test_time_errors(monty_run: RunMonty, expression: str, message: str):
    """time.md: the C functions' argument errors and tuple validation."""
    exc_type, text = error(monty_run, f"import time\n{expression}")
    assert text == f"{exc_type}: {message}"


def test_time_strftime_uses_the_tuple_fields(monty_run: RunMonty):
    """time.md: ``%a``/``%j``/``%w``/``%U`` print the tuple's own fields, not recomputed ones."""
    code = """
import time
claimed = (2024, 6, 15, 12, 30, 0, 0, 1, 0)
(
    time.strftime('%a|%A|%d|%m|%j|%w|%u|%U|%W', claimed),
    time.strftime('%z', time.gmtime(0)),
    time.strftime('%%Y literal', time.gmtime(0)),
)
"""
    assert monty_run(code) == ("Mon|Monday|15|06|001|1|1|00|01", "+0000", "%Y literal")


def test_time_strptime_defaults_and_round_trip(monty_run: RunMonty):
    """time.md: unset fields come from 1900-01-01 and ``tm_isdst`` stays unknown."""
    code = """
import time
parsed = time.strptime('2026-01-02', '%Y-%m-%d')
timed = time.strptime('12:30', '%H:%M')
(
    (parsed.tm_year, parsed.tm_mon, parsed.tm_mday, parsed.tm_wday, parsed.tm_yday),
    parsed.tm_isdst,
    timed[:6],
    time.strptime(time.asctime(time.gmtime(0)))[:6],
    time.strptime('2023 366', '%Y %j')[:3],
)
"""
    assert monty_run(code) == (
        (2026, 1, 2, 4, 2),
        -1,
        (1900, 1, 1, 12, 30, 0),
        (1970, 1, 1, 0, 0, 0),
        (2024, 1, 1),
    )


# --- errno, stat, token, types, ast --------------------------------------------------------


def test_errno_table(monty_run: RunMonty):
    """errno.md: Linux's numbers and names whoever the host is, with Linux's preferred aliases."""
    code = """
import errno
(
    (errno.EACCES, errno.EEXIST, errno.ENOENT),
    (errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK, errno.EDEADLOCK),
    (errno.EOPNOTSUPP, errno.ENOTSUP),
    (errno.errorcode[11], errno.errorcode[35], errno.errorcode[95]),
    len(errno.errorcode),
    (hasattr(errno, 'strerror'), hasattr(errno, 'EFTYPE'), hasattr(errno, 'WSAEINTR')),
    [name for code, name in errno.errorcode.items() if getattr(errno, name) != code],
)
"""
    assert monty_run(code) == (
        (13, 17, 2),
        (11, 11, 35, 35),
        (95, 95),
        ("EAGAIN", "EDEADLOCK", "ENOTSUP"),
        131,
        (False, False, False),
        [],
    )


def test_errno_missing_key(monty_run: RunMonty):
    """errno.md: a missing ``errorcode`` key follows the ``KeyError`` text limitation."""
    exc_type, text = error(monty_run, "import errno\nerrno.errorcode[0]")
    assert (exc_type, text) == ("KeyError", "KeyError: 0")


def test_stat_is_the_portable_source(monty_run: RunMonty):
    """modules.md: the vendored ``stat`` masks modes instead of rejecting them."""
    code = """
import stat
(
    stat.S_ISDIR(0o040755), stat.S_ISREG(0o040755), stat.S_ISDIR(-1),
    stat.S_IMODE(0o104755), stat.filemode(0o104755), stat.filemode(0o041777),
    (stat.S_IFDIR, stat.S_IFWHT, stat.SF_SETTABLE),
)
"""
    assert monty_run(code) == (
        True,
        False,
        False,
        0o4755,
        "-rwsr-xr-x",
        "drwxrwxrwt",
        (0o040000, 0, 0xFFFF0000),
    )


def test_token_table_matches_the_vendored_source(monty_run: RunMonty):
    """token.md: CPython 3.15's generated table, including the ``TSTRING_*`` names."""
    code = """
import token
(
    (token.ENDMARKER, token.OP, token.TSTRING_START, token.COMMENT, token.N_TOKENS),
    len(token.tok_name),
    token.tok_name[token.N_TOKENS],
    token.EXACT_TOKEN_TYPES[':='] == token.COLONEQUAL,
    token.ISTERMINAL(-1), token.ISNONTERMINAL(256), token.ISEOF(token.ENDMARKER),
    token.__all__[:2],
)
"""
    assert monty_run(code) == (
        (0, 55, 62, 65, 69),
        71,
        "N_TOKENS",
        True,
        True,
        True,
        True,
        ["tok_name", "ISTERMINAL"],
    )


def test_types_omits_the_class_shaped_names(monty_run: RunMonty):
    """types.md: the names Monty does not provide, and the ones it does."""
    code = """
import types
(
    [name for name in (
        'SimpleNamespace', 'MappingProxyType', 'MethodType', 'DynamicClassAttribute',
        'CodeType', 'FrameType', 'TracebackType',
    ) if hasattr(types, name)],
    isinstance(None, types.NoneType),
    isinstance(lambda: None, types.FunctionType),
    types.LambdaType is types.FunctionType,
    types.BuiltinMethodType is types.BuiltinFunctionType,
)
"""
    assert monty_run(code) == ([], True, True, True, True)


def test_ast_literal_eval(monty_run: RunMonty):
    """ast.md: literals only, and a non-string argument raises ``ValueError`` without a repr."""
    code = """
import ast
(
    ast.literal_eval('[-1 + 2j, 3 - 4j]'),
    ast.literal_eval('{1, 2}'),
    ast.literal_eval("b'x'"),
    ast.literal_eval('  [1, (2, 3)]'),
)
"""
    assert monty_run(code) == ([-1 + 2j, 3 - 4j], {1, 2}, b"x", [1, (2, 3)])


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("'1 + 2'", "malformed node or string"),
        ("'(lambda: 42)()'", "malformed node or string"),
        ("42", "malformed node or string"),
    ],
)
def test_ast_refusals(monty_run: RunMonty, source: str, message: str):
    """ast.md: unsupported input is a plain ``ValueError`` with no node representation."""
    exc_type, text = error(monty_run, f"import ast\nast.literal_eval({source})")
    assert (exc_type, text) == ("ValueError", f"ValueError: {message}")


def test_modules_stay_stdlib_only(monty_run: RunMonty):
    """The seam imports nothing outside the stdlib and ``pymonty`` at sandbox runtime."""
    code = """
import datetime
import time
import errno
import stat
import token
import types
import ast
(
    repr(datetime.datetime(2024, 1, 1))[0],
    time.gmtime(0).tm_zone,
    errno.ENOENT,
    stat.S_IFREG,
    token.NAME,
    isinstance(None, types.NoneType),
    ast.literal_eval('1'),
)
"""
    assert monty_run(code) == ("d", "UTC", 2, 0o100000, 1, True, 1)


def test_time_sleep_is_charged_to_the_session_budget(monkeypatch: pytest.MonkeyPatch):
    """time.md: a sleep is charged against ``max_total_sleep_secs`` before the host waits."""
    from pymonty import Monty

    class Observing:
        """The session's real tracker with the sleep it is charged recorded for the test."""

        def __init__(self, inner: Any, charged: list[float]) -> None:
            self.inner = inner
            self.charged = charged

        def __getattr__(self, name: str) -> Any:
            return getattr(self.inner, name)

        def sandbox_sleep(self, seconds: float) -> None:
            self.charged.append(seconds)
            self.inner.sandbox_sleep(seconds)

    charged: list[float] = []
    with Monty() as pool, pool.checkout() as session:
        session.feed_run("1")
        monkeypatch.setattr(
            session._interp, "resources", Observing(session._interp.resources, charged)
        )
        assert session.feed_run("import time\ntime.sleep(0.01)") is None
    assert charged == [0.01]

    class Capped:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self.inner, name)

        def sandbox_sleep(self, seconds: float) -> None:
            raise ValueError(f"max_total_sleep_secs exceeded, asked for {seconds}")

    with Monty() as pool, pool.checkout() as session:
        session.feed_run("1")
        monkeypatch.setattr(session._interp, "resources", Capped(session._interp.resources))
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("import time\ntime.sleep(1)")
    assert exc_info.value.exc_type == "ValueError"
    assert "max_total_sleep_secs exceeded" in str(exc_info.value)
