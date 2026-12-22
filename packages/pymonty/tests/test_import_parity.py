"""The sandbox's own import machinery: file modules, relative imports and star imports.

Transcribed from ``reff/docs/limitations/modules.md`` §Modules from files and §Imports, and from
``reff/crates/monty/test_cases/{import__files,import__relative,import__star,import__dotted_error}.py``,
which run whole in ``handoffs/VTX-106/ext_runner.py``. The cases here pin the parts of that surface
this module owns, so a regression shows up without the reference corpus.
"""

from __future__ import annotations

import contextlib
from typing import Any

import pytest
from pymonty import Monty, MontyRuntimeError, MontySession
from pymonty.rt import fs as vfs

MOUNT = "/mnt"


def _dir() -> Any:
    return vfs._Node(directory=True)


def _file(source: str) -> Any:
    return vfs._Node(directory=False, content=source.encode())


def _tree(files: dict[str, str]) -> Any:
    root = _dir()
    for name, source in files.items():
        parts = name.split("/")
        node = root
        for part in parts[:-1]:
            node = node.children.setdefault(part, _dir())
        node.children[parts[-1]] = _file(source)
    return root


@contextlib.contextmanager
def mounted(files: dict[str, str]) -> Any:
    """A session whose ``/mnt`` holds ``files`` and whose working directory is ``/mnt``."""
    mount = vfs.Mount(
        MOUNT, vfs.READ_WRITE if files else vfs.OVERLAY, tree=_tree(files) if files else None
    )
    with Monty() as pool, pool.checkout() as session:
        yield session, mount


def run(files: dict[str, str], code: str) -> Any:
    with mounted(files) as (session, mount):
        return session.feed_run(code, mount=mount, cwd=MOUNT)


def fails(files: dict[str, str], code: str) -> MontyRuntimeError:
    with pytest.raises(MontyRuntimeError) as exc_info:
        run(files, code)
    return exc_info.value


# -- modules from files ---------------------------------------------------------------------


def test_a_module_file_runs_once_and_has_one_identity() -> None:
    files = {"counter.py": "items = []\nitems.append(len(items))\n"}
    code = "import counter\nimport counter as again\n(again is counter, counter.items)"
    assert run(files, code) == (True, [0])


def test_a_module_file_carries_its_dunders_and_repr() -> None:
    files = {"foo.py": "x = 41\ndef f():\n    return x + 1\n"}
    code = "import foo\n(foo.__name__, foo.__file__, foo.__package__, repr(foo), foo.f())"
    assert run(files, code) == ("foo", "/mnt/foo.py", "", "<module 'foo' from '/mnt/foo.py'>", 42)


def test_writing_an_attribute_rebinds_the_module_globals() -> None:
    files = {"foo.py": "x = 41\ndef f():\n    return x + 1\n"}
    code = "import foo\nfoo.x = 1\nfoo.z = 5\n(foo.f(), foo.z)"
    assert run(files, code) == (2, 5)


def test_a_module_body_sees_only_its_own_globals() -> None:
    files = {"helpers.py": "def run():\n    return fetch()\n"}
    error = fails(files, "fetch = lambda: 1\nimport helpers\nhelpers.run()")
    assert error.exc_type == "NameError"
    assert run(files, "import helpers\nhelpers.fetch = lambda: 42\nhelpers.run()") == 42


def test_a_module_whose_body_raises_is_not_cached() -> None:
    files = {
        "attempts.py": "count = 0\n",
        "flaky.py": (
            "import attempts\n"
            "attempts.count += 1\n"
            "if attempts.count == 1:\n"
            "    raise ValueError('first time')\n"
        ),
    }
    code = (
        "import attempts\n"
        "try:\n"
        "    import flaky\n"
        "except ValueError as exc:\n"
        "    first = str(exc)\n"
        "import flaky\n"
        "(first, attempts.count)\n"
    )
    assert run(files, code) == ("first time", 2)


def test_a_package_is_a_module_with_a_path() -> None:
    files = {"pkg/__init__.py": "top = 'pkg'\n", "pkg/sub.py": "value = 3\n"}
    code = "import pkg.sub\n(pkg.top, pkg.sub.value, pkg.__path__, pkg.sub.__package__)"
    assert run(files, code) == ("pkg", 3, ["/mnt/pkg"], "pkg")


