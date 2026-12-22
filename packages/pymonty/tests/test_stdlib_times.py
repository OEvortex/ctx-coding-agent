"""The ``times`` seam: ``datetime``, ``time``, ``errno``, ``stat``, ``token``, ``types``, ``ast``.

Each case names the reference page it follows. ``datetime`` is sandbox-native, so the cases also
check that no host ``date``/``datetime``/``timedelta`` instance is reachable from a snippet.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import pytest
from conftest import RunMonty
from pymonty import Monty, MontyRuntimeError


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


def test_replace_takes_positional_arguments(monty_run: RunMonty):
    """datetime.md: ``replace`` binds like CPython's clinic, positions included."""
    code = """
import datetime
value = datetime.datetime(2024, 6, 15, 10, 30, 45, 123456)
(
    repr(value.replace(2025)),
    repr(value.replace(2025, 7, 1, 2)),
    repr(value.replace(2024, 6, 15, 10, 30, 45, 123456, None, fold=1)),
    repr(datetime.date(2024, 6, 15).replace(2025, 1, 2)),
    repr(datetime.time(1, 2).replace(3, 4)),
)
"""
    assert monty_run(code) == (
        "datetime.datetime(2025, 6, 15, 10, 30, 45, 123456)",
        "datetime.datetime(2025, 7, 1, 2, 30, 45, 123456)",
        "datetime.datetime(2024, 6, 15, 10, 30, 45, 123456)",
        "datetime.date(2025, 1, 2)",
        "datetime.time(3, 4)",
    )


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        (
            "datetime.datetime(2024, 6, 15).replace(1, 2, 3, 4, 5, 6, 7, None, 0, 1)",
            "replace() takes at most 9 arguments (10 given)",
        ),
        (
            "datetime.datetime(2024, 6, 15).replace(1, 2, 3, 4, 5, 6, 7, None, 0)",
            "replace() takes at most 8 positional arguments (9 given)",
        ),
        (
            "datetime.date(2024, 6, 15).replace(1, 2, 3, 4)",
            "replace() takes at most 3 arguments (4 given)",
        ),
        (
            "datetime.time(1).replace(1, 2, 3, 4, 5, 6)",
            "replace() takes at most 5 positional arguments (6 given)",
        ),
        (
            "datetime.datetime(2024, 6, 15).replace(2025, year=2026)",
            "argument for replace() given by name ('year') and position (1)",
        ),
        (
            "datetime.datetime(2024, 6, 15).replace(bogus=1)",
            "replace() got an unexpected keyword argument 'bogus'",
        ),
    ],
)
def test_replace_argument_errors(monty_run: RunMonty, expression: str, message: str):
    """CPython's clinic counts the total first, then the positions, then the keywords."""
    exc_type, text = error(monty_run, f"import datetime\n{expression}")
    assert exc_type == "TypeError"
    assert message in text


def test_strptime_week_and_alias_directives(monty_run: RunMonty):
    """datetime.md: ``%U``/``%W``/``%V`` week dates, ``%j`` precedence and the aliases."""
    code = """
import datetime
(
    str(datetime.datetime.strptime('01 1', '%W %w')),
    str(datetime.datetime.strptime('2020 01 1', '%G %V %u')),
    str(datetime.datetime.strptime('2024-03-01 060', '%Y-%m-%d %j')),
    str(datetime.datetime.strptime('2023 366', '%Y %j')),
    str(datetime.datetime.strptime('2023 W01 1 010', '%Y W%W %w %j')),
    str(datetime.datetime.strptime('06/15/24 10:30:45', '%x %X')),
    str(datetime.datetime.strptime('Sat Jun 15 10:30:45 2024', '%c')),
    str(datetime.datetime.strptime('2024-06-15', '%F')),
    str(datetime.datetime.strptime('2024-06-15 +01:00', '%F %:z').utcoffset()),
)
"""
    assert monty_run(code) == (
        "1900-01-01 00:00:00",
        "2019-12-30 00:00:00",
        "2024-02-29 00:00:00",
        "2024-01-01 00:00:00",
        "2023-01-10 00:00:00",
        "2024-06-15 10:30:45",
        "2024-06-15 10:30:45",
        "2024-06-15 00:00:00",
        "1:00:00",
    )


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ("'2024', '%s'", "'s' is a bad directive in format '%s'"),
        ("'2024', '%-d'", "'-d' is a bad directive in format '%-d'"),
        ("'2024', '%Ez'", "'Ez' is a bad directive in format '%Ez'"),
        ("'2024', '%'", "stray % in format '%'"),
        ("'02/29', '%m/%d'", "Day of month directive '%d' may not be used without a year"),
        ("'2024-06-15 +01:0203', '%Y-%m-%d %z'", "Inconsistent use of : in +01:0203"),
        ("'2024-06-15 +2400', '%Y-%m-%d %z'", "offset must be a timedelta strictly between"),
        ("'2024-06-15 0100', '%Y-%m-%d %z'", "unconverted data remains: 0100"),
        ("'+01:00 +0200x', '%:z %z'", "Missing colon in %:z before 'x'"),
    ],
)
def test_strptime_directive_errors(monty_run: RunMonty, arguments: str, message: str):
    """datetime.md: CPython's directive table, its ``%z`` grammar and Monty's wordings."""
    exc_type, text = error(monty_run, f"import datetime\ndatetime.datetime.strptime({arguments})")
    assert exc_type == "ValueError"
    assert message in text


