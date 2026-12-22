"""Machine-level modules: ``sys``, ``typing``, ``io``, ``os`` and the phase stubs.

None of these may touch the real machine: ``sys`` reports the sandbox's own identity, ``io``
offers the in-memory streams, ``os.path`` is the pure string algebra, and everything that needs a
real file or process raises a ``NotImplementedError`` that names the phase which will add it.
"""

from __future__ import annotations

import io as _host_io
import posixpath
import sys as _host_sys
import types
import typing
from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.stdlib._facade import SandboxModule, expose, fn, klass, module

_TYPING_NAMES = [
    "Any",
    "AnyStr",
    "Callable",
    "ClassVar",
    "Dict",
    "Final",
    "FrozenSet",
    "Generator",
    "Generic",
    "Iterable",
    "Iterator",
    "List",
    "Literal",
    "Mapping",
    "MutableMapping",
    "MutableSequence",
    "NamedTuple",
    "NewType",
    "NoReturn",
    "Never",
    "Optional",
    "Protocol",
    "Sequence",
    "Set",
    "Tuple",
    "Type",
    "TypeVar",
    "TypedDict",
    "Union",
    "cast",
    "get_args",
    "get_origin",
    "overload",
]

_POSIXPATH_NAMES = [
    "join",
    "split",
    "splitext",
    "splitdrive",
    "basename",
    "dirname",
    "normpath",
    "normcase",
    "commonprefix",
    "commonpath",
    "isabs",
    "sep",
    "pathsep",
    "curdir",
    "pardir",
    "extsep",
    "defpath",
]

_IO_NAMES = [
    "StringIO",
    "BytesIO",
    "SEEK_SET",
    "SEEK_CUR",
    "SEEK_END",
    "UnsupportedOperation",
    "DEFAULT_BUFFER_SIZE",
]


