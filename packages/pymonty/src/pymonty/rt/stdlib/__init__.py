"""The reimplemented standard library: one builder per importable module.

``BUILDERS`` is the single table the import gate consults; ``UNSUPPORTED`` names the reference
modules this port leaves out on purpose, with the reason, so ``test_modules.py`` can walk Monty's
registry and hold every name to one answer or the other.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import NativeFunction
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.stdlib import algos, data, hostmods, maths, texts, times
from pymonty.rt.stdlib._facade import SandboxModule


def build_gc(interp: Any) -> SandboxModule:
    """``gc``: the reference's test-hook collector surface over a heap this port does not own.

    The reference compiles ``gc`` in only under its ``test-hooks`` feature so its own suite can
    script a collection; the surface is ``collect()``, ``disable()``, ``enable()`` and nothing
    else, with no observation or threshold API (those would expose heap internals). Everything a
    snippet allocates here is a host object, which the host's collector already reclaims, so
    ``collect()`` reports 0 instead of reaching the host heap: calling the host collector would
    both suppress the host's own schedule and leak how many host objects it found. The enable
    flag is session state that ``isenabled()`` reads, which is why ``disable()`` is observable
    without changing anything.
    """
    del interp
    state = {"enabled": True}

    def zero(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"{name}() takes no keyword arguments"))
        if args:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"{name}() takes no arguments ({len(args)} given)")
            )

    def collect(*args: Any, **kwargs: Any) -> int:
        zero("gc.collect", args, kwargs)
        return 0

    def disable(*args: Any, **kwargs: Any) -> None:
        zero("gc.disable", args, kwargs)
        state["enabled"] = False

    def enable(*args: Any, **kwargs: Any) -> None:
        zero("gc.enable", args, kwargs)
        state["enabled"] = True

    def isenabled(*args: Any, **kwargs: Any) -> bool:
        zero("gc.isenabled", args, kwargs)
        return state["enabled"]

    return SandboxModule(
        "gc",
        {
            "collect": NativeFunction("collect", collect),
            "disable": NativeFunction("disable", disable),
            "enable": NativeFunction("enable", enable),
            "isenabled": NativeFunction("isenabled", isenabled),
        },
    )


BUILDERS: dict[str, Any] = {
    "_io": hostmods.build_under_io,
    "_markupbase": texts.build_markupbase,
    "annotationlib": hostmods.build_annotationlib,
    "ast": times.build_ast,
    "asyncio": hostmods.build_asyncio,
    "base64": data.build_base64,
    "binascii": data.build_binascii,
    "bisect": algos.build_bisect,
    "builtins": hostmods.build_builtins_module,
    "collections": algos.build_collections,
    "colorsys": texts.build_colorsys,
    "copy": algos.build_copy,
    "csv": data.build_csv,
    "datetime": times.build_datetime,
    "decimal": maths.build_decimal,
    "difflib": texts.build_difflib,
    "errno": times.build_errno,
    "fnmatch": texts.build_fnmatch,
    "functools": algos.build_functools,
    "gc": build_gc,
    "hashlib": data.build_hashlib,
    "heapq": algos.build_heapq,
    "html": texts.build_html,
    "html.entities": texts.build_html_entities,
    "html.parser": texts.build_html_parser,
    "io": hostmods.build_io,
    "itertools": algos.build_itertools,
    "json": data.build_json,
    "keyword": texts.build_keyword,
    "math": maths.build_math,
    "operator": algos.build_operator,
    "os": hostmods.build_os,
    "os.path": hostmods.build_posixpath,
    "pathlib": hostmods.build_pathlib,
    "posixpath": hostmods.build_posixpath,
    "quopri": texts.build_quopri,
    "random": maths.build_random,
    "re": texts.build_re,
    "shlex": texts.build_shlex,
    "stat": times.build_stat,
    "statistics": maths.build_statistics,
    "string": texts.build_string,
    "sys": hostmods.build_sys,
    "textwrap": texts.build_textwrap,
    "this": texts.build_this,
    "time": times.build_time,
    "token": times.build_token,
    "tomllib": data.build_tomllib,
    "types": times.build_types,
    "typing": hostmods.build_typing,
    "unicodedata": texts.build_unicodedata,
}

#: Reference modules this port does not implement, each with the reason.
UNSUPPORTED: dict[str, str] = {
    "annotationlib": "needs the annotation machinery of real classes this port does not have",
    "pydantic": "needs pydantic's own validation stack, which the sandbox has no copy of",
}

#: Dotted names that resolve to a top-level module, as CPython's aliasing does.
ALIASES: dict[str, str] = {"os.path": "posixpath"}

#: Host packages the sandbox must never reach, whatever the allowlist says.
BLOCKED = frozenset(
    {
        "ctypes",
        "ctypes.util",
        "__future__",
        "importlib",
        "multiprocessing",
        "socket",
        "ssl",
        "subprocess",
        "threading",
    }
)