# --- the session zone ----------------------------------------------------------------------


@contextmanager
def zoned(name: str) -> Generator[Any, None, None]:
    """One session whose clock names an IANA zone, as the reference harness configures one."""
    with Monty() as pool, pool.checkout(timezone=name) as session:
        yield session


def test_session_zone_defaults_to_utc(monty_run: RunMonty):
    """datetime.md: the default zone is ``timezone(timedelta(0), 'UTC')``, named."""
    code = """
import datetime, time
(
    repr(datetime.datetime(2024, 6, 15, 12, 30).astimezone().tzinfo),
    datetime.datetime(2024, 6, 15, 12, 30).astimezone().tzname(),
    repr(datetime.datetime(2024, 6, 15, 12, 30).timestamp()),
    (time.timezone, time.altzone, time.daylight, time.tzname),
)
"""
    assert monty_run(code) == (
        "datetime.timezone(datetime.timedelta(0), 'UTC')",
        "UTC",
        "1718454600.0",
        (0, 0, 0, ("UTC", "UTC")),
    )


def test_session_zone_northern_dst():
    """datetime.md: ``astimezone``, ``timestamp`` and the ``time`` constants read the zone."""
    with zoned("Europe/London") as session:
        assert session.feed_run("""
import datetime, time
(
    repr(datetime.datetime(2024, 6, 15, 12, 30, tzinfo=datetime.timezone.utc).astimezone()),
    repr(datetime.datetime(2024, 1, 15, 12, 30, tzinfo=datetime.timezone.utc).astimezone()),
    repr(datetime.datetime(2024, 6, 15, 12, 30).timestamp()),
    repr(datetime.datetime(1970, 1, 1).timestamp()),
    (time.timezone, time.altzone, time.daylight, time.tzname),
)
""") == (
            "datetime.datetime(2024, 6, 15, 13, 30, tzinfo=datetime.timezone("
            "datetime.timedelta(seconds=3600), 'BST'))",
            "datetime.datetime(2024, 1, 15, 12, 30, tzinfo=datetime.timezone("
            "datetime.timedelta(0), 'GMT'))",
            "1718451000.0",
            "-3600.0",
            (0, -3600, 1, ("GMT", "BST")),
        )
        assert session.feed_run("""
import time
summer = time.localtime(1718451000)
winter = time.localtime(1705321800)
(
    (summer.tm_hour, summer.tm_isdst, summer.tm_zone, summer.tm_gmtoff),
    (winter.tm_hour, winter.tm_isdst, winter.tm_zone, winter.tm_gmtoff),
    time.strftime('%H:%M %Z %z', summer),
    time.mktime(summer),
)
""") == ((12, 1, "BST", 3600), (12, 0, "GMT", 0), "12:30 BST +0100", 1718451000.0)
        assert session.feed_run("""
import datetime
(
    repr(datetime.datetime.fromtimestamp(1718454600)),
    repr(datetime.date.fromtimestamp(1718494200)),
    datetime.datetime.strptime('2024-06-15 BST', '%Y-%m-%d %Z') == datetime.datetime(2024, 6, 15),
)
""") == ("datetime.datetime(2024, 6, 15, 13, 30)", "datetime.date(2024, 6, 16)", True)
        exc_type, text = error(
            session.feed_run,
            "import datetime\ndatetime.datetime.strptime('2024-01-15 EST', '%Y-%m-%d %Z')",
        )
        assert exc_type == "ValueError"
        assert "does not match format" in text


