"""The import allowlist: host modules a snippet may reach, name by name.

Only explicitly listed attributes are reachable, and only through a ``Module`` proxy, so a
snippet never sees a host module object, a file handle, a socket or a private attribute.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import datetime
import decimal
import hashlib
import itertools
import json
import math
import pprint
import random
import re
import statistics
import string
import textwrap
import time as _time
from email.utils import formataddr as _formataddr
from email.utils import parseaddr as _parseaddr
from html import entities as _html_entities
from html import escape as _html_escape
from html import unescape as _html_unescape

from ctx.code.tools.repl.sandbox.errors import Raised
from ctx.code.tools.repl.sandbox.interp import Builtin, Module, Pending


def _host(name: str):
    return {
        "math": math,
        "json": json,
        "re": re,
        "datetime": datetime,
        "decimal": decimal,
        "collections": collections,
        "itertools": itertools,
        "string": string,
        "random": random,
        "hashlib": hashlib,
        "base64": base64,
        "statistics": statistics,
        "textwrap": textwrap,
        "pprint": pprint,
        "time": _time,
    }[name]


_EXPORTS = {
    "math": (
        "ceil floor sqrt exp log log2 log10 log1p pow fabs fmod factorial gcd lcm "
        "isfinite isinf isnan hypot trunc copysign degrees radians sin cos tan asin "
        "acos atan atan2 sinh cosh tanh erf erfc gamma lgamma dist prod comb perm isqrt "
        "nextafter ulp pi e tau inf nan"
    ),
    "json": "dumps loads JSONDecodeError",
    "re": (
        "compile search match fullmatch findall finditer sub subn split escape "
        "IGNORECASE MULTILINE DOTALL VERBOSE ASCII I M S X A"
    ),
    "datetime": "date datetime time timedelta timezone UTC MINYEAR MAXYEAR",
    "decimal": "Decimal DecimalException InvalidOperation DivisionByZero getcontext",
    "collections": "Counter defaultdict OrderedDict deque namedtuple ChainMap",
    "itertools": (
        "chain islice count repeat product combinations permutations "
        "combinations_with_replacement groupby accumulate zip_longest takewhile dropwhile "
        "filterfalse starmap tee pairwise"
    ),
    "string": (
        "ascii_letters ascii_lowercase ascii_uppercase digits hexdigits printable "
        "punctuation whitespace capwords"
    ),
    "random": "random randint randrange choice choices shuffle sample uniform seed gauss",
    "hashlib": "sha256 sha1 sha512 md5 new",
    "base64": "b64encode b64decode urlsafe_b64encode urlsafe_b64decode b32encode b32decode",
    "statistics": (
        "mean median mode fmean stdev pstdev variance pvariance fsum multimode quantiles"
    ),
    "textwrap": "fill wrap shorten dedent indent",
    "pprint": "pformat pprint",
    "time": "time monotonic perf_counter strftime gmtime localtime mktime struct_time",
}

EXPORTS: dict[str, tuple[str, ...]] = {
    name: tuple(text.split()) for name, text in _EXPORTS.items()
}


def _reduce(interp):
    def reduce_(_i, args, kwargs):
        return (yield from _reduce_body(interp, args, kwargs))

    return reduce_


def _reduce_body(interp, args, kwargs):
    func, items, initial = (
        args[0],
        args[1],
        (args[2] if len(args) > 2 else kwargs.get("initial", "__missing__")),
    )
    values = list(items)
    if initial == "__missing__":
        if not values:
            raise Raised("TypeError", "reduce() of empty iterable with no initial value")
        accumulator, rest = values[0], values[1:]
    else:
        accumulator, rest = initial, values
    for item in rest:
        accumulator = yield from interp.call(func, [accumulator, item], {}, None)
    return accumulator


def _sleep(interp):
    def sleep(_i, args, kwargs):
        seconds = args[0] if args else 0
        try:
            delay = float(seconds)
        except (TypeError, ValueError):
            raise Raised("TypeError", "sleep() argument must be a number") from None
        if delay < 0:
            raise Raised("ValueError", "sleep length must be non-negative")
        cap = min(delay, interp.sandbox.limits.max_sleep)
        return Pending(lambda: asyncio.sleep(cap), "time.sleep")

    return sleep


def _gather(_interp):
    def gather(_i, args, kwargs):
        pending = args

        async def collect():
            results = []
            for item in pending:
                results.append(await item.awaitable if isinstance(item, Pending) else item)
            return results

        return Pending(lambda: collect(), "asyncio.gather")

    return gather


def _refuse_files(name: str):
    def refuse(*args, **kwargs):
        raise Raised("NotImplementedError", f"{name}() needs a file object; use the string form")

    return refuse


def build_modules() -> dict[str, Module]:
    """Every allowlisted module, before the per-run dynamic functions are bound."""

    modules: dict[str, Module] = {}
    for name, names in EXPORTS.items():
        host = _host(name)
        modules[name] = Module(
            name, {attr: getattr(host, attr) for attr in names if hasattr(host, attr)}
        )
    modules["html"] = Module("html", {"escape": _html_escape, "unescape": _html_unescape})
    modules["html.entities"] = Module("html.entities", {"html5": dict(_html_entities.html5)})
    modules["email"] = Module("email", {})
    modules["email.utils"] = Module(
        "email.utils", {"parseaddr": _parseaddr, "formataddr": _formataddr}
    )
    modules["functools"] = Module("functools", {})
    modules["asyncio"] = Module("asyncio", {})
    modules["json"].attrs.update(
        {
            "load": Builtin("load", _refuse_files("json.load")),
            "dump": Builtin("dump", _refuse_files("json.dump")),
        }
    )
    return modules


def bind_dynamic(modules: dict[str, Module], interp) -> None:
    """Attach the helpers that need a live interpreter (they may call back into snippets)."""

    modules["functools"].attrs["reduce"] = Builtin("reduce", _reduce(interp))
    sleep = Builtin("sleep", _sleep(interp))
    modules["time"].attrs["sleep"] = sleep
    modules["asyncio"].attrs["sleep"] = sleep
    modules["asyncio"].attrs["gather"] = Builtin("gather", _gather(interp))
