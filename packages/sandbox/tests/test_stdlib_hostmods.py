"""The sandbox boundary: ``sys``, ``io``, ``os``, ``pathlib``, ``typing`` and ``asyncio``.

This seam is judged on what it *refuses*, so the tests are grouped by module and each one pins one
of three answers, straight from ``reff/docs/limitations/``:

* the documented surface, value for value (``sys``), or CPython's own behaviour for the in-memory
  streams (``io``), which run side by side with the host here;
* a named phase refusal — phase P3 for anything that needs virtual mounts, phase P4 for the event
  loop and the annotation machinery;
* an absence, for a name the reference does not implement at all, so a snippet gets the same
  ``AttributeError`` Monty's module raises.

The last test reads this seam's own source and holds it to the rule that makes the rest worth
anything: it may import the standard library only for pure computation, never a module that can
touch the machine.
"""

from __future__ import annotations

import ast
import builtins
import sys as host_sys
from typing import cast

import pytest
from conftest import RunMonty
from sandbox import Monty, MontyRuntimeError
from sandbox.rt.modules import available
from sandbox.rt.stdlib import hostmods

#: ``(snippet, repr of the value)`` for every attribute ``docs/limitations/sys.md`` documents.
SYS_SURFACE: list[tuple[str, str]] = [
    ("sys.platform", "'monty'"),
    # The reference's own string: the vendored case files branch on `'Monty' in sys.version`.
    ("sys.version", "'3.15.3 (Monty)'"),
    (
        "sys.version_info",
        "sys.version_info(major=3, minor=15, micro=3, releaselevel='final', serial=0)",
    ),
    ("sys.hexversion", "51315696"),
    ("sys.api_version", "1013"),
    ("sys.maxsize", "9223372036854775807"),
    ("sys.maxunicode", "1114111"),
    ("sys.byteorder", "'little'"),
    ("sys.float_repr_style", "'short'"),
    ("sys.argv", "['main.py']"),
    ("sys.executable, sys.prefix, sys.exec_prefix", "('', '', '')"),
    ("sys.base_prefix, sys.base_exec_prefix, sys.abiflags", "('', '', '')"),
    ("sys.platlibdir", "'lib'"),
    ("sys.dont_write_bytecode", "True"),
    ("sys.pycache_prefix", "None"),
    ("sys.stdin, sys.__stdin__", "(None, None)"),
    ("sys.stdout, sys.stderr", "(<sys.stdout>, <sys.stderr>)"),
    ("sys.lazy_modules", "set()"),
    ("sys.version_info[:2], sys.version_info == (3, 15, 3, 'final', 0)", "((3, 15), True)"),
    ("sys.flags.utf8_mode, sys.flags.dont_write_bytecode", "(1, 1)"),
    ("sys.flags.hash_randomization, sys.flags.int_max_str_digits", "(0, 4300)"),
    ("sys.flags.dev_mode, sys.flags.safe_path, len(sys.flags)", "(False, False, 18)"),
    ("sys.flags[0], sys.flags[4]", "(0, 1)"),
    ("sys.float_info.dig, sys.float_info.mant_dig", "(15, 53)"),
    ("sys.float_info.radix, sys.float_info.rounds", "(2, 1)"),
    ("sys.float_info.max_exp, sys.float_info.min_exp", "(1024, -1021)"),
    ("sys.float_info.max_10_exp, sys.float_info.min_10_exp", "(308, -307)"),
    ("sys.float_info.max > 1e308, sys.float_info.epsilon > 0", "(True, True)"),
    ("sorted(sys.modules), sys.modules['sys'] is sys", "(['sys'], True)"),
    ("sys.setrecursionlimit(50)", "None"),
]

#: Names ``docs/limitations/sys.md`` puts under "Not implemented"; each must not exist at all.
SYS_ABSENT = [
    "path",
    "exit",
    "exc_info",
    "getrecursionlimit",
    "getsizeof",
    "getrefcount",
    "intern",
    "displayhook",
    "excepthook",
    "settrace",
    "setprofile",
    "_getframe",
    "audit",
    "hash_info",
    "int_info",
    "thread_info",
    "ps1",
    "ps2",
    "__stdout__",
    "_base_executable",
    "_framework",
    "_git",
    "_home",
    "_stdlib_dir",
]


def _run(code: str) -> object:
    with Monty() as pool, pool.checkout() as session:
        return session.feed_run(f"import sys\n{code}")


@pytest.mark.parametrize(("code", "expected"), SYS_SURFACE)
def test_sys_reports_the_documented_surface(code: str, expected: str) -> None:
    assert repr(_run(code)) == expected


@pytest.mark.parametrize("name", SYS_ABSENT)
def test_sys_has_no_undocumented_name(name: str) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        _run(f"sys.{name}")
    assert exc_info.value.exc_type == "AttributeError"
    assert f"has no attribute '{name}'" in str(exc_info.value)


