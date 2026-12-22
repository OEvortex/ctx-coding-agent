"""The import gate: Monty's module registry, dotted names, aliases and the host boundary.

``REFERENCE_MODULES`` is the reference's own list of importable names — everything in
``crates/monty/src/modules/mod.rs`` plus the modules it vendors from CPython's ``Lib`` — so the
first test fails if this port ever drifts from it in either direction.
"""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import Monty, MontyRuntimeError
from pymonty.rt.modules import available
from pymonty.rt.stdlib import BUILDERS, UNSUPPORTED

#: Every module the reference lets a snippet import.
REFERENCE_MODULES = [
    "_io",
    "_markupbase",
    "annotationlib",
    "ast",
    "asyncio",
    "base64",
    "binascii",
    "bisect",
    "builtins",
    "collections",
    "colorsys",
    "copy",
    "csv",
    "dataclasses",
    "datetime",
    "decimal",
    "difflib",
    "errno",
    "fnmatch",
    "functools",
    "gc",
    "hashlib",
    "heapq",
    "html",
    "html.entities",
    "html.parser",
    "io",
    "itertools",
    "json",
    "keyword",
    "math",
    "operator",
    "os",
    "os.path",
    "pathlib",
    "posixpath",
    "pydantic",
    "quopri",
    "random",
    "re",
    "shlex",
    "stat",
    "statistics",
    "string",
    "sys",
    "textwrap",
    "this",
    "time",
    "token",
    "tomllib",
    "types",
    "typing",
    "unicodedata",
]


def test_every_reference_module_is_accounted_for() -> None:
    """Each reference module is either implemented or listed as unsupported with a reason."""
    implemented = set(available())
    unaccounted = [
        name for name in REFERENCE_MODULES if name not in implemented | set(UNSUPPORTED)
    ]
    assert not unaccounted, f"no answer for {unaccounted}"


def test_no_module_beyond_the_reference_registry() -> None:
    """A module this port invented would widen the sandbox beyond what the reference allows."""
    extra = sorted(set(available()) - set(REFERENCE_MODULES))
    assert not extra, f"not in the reference registry: {extra}"


def test_every_unsupported_module_has_a_reason() -> None:
    for module, reason in UNSUPPORTED.items():
        assert reason and len(reason) > 20, module
        assert module in REFERENCE_MODULES, module


@pytest.mark.parametrize("module", REFERENCE_MODULES)
def test_module_imports_or_explains_itself(module: str) -> None:
    """Importing any reference name either works or fails with a message that says why."""
    with Monty() as pool, pool.checkout() as session:
        try:
            session.feed_run(f"import {module}")
        except MontyRuntimeError as exc:
            assert exc.exc_type == "ModuleNotFoundError", f"{module}: {exc}"
            assert "No module named" in str(exc), module
            if module not in UNSUPPORTED:
                raise AssertionError(f"{module} is neither implemented nor unsupported") from None


@pytest.mark.parametrize("module", [name for name in BUILDERS if name != "os.path"])
def test_no_module_exposes_host_introspection(module: str) -> None:
    """No module object offers a route to the host: no loader, spec, or builtins."""
    with Monty() as pool, pool.checkout() as session:
        for attribute in ("__loader__", "__spec__", "__builtins__", "__globals__", "__dict__"):
            with pytest.raises(MontyRuntimeError) as exc_info:
                session.feed_run(f"import {module}\n{module}.{attribute}")
            assert exc_info.value.exc_type == "AttributeError", (module, attribute)


