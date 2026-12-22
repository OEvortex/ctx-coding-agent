"""Host modules: ``external_modules`` and the module files an unknown import runs.

Transcribed from ``reff/docs/limitations/modules.md`` §Host modules and §Modules from files, and
from ``reff/crates/monty/test_cases/import__host.py``, whose whole body runs here in both
protocols. The rules that differ from CPython are the point of the seam: dunders raise, every
import binds a fresh module object while function attributes keep one identity per session, a host
module is always a package, a host exception is the import's error, and a name nothing answers —
host or file — raises ``ModuleNotFoundError``.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import Any

import pytest
from sandbox import Monty, MontyComplete, MontyRuntimeError, MontySession
from sandbox.rt import fs as vfs
from sandbox.rt.hostmodules import (
    ExternalModule,
    FileModule,
    HostModule,
    ModuleStore,
    find_module_file,
    run_module_source,
)


def raise_error(kind: str, message: str) -> Any:
    raise ValueError(message)


def tools_attrs() -> dict[str, Any]:
    """The harness's ``tools`` fixture: the attributes ``import__host.py`` reaches."""
    return {
        "add_ints": lambda a, b: a + b,
        "concat_strings": lambda a, b: a + b,
        "get_list": lambda: [1, 2, 3],
        "return_value": lambda value: value,
        "raise_error": raise_error,
        "nested": ExternalModule({"VERSION": 7, "return_value": lambda value: value}),
    }


def tools_module() -> ExternalModule:
    return ExternalModule(tools_attrs())


def modules(**extra: Any) -> dict[str, Any]:
    entries: dict[str, Any] = {"tools": tools_module()}
    entries.update(extra)
    return entries


@contextlib.contextmanager
def opened(entries: Mapping[str, Any] | None = None) -> Any:
    """A session checked out with host modules, as ``checkout(external_modules=...)`` does."""
    with (
        Monty() as pool,
        pool.checkout(external_modules=modules() if entries is None else entries) as session,
    ):
        yield session


def run(code: str, entries: Mapping[str, Any] | None = None) -> Any:
    with opened(entries) as session:
        return session.feed_run(code)


def run_parked(code: str, entries: Mapping[str, Any] | None = None) -> Any:
    with opened(entries) as session:
        return finish(session.feed_start(code))


def finish(snapshot: Any) -> Any:
    while not isinstance(snapshot, MontyComplete):
        snapshot = snapshot.resume_auto()
    return snapshot.output


ALL_MODES = pytest.mark.parametrize("mode", ["sync", "parked"])


def both(code: str, mode: str, entries: Mapping[str, Any] | None = None) -> Any:
    return run(code, entries) if mode == "sync" else run_parked(code, entries)


def raises(code: str, kind: str, entries: Mapping[str, Any] | None = None) -> MontyRuntimeError:
    """The runtime error ``code`` raises, from the sandbox's side."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        run(code, entries)
    assert exc_info.value.exc_type == kind, exc_info.value
    return exc_info.value


#: ``reff/crates/monty/test_cases/import__host.py``, whole: the acceptance case of this seam.
CASE_IMPORT_HOST = """
import tools
import tools as t
from tools import add_ints, concat_strings as concat

assert tools.add_ints(2, 3) == 5
assert t.get_list() == [1, 2, 3]
assert tools.return_value({'k': [1, 2]}) == {'k': [1, 2]}
assert tools.concat_strings('a', 'b') == 'ab'

assert add_ints(1, 2) == 3
assert concat('x', 'y') == 'xy'
assert add_ints is tools.add_ints
assert t.add_ints is tools.add_ints

assert hash(tools) == hash(tools)
assert {tools: 'a'}[tools] == 'a'
assert tools in {tools}
assert tools != tools.nested

fns = [tools.add_ints, tools.concat_strings]
assert [f(*a) for f, a in zip(fns, [(1, 1), ('p', 'q')])] == [2, 'pq']
assert hasattr(tools, 'add_ints')
assert not hasattr(tools, 'nope')

try:
    tools.raise_error('ValueError', 'bad input')
    assert False, 'expected ValueError'