def test_sys_carries_no_host_identity() -> None:
    """Nothing in ``sys`` names the host interpreter, its install tree or its script path."""
    assert _run("sys.argv") == ["main.py"]
    assert _run("'/' in sys.argv[0]") is False
    assert _run("sys.executable, sys.prefix, sys.base_prefix") == ("", "", "")
    assert _run("sys.platform in ('linux', 'darwin', 'win32')") is False
    assert _run("sys.platform") == "monty"
    assert _run("'sandbox.rt' in str(sys.version_info) + sys.version") is False


def test_sys_builtin_module_names_lists_the_native_modules() -> None:
    """``import__sys_monty.py``: the reference's native set, minus ``gc`` outside a test build."""
    names = cast("tuple[str, ...]", _run("sys.builtin_module_names"))
    expected = (
        "_io",
        "annotationlib",
        "ast",
        "asyncio",
        "base64",
        "binascii",
        "bisect",
        "builtins",
        "collections",
        "copy",
        "csv",
        "dataclasses",
        "datetime",
        "decimal",
        "errno",
        "functools",
        "hashlib",
        "itertools",
        "json",
        "math",
        "os",
        "os.path",
        "pathlib",
        "posixpath",
        "pydantic",
        "random",
        "re",
        "statistics",
        "sys",
        "time",
        "tomllib",
        "typing",
        "unicodedata",
    )
    assert tuple(name for name in names if name != "gc") == expected
    assert "socket" not in names
    assert "subprocess" not in names
    # The modules CPython itself writes in Python are importable here but not builtin.
    for name in ("fnmatch", "difflib", "html", "string", "textwrap", "this"):
        assert name in available(), name
        assert name not in names, name


def test_argv_and_file_follow_the_script_name() -> None:
    """``argv[0]`` is the script, and ``__file__`` places it under the working directory."""
    with Monty() as pool, pool.checkout(script_name="case.py") as session:
        assert session.feed_run("import sys\nsys.argv") == ["case.py"]
        assert session.feed_run("__file__") == "/case.py"
        assert session.feed_run("import sys\nsys.argv.append('--flag')\nsys.argv") == [
            "case.py",
            "--flag",
        ]


def test_sys_modules_is_a_snapshot_of_the_cache() -> None:
    """The copy is taken as ``sys`` is built, so a later import never appears in it."""
    with Monty() as pool, pool.checkout() as session:
        session.feed_run("import sys\nbefore = sys.modules")
        session.feed_run("import json")
        assert session.feed_run("'json' in before") is False
        assert session.feed_run("sys.modules['sys'] is sys") is True


def test_sys_streams_are_markers_without_methods() -> None:
    """``sys.md``: markers with no methods, typed ``_io.TextIOWrapper`` as CPython's stdout is."""
    for call, method in (("sys.stdout.write('x')", "write"), ("sys.stderr.flush()", "flush")):
        with pytest.raises(MontyRuntimeError) as exc_info:
            _run(call)
        assert (
            str(exc_info.value)
            == f"AttributeError: '_io.TextIOWrapper' object has no attribute '{method}'"
        ), call
    assert _run("type(sys.stdout).__name__, type(sys.stderr).__name__") == (
        "TextIOWrapper",
        "TextIOWrapper",
    )
    assert _run("str(type(sys.stdout))") == "<class '_io.TextIOWrapper'>"


def test_sys_snapshots_are_inert_data() -> None:
    """``flags``/``float_info`` answer by field and index only, with no live host object behind."""
    assert _run("type(sys.flags).__name__, type(sys.float_info).__name__") == (
        "flags",
        "float_info",
    )
    assert _run("sys.float_info.dig, sys.float_info[6]") == (15, 15)
    assert _run("sys.version_info.n_fields") == 5
    with pytest.raises(MontyRuntimeError) as exc_info:
        _run("sys.flags.no_such_field")
    assert exc_info.value.exc_type == "AttributeError"


@pytest.mark.parametrize("helper", ["_fields", "_field_defaults", "_asdict", "_replace", "_make"])
def test_sys_version_info_is_a_structseq_not_a_namedtuple(helper: str) -> None:
    """``docs/limitations/sys.md``: the snapshots are structseqs, so the helpers do not exist.

    Transcribed from ``reff/crates/monty/test_cases/namedtuple__ops.py``, which pins both the
    absent helpers and the tuple surface a structseq does inherit.
    """
    with pytest.raises(MontyRuntimeError) as exc_info:
        _run(f"sys.version_info.{helper}")
    assert exc_info.value.exc_type == "AttributeError"
    assert str(exc_info.value) == (
        f"AttributeError: 'sys.version_info' object has no attribute '{helper}'"
    )


