"""Opt-in host machine access: ``os``, ``os.path``/``posixpath`` and ``pathlib``."""

from __future__ import annotations

import os

import pytest
from conftest import RunMonty
from sandbox import Monty, MontyRuntimeError


@pytest.mark.parametrize(
    "code", ["import os", "import os.path", "import posixpath", "import pathlib"]
)
def test_machine_modules_are_closed_by_default(monty_run: RunMonty, code: str) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert exc_info.value.exc_type == "ModuleNotFoundError"


def test_allow_host_modules_opens_os_and_pathlib() -> None:
    with Monty() as pool, pool.checkout(allow_host_modules=True) as session:
        assert session.feed_run("import os\nos.sep, os.path.join('a', 'b')") == ("/", "a/b")
        assert session.feed_run("import os.path\nos.path.basename('/x/y.py')") == "y.py"
        assert session.feed_run("import posixpath\nposixpath.normpath('a//b/../c')") == "a/c"
        assert session.feed_run("import pathlib\nstr(pathlib.Path('/a') / 'b')") == "/a/b"
        assert session.feed_run("import os\nos.getcwd()") == os.getcwd()


def test_allow_host_modules_with_type_checking() -> None:
    with Monty() as pool, pool.checkout(allow_host_modules=True, type_check=True) as session:
        assert session.feed_run("import os\nos.name") in ("posix", "nt")
        assert session.feed_run("import json\njson.dumps({'a': 1})") == '{"a": 1}'


def test_allow_host_modules_does_not_open_process_modules() -> None:
    with Monty() as pool, pool.checkout(allow_host_modules=True) as session:
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("import subprocess")
        assert exc_info.value.exc_type == "ModuleNotFoundError"