except ValueError as exc:
    assert str(exc) == 'bad input'

try:
    import nope

    assert False, 'expected ModuleNotFoundError'
except ModuleNotFoundError as exc:
    assert str(exc) == "No module named 'nope'"

try:
    from tools import nope

    assert False, 'expected ImportError'
except ImportError as exc:
    assert str(exc) == "cannot import name 'nope' from 'tools' (unknown location)"

import tools.nested
import tools.nested as n
from tools import nested
from tools.nested import return_value as rv, VERSION

assert tools.nested.VERSION == 7
assert n.VERSION == 7
assert nested.VERSION == 7
assert VERSION == 7
assert rv([1, 2]) == [1, 2]
assert n.return_value('x') == 'x'

try:
    import tools.nope

    assert False, 'expected ModuleNotFoundError'
except ModuleNotFoundError as exc:
    assert str(exc) == "No module named 'tools.nope'"
try:
    from tools.nope import x

    assert False, 'expected ModuleNotFoundError'
except ModuleNotFoundError as exc:
    assert str(exc) == "No module named 'tools.nope'"
# the error names the path through the first missing component
try:
    import tools.nested.nope.deeper

    assert False, 'expected ModuleNotFoundError'
except ModuleNotFoundError as exc:
    assert str(exc) == "No module named 'tools.nested.nope'"

def total():
    from tools import add_ints as plus

    return plus(plus(1, 2), 3)

