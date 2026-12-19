"""Pure-stdlib AST search: metavars, sequence wildcards, field significance."""

import tempfile
from pathlib import Path

from ctx.code.tools.ast_search import search_files


def run(pattern: str, source: str, jobs: int = 1):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sample.py"
        path.write_text(source, encoding="utf-8")
        return search_files([pattern], [path], cwd=Path(tmp), jobs=jobs)


def lines(result) -> list[int]:
    return [hit.line for hit in result.hits]


class TestSingleNode:
    def test_a_metavar_matches_one_node(self):
        result = run("await $X", "async def f():\n    await a()\n    await b()\n")
        assert lines(result) == [2, 3]
        assert result.total == 2

    def test_a_plain_identifier_matches_name_nodes(self):
        result = run("ShellSession", "x = ShellSession\ny = other\n")
        assert lines(result) == [1]

    def test_matching_is_over_the_ast_not_text(self):
        # Comments and string literals can never match a Raise pattern.
        result = run("raise $E", '# raise X\ns = "raise X"\nraise X\n')
        assert lines(result) == [3]

    def test_the_same_name_twice_requires_equal_nodes(self):
        result = run("$A == $A", "a = x == x\nb = x == y\n")
        assert lines(result) == [1]

    def test_a_function_name_is_captured_from_a_string_field(self):
        result = run("def $F(): pass", "def one():\n    pass\ndef two():\n    return 1\n")
        assert lines(result) == [1]


class TestFieldSignificance:
    def test_an_unwritten_clause_does_not_fail_the_match(self):
        # `raise X from Y` still matches `raise $E`: no cause was written.
        result = run("raise $E", "raise A\ntry:\n    pass\nexcept B as e:\n    raise C from e\n")
        assert lines(result) == [1, 5]

    def test_a_decorated_function_still_matches(self):
        result = run("def $F(): $$$B", "@dec\ndef f():\n    pass\n")
        assert lines(result) == [2]

    def test_written_fields_are_still_required(self):
        assert run("raise A from $C", "raise A\n").hits == []
        assert lines(run("raise A from $C", "raise A from b\n")) == [1]


class TestSequenceWildcards:
    def test_multi_matches_zero_or_more_call_arguments(self):
        source = "f()\nf(1)\nf(1, 2)\nf(1, key=2)\n"
        result = run("f($$$A)", source)
        assert lines(result) == [1, 2, 3, 4]

    def test_multi_is_lazy_and_backtracks(self):
        assert lines(run("f($$$A, 2)", "f(1, 2)\n")) == [1]
        assert run("f($$$A, 2)", "f(1, 2, 3)\n").hits == []

    def test_multi_in_a_parameter_list_covers_defaults(self):
        result = run("def $F($$$A): $$$B", "def f(a, b=1, *args, c=2, **kw):\n    return a\n")
        assert lines(result) == [1]

    def test_multi_in_a_body_matches_any_statements(self):
        result = run("if $C: $$$B", "if x:\n    a()\n    b()\nif y:\n    c()\n")
        assert lines(result) == [1, 4]


class TestStatementSequences:
    def test_a_multi_statement_pattern_matches_a_subsequence(self):
        result = run(
            "setup()\nrun()", "def f():\n    setup()\n    run()\n    setup()\n    other()\n"
        )
        # The hit is the first statement of the matched run.
        assert lines(result) == [2]

    def test_a_sequence_metavar_spans_statements(self):
        result = run("try: $$$T\nexcept $E: $$$H", "try:\n    a()\nexcept X:\n    b()\n")
        assert lines(result) == [1]


class TestParallelAndErrors:
    def test_parallel_matches_serial(self):
        source = "".join(f"await f{i}()\n" for i in range(80))
        serial = run("await $X", "async def g():\n" + source, jobs=1)
        parallel = run("await $X", "async def g():\n" + source, jobs=2)
        assert sorted(hit.line for hit in parallel.hits) == sorted(hit.line for hit in serial.hits)

    def test_an_invalid_pattern_is_an_error_not_a_crash(self):
        result = run("a(b", "x = 1\n")
        assert result.error
        assert "not valid Python" in result.error

    def test_an_empty_pattern_is_an_error(self):
        assert run("   ", "x = 1\n").error

    def test_a_file_that_does_not_parse_is_skipped(self):
        result = run("x", "def broken(:\n")
        assert result.hits == []
        assert not result.error

    def test_long_hit_text_is_clipped(self):
        result = run("$X", "value = " + "x" * 2000 + "\n")
        assert all(len(hit.text) <= 400 for hit in result.hits)