def test_session_zone_fractional_offset_without_dst():
    """datetime.md: a sub-hour offset and a zone that never changes its abbreviation."""
    with zoned("Asia/Kathmandu") as session:
        assert session.feed_run("""
import datetime, time
(
    repr(datetime.datetime(2024, 6, 15, 12, 30, tzinfo=datetime.timezone.utc).astimezone()),
    repr(datetime.datetime(2024, 6, 15, 12, 30).timestamp()),
    (time.timezone, time.altzone, time.daylight, time.tzname),
    time.localtime(1718451000).tm_zone,
)
""") == (
            "datetime.datetime(2024, 6, 15, 18, 15, tzinfo=datetime.timezone("
            "datetime.timedelta(seconds=20700), '+0545'))",
            "1718433900.0",
            (-20700, -20700, 0, ("+0545", "+0545")),
            "+0545",
        )


def test_strftime_reads_a_bare_tuple_zone_from_the_session():
    """time.md: a nine-item tuple takes ``%Z``/``%z`` from the session zone's half."""
    with zoned("Europe/London") as session:
        assert session.feed_run("""
import time
summer = (2024, 6, 15, 12, 30, 0, 5, 167, 1)
winter = (2024, 1, 15, 12, 30, 0, 0, 15, 0)
(time.strftime('%Z|%z', summer), time.strftime('%Z|%z', winter))
""") == ("BST|+0100", "GMT|+0000")


def test_session_zone_year_probes_match_cpython():
    """datetime.md: the ends of the civil range raise where CPython's probes do."""
    with zoned("Europe/London") as session:
        for code, message in [
            (
                "import datetime\ndatetime.datetime(9999, 12, 31, 12, 0).astimezone("
                "datetime.timezone.utc)",
                "year must be in 1..9999, not 10000",
            ),
            (
                "import datetime\ndatetime.datetime(1, 1, 1, 12, 0).astimezone("
                "datetime.timezone.utc)",
                "year must be in 1..9999, not 0",
            ),
            (
                "import datetime\ndatetime.datetime(1, 1, 1, 12, 0).timestamp()",
                "year must be in 1..9999, not 0",
            ),
        ]:
            exc_type, text = error(session.feed_run, code)
            assert exc_type == "ValueError"
            assert message in text


def test_session_zone_values_stay_sandbox_native():
    """The zone is resolved host-side; a snippet still holds only sandbox values."""
    with zoned("Europe/London") as session:
        assert session.feed_run("""
import datetime
local = datetime.datetime(2024, 6, 15, 12, 30, tzinfo=datetime.timezone.utc).astimezone()
(
    isinstance(local, datetime.datetime),
    isinstance(local.tzinfo, datetime.timezone),
    hasattr(local, '__reduce__'),
    hasattr(local.tzinfo, '__dict__'),
)
""") == (True, True, False, False)
        exc_type, _ = error(session.feed_run, "import zoneinfo")
        assert exc_type == "ModuleNotFoundError"


# --- types ---------------------------------------------------------------------------------


def test_types_new_class_and_prepare_class(monty_run: RunMonty):
    """types.md: ``new_class``/``prepare_class`` follow CPython's pure-Python versions."""
    code = """
from types import get_original_bases, new_class, prepare_class, resolve_bases


class Base:
    pass


class Other:
    pass


class Entries:
    def __mro_entries__(self, bases):
        return (Base, Other)


def body(ns):
    ns['value'] = 42


bases = (Entries(),)
child = new_class('Child', bases, exec_body=body)
(
    resolve_bases(bases) == (Base, Other),
    resolve_bases((Base,)) is not None,
    prepare_class('Child', (Base,)) == (type, {}, {}),
    child.__bases__ == (Base, Other),
    child.value == 42,
    get_original_bases(child) == bases,
    get_original_bases(Base) == (object,),
)
"""
    assert monty_run(code) == (True, True, True, True, True, True, True)