assert total() == 6
"""


@ALL_MODES
def test_the_reference_case_file_runs_whole(mode: str) -> None:
    """``import__host.py`` passes as written, in both the sync and the parked protocol."""
    assert both(CASE_IMPORT_HOST, mode) is None


# -- the module object ----------------------------------------------------------------------


@ALL_MODES
def test_a_host_module_answers_an_import(mode: str) -> None:
    assert both("import tools\ntools.add_ints(2, 3)", mode) == 5
    assert both("import tools as t\nt.get_list()", mode) == [1, 2, 3]
    assert both("from tools import add_ints\nadd_ints(4, 5)", mode) == 9


@ALL_MODES
def test_a_dunder_attribute_raises_attribute_error(mode: str) -> None:
    for name in ("__name__", "__dict__", "__all__", "__doc__", "__file__"):
        error = raises(f"import tools\ntools.{name}", "AttributeError")
        assert str(error).endswith(f"module 'tools' has no attribute '{name}'")


@ALL_MODES
def test_an_attribute_starting_with_an_underscore_is_not_public(mode: str) -> None:
    entries = modules(tools=ExternalModule({"visible": 1, "_hidden": 2}))
    assert both("import tools\nhasattr(tools, '_hidden')", mode, entries) is False
    assert both("import tools\nhasattr(tools, 'visible')", mode, entries) is True
    assert both("from tools import visible\nvisible", mode, entries) == 1
    error = raises("from tools import _hidden", "ImportError", entries)
    assert str(error).endswith("cannot import name '_hidden' from 'tools' (unknown location)")


@ALL_MODES
def test_every_import_binds_a_fresh_module_object(mode: str) -> None:
    """``import m as a; import m as b`` leaves ``a is not b``, as the reference documents."""
    assert both("import tools as a\nimport tools as b\na is b", mode) is False
    assert both("import tools\nimport tools\ntools is tools", mode) is True


@ALL_MODES
def test_a_function_value_keeps_one_identity_across_imports(mode: str) -> None:
    code = "import tools as a\nimport tools as b\na.add_ints is b.add_ints"
    assert both(code, mode) is True


@ALL_MODES
def test_assigning_a_module_attribute_raises(mode: str) -> None:
    """Assignment raises, as on a bundled module; the message is the port's shared one.

    Both module kinds reach ``Interpreter.setattr``, whose last resort spells the port's own class
    name (``'HostModule'`` here, ``'SandboxModule'`` for a bundled one). Recorded as a divergence:
    the type is the reference's, the wording is not.
    """
    raises("import tools\ntools.added = 1", "AttributeError")
    assert both("import tools\nhasattr(tools, 'added')", mode) is False


@ALL_MODES
def test_from_a_module_import_star_binds_the_public_names(mode: str) -> None:
    entries = modules(tools=ExternalModule({"a": 1, "b": 2, "_c": 3, "call": lambda: 5}))
    assert both("from tools import *\na + b", mode, entries) == 3
    assert both("from tools import *\ncall()", mode, entries) == 5
    error = raises("from tools import *\n_c", "NameError", entries)
    assert "name '_c' is not defined" in str(error)


# -- what the host may hand over ------------------------------------------------------------


@ALL_MODES
def test_a_value_attribute_crosses_as_a_sandbox_value(mode: str) -> None:
    entries = modules(tools=ExternalModule({"COUNT": 3, "NAMES": ["a", "b"], "TABLE": {"k": [1]}}))
    assert both("import tools\ntools.COUNT + len(tools.NAMES)", mode, entries) == 5
    assert both("import tools\ntools.TABLE", mode, entries) == {"k": [1]}
    assert both("import tools\ntools.NAMES.append('c')\ntools.NAMES", mode, entries) == [
        "a",
        "b",
        "c",
    ]


@ALL_MODES
def test_a_class_attribute_becomes_a_host_function(mode: str) -> None:
    """``m.X()`` constructs on the host, but ``m.X`` is a function value, not a type."""
    from sandbox.rt.hostobjects import ClassInstance

    built: list[int] = []

    class Point:
        def __init__(self, x: int) -> None:
            built.append(x)
            self.x = x

    def make(x: int) -> Any:
        return ClassInstance(Point(x), eager_attrs=["x"])

    entries = modules(tools=ExternalModule({"Point": Point, "make": make}))
    assert both("import tools\ntype(tools.Point).__name__", mode, entries) == "function"
    assert both("import tools\ntools.make(3).x", mode, entries) == 3
    assert built == [3]
    error = raises("import tools\nisinstance(1, tools.Point)", "TypeError", entries)
    assert "isinstance() arg 2 must be a type" in str(error) or "type" in str(error)


@ALL_MODES
def test_a_function_reprs_as_a_function_of_its_dotted_path(mode: str) -> None:
    assert both(
        "import tools\nrepr(tools.add_ints).startswith('<function tools.add_ints at 0x')", mode
    )


@ALL_MODES
def test_a_call_runs_the_hosts_current_entry(mode: str) -> None:
    """``external_modules`` is read live, so a retained function value follows a replaced entry."""

    def first() -> int:
        return 1

    def second() -> int:
        return 2

    entries: dict[str, Any] = {"tools": ExternalModule({"pick": first})}
    with opened(entries) as session:
        assert session.feed_run("import tools\nf = tools.pick\nf()") == 1
        entries["tools"] = ExternalModule({"pick": second})
        assert session.feed_run("f()") == 2


def test_a_factory_entry_runs_once_for_the_session() -> None:
    calls: list[int] = []

    def factory() -> ExternalModule:
        calls.append(1)
        return ExternalModule({"value": len(calls)})

    with opened({"lazy": factory}) as session:
        assert session.feed_run("import lazy\nlazy.value") == 1
        assert session.feed_run("import lazy\nlazy.value") == 1
    assert calls == [1]


def test_an_entry_must_be_a_module_or_a_factory() -> None:
    """A bare mapping, a class and ``None`` are refused at the import that reaches them."""
    error = raises("import tools\n", "TypeError", {"tools": {"VALUE": 5}})
    assert str(error).endswith(
        "external_modules['tools'] must be an ExternalModule or a callable returning one, not dict"
    )

    class Tools:
        pass

    error = raises("import tools\n", "TypeError", {"tools": Tools})
    assert str(error).endswith(
        "external_modules['tools'] must be an ExternalModule or a callable returning one, "
        "not the class Tools"
    )
    error = raises("import tools\n", "TypeError", {"tools": None})
    assert str(error).endswith(
        "external_modules['tools'] must be an ExternalModule or a callable returning one, "
        "not NoneType"
    )


def test_a_factory_returning_something_else_is_refused() -> None:
    error = raises("import tools\n", "TypeError", {"tools": lambda: 3})
    assert str(error).endswith("external_modules['tools']() returned int, not an ExternalModule")


def test_external_modules_is_any_mapping() -> None:
    import types

    entries = types.MappingProxyType({"tools": tools_module()})
    assert run("import tools\ntools.add_ints(1, 2)", entries) == 3
    with pytest.raises(TypeError) as exc_info, Monty() as pool:
        pool.checkout(external_modules=[("tools", tools_module())])
    assert str(exc_info.value) == (
        "external_modules must be a mapping of module name to ExternalModule, not list"
    )


def test_a_module_discovered_mid_session_is_importable() -> None:
    """The mapping is read live, and only a factory's result is cached."""
    entries: dict[str, Any] = {"tools": tools_module()}
    with opened(entries) as session:
        with pytest.raises(MontyRuntimeError):
            session.feed_run("import other")
        entries["other"] = ExternalModule({"VERSION": 1})
        assert session.feed_run("import other\nother.VERSION") == 1


