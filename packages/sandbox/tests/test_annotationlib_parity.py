"""The annotationlib surface and the bundled modules' ``__all__``.

From ``reff/docs/limitations/{annotationlib,modules}.md`` and
``reff/crates/monty/test_cases/import__star_bundled.py``: a bundled module publishes CPython's
``__all__`` cut to the names this port implements, and ``ForwardRef.evaluate()`` resolves the
reference's text against the namespaces it is given.
"""

from __future__ import annotations

from typing import Any

import pytest
from sandbox import Monty, MontyRuntimeError
from sandbox.rt import fs as vfs
from sandbox.rt.stdlib.all_names import ALL_NAMES, all_names

MOUNT = "/mnt"


def _tree(files: dict[str, str]) -> Any:
    root = vfs._Node(directory=True)
    for name, source in files.items():
        root.children[name] = vfs._Node(directory=False, content=source.encode())
    return root


def run(code: str, files: dict[str, str] | None = None) -> Any:
    with Monty() as pool, pool.checkout() as session:
        if files is None:
            return session.feed_run(code)
        mount = vfs.Mount(MOUNT, vfs.OVERLAY, tree=_tree(files))
        return session.feed_run(code, mount=mount, cwd=MOUNT)


def fails(code: str, files: dict[str, str] | None = None) -> MontyRuntimeError:
    with pytest.raises(MontyRuntimeError) as exc_info:
        run(code, files)
    return exc_info.value


# -- the bundled `__all__` ------------------------------------------------------------------


def test_a_bundled_module_publishes_the_reference_cut() -> None:
    assert all_names("annotationlib") == ("Format", "ForwardRef", "get_annotations")
    assert run("import annotationlib\nsorted(annotationlib.__all__)") == [
        "Format",
        "ForwardRef",
        "get_annotations",
    ]
    assert run("import json\nsorted(json.__all__)") == [
        "JSONDecodeError",
        "dump",
        "dumps",
        "load",
        "loads",
    ]
    # A module whose CPython counterpart has none publishes none.
    assert all_names("math") is None
    assert all_names("decimal") is None
    assert run("import math\nhasattr(math, '__all__')") is False


def test_the_table_is_the_case_file_s_own_list() -> None:
    """Every module the reference gives an `__all__` has one here, and nothing else does."""
    assert set(ALL_NAMES) == {
        "annotationlib",
        "asyncio",
        "base64",
        "collections",
        "copy",
        "csv",
        "dataclasses",
        "datetime",
        "fnmatch",
        "functools",
        "hashlib",
        "json",
        "os",
        "pathlib",
        "posixpath",
        "random",
        "re",
        "statistics",
        "tomllib",
        "typing",
    }
    assert run("import dataclasses\nsorted(dataclasses.__all__)") == [
        "FrozenInstanceError",
        "MISSING",
        "dataclass",
        "field",
        "is_dataclass",
    ]


def test_a_star_import_binds_exactly_what_all_lists() -> None:
    code = (
        "import base64\n"
        "ns = {}\n"
        "exec('from base64 import *', ns)\n"
        "sorted(k for k in ns if k != '__builtins__')\n"
    )
    assert run(code) == sorted(all_names("base64") or ())
    error = fails("from base64 import *\nMAXBINSIZE")
    assert error.exc_type == "NameError"


# -- the posixpath names the reference implements -------------------------------------------


def test_posixpath_has_the_windows_only_helpers_and_the_altsep() -> None:
    code = (
        "import os.path\n"
        "(os.path.altsep, os.path.devnull, os.path.isjunction('/x'), "
        "os.path.isdevdrive('/x'))\n"
    )
    assert run(code) == (None, "/dev/null", False, False)


def test_splitroot_names_the_root_the_reference_does() -> None:
    code = (
        "import os.path\n"
        "(os.path.splitroot('/a/b'), os.path.splitroot('//a'), os.path.splitroot('a'), "
        "os.path.splitroot('///a'))\n"
    )
    assert run(code) == (("", "/", "a/b"), ("", "//", "a"), ("", "", "a"), ("", "/", "//a"))


# -- `ForwardRef.evaluate()` ----------------------------------------------------------------


def test_evaluate_resolves_against_the_globals_it_is_given() -> None:
    code = (
        "import annotationlib\n"
        "ref = annotationlib.ForwardRef('Later | None')\n"
        "ref.evaluate(globals={'Later': int})\n"
    )
    assert run(code) is not None
    assert run("import annotationlib\nannotationlib.ForwardRef('int').evaluate() is int") is True


def test_evaluate_sees_builtins_only_without_globals() -> None:
    error = fails("import annotationlib\nannotationlib.ForwardRef('Later').evaluate()")
    assert error.exc_type == "NameError"


def test_evaluate_finds_a_native_module_before_it_is_imported() -> None:
    code = "import annotationlib\nannotationlib.ForwardRef('pi', module='math').evaluate()"
    assert run(code) == 3.141592653589793


def test_evaluate_finds_a_file_module_only_once_imported() -> None:
    files = {"refmod.py": "target = 'refmod'\n"}
    assert run(
        "import annotationlib\nimport refmod\n"
        "annotationlib.ForwardRef('target', module='refmod').evaluate()",
        files,
    ) == ("refmod")
    error = fails(
        "import annotationlib\nannotationlib.ForwardRef('target', module='refmod').evaluate()\n",
        files,
    )
    assert error.exc_type == "NameError"


def test_evaluate_in_forwardref_format_keeps_what_it_cannot_resolve() -> None:
    code = (
        "import annotationlib\n"
        "ref = annotationlib.ForwardRef('Missing | int')\n"
        "ref.evaluate(format=annotationlib.Format.FORWARDREF)\n"
    )
    value = run(code)
    assert value is not None


def test_evaluate_validates_its_arguments() -> None:
    error = fails("import annotationlib\nannotationlib.ForwardRef('int').evaluate(globals=[])\n")
    assert error.exc_type == "TypeError"
    assert str(error).endswith("ForwardRef.evaluate() globals must be a dict, not list")
    error = fails(
        "import annotationlib\n"
        "annotationlib.ForwardRef('int').evaluate(format=annotationlib.Format.VALUE_WITH_FAKE_GLOBALS)\n"
    )
    assert error.exc_type == "NotImplementedError"
    assert str(error).endswith("NotImplementedError('2')") or str(error).endswith("2")
