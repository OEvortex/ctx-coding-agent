"""The reduction engine: primitives, declarative filters, reducers, guarantees."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ctx.code.tools.reduce import configure, dispatch, reduce_detail, reduce_output, reset
from ctx.code.tools.reduce import ledger as metrics
from ctx.code.tools.reduce import reducers as smart
from ctx.code.tools.reduce.filters import FILTER_FILE, Registry, load_filters
from ctx.code.tools.reduce.text import (
    collapse_repeats,
    estimate_tokens,
    head_tail,
    strip_ansi,
    truncate,
)
from ctx.term.utility import Escape

PYTEST_FAIL = """\
============================= test session starts ==============================
collected 4 items

tests/test_auth.py .F.                                               [ 75%]
tests/test_billing.py .                                               [100%]

=================================== FAILURES ===================================
_____________________________ test_login_returns_token _____________________________

client = <Client 1>

    def test_login_returns_token(client):
        response = client.post("/login")
>       assert response.status_code == 200
E       assert 401 == 200
E        +  where 401 = <Response [401]>.status_code

tests/test_auth.py:14: AssertionError
=========================== short test summary info ============================
FAILED tests/test_auth.py::test_login_returns_token - assert 401 == 200
========================= 1 failed, 3 passed in 0.42s ==========================
"""

PYTEST_PASS = """\
============================= test session starts ==============================
collected 12 items

tests/test_api.py ............                                       [100%]

============================== 12 passed in 0.31s ==============================
"""

CARGO_TEST = """\
   Compiling app v0.1.0 (/tmp/app)
    Finished `test` profile [unoptimized + debuginfo] target(s) in 0.52s
     Running unittests src/lib.rs

running 3 tests
test math::adds ... ok
test math::divides ... FAILED
test math::subs ... ok

failures:

---- math::divides stdout ----
thread 'math::divides' panicked at src/math.rs:12:5:
attempt to divide by zero
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace

failures:
    math::divides

test result: FAILED. 2 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out
"""

GIT_STATUS = """\
## main...origin/main [ahead 1]
 M packages/sandbox/README.md
 M packages/sandbox/src/sandbox/interp.py
M  packages/sandbox/pyproject.toml
?? .lab/rtklite/rtklite/cli.py
?? .lab/rtklite/rtklite/engine.py
"""

GIT_DIFF = """\
diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -1,12 +1,13 @@
 import os
 import sys
 import json
 import re
 import time
+import requests

+def helper():
+    return 1
+
 def main():
     print("hello")
     return 0
diff --git a/other.py b/other.py
index 3333333..4444444 100644
--- a/other.py
+++ b/other.py
@@ -3,3 +3,3 @@
 x = 1
-y = 2
+y = 3
 z = 4