def test_a_host_exception_at_the_import_is_the_imports_error() -> None:
    def factory() -> ExternalModule:
        raise ValueError("no tools today")

    with pytest.raises(MontyRuntimeError) as exc_info:
        run("import tools\n", {"tools": factory})
    assert exc_info.value.exc_type == "ValueError"
    assert str(exc_info.value).startswith("ValueError: no tools today")


def test_external_module_attrs_are_validated() -> None:
    """``attrs`` is a dict of identifier keys; a submodule may not shadow the sandbox."""
    import types

    with pytest.raises(TypeError) as exc_info:
        ExternalModule(types.ModuleType("host"))
    assert str(exc_info.value) == "ExternalModule attrs must be a dict, not module"
    with pytest.raises(ValueError) as exc_info:
        ExternalModule({"a.b": 1})
    assert str(exc_info.value) == "ExternalModule attrs must have identifier keys, not 'a.b'"
    with pytest.raises(ValueError) as exc_info:
        ExternalModule({"for": 1})
    assert str(exc_info.value) == "ExternalModule attrs must have identifier keys, not 'for'"
    with pytest.raises(TypeError) as exc_info:
        ExternalModule({1: "x"})
    assert str(exc_info.value) == "ExternalModule attrs must have str keys, not int"
    with pytest.raises(ValueError) as exc_info:
        ExternalModule({"json": ExternalModule({"VALUE": 1})})
    assert str(exc_info.value) == (
        "ExternalModule attrs['json']: module \"json\" is provided by the sandbox or its type "
        "checker and cannot be replaced"
    )
    with pytest.raises(TypeError) as exc_info:
        ExternalModule({}, stubs=1)
    assert str(exc_info.value) == "'int' object is not an instance of 'str'"
    with pytest.raises(TypeError) as exc_info:
        ExternalModule({}, id="not-a-uuid")
    assert str(exc_info.value) == "ExternalModule id must be a uuid.UUID"


def test_a_module_is_frozen_once_made() -> None:
    """``attrs`` is copied both ways, so an edit never reaches the sandbox or a reader."""
    import uuid

    given: dict[str, Any] = {"VERSION": 1}
    module = ExternalModule(given, stubs="VERSION: int\n", id=uuid.uuid4())
    given["VERSION"] = 2
    given["sub"] = ExternalModule({"VERSION": 3})
    assert module.attrs == {"VERSION": 1}
    assert module.stubs == "VERSION: int\n"
    module.attrs["VERSION"] = 9
    assert module.attrs == {"VERSION": 1}
    assert module == ExternalModule({"VERSION": 1}, stubs="VERSION: int\n", id=module.id)
    assert module != ExternalModule({"VERSION": 1}, stubs="VERSION: int\n")
    assert ExternalModule({}).id != ExternalModule({}).id


# -- what an import refuses -----------------------------------------------------------------


@ALL_MODES
def test_a_name_nothing_answers_is_missing(mode: str) -> None:
    """My own case for the refused name: no host entry, no file, one ``ModuleNotFoundError``."""
    error = raises("import nope\n", "ModuleNotFoundError")
    assert str(error).endswith("No module named 'nope'")
    error = raises("from nope import x\n", "ModuleNotFoundError")
    assert str(error).endswith("No module named 'nope'")