def test_sys_version_info_keeps_the_tuple_surface() -> None:
    assert _run("sys.version_info[:2]") == (3, 15)
    assert _run("type(sys.version_info[:2]) is tuple") is True
    assert _run("sys.version_info == (3, 15, 3, 'final', 0)") is True
    assert _run("sys.version_info + (1,) == (3, 15, 3, 'final', 0, 1)") is True
    assert _run("sys.version_info * 0") == ()
    assert _run("sys.version_info.__getnewargs__() == ((3, 15, 3, 'final', 0),)") is True
    assert _run("repr(type(sys.version_info))") == "<class 'sys.version_info'>"


def test_sys_setrecursionlimit_only_lowers(monty_run: RunMonty) -> None:
    """The reference's test hook: tighten the live ceiling, never raise it (``modules/sys.rs``).

    Transcribed from ``reff/crates/monty/test_cases/recursion__limit_depth.py``: inside the new
    ceiling a call returns, past it ``RecursionError`` is raised, and putting the ceiling back up
    is a ``ValueError`` naming the limit in force.
    """
    code = (
        "import sys\n"
        "sys.setrecursionlimit(10)\n"
        "def recurse(n):\n"
        "    return recurse(n - 1) if n > 0 else 0\n"
        "inside = recurse(5)\n"
        "def overflow():\n"
        "    try:\n"
        "        recurse(100)\n"
        "    except RecursionError as exc:\n"
        "        return str(exc)\n"
        "def raise_it():\n"
        "    try:\n"
        "        sys.setrecursionlimit(1000)\n"
        "    except ValueError as exc:\n"
        "        return str(exc)\n"
        "def not_an_int():\n"
        "    try:\n"
        "        sys.setrecursionlimit('x')\n"
        "    except TypeError as exc:\n"
        "        return str(exc)\n"
        "def zero():\n"
        "    try:\n"
        "        sys.setrecursionlimit(0)\n"
        "    except ValueError as exc:\n"
        "        return str(exc)\n"
        "(inside, overflow(), raise_it(), not_an_int(), zero())"
    )
    assert monty_run(code) == (
        0,
        "maximum recursion depth exceeded",
        "sys.setrecursionlimit: cannot raise above current limit 10 "
        "(sandbox only allows lowering)",
        "sys.setrecursionlimit() argument must be int",
        "recursion limit must be greater or equal than 1",
    )


# -- io ---------------------------------------------------------------------

#: Snippets that must behave exactly as CPython's in-memory streams do.
IO_CASES = [
    "s = io.StringIO()\ns.write('hi'), s.getvalue(), s.tell()",
    "s = io.StringIO('abc')\n(s.read(2), s.read(), s.read())",
    "s = io.StringIO('a\\nb\\nc')\n(s.readline(), s.readline(), s.readline(), s.readline())",
    "s = io.StringIO('a\\nb\\nc')\ns.readlines()",
    "s = io.StringIO('a\\nb\\nc')\nlist(s)",
    "b = io.BytesIO(b'a\\nb')\nlist(b)",
    "s = io.StringIO('abcdef')\n(s.seek(3), s.tell(), s.read(1))",
    "s = io.StringIO('abcdef')\n(s.seek(0, 2), s.seek(0, 1))",
    "s = io.StringIO('abcdef')\ns.truncate(2)\n(s.getvalue(), s.tell())",
    "b = io.BytesIO(b'abcdef')\nb.seek(2)\n(b.truncate(), b.getvalue())",
    "s = io.StringIO()\n(s.writelines(['a', 'b']), s.getvalue())",
    "s = io.StringIO('ab')\ns.seek(5)\n(s.write('c'), s.getvalue(), s.tell())",
    "b = io.BytesIO(b'ab')\nb.seek(5)\n(b.write(b'c'), b.getvalue())",
    "b = io.BytesIO(bytearray(b'xy'))\nb.getvalue()",
    "b = io.BytesIO()\nb.write(bytearray(b'z'))\nb.getvalue()",
    "s = io.StringIO(newline=None)\ns.write('a\\r\\nb\\rc\\n')\ns.getvalue()",
    "s = io.StringIO(newline='')\ns.write('a\\r\\nb\\n')\ns.getvalue()",
    "s = io.StringIO(newline='\\r')\ns.write('a\\nb')\ns.getvalue()",
    "s = io.StringIO(newline='\\r\\n')\ns.write('a\\nb')\ns.getvalue()",
    "s = io.StringIO('a\\rb\\r\\nc')\ns.readlines()",
    "s = io.StringIO()\n(s.readable(), s.writable(), s.seekable(), s.isatty(), s.closed)",
    "s = io.StringIO('x')\ns.close()\n(s.closed, s.flush())",
    "s = io.StringIO(None)\ns.getvalue()",
    "b = io.BytesIO(None)\nb.getvalue()",
    "s = io.StringIO('a\\nb')\n[s.readline(1), s.readline(0)]",
    "s = io.StringIO('abcdef')\n(s.read(0), s.read(None))",
    "s = io.StringIO('abc')\ns.read(1)\ns.write('Z')\ns.getvalue()",
    "s = io.StringIO('a')\nwith s as f:\n    f.read()\ns.closed",
    "b = io.BytesIO(b'abc')\nb.seek(-1, 2), b.tell()",
]