"""

RUFF = """\
src/a.py:1:1: F401 `os` imported but unused
src/a.py:9:5: E501 Line too long (120 > 99)
src/b.py:2:1: F401 `sys` imported but unused
src/b.py:4:9: F841 Local variable `x` is assigned to but never used
Found 4 errors.
"""

MYPY = """\
src/a.py:3: error: Incompatible return value type (got "str", expected "int")  [return-value]
src/b.py:9: error: Name "missing" is not defined  [name-defined]
Found 2 errors in 2 files (checked 4 source files)
"""

RG = (
    "\n".join(
        [
            f"packages/sandbox/src/sandbox/{module}.py:{line}:    found_{module}_{line} = True"
            for module in ("interp", "builtins", "modules", "parsing", "errors", "cli")
            for line in range(1, 8)
        ]
    )
    + "\n"
)


@pytest.fixture(autouse=True)
def _clean_reduce_state():
    reset()
    yield
    reset()


# -- text ------------------------------------------------------------------------------


def test_text_primitives():
    assert strip_ansi(f"{Escape.ESC}[31mred{Escape.RESET}") == "red"
    assert truncate("abcdef", 5) == "abcd…"
    assert truncate("abc", 5) == "abc"
    assert collapse_repeats(["a", "a", "a", "b"]) == ["a", "a ×3", "b"]
    assert head_tail([str(i) for i in range(100)], 2, 2) == [
        "0",
        "1",
        "… 96 more lines …",
        "98",
        "99",
    ]
    assert head_tail(["a"], 2, 2) == ["a"]
    assert estimate_tokens("x" * 400) == 100


# -- declarative filters ---------------------------------------------------------------


def test_builtin_filters_load_and_match():
    registry = Registry(load_filters(FILTER_FILE))
    found = registry.find("git push origin main")
    assert found is not None and found.name == "git-push"
    assert registry.find("git status") is None


def test_filter_stage_order_and_on_empty():
    filtered = Registry(load_filters(FILTER_FILE)).find("make all")
    assert filtered is not None
    assert (
        filtered.apply(
            "make[1]: Entering directory '/x'\ngcc -c a.c\nmake[1]: Leaving directory '/x'"
        )
        == "gcc -c a.c"
    )
    assert filtered.apply("make[1]: Entering directory '/x'") == "make: ok"


def test_unknown_field_is_rejected(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"filters": {"bad": {"match_command": "^x", "not_a_field": 1}}}))
    with pytest.raises(ValueError, match="unknown field"):
        load_filters(bad)


def test_every_builtin_filter_has_a_description():
    data = json.loads(FILTER_FILE.read_text())
    names = []
    for name, spec in data["filters"].items():
        names.append(name)
        assert spec.get("description"), f"{name} needs a description"
        assert "match_command" in spec
    assert len(names) == len(set(names)), "filter names must be unique"


def test_inline_filter_tests_pass():
    """The filter file carries its own cases, keyed by filter name."""
    data = json.loads(FILTER_FILE.read_text())
    by_name = {filt.name: filt for filt in load_filters(FILTER_FILE)}
    checked = 0
    for name, cases in (data.get("tests") or {}).items():
        filt = by_name[name]
        for case in cases:
            assert filt.apply(case["input"]) == case["expected"], (name, case["name"])
            checked += 1
    assert checked >= 8


# -- structured reducers ---------------------------------------------------------------


def test_pytest_keeps_failure_and_summary_only():
    reduced = smart.reduce_pytest(PYTEST_FAIL)
    assert "test_login_returns_token" in reduced
    assert "assert 401 == 200" in reduced
    assert "1 failed, 3 passed" in reduced
    assert "============================= test session starts" not in reduced
    assert len(reduced.splitlines()) < len(PYTEST_FAIL.splitlines())
    assert "no failures" in smart.reduce_pytest(PYTEST_PASS)
    assert "12 passed" in smart.reduce_pytest(PYTEST_PASS)


def test_cargo_test_keeps_failed_names_and_result_lines():
    reduced = smart.reduce_cargo_test(CARGO_TEST)
    assert "FAILED math::divides" in reduced
    assert "attempt to divide by zero" in reduced
    assert "test result: FAILED. 2 passed; 1 failed" in reduced
    assert "test math::adds ... ok" not in reduced


def test_npm_and_go_test_reducers():
    npm = (
        "FAIL  src/app.test.ts > renders\n  × renders a row\n"
        "Tests  1 failed | 2 passed (3)\nDuration 1.2s"
    )
    reduced = smart.reduce_npm_test(npm)
    assert "renders a row" in reduced and "Tests  1 failed" in reduced
    go = (
        "--- FAIL: TestSum (0.00s)\n    sum_test.go:12: got 4, want 5\n"
        "FAIL\nexit status 1\nok  other 0.01s"
    )
    reduced_go = smart.reduce_go_test(go)
    assert "--- FAIL: TestSum" in reduced_go and "sum_test.go:12" in reduced_go


def test_git_status_summarises_by_state():
    reduced = smart.reduce_git_status(GIT_STATUS)
    assert reduced.startswith("* main...origin/main [ahead 1]")
    assert "modified (staged): packages/sandbox/pyproject.toml" in reduced
    assert "untracked: .lab/rtklite/rtklite/cli.py" in reduced
    assert "1 staged, 2 unstaged, 2 untracked" in reduced
    assert smart.reduce_git_status("") == "clean — nothing to commit"
    assert smart.reduce_git_status("## main").endswith("clean — nothing to commit")


def test_git_diff_counts_per_file_and_squeezes_context():
    reduced = smart.reduce_git_diff(GIT_DIFF)
    assert "app.py: +4 -0" in reduced
    assert "other.py: +1 -1" in reduced
    assert " …" in reduced
    assert len(reduced.splitlines()) < len(GIT_DIFF.splitlines())


def test_small_diffs_pass_through_unchanged():
    tiny = "diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1 +1 @@\n-x\n+y\n"
    assert smart.reduce_git_diff(tiny) == tiny


def test_git_log_keeps_one_line_per_commit_oneline():
    log = "abc1234 fix: thing\n\ndetails here\n\n-files\n\ndef5678 feat: other\n"
    reduced = smart.reduce_git_log(log)
    assert reduced.splitlines() == ["abc1234 fix: thing", "def5678 feat: other"]


def test_git_log_handles_the_default_commit_format():
    log = (
        "commit 63b16d398a0f9807433da84feea7b51aea670803\n"
        "Author: OEvortex <x@example.com>\n"
        "Date:   Wed Dec 23 16:11:15 2026 +0530\n\n"
        "    refactor(code): fold ctx-index into ctx.code.tools.index\n\n"
        "    body line dropped\n"
    )
    reduced = smart.reduce_git_log(log)
    assert reduced == "63b16d3 refactor(code): fold ctx-index into ctx.code.tools.index"


def test_ruff_and_mypy_grouping():
    reduced = smart.reduce_ruff(RUFF)
    assert reduced.startswith("4 findings")
    assert "F401 ×2: src/a.py:1, src/b.py:2" in reduced
    mypy = smart.reduce_mypy(MYPY)
    assert mypy.count("error:") == 2 and "Found 2 errors" in mypy


def test_search_groups_by_file_with_counts():
    reduced = smart.reduce_search(RG)
    assert "packages/sandbox/src/sandbox/interp.py (7)" in reduced
    assert "1:" in reduced
    assert len(reduced.splitlines()) < len(RG.splitlines())


def test_search_passes_small_output_through():
    small = "a.py:1:x\nb.py:2:y\n"
    assert smart.reduce_search(small) == small.rstrip()


def test_ls_tree_and_table_reducers():
    listing = (
        "total 8\n"
        "drwxr-xr-x 2 u u 4096 Jan 1 10:00 src\n"
        "-rw-r--r-- 1 u u 191 Jan 1 10:00 README.md\n"
    )
    reduced = smart.reduce_ls_long(listing)
    assert "d      4096  src" in reduced and "-       191  README.md" in reduced
    tree = "\n".join([f"├── f{i}" for i in range(30)] + ["", "30 directories, 30 files"])
    assert "30 directories, 30 files" in smart.reduce_tree(tree)
    table = "NAME  STATUS\n" + "".join(f"pod-{i}  Running\n" for i in range(30))
    reduced_table = smart.reduce_table(table)
    assert "NAME  STATUS" in reduced_table and "more rows" in reduced_table


def test_install_reducer_keeps_result_or_errors():
    ok = "Collecting x\n  Downloading x\nSuccessfully installed x-1.0 y-2.0"
    assert smart.reduce_install(ok) == "Successfully installed x-1.0 y-2.0"
    bad = "Collecting z\nERROR: Could not find a version that satisfies the requirement z"
    assert "ERROR" in smart.reduce_install(bad)


def test_pytest_failures_render_as_one_actionable_line():
    reduced = smart.reduce_pytest(
        "=========================== short test summary info ============================\n"
        "FAILED tests/test_a.py::test_one - assert 401 == 200\n"
        "FAILED tests/test_b.py::test_two - KeyError: 'items'\n"
        "3 failed in 0.03s\n"
    )
    lines = [line for line in reduced.splitlines() if line.strip()]
    assert lines[0] == "1. tests/test_a.py::test_one — assert 401 == 200"
    assert lines[1] == "2. tests/test_b.py::test_two — KeyError: 'items'"
    assert "3 failed in 0.03s" in reduced


def test_search_groups_wide_output():
    grouped = smart.reduce_search("\n".join(f"a.py:{n}:match {n}" for n in range(40)) + "\n")
    assert "a.py (40)" in grouped


# -- dispatch --------------------------------------------------------------------------


def test_dispatch_chooses_a_reducer_without_rewriting_the_command():
    assert dispatch.choose("git status") == "git_status"
    assert dispatch.choose("pytest tests/test_a.py") == "pytest"
    assert dispatch.choose("python -m pytest x") == "pytest"
    assert dispatch.choose("cargo test") == "cargo_test"
    assert dispatch.choose("docker ps") == "table"
    assert dispatch.choose("rg needle src") == "search"
    assert dispatch.choose("git log --oneline") == "git_log"
    assert dispatch.choose("somethingelse") is None


def test_dispatch_skips_compound_and_unparsable_commands():
    assert dispatch.choose("rg foo | head") is None
    assert dispatch.choose("ls && rg foo") is None
    assert dispatch.choose("echo $(git status)") is None
    assert dispatch.choose("git status > out.txt") is None
    # quoted alternation is content, not a pipe
    assert dispatch.choose("rg 'a|b' src") == "search"


# -- the engine's guarantees -----------------------------------------------------------


def test_reduce_output_never_worse_than_the_input():
    raw = "a\nb\n"
    assert reduce_output("sh -c 'printf a'", raw) == raw


def test_reduce_output_applies_the_structured_reducer():
    reduced, kind = reduce_detail("pytest -q", PYTEST_FAIL)
    assert kind == "pytest"
    assert "1 failed, 3 passed" in reduced
    assert len(reduced) < len(PYTEST_FAIL)


def test_reduce_output_disabled_is_passthrough():
    configure(enabled=False)
    assert reduce_output("pytest -q", PYTEST_FAIL) == PYTEST_FAIL


def test_a_raising_reducer_falls_back_to_raw(monkeypatch: pytest.MonkeyPatch):
    def boom(_raw: str) -> str:
        raise RuntimeError("boom")

    monkeypatch.setitem(smart.REDUCERS, "git_status", boom)
    reduced, kind = reduce_detail("git status", GIT_STATUS)
    assert kind == "passthrough"
    assert reduced == GIT_STATUS


def test_generic_path_preserves_document_blank_lines():
    doc = "# Title\n\nfirst paragraph\n\nsecond paragraph\n"
    assert reduce_output("cat README.md", doc).rstrip("\n") == doc.rstrip("\n")


def test_generic_path_folds_repeated_lines():
    raw = "\n".join(["same line"] * 5) + "\n"
    reduced = reduce_output("some-tool", raw)
    assert "×5" in reduced
    assert len(reduced) < len(raw)


# -- ledger ----------------------------------------------------------------------------


def test_ledger_records_and_summarises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CTX_REDUCE_LEDGER", str(tmp_path / "gain.jsonl"))
    metrics.record(metrics.Entry("git status", "git status", 4000, 400, 0, 12))
    metrics.record(metrics.Entry("npm install", "install", 8000, 400, 0, 900))
    entries = metrics.load(None)
    assert len(entries) == 2
    summary = metrics.summarise(entries)
    assert summary["runs"] == 2
    assert summary["saved_tokens"] == (1000 - 100) + (2000 - 100)
    assert summary["commands"]["git status"]["ratio"] == pytest.approx(0.9)
    assert "ctx reduce gain" in metrics.render_summary(entries)
    assert metrics.discover(entries).startswith("ctx reduce discover: nothing unfiltered")