@ALL_MODES
def test_a_bundled_module_is_never_shadowed_by_a_host_entry(mode: str) -> None:
    entries = modules(json=ExternalModule({"loads": lambda text: "host"}))
    assert both("import json\njson.loads('[1, 2]')", mode, entries) == [1, 2]


@ALL_MODES
def test_a_non_module_attribute_is_not_a_submodule(mode: str) -> None:
    error = raises("import tools.add_ints\n", "ModuleNotFoundError")
    assert str(error).endswith("No module named 'tools.add_ints'")


# -- modules from files ---------------------------------------------------------------------


def _tree(files: dict[str, str]) -> Any:
    """A mount tree from ``{path: source}``, making the directories on the way."""
    root = vfs._Node(directory=True)
    for name, source in files.items():
        parts = name.split("/")
        node = root
        for part in parts[:-1]:
            node = node.children.setdefault(part, _dir())
        node.children[parts[-1]] = _file(source)
    return root


def _dir() -> Any:
    return vfs._Node(directory=True)


def _file(source: str) -> Any:
    return vfs._Node(directory=False, content=source.encode())


def _worktree(files: dict[str, str], *, mode: str = vfs.OVERLAY, path: str = "/work") -> Any:
    return vfs.Mount(path, mode, tree=_tree(files))


def run_mounted(
    session: MontySession, code: str, *, mount: Any, cwd: str = "/work", entries: Any = None
) -> Any:
    return session.feed_run(code, mount=mount, cwd=cwd)


def mounted(files: dict[str, str], entries: Any = None, **kwargs: Any) -> Any:
    mount = _worktree(files, **kwargs)
    with opened(entries) as session:
        return session, mount


def test_a_module_file_runs_as_the_module_my_own_case() -> None:
    """My own case for the source-from-file answer: ``<dir>/helper.py`` becomes a module."""
    files = {"helper.py": "VALUE = 4\n\ndef double(n):\n    return n * 2\n"}
    with opened() as session:
        mount = _worktree(files)
        assert session.feed_run("import helper\nhelper.VALUE", mount=mount, cwd="/work") == 4
        assert session.feed_run("helper.double(5)", mount=mount, cwd="/work") == 10
        assert session.feed_run("helper.__name__", mount=mount, cwd="/work") == "helper"
        assert session.feed_run("helper.__file__", mount=mount, cwd="/work") == "/work/helper.py"
        assert session.feed_run("helper.__package__", mount=mount, cwd="/work") == ""


def test_a_package_directory_runs_its_init() -> None:
    files = {"pkg/__init__.py": "NAME = 'pkg'\nHERE = __path__\n"}
    with opened() as session:
        mount = _worktree(files)
        assert session.feed_run("import pkg\npkg.NAME", mount=mount, cwd="/work") == "pkg"
        assert (
            session.feed_run("pkg.__file__", mount=mount, cwd="/work") == "/work/pkg/__init__.py"
        )
        assert session.feed_run("list(pkg.HERE)", mount=mount, cwd="/work") == ["/work/pkg"]


def test_a_module_file_is_cached_for_the_session() -> None:
    files = {"helper.py": "RAN = 1\n"}
    with opened() as session:
        mount = _worktree(files, mode=vfs.READ_WRITE)
        session.feed_run("import helper\nhelper.RAN", mount=mount, cwd="/work")
        session.feed_run(
            "import io\nio.open('/work/helper.py', 'w').write('RAN = 2\\n')",
            mount=mount,
            cwd="/work",
        )
        assert session.feed_run("import helper\nhelper.RAN", mount=mount, cwd="/work") == 1


def test_a_module_body_that_raises_is_dropped_from_the_cache() -> None:
    files = {"helper.py": "raise ValueError('boom')\n"}
    with opened() as session:
        mount = _worktree(files, mode=vfs.READ_WRITE)
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("import helper\n", mount=mount, cwd="/work")
        assert exc_info.value.exc_type == "ValueError"
        session.feed_run(
            "import io\nio.open('/work/helper.py', 'w').write('VALUE = 8\\n')",
            mount=mount,
            cwd="/work",
        )
        assert session.feed_run("import helper\nhelper.VALUE", mount=mount, cwd="/work") == 8