def test_from_a_package_import_binds_its_submodule() -> None:
    files = {"pkg/__init__.py": "", "pkg/sub.py": "value = 3\n"}
    assert run(files, "from pkg import sub\nsub.value") == 3
    assert run(files, "import pkg\nimport pkg.sub as s\ns is pkg.sub") is True


def test_a_missing_submodule_names_itself() -> None:
    files = {"pkg/__init__.py": "", "mod.py": "x = 1\n"}
    error = fails(files, "import pkg.nope\n")
    assert error.exc_type == "ModuleNotFoundError"
    assert str(error).endswith("No module named 'pkg.nope'")
    error = fails(files, "import mod.nope\n")
    assert str(error).endswith("No module named 'mod.nope'; 'mod' is not a package")


# -- relative imports -----------------------------------------------------------------------


def test_relative_imports_resolve_against_the_package() -> None:
    files = {
        "rel/__init__.py": "from . import a\nfrom .a import A\nfrom . import a as alias\n",
        "rel/a.py": "A = 1\n",
        "rel/sub/__init__.py": "",
        "rel/sub/deep.py": "from .. import a as parent_a\nfrom ..sub import leaf\nD = 2\n",
        "rel/sub/leaf.py": "L = 3\n",
    }
    code = (
        "import rel\n"
        "import rel.sub.deep\n"
        "(rel.A, rel.a is rel.alias, rel.sub.deep.parent_a is rel.a, rel.sub.deep.leaf.L)\n"
    )
    assert run(files, code) == (1, True, True, 3)


def test_a_relative_import_inside_a_function_resolves_when_it_runs() -> None:
    files = {
        "rel/__init__.py": "",
        "rel/a.py": "A = 1\n",
        "rel/lazy.py": "def load():\n    from .a import A\n    return A\n",
    }
    assert run(files, "import rel.lazy\nrel.lazy.load()") == 1


def test_a_relative_import_beyond_the_top_level_is_refused() -> None:
    files = {"rel/__init__.py": "", "rel/beyond.py": "from ... import x\n"}
    error = fails(files, "import rel.beyond\n")
    assert error.exc_type == "ImportError"
    assert str(error).endswith("attempted relative import beyond top-level package")


def test_a_top_level_module_has_no_parent_package() -> None:
    files = {"top.py": "from . import x\n"}
    error = fails(files, "import top\n")
    assert error.exc_type == "ImportError"
    assert str(error).endswith("attempted relative import with no known parent package")


def test_exec_reads_its_globals_package() -> None:
    files = {"rel/__init__.py": "", "rel/a.py": "A = 1\n"}
    code = "import rel\ng = {'__package__': 'rel'}\nexec('from . import a', g)\ng['a'] is rel.a"
    assert run(files, code) is True
    code = (
        "import rel\n"
        "try:\n"
        "    exec('from . import a', {'__package__': ''})\n"
        "except ImportError as exc:\n"
        "    msg = str(exc)\n"
        "msg\n"
    )
    assert run(files, code) == "attempted relative import with no known parent package"
    code = (
        "try:\n"
        "    exec('from . import a', {'__package__': 3})\n"
        "except TypeError as exc:\n"
        "    msg = str(exc)\n"
        "msg\n"
    )
    assert run(files, code) == "package must be a string"


def test_a_partly_initialised_module_says_so() -> None:
    files = {
        "circ/__init__.py": "from . import mod\nlate = 1\n",
        "circ/mod.py": (
            "try:\n    from . import late\nexcept ImportError as exc:\n    msg = str(exc)\n"
        ),
    }
    message = run(files, "import circ\ncirc.mod.msg")
    assert message.startswith("cannot import name 'late' from partially initialized module 'circ'")
    assert message.endswith("(/mnt/circ/__init__.py)")


# -- bundled modules ------------------------------------------------------------------------


def test_writing_an_attribute_rebinds_a_bundled_module() -> None:
    code = "import html\nold = html.escape\nhtml.escape = lambda s: s\n"
    code += "(html.escape('&'), html.escape is old)"
    assert run({}, code) == ("&", False)


def test_writing_a_new_attribute_defines_it_on_a_bundled_module() -> None:
    code = "import keyword\nkeyword.custom = 5\nimport keyword as again\n"
    code += "(again.custom, again is keyword)"
    assert run({}, code) == (5, True)