def _phase(name: str, phase: str, what: str) -> Any:
    def stub(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise MontyExit(
            EXCEPTION_CLASSES["NotImplementedError"](
                f"{name}() {what}, which arrive in phase {phase}"
            )
        )

    return stub


def build_sys(interp: Any) -> SandboxModule:
    attrs: dict[str, Any] = {
        "platform": "pymonty",
        "version": "3.13 (pymonty sandbox)",
        "version_info": (3, 13, 0, "final", 0),
        "hexversion": 0x030D00F0,
        "api_version": 1013,
        "copyright": "pymonty: a sandboxed Python subset, no host access",
        "maxsize": _host_sys.maxsize,
        "maxunicode": 0x10FFFF,
        "byteorder": "little" if _host_sys.byteorder == "little" else "big",
        "float_repr_style": "short",
        "float_info": types.SimpleNamespace(
            max=_host_sys.float_info.max,
            min=_host_sys.float_info.min,
            epsilon=_host_sys.float_info.epsilon,
            dig=_host_sys.float_info.dig,
            mant_dig=_host_sys.float_info.mant_dig,
            max_exp=_host_sys.float_info.max_exp,
            min_exp=_host_sys.float_info.min_exp,
            max_10_exp=_host_sys.float_info.max_10_exp,
            min_10_exp=_host_sys.float_info.min_10_exp,
            radix=_host_sys.float_info.radix,
            rounds=_host_sys.float_info.rounds,
        ),
        "argv": [],
        "executable": "",
        "prefix": "",
        "base_prefix": "",
        "builtin_module_names": (),
        "modules": {},
        "setrecursionlimit": fn("setrecursionlimit", _setrecursionlimit(interp)),
    }
    return module("sys", attrs)


def _setrecursionlimit(interp: Any) -> Any:
    def setrecursionlimit(limit: Any) -> None:
        interp.max_depth = int(limit)

    return setrecursionlimit


def build_typing(interp: Any) -> SandboxModule:
    """Typing objects stay raw: ``Optional[int]`` is a host subscription, not a sandbox call."""
    del interp
    return module("typing", {name: getattr(typing, name) for name in _TYPING_NAMES})


def build_io(interp: Any) -> SandboxModule:
    attrs = {
        "StringIO": klass(interp, "StringIO", _host_io.StringIO),
        "BytesIO": klass(interp, "BytesIO", _host_io.BytesIO),
        "SEEK_SET": _host_io.SEEK_SET,
        "SEEK_CUR": _host_io.SEEK_CUR,
        "SEEK_END": _host_io.SEEK_END,
        "UnsupportedOperation": _host_io.UnsupportedOperation,
        "DEFAULT_BUFFER_SIZE": _host_io.DEFAULT_BUFFER_SIZE,
        "open": fn("open", _phase("open", "P3", "needs virtual mounts and files")),
    }
    return module("io", attrs)


def build_under_io(interp: Any) -> SandboxModule:
    built = build_io(interp)
    built.name = "_io"
    return built


def build_posixpath(interp: Any) -> SandboxModule:
    return module("posixpath", expose(interp, posixpath, _POSIXPATH_NAMES))


def build_os(interp: Any) -> SandboxModule:
    path_module = _path_alias(interp)
    attrs: dict[str, Any] = {
        "path": path_module,
        "sep": "/",
        "pathsep": ":",
        "linesep": "\n",
        "curdir": ".",
        "pardir": "..",
        "extsep": ".",
        "devnull": "/dev/null",
        "name": "posix",
        "environ": {},
        "getcwd": fn("getcwd", _phase("getcwd", "P3", "needs mounts")),
        "getenv": fn("getenv", _getenv()),
        "listdir": fn("listdir", _phase("listdir", "P3", "needs mounts")),
        "stat": fn("stat", _phase("stat", "P3", "needs mounts")),
        "mkdir": fn("mkdir", _phase("mkdir", "P3", "needs mounts")),
        "makedirs": fn("makedirs", _phase("makedirs", "P3", "needs mounts")),
        "remove": fn("remove", _phase("remove", "P3", "needs mounts")),
        "unlink": fn("unlink", _phase("unlink", "P3", "needs mounts")),
        "rmdir": fn("rmdir", _phase("rmdir", "P3", "needs mounts")),
        "rename": fn("rename", _phase("rename", "P3", "needs mounts")),
        "replace": fn("replace", _phase("replace", "P3", "needs mounts")),
        "urandom": fn("urandom", _phase("urandom", "P3", "needs host entropy")),
        "system": fn("system", _phase("system", "P3", "needs host processes")),
    }
    return module("os", attrs)


def _path_alias(interp: Any) -> SandboxModule:
    """``os.path`` is the same object as ``posixpath``, so both names behave identically."""
    cached = interp._modules.get("posixpath")
    if cached is not None:
        return cached
    built = build_posixpath(interp)
    built.name = "posixpath"
    interp._modules["posixpath"] = built
    return built


def _getenv() -> Any:
    def getenv(name: Any, default: Any = None) -> Any:
        del name
        return default

    return getenv


def build_pathlib(interp: Any) -> SandboxModule:
    del interp
    return module(
        "pathlib",
        {
            "Path": fn("Path", _phase("Path", "P3", "needs virtual mounts")),
            "PurePath": fn("PurePath", _phase("PurePath", "P3", "needs virtual mounts")),
            "PosixPath": fn("PosixPath", _phase("PosixPath", "P3", "needs virtual mounts")),
        },
    )


def build_asyncio(interp: Any) -> SandboxModule:
    del interp
    return module(
        "asyncio",
        {
            "run": fn("run", _phase("asyncio.run", "P4", "needs the event loop")),
            "gather": fn("gather", _phase("asyncio.gather", "P4", "needs the event loop")),
            "sleep": fn("sleep", _phase("asyncio.sleep", "P4", "needs the event loop")),
        },
    )


def build_builtins_module(interp: Any) -> SandboxModule:
    return module("builtins", dict(interp.builtins))