def test_os_cannot_reach_the_host() -> None:
    """Every filesystem entry reads the sandbox's own mounts, so with none it denies the path."""
    with Monty() as pool, pool.checkout() as session:
        for call in (
            "os.listdir('.')",
            "os.stat('x')",
            "os.mkdir('x')",
            "os.remove('x')",
            "os.rename('a', 'b')",
        ):
            with pytest.raises(MontyRuntimeError) as exc_info:
                session.feed_run(f"import os\n{call}")
            assert exc_info.value.exc_type == "PermissionError", call
            assert "Permission denied" in str(exc_info.value), call
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("import os\nos.urandom(2)")
        assert exc_info.value.exc_type == "NotImplementedError"
        assert "phase P3" in str(exc_info.value)
        assert session.feed_run("import os\nos.getenv('PATH', 'missing')") == "missing"
        # `os.system` is not even a stub: the reference has no such name, so it stays unreachable.
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("import os\nos.system")
        assert exc_info.value.exc_type == "AttributeError"


def test_dotted_import_attaches_the_child(monty_run: RunMonty) -> None:
    """``import html.entities`` leaves the child reachable through its parent, as CPython does."""
    assert monty_run("import html.entities\nhtml.entities.name2codepoint['amp']") == 38
    assert monty_run("import html\nhtml.entities.entitydefs['amp']") == "&"
    assert monty_run("from html import entities\nentities.html5['amp']") == "&"
    assert monty_run("import html.entities as he\nhe.codepoint2name[38]") == "amp"


def test_os_path_and_posixpath_are_one_module(monty_run: RunMonty) -> None:
    """``os.path`` is CPython's ``posixpath`` here too, so both names see the same object."""
    assert monty_run("import os\nimport posixpath\nos.path is posixpath") is True
    assert monty_run("import os.path\nimport posixpath\nos.path is posixpath") is True
    assert monty_run("from posixpath import join\njoin('a', 'b')") == "a/b"


def test_missing_submodule_names_the_parent(monty_run: RunMonty) -> None:
    """The reference's wording: the missing child alone under a package, else "is not a package".

    ``os.path`` is the same module as ``posixpath``, so it is an attribute of ``os`` rather than a
    package child, which is why ``os`` reports itself as not a package
    (``test_cases/import__dotted_error.py``).
    """
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import math.nope")
    assert exc_info.value.exc_type == "ModuleNotFoundError"
    assert str(exc_info.value).endswith("No module named 'math.nope'; 'math' is not a package")
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import os.nope")
    assert str(exc_info.value).endswith("No module named 'os.nope'; 'os' is not a package")
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import html.nope")
    assert str(exc_info.value).endswith("No module named 'html.nope'")


def test_relative_imports_are_refused(monty_run: RunMonty) -> None:
    """A snippet is a top-level module, so a relative import can only be a mistake."""
    for code in ("from . import x", "from .math import pi", "from .. import x"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert exc_info.value.exc_type == "ImportError", code
        assert "relative import" in str(exc_info.value), code


def test_import_inside_a_function_stays_local(monty_run: RunMonty) -> None:
    """An import is a binding like any other, so a function-local import does not leak out."""
    assert monty_run("def f():\n    import math\n    return math.floor(1.5)\nf()") == 1
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("def f():\n    import math\n    return 1\nf()\nmath.pi")
    assert exc_info.value.exc_type == "NameError"


def test_star_import_skips_private_names(monty_run: RunMonty) -> None:
    for private in ("_something", "__loader__"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(f"from math import *\n{private}")
        assert exc_info.value.exc_type == "NameError", private


def test_import_binds_the_dotted_top_name_only(monty_run: RunMonty) -> None:
    """``import a.b`` binds ``a``; the child is reached through it, never as a bare name."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import html.entities\nentities")
    assert exc_info.value.exc_type == "NameError"


def test_module_state_is_per_session() -> None:
    """Two sessions never share a module object, so module-level state cannot leak between runs."""
    with Monty() as pool:
        with pool.checkout() as first:
            first.feed_run("import random\nrandom.seed(11)\na = random.random()")
        with pool.checkout() as second:
            second.feed_run("import random\nrandom.seed(11)")
            assert second.feed_run("random.random()") == first.feed_run("a")