def test_setting_a_native_hook_to_none_reaches_the_python_fallback() -> None:
    code = "import quopri\nquopri.b2a_qp = None\n(quopri.b2a_qp, quopri.encodestring(b'a=b'))"
    assert run({}, code) == (None, b"a=3Db")


def test_a_file_module_and_a_bundled_module_share_the_assignment_rule() -> None:
    files = {"mod.py": "x = 1\n"}
    code = "import mod\nmod.x = 2\nmod.y = 3\n(mod.x, mod.y)"
    assert run(files, code) == (2, 3)


# -- star imports ---------------------------------------------------------------------------


def test_star_binds_the_public_names_without_all() -> None:
    files = {"plain.py": "a = 1\n_hidden = 2\n__dunder__ = 3\n"}
    assert run(files, "from plain import *\na") == 1
    error = fails(files, "from plain import *\n_hidden")
    assert error.exc_type == "NameError"


def test_star_reads_all_and_keeps_the_private_names_it_lists() -> None:
    files = {"listed.py": "__all__ = ['x', '_y']\nx = 10\n_y = 20\nz = 30\n"}
    assert run(files, "from listed import *\n(x, _y)") == (10, 20)
    error = fails(files, "from listed import *\nz")
    assert error.exc_type == "NameError"


def test_all_may_be_any_sequence() -> None:
    files = {
        "tupled.py": "__all__ = ('p',)\np = 'p'\nq = 'q'\n",
        "stringed.py": "__all__ = 'uv'\nu = 1\nv = 2\nw = 3\n",
        "ranged.py": "__all__ = range(0)\na = 'a'\n",
    }
    assert run(files, "from tupled import *\np") == "p"
    assert run(files, "from stringed import *\n(u, v)") == (1, 2)
    error = fails(files, "from ranged import *\na")
    assert error.exc_type == "NameError"


def test_a_non_str_item_is_refused_after_the_names_before_it() -> None:
    files = {"bad_item.py": "__all__ = ['ok', 1]\nok = 'ok'\n"}
    error = fails(files, "from bad_item import *\n")
    assert error.exc_type == "TypeError"
    assert str(error).endswith("Item in bad_item.__all__ must be str, not int")
    assert run(files, "try:\n    from bad_item import *\nexcept TypeError:\n    pass\nok") == "ok"


def test_a_name_all_lists_but_the_module_lacks_raises_attribute_error() -> None:
    files = {"partial.py": "__all__ = ['there', 'missing']\nthere = 1\n"}
    error = fails(files, "from partial import *\n")
    assert error.exc_type == "AttributeError"
    assert str(error).endswith("module 'partial' has no attribute 'missing'")


def test_all_that_is_not_a_sequence_names_its_type() -> None:
    files = {
        "none_all.py": "__all__ = None\n",
        "dict_all.py": "__all__ = {'k': 1}\n",
        "counted.py": "import collections\n__all__ = collections.Counter({0: 'c0'})\nc0 = 0\n",
    }
    assert str(fails(files, "from none_all import *\n")).endswith(
        "'NoneType' object does not support indexing"
    )
    assert str(fails(files, "from dict_all import *\n")).endswith("dict is not a sequence")
    assert str(fails(files, "from counted import *\n")).endswith(
        "Item in counted.__all__ must be str, not int"
    )


def test_a_star_import_can_shadow_a_builtin() -> None:
    files = {"shadow.py": "__all__ = ['len']\ndef len(o):\n    return 'shadowed'\n"}
    assert run(files, "from shadow import *\nlen([1])") == "shadowed"


# -- the bundled gate ---------------------------------------------------------------------


def test_a_dotted_import_names_the_first_missing_component() -> None:
    with Monty() as pool, pool.checkout() as session:
        error = _error(session, "import a.b")
        assert str(error).endswith("No module named 'a'")
        error = _error(session, "import os.nothing.more")
        assert str(error).endswith("No module named 'os.nothing'; 'os' is not a package")
        error = _error(session, "import html.nope")
        assert str(error).endswith("No module named 'html.nope'")


def _error(session: MontySession, code: str) -> MontyRuntimeError:
    with pytest.raises(MontyRuntimeError) as exc_info:
        session.feed_run(code)
    return exc_info.value
