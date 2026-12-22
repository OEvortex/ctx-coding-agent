"""Time and introspection modules: ``datetime``, ``time``, ``stat``, ``token``, ``types``,
``errno`` and ``ast``.

``datetime`` and ``time`` are host-served in Monty too, so the clock a snippet reads is the host's.
``ast`` is ``literal_eval`` only: there is no parser to hand out and no code objects exist.
"""

from __future__ import annotations

import ast
import datetime
import errno
import stat
import time as _host_time
import token
import types
from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.stdlib._facade import SandboxModule, expose, fn, klass, module

_DATETIME_NAMES = [
    "date",
    "datetime",
    "time",
    "timedelta",
    "timezone",
    "tzinfo",
    "UTC",
    "MINYEAR",
    "MAXYEAR",
]

_TIME_NAMES = [
    "time",
    "time_ns",
    "monotonic",
    "monotonic_ns",
    "perf_counter",
    "perf_counter_ns",
    "process_time",
    "process_time_ns",
    "sleep",
    "gmtime",
    "localtime",
    "mktime",
    "strftime",
    "strptime",
    "asctime",
    "ctime",
    "struct_time",
    "timezone",
    "altzone",
    "daylight",
    "tzname",
]

_STAT_NAMES = [
    "S_IFMT",
    "S_IFDIR",
    "S_IFCHR",
    "S_IFBLK",
    "S_IFREG",
    "S_IFIFO",
    "S_IFLNK",
    "S_IFSOCK",
    "S_ISDIR",
    "S_ISCHR",
    "S_ISBLK",
    "S_ISREG",
    "S_ISFIFO",
    "S_ISLNK",
    "S_ISSOCK",
    "S_IMODE",
    "S_IRUSR",
    "S_IWUSR",
    "S_IXUSR",
    "S_IRGRP",
    "S_IWGRP",
    "S_IXGRP",
    "S_IROTH",
    "S_IWOTH",
    "S_IXOTH",
    "S_IRWXU",
    "S_IRWXG",
    "S_IRWXO",
    "S_ENFMT",
    "S_ISUID",
    "S_ISGID",
    "S_ISVTX",
    "filemode",
]

_TOKEN_NAMES = [
    "ENDMARKER",
    "NAME",
    "NUMBER",
    "STRING",
    "NEWLINE",
    "INDENT",
    "DEDENT",
    "OP",
    "COMMENT",
    "NL",
    "ENCODING",
    "ERRORTOKEN",
    "N_TOKENS",
    "NT_OFFSET",
    "tok_name",
    "ISTERMINAL",
    "ISNONTERMINAL",
    "ISEOF",
    "EXACT_TOKEN_TYPES",
]

_TYPES_NAMES = [
    "SimpleNamespace",
    "MappingProxyType",
    "DynamicClassAttribute",
    "FunctionType",
    "LambdaType",
    "BuiltinFunctionType",
    "BuiltinMethodType",
    "MethodType",
    "ModuleType",
    "GeneratorType",
    "CoroutineType",
    "NoneType",
    "EllipsisType",
    "NotImplementedType",
    "UnionType",
    "GenericAlias",
]


def build_datetime(interp: Any) -> SandboxModule:
    attrs = expose(interp, datetime, _DATETIME_NAMES)
    return module("datetime", attrs)


def build_time(interp: Any) -> SandboxModule:
    attrs = expose(interp, _host_time, _TIME_NAMES)
    attrs["struct_time"] = klass(interp, "struct_time", _host_time.struct_time)
    return module("time", attrs)


def build_stat(interp: Any) -> SandboxModule:
    return module("stat", expose(interp, stat, _STAT_NAMES))


def build_token(interp: Any) -> SandboxModule:
    names = [name for name in dir(token) if not name.startswith("_")]
    attrs = expose(interp, token, names)
    attrs["EXACT_TOKEN_TYPES"] = dict(token.EXACT_TOKEN_TYPES)
    return module("token", attrs)


def build_types(interp: Any) -> SandboxModule:
    attrs = expose(interp, types, _TYPES_NAMES)
    attrs["SimpleNamespace"] = klass(interp, "SimpleNamespace", types.SimpleNamespace)
    return module("types", attrs)


def build_errno(interp: Any) -> SandboxModule:
    del interp
    attrs: dict[str, Any] = {
        name: getattr(errno, name) for name in dir(errno) if name.startswith("E")
    }
    attrs["errorcode"] = dict(errno.errorcode)
    return module("errno", attrs)


def build_ast(interp: Any) -> SandboxModule:
    del interp

    def literal_eval(source: Any) -> Any:
        try:
            return ast.literal_eval(source)
        except MontyExit:
            raise
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError) as exc:
            raise MontyExit(EXCEPTION_CLASSES[type(exc).__name__](str(exc))) from None

    return module("ast", {"literal_eval": fn("literal_eval", literal_eval)})