#: ``(snippet, exception type, message)`` — the errors CPython's streams raise, wording included.
IO_ERRORS = [
    ("io.StringIO().read('x')", "TypeError", "argument should be integer or None, not 'str'"),
    ("io.BytesIO().read(1.5)", "TypeError", "argument should be integer or None, not 'float'"),
    ("io.StringIO().write(1)", "TypeError", "string argument expected, got 'int'"),
    ("io.BytesIO().write('x')", "TypeError", "a bytes-like object is required, not 'str'"),
    ("io.BytesIO(1)", "TypeError", "a bytes-like object is required, not 'int'"),
    ("io.StringIO(3)", "TypeError", "initial_value must be str or None, not int"),
    ("io.StringIO(newline='q')", "ValueError", "illegal newline value: 'q'"),
    ("io.StringIO('ab').truncate(-1)", "ValueError", "Negative size value -1"),
    ("io.StringIO('abc').seek(1, 9)", "ValueError", "Invalid whence (9, should be 0, 1 or 2)"),
    ("io.BytesIO().seek(0, 7)", "ValueError", "invalid whence (7, should be 0, 1 or 2)"),
    ("io.StringIO('abc').seek(1, 1)", "OSError", "Can't do nonzero cur-relative seeks"),
    ("io.StringIO('abc').seek(-1, 0)", "ValueError", "Negative seek position -1"),
]


def _host_value(snippet: str) -> object:
    """Run ``snippet`` against the host's own streams; the value of its last statement."""
    body = ast.parse("import io\n" + snippet).body
    namespace: dict[str, object] = {"__builtins__": builtins}
    last = body[-1]
    assert isinstance(last, ast.Expr)
    exec(compile(ast.Module(body=body[:-1], type_ignores=[]), "<host>", "exec"), namespace)
    return eval(compile(ast.Expression(last.value), "<host>", "eval"), namespace)


@pytest.mark.parametrize("snippet", IO_CASES)
def test_io_streams_behave_like_cpython(monty_run: RunMonty, snippet: str) -> None:
    assert repr(monty_run(f"import io\n{snippet}")) == repr(_host_value(snippet))


@pytest.mark.parametrize(("snippet", "exc_type", "message"), IO_ERRORS)
def test_io_stream_errors_match_cpython(
    monty_run: RunMonty, snippet: str, exc_type: str, message: str
) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import io\n{snippet}")
    assert exc_info.value.exc_type == exc_type
    assert str(exc_info.value) == f"{exc_type}: {message}"