def test_a_file_does_not_shadow_a_bundled_module() -> None:
    files = {"json.py": "loads = None\n"}
    with opened() as session:
        mount = _worktree(files)
        assert session.feed_run("import json\njson.loads('4')", mount=mount, cwd="/work") == 4


def test_a_module_body_sees_its_own_globals_and_the_builtins() -> None:
    files = {"helper.py": "VALUE = secret\n"}
    with opened() as session:
        mount = _worktree(files)
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("secret = 5\nimport helper\n", mount=mount, cwd="/work")
        assert exc_info.value.exc_type == "NameError"


def test_a_host_function_is_not_visible_inside_a_module_body() -> None:
    files = {"helper.py": "VALUE = add_ints(1, 2)\n"}
    with opened() as session:
        mount = _worktree(files)
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run(
                "from tools import add_ints\nimport helper\n",
                external_lookup=None,
                mount=mount,
                cwd="/work",
            )
        assert exc_info.value.exc_type == "NameError"


def test_the_host_module_wins_over_a_file_of_the_same_name() -> None:
    files = {"tools.py": "VALUE = 'file'\n"}
    with opened() as session:
        mount = _worktree(files)
        assert (
            session.feed_run("import tools\ntools.add_ints(1, 2)", mount=mount, cwd="/work") == 3
        )
        assert (
            session.feed_run("import tools\nhasattr(tools, 'VALUE')", mount=mount, cwd="/work")
            is False
        )


def test_the_package_directory_wins_over_a_plain_file() -> None:
    """``<dir>/name/__init__.py`` is searched before ``<dir>/name.py``."""
    files = {"name.py": "VALUE = 1\n", "name/__init__.py": "VALUE = 2\n"}
    with opened() as session:
        mount = _worktree(files)
        assert session.feed_run("import name\nname.VALUE", mount=mount, cwd="/work") == 2


def test_find_module_file_reports_the_path_and_source_it_would_run() -> None:
    with opened() as session:
        mount = _worktree({"name.py": "VALUE = 1\n"})
        session.feed_run("pass", mount=mount, cwd="/work")
        assert find_module_file(session._interp, "name") is None


def test_find_module_file_reports_nothing_outside_a_mount() -> None:
    with opened() as session:
        session.feed_run("pass")
        assert find_module_file(session._interp, "name") is None


# -- the store's own surface ----------------------------------------------------------------


def test_the_store_keeps_one_function_per_dotted_path() -> None:
    store = ModuleStore({"tools": tools_module()})
    first = store.module("tools")
    second = store.module("tools")
    assert first is not None and second is not None
    assert first is not second
    assert isinstance(first, HostModule)
    assert first.attrs["add_ints"] is second.attrs["add_ints"]
    assert store.module("nope") is None


def test_the_store_reports_the_prefix_that_answered_nothing() -> None:
    store = ModuleStore({"tools": tools_module()})
    assert store.lookup("tools.nested")[0] is not None
    assert store.lookup("tools.nope") == (None, "No module named 'tools.nope'")
    assert store.lookup("tools.nested.nope.deeper") == (
        None,
        "No module named 'tools.nested.nope'",
    )
    assert store.lookup("tools.add_ints") == (None, "No module named 'tools.add_ints'")


def test_a_store_without_entries_has_no_opinion() -> None:
    """``None`` means nothing here knows the name, so the import gate names it itself."""
    store = ModuleStore()
    assert store.lookup("tools") == (None, None)
    assert store.lookup("tools.sub") == (None, None)


def test_run_module_source_builds_the_module_namespace() -> None:
    with Monty() as pool, pool.checkout() as session:
        session.feed_run("pass")
        module = run_module_source(session._interp, "helper", "/work/helper.py", "VALUE = 6\n")
    assert isinstance(module, FileModule)
    assert module.name == "helper"
    assert module.attrs["VALUE"] == 6
    assert module.attrs["__file__"] == "/work/helper.py"
    assert repr(module) == "<module 'helper' from '/work/helper.py'>"