def test_token_module_exports_only_its_own_names(monty_run: RunMonty):
    """token.md: the vendored table, and nothing from the ``stat``/``errno`` tables beside it."""
    code = """
import token
ns = {}
exec('from token import *', ns)
(
    sorted(k for k in ns if k != '__builtins__') == sorted(token.__all__),
    len(token.__all__),
    token.N_TOKENS,
    hasattr(token, 'S_IFREG'),
    hasattr(token, 'ENOENT'),
)
"""
    assert monty_run(code) == (True, 76, 69, False, False)


def test_types_reports_the_interpreter_type_objects(monty_run: RunMonty):
    """types.md: each exposed type is the object ``type()`` answers, not a second wrapper."""
    code = """
import asyncio, types


def generate():
    yield 1


async def result():
    return 1


coro = result()
(
    types.FunctionType is type(generate),
    types.GeneratorType is type(generate()),
    types.CoroutineType is type(coro),
    asyncio.run(coro),
    types.BuiltinFunctionType is type(len),
    types.BuiltinMethodType is types.BuiltinFunctionType,
    types.ModuleType is type(types),
    types.NoneType is type(None),
    types.EllipsisType is type(...),
    types.NotImplementedType is type(NotImplemented),
)
"""
    assert monty_run(code) == (True, True, True, 1, True, True, True, True, True, True)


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
        # ast.md: the node's line, not CPython's node repr follows the refusal.
        ("'1 + 2'", "malformed node or string on line 1"),
        ("'(lambda: 42)()'", "malformed node or string on line 1"),
        ("42", "malformed node or string"),
    ],
)
def test_ast_refusals(monty_run: RunMonty, source: str, message: str):
    """ast.md: unsupported input is a ``ValueError`` naming the node's line and nothing else."""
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


def test_class_methods_are_native_descriptors(monty_run: RunMonty):
    """builtin__saved_methods: a stdlib class's method reprs as a C method descriptor."""
    code = """
import datetime
from datetime import date, datetime, time, timedelta, timezone
replace = date.replace
(
    repr(replace),
    str(replace(datetime(2024, 2, 3), year=2025)),
    date(2024, 1, 1).replace(year=2025).isoformat(),
    repr(datetime.isoformat),
    repr(time.strftime),
    repr(timedelta.total_seconds),
    repr(timezone.utcoffset),
)
"""
    assert monty_run(code) == (
        "<method 'replace' of 'datetime.date' objects>",
        "2025-02-03 00:00:00",
        "2025-01-01",
        "<method 'isoformat' of 'datetime.datetime' objects>",
        "<method 'strftime' of 'datetime.time' objects>",
        "<method 'total_seconds' of 'datetime.timedelta' objects>",
        "<method 'utcoffset' of 'datetime.timezone' objects>",
    )


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (
            "date.isoformat(None)",
            "descriptor 'isoformat' for 'datetime.date' objects doesn't apply to a "
            "'NoneType' object",
        ),
        (
            "date.isoformat(1)",
            "descriptor 'isoformat' for 'datetime.date' objects doesn't apply to a 'int' object",
        ),
        (
            "datetime.isoformat(1)",
            "descriptor 'isoformat' for 'datetime.datetime' objects doesn't apply to a "
            "'int' object",
        ),
        (
            "time.strftime(1)",
            "descriptor 'strftime' for 'datetime.time' objects doesn't apply to a 'int' object",
        ),
        ("date.replace()", "unbound method date.replace() needs an argument"),
    ],
)
def test_unbound_method_descriptor_refusals(monty_run: RunMonty, call: str, message: str):
    """builtin__method_calls: a descriptor rejects a receiver of the wrong type."""
    exc_type, text = error(
        monty_run, f"import datetime\nfrom datetime import date, datetime, time\n{call}"
    )
    assert (exc_type, text) == ("TypeError", f"TypeError: {message}")


def test_a_datetime_receiver_suits_the_date_descriptor(monty_run: RunMonty):
    """datetime subclasses date, so ``date.isoformat(dt)`` reads the datetime's own value."""
    code = """
import datetime
datetime.date.isoformat(datetime.datetime(2024, 1, 1, 12, 0))
"""
    assert monty_run(code) == "2024-01-01"