@pytest.mark.parametrize(
    "snippet",
    [
        "io.StringIO().getbuffer",
        "io.BytesIO().getbuffer",
        "io.BytesIO().readinto",
        "io.BytesIO().readinto1",
        "io.BytesIO().__getstate__",
    ],
)
def test_io_streams_lack_the_names_monty_leaves_out(monty_run: RunMonty, snippet: str) -> None:
    """``docs/limitations/io.md``: no ``getbuffer``/``readinto``/``readinto1``/pickle hooks."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import io\n{snippet}")
    assert exc_info.value.exc_type == "AttributeError"


def test_io_streams_are_sandbox_values(monty_run: RunMonty) -> None:
    """No instance dictionary, no subclassing and no host module path in a class repr."""
    for snippet in ("io.StringIO().x = 1", "io.BytesIO().x = 1"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(f"import io\n{snippet}")
        assert exc_info.value.exc_type == "AttributeError"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import io\nclass S(io.StringIO):\n    pass")
    assert exc_info.value.exc_type == "TypeError"
    assert monty_run("import io\ntype(io.StringIO()).__name__") == "StringIO"
    assert repr(monty_run("import io\nio.StringIO().__class__")) == "<class '_io.StringIO'>"
    assert repr(monty_run("import io\nio.BytesIO().__class__")) == "<class '_io.BytesIO'>"
    assert monty_run("import io\nio.StringIO().closed, io.BytesIO().closed") == (False, False)


def test_io_file_classes_refuse_construction(monty_run: RunMonty) -> None:
    """``docs/limitations/io.md``: ``open()``'s classes exist for ``isinstance`` only."""
    for name in ("TextIOWrapper", "BufferedReader", "BufferedWriter", "BufferedRandom"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(f"import io\nio.{name}()")
        assert exc_info.value.exc_type == "TypeError"
        assert str(exc_info.value) == f"TypeError: cannot create '_io.{name}' instances"


def test_io_constants_and_exceptions(monty_run: RunMonty) -> None:
    assert monty_run(
        "import io\nio.DEFAULT_BUFFER_SIZE, io.SEEK_SET, io.SEEK_CUR, io.SEEK_END"
    ) == (hostmods.DEFAULT_BUFFER_SIZE, 0, 1, 2)
    assert monty_run("import io\nio.text_encoding(), io.text_encoding('utf-8')") == (
        "utf-8",
        "utf-8",
    )
    # CPython defines io.UnsupportedOperation as both an OSError and a ValueError.
    assert monty_run(
        "import io\nisinstance(io.UnsupportedOperation(), OSError), "
        "isinstance(io.UnsupportedOperation(), ValueError)"
    ) == (True, True)
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import io\nraise io.BlockingIOError('x')")
    assert exc_info.value.exc_type == "BlockingIOError"


@pytest.mark.parametrize("call", ["io.open('x')", "io.open_code('x')"])
def test_io_open_is_denied_by_default(monty_run: RunMonty, call: str) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import io\n{call}")
    assert exc_info.value.exc_type == "PermissionError"
    assert "[Errno 13] Permission denied" in str(exc_info.value)


# -- os and os.path ---------------------------------------------------------

#: Every ``os`` call that reaches the filesystem: with nothing mounted, each is denied by path.
OS_MOUNT_CALLS = [
    "os.chdir('x')",
    "os.listdir('.')",
    "os.stat('x')",
    "os.mkdir('x')",
    "os.makedirs('x')",
    "os.remove('x')",
    "os.unlink('x')",
    "os.rmdir('x')",
    "os.rename('a', 'b')",
    "os.replace('a', 'b')",
]

#: ``os.path`` names answered through ``os.stat`` or a mount; ``expanduser``/``expandvars`` and the
#: pure algebra need nothing, so they are covered by the pure path test instead.
OS_PATH_MOUNT_CALLS = [
    "os.path.exists('x')",
    "os.path.isfile('x')",
    "os.path.isdir('x')",
    "os.path.islink('x')",
    "os.path.lexists('x')",
    "os.path.ismount('x')",
    "os.path.samefile('a', 'b')",
    "os.path.getsize('x')",
    "os.path.getmtime('x')",
    "os.path.getatime('x')",
    "os.path.getctime('x')",
    "os.path.realpath('x')",
]


def test_os_constants_are_posix_on_every_host(monty_run: RunMonty) -> None:
    assert monty_run(
        "import os\nos.sep, os.altsep, os.extsep, os.curdir, os.pardir, os.linesep, os.name"
    ) == ("/", None, ".", ".", "..", "\n", "posix")
    assert monty_run("import os\nos.devnull, os.pathsep") == ("/dev/null", ":")


def test_os_environment_is_empty_and_inert(monty_run: RunMonty) -> None:
    """No host variable is visible, ``getenv`` answers its default, and mutation goes nowhere."""
    assert monty_run("import os\nos.environ") == {}
    assert monty_run("import os\nos.getenv('PATH', 'missing')") == "missing"
    assert monty_run("import os\nos.getenv('PATH')") is None
    assert monty_run("import os\nos.environ['X'] = 'y'\nos.getenv('X', 'missing')") == "missing"
    assert monty_run("import os\ntype(os.environ).__name__") == "dict"


def test_os_environ_snapshots_the_sessions_environment() -> None:
    """``os.environ`` is a plain ``dict`` of the curated environment, and mutation goes nowhere."""
    environment = {
        "VIRTUAL_HOME": "/virtual/home",
        "VIRTUAL_USER": "testuser",
        "VIRTUAL_EMPTY": "",
    }
    with Monty() as pool, pool.checkout() as session:
        session.feed_run("pass")
        session._interp.environ = {**environment, "not_a_string": 3}
        assert session.feed_run("import os\ndict(os.environ)") == environment
        assert session.feed_run("import os\ntype(os.environ).__name__") == "dict"
        assert session.feed_run(
            "import os\n"
            "(os.environ['VIRTUAL_HOME'], os.environ.get('VIRTUAL_EMPTY'), "
            "len(os.environ), 'VIRTUAL_USER' in os.environ, "
            "sorted(os.environ.keys()), sorted(os.environ.values()))"
        ) == (
            "/virtual/home",
            "",
            3,
            True,
            ["VIRTUAL_EMPTY", "VIRTUAL_HOME", "VIRTUAL_USER"],
            ["", "/virtual/home", "testuser"],
        )
        assert (
            session.feed_run("import os\nos.environ['ADDED'] = 'x'\n'ADDED' in os.environ") is True
        )
        assert session._interp.environ == {**environment, "not_a_string": 3}


def test_os_getenv_reads_the_environment_and_checks_its_key() -> None:
    """`docs/limitations/os.md`: the key must be ``str``, with ``_Environ``'s own wording."""
    with Monty() as pool, pool.checkout() as session:
        session.feed_run("pass")
        session._interp.environ = {"VIRTUAL_HOME": "/virtual/home", "VIRTUAL_EMPTY": ""}
        assert session.feed_run(
            "import os\n"
            "(os.getenv('VIRTUAL_HOME'), os.getenv('VIRTUAL_EMPTY', 'not_used'), "
            "os.getenv('MISSING'), os.getenv('MISSING', ''), os.getenv('MISSING', None))"
        ) == ("/virtual/home", "", None, "", None)
        for key, name in (("None", "NoneType"), ("[1, 2, 3]", "list"), ("123", "int")):
            with pytest.raises(MontyRuntimeError) as exc_info:
                session.feed_run(f"import os\nos.getenv({key})")
            assert str(exc_info.value) == f"TypeError: str expected, not {name}", key


def test_os_fspath_is_pure(monty_run: RunMonty) -> None:
    assert monty_run("import os\nos.fspath('a'), os.fspath(b'a')") == ("a", b"a")
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(
            "import os\nclass P:\n    def __fspath__(self):\n        return 'x'\nos.fspath(P())"
        )
    assert exc_info.value.exc_type == "TypeError"
    assert "expected str, bytes or os.PathLike object" in str(exc_info.value)


def test_user_fspath_is_callable_directly(monty_run: RunMonty) -> None:
    """A snippet may call ``obj.__fspath__()`` itself, not only through ``os.fspath``."""
    code = "class P:\n    def __fspath__(self):\n        return 'x'\nP().__fspath__()"
    assert monty_run(code) == "x"


def test_os_fspath_accepts_a_sandbox_path(monty_run: RunMonty) -> None:
    """``os.fspath(Path('/x/y'))`` answers the spelling (``reff/.../os__functions.py``).

    The path arm is in place now; a path can only be built once phase P3 mounts land, so the
    assertion is skipped until then rather than weakened.
    """
    try:
        monty_run("import pathlib\npathlib.Path('/x/y')")
    except MontyRuntimeError as exc:
        pytest.skip(f"pathlib construction arrives with the P3 mounts: {exc}")
    assert monty_run("import os\nfrom pathlib import Path\nos.fspath(Path('/x/y'))") == "/x/y"
    assert monty_run("import os\nfrom pathlib import Path\nos.fspath(Path('x'))") == "x"
    assert monty_run("import os\nos.fspath('plain'), os.fspath(b'plain')") == ("plain", b"plain")


@pytest.mark.parametrize("call", OS_MOUNT_CALLS)
def test_os_filesystem_calls_are_denied_by_default(monty_run: RunMonty, call: str) -> None:
    """With no mount, every filesystem call is denied and names the path (docs/filesystem.md)."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import os\n{call}")
    assert exc_info.value.exc_type == "PermissionError"
    assert "[Errno 13] Permission denied" in str(exc_info.value)


def test_scan_based_walks_and_globs_answer_nothing_without_a_mount(monty_run: RunMonty) -> None:
    """A scan's denial is the walk's `onerror` error and the glob's empty answer, as in CPython."""
    assert monty_run("import os\nlist(os.walk('.'))") == []
    assert monty_run("import pathlib\nlist(pathlib.Path('.').glob('*'))") == []
    assert monty_run(
        "import pathlib\n"
        "seen = []\n"
        "list(pathlib.Path('.').walk(on_error=seen.append))\n"
        "[type(error).__name__ for error in seen]"
    ) == ["PermissionError"]


@pytest.mark.parametrize(
    "name", ["system", "popen", "fork", "kill", "getpid", "access", "symlink", "lstat"]
)
def test_os_lacks_the_names_monty_never_implements(monty_run: RunMonty, name: str) -> None:
    """These are absent rather than stubbed: the reference's ``os`` has no such name at all."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import os\nos.{name}")
    assert exc_info.value.exc_type == "AttributeError"


def test_os_path_is_pure_string_algebra(monty_run: RunMonty) -> None:
    assert monty_run("import os.path\nos.path.expanduser('~'), os.path.expandvars('$X')") == (
        "~",
        "$X",
    )
    assert monty_run(
        "import os.path\nos.path.join('a', 'b'), os.path.basename('/x/y.py'), "
        "os.path.splitext('a.tar.gz'), os.path.normpath('a//b/../c')"
    ) == ("a/b", "y.py", ("a.tar", ".gz"), "a/c")
    assert monty_run("import posixpath\nposixpath.isabs('/a'), posixpath.dirname('/x/y.py')") == (
        True,
        "/x",
    )
    assert monty_run("import posixpath\nposixpath.supports_unicode_filenames") is False


@pytest.mark.parametrize("call", OS_PATH_MOUNT_CALLS)
def test_os_path_predicates_are_denied_by_default(monty_run: RunMonty, call: str) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import os.path\n{call}")
    assert exc_info.value.exc_type == "PermissionError"
    assert "[Errno 13] Permission denied" in str(exc_info.value)


def test_os_path_and_posixpath_are_one_module(monty_run: RunMonty) -> None:
    assert monty_run("import os\nimport posixpath\nos.path is posixpath") is True


# -- pathlib ----------------------------------------------------------------


def test_pathlib_exports_only_path(monty_run: RunMonty) -> None:
    """``docs/limitations/pathlib.md``: one class, and it reports itself as ``PosixPath``."""
    assert repr(monty_run("import pathlib\npathlib.Path")) == "<class 'PosixPath'>"
    assert monty_run("import pathlib\npathlib.Path.__name__") == "PosixPath"
    for name in ("PurePath", "PosixPath", "PurePosixPath", "WindowsPath", "PureWindowsPath"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(f"import pathlib\npathlib.{name}")
        assert exc_info.value.exc_type == "AttributeError"


def test_pathlib_construction_is_pure(monty_run: RunMonty) -> None:
    """A path can be built with no mount; only the methods that reach the filesystem are denied."""
    assert monty_run("import pathlib\nrepr(pathlib.Path('.'))") == "PosixPath('.')"
    assert monty_run("import pathlib\nrepr(pathlib.Path('a', 'b'))") == "PosixPath('a/b')"
    assert monty_run("import pathlib\nstr(pathlib.Path('/x') / 'y')") == "/x/y"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import pathlib\npathlib.Path('/x').exists()")
    assert exc_info.value.exc_type == "PermissionError"


# -- typing -----------------------------------------------------------------


def test_typing_forms_are_inert_markers(monty_run: RunMonty) -> None:
    """Subscription only records a spelling: nothing resolves, so no host alias is reachable."""
    assert monty_run(
        "import typing\nrepr(typing.List[int]), repr(typing.Dict[str, int]), "
        "repr(typing.Tuple[int, str])"
    ) == ("typing.List[int]", "typing.Dict[str, int]", "typing.Tuple[int, str]")
    assert monty_run("import typing\nrepr(typing.Any), typing.TYPE_CHECKING") == (
        "typing.Any",
        False,
    )
    assert monty_run("import typing\nrepr(typing.List[int]) == repr(typing.List[int])") is True
    assert (
        monty_run("import typing\nrepr(typing.Annotated[int, 'x'])")
        == "typing.Annotated[int, 'x']"
    )


def test_typing_unions_join_their_members(monty_run: RunMonty) -> None:
    """``docs/limitations/typing.md``: ``Optional[X]`` builds a union that prints ``X | None``."""
    assert monty_run("import typing\nrepr(typing.Optional[int])") == "int | None"
    assert monty_run("import typing\nrepr(typing.Union[int, str])") == "int | str"
    assert monty_run("import typing\nrepr(typing.Optional['Foo'])") == "'Foo' | None"


@pytest.mark.parametrize(
    "snippet",
    [
        "typing.Any[int]",
        "typing.Self[int]",
        "typing.Never[int]",
        "typing.NoReturn[int]",
        "typing.Generic[int]",
        "typing.Protocol[int]",
        "typing.TypeVar('T')[int]",
        "typing.Annotated[int]",
        "typing.Optional[int, str]",
    ],
)
def test_typing_subscription_errors_follow_the_reference(
    monty_run: RunMonty, snippet: str
) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import typing\n{snippet}")
    assert exc_info.value.exc_type == "TypeError"


def test_typing_helpers(monty_run: RunMonty) -> None:
    assert repr(monty_run("import typing\ntyping.TypeVar('T')")) == "~T"
    assert monty_run("import typing\ntyping.cast(int, 'x')") == "x"
    assert monty_run("import typing\ntyping.assert_type(1, int)") == 1
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import typing\ntyping.assert_never(1)")
    assert exc_info.value.exc_type == "AssertionError"


@pytest.mark.parametrize(
    "name",
    [
        "get_args",
        "get_origin",
        "overload",
        "final",
        "runtime_checkable",
        "NewType",
        "NamedTuple",
        "TypedDict",
        "dataclass_transform",
        "ParamSpec",
        "Concatenate",
        "Unpack",
        "TypeAlias",
        "TypeAliasType",
        "LiteralString",
    ],
)
def test_typing_lacks_the_names_monty_leaves_out(monty_run: RunMonty, name: str) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"import typing\ntyping.{name}")
    assert exc_info.value.exc_type == "AttributeError"


def test_annotationlib_reports_its_public_class_names(monty_run: RunMonty) -> None:
    """``class__type_introspection.py``: the public name and home, never this file's prefixes."""
    assert monty_run(
        "import annotationlib\n"
        "[(ty.__name__, ty.__qualname__, ty.__module__) for ty in "
        "(annotationlib.ForwardRef, annotationlib.Format)]"
    ) == [("ForwardRef", "ForwardRef", "annotationlib"), ("Format", "Format", "annotationlib")]
    assert monty_run(
        "import annotationlib, typing\n"
        "(typing.ForwardRef is annotationlib.ForwardRef, str(annotationlib.ForwardRef), "
        "str(annotationlib.Format))"
    ) == (True, "<class 'annotationlib.ForwardRef'>", "<class 'annotationlib.Format'>")


@pytest.mark.parametrize(
    ("call", "expected"),
    [("typing.get_type_hints(int)", {}), ("repr(typing.ForwardRef('X'))", "ForwardRef('X')")],
)
def test_typing_machinery_answers(monty_run: RunMonty, call: str, expected: object) -> None:
    """P4 landed the machinery: a builtin has no hints, and a reference prints its text."""
    assert monty_run(f"import typing\n{call}") == expected


# -- asyncio ----------------------------------------------------------------


def test_asyncio_runs_a_coroutine(monty_run: RunMonty) -> None:
    """The module's five entry points are live now that phase P4 owns the scheduler."""
    assert (
        monty_run("import asyncio\nasync def add(a, b):\n    return a + b\nasyncio.run(add(1, 2))")
        == 3
    )
    assert monty_run("import asyncio\nasyncio.gather(1)") is not None
    assert monty_run("import asyncio\nasyncio.sleep(0)") is not None


def test_asyncio_constants_and_exception(monty_run: RunMonty) -> None:
    assert monty_run(
        "import asyncio\nasyncio.FIRST_COMPLETED, asyncio.FIRST_EXCEPTION, asyncio.ALL_COMPLETED"
    ) == ("FIRST_COMPLETED", "FIRST_EXCEPTION", "ALL_COMPLETED")
    assert (
        monty_run(
            "import asyncio\n"
            "def f():\n"
            "    try:\n"
            "        raise asyncio.InvalidStateError('x')\n"
            "    except Exception:\n"
            "        return 'caught'\n"
            "f()"
        )
        == "caught"
    )
    assert repr(monty_run("import asyncio\nasyncio.Task")) == "<class '_asyncio.Task'>"
    assert monty_run("import asyncio\nasyncio.Task.__name__") == "Task"
    for name in ("wait_for", "shield", "get_event_loop", "current_task", "Queue", "Lock"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(f"import asyncio\nasyncio.{name}")
        assert exc_info.value.exc_type == "AttributeError"


# -- builtins ---------------------------------------------------------------


def test_builtins_module_is_the_sandbox_builtins(monty_run: RunMonty) -> None:
    assert monty_run("import builtins\nbuiltins.len('ab'), builtins.abs(-2)") == (2, 2)
    assert monty_run("import builtins\nbuiltins.str is str") is True


# -- the boundary itself ----------------------------------------------------


def test_no_class_exposed_by_this_seam_names_the_host() -> None:
    """A class repr must never hand out this port's own module path."""
    with Monty() as pool, pool.checkout() as session:
        for code in (
            "import io\nio.StringIO().__class__",
            "import io\nio.BytesIO().__class__",
            "import sys\nsys.stdout.__class__",
            "import sys\nsys.flags.__class__",
            "import asyncio\nasyncio.Task.__class__",
            "import typing\ntyping.List.__class__",
        ):
            text = repr(session.feed_run(code))
            assert "sandbox" not in text and "hostmods" not in text, (code, text)


def test_this_seam_imports_only_the_pure_stdlib() -> None:
    """The file may reach the machine only through the modules it stubs, so it imports none."""
    source = host_sys.modules["sandbox.rt.stdlib.hostmods"].__file__
    assert source is not None
    with open(source, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split(".")[0])
    forbidden = imported & {
        "io",
        "os",
        "pathlib",
        "socket",
        "subprocess",
        "shutil",
        "tempfile",
        "glob",
    }
    assert not forbidden, f"the boundary imports host machinery: {sorted(forbidden)}"
    allowed = {"__future__", "posixpath", "sandbox", "typing"} | set(
        host_sys.stdlib_module_names
    ) - {"io", "os", "pathlib", "socket", "subprocess", "shutil", "tempfile", "glob"}
    assert imported <= allowed, sorted(imported - allowed)
