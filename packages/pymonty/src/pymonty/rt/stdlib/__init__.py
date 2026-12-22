"""The reimplemented standard library: one builder per importable module.

``BUILDERS`` is the single table the import gate consults; ``UNSUPPORTED`` names the reference
modules this port leaves out on purpose, with the reason, so ``test_modules.py`` can walk Monty's
registry and hold every name to one answer or the other.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.stdlib import algos, data, hostmods, maths, texts, times

BUILDERS: dict[str, Any] = {
    "_io": hostmods.build_under_io,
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
    "hashlib": data.build_hashlib,
    "heapq": algos.build_heapq,
    "html": texts.build_html,
    "html.entities": texts.build_html_entities,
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
    "gc": "exposes the reference's test hooks, which a sandbox must not reach",
    "pydantic": "needs pydantic's own validation stack, which the sandbox has no copy of",
    "_markupbase": "only exists to back html.parser, which this port does not ship",
    "html.parser": "needs the markup parser, out of scope for this port",
}

#: Dotted names that resolve to a top-level module, as CPython's aliasing does.
ALIASES: dict[str, str] = {"os.path": "posixpath"}

#: Host packages the sandbox must never reach, whatever the allowlist says.
BLOCKED = frozenset(
    {
        "ctypes",
        "ctypes.util",
        "importlib",
        "multiprocessing",
        "socket",
        "ssl",
        "subprocess",
        "threading",
    }
)
