"""Skeleton indexing: shapes, line spans, fallbacks, and the CLI."""

from __future__ import annotations

import json
import textwrap

import pytest
from ctxindex import estimate_tokens, index_source, parse_terse
from ctxindex.cli import main
from ctxindex.skeleton import TREE_SITTER, _outline, _python_ast
from ctxindex.specs import spec_for

PY_SOURCE = textwrap.dedent(
    """\
    import os


    class Server:
        \"\"\"A server.\"\"\"

        def __init__(self, port: int) -> None:
            self.port = port

        async def handle(self, request):
            if request.method == "GET":
                return await self._read(request)
            return None

        def _read(self, request):
            def inner():
                return 1

            return inner


    def main(argv):
        return Server(8080)
    """
)

TS_SOURCE = textwrap.dedent(
    """\
    export class Store {
      constructor(private state: Map<string, number>) {}

      get(key: string): number | undefined {
        return this.state.get(key);
      }
    }

    export function makeStore(): Store {
      return new Store(new Map());
    }

    export const helper = (x: number) => x * 2;
    """
)

RS_SOURCE = textwrap.dedent(
    """\
    pub struct Session {
        id: u64,
    }

    impl Session {
        pub fn new(id: u64) -> Self {
            Self { id }
        }

        fn close(&mut self) {}
    }

    pub fn run() {}
    """
)


def names(skeleton) -> list[str]:
    return [node.name for item in skeleton.items for node in item.walk()]


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_python_shape_and_spans():
    skeleton = index_source(PY_SOURCE, "server.py")
    assert skeleton.engine == "ast"
    assert skeleton.language == "python"
    assert skeleton.total_lines == 24
    top = [(item.kind, item.name, item.start) for item in skeleton.items]
    assert top == [("class", "Server", 4), ("def", "main", 22)]
    server = skeleton.items[0]
    assert server.end == 19
    assert [child.name for child in server.children] == ["__init__", "handle", "_read"]
    assert server.children[1].kind == "def"
    assert "async def handle" in server.children[1].signature


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_python_can_still_use_the_grammar():
    skeleton = index_source(PY_SOURCE, "server.py", engine="tree-sitter")
    assert skeleton.engine == "tree-sitter"
    assert names(skeleton) == names(index_source(PY_SOURCE, "server.py"))


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_nested_functions_are_nested():
    skeleton = index_source(PY_SOURCE, "server.py")
    deep = skeleton.items[0].children[2].children
    assert [item.name for item in deep] == ["inner"]


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_typescript_descends_export_wrappers():
    skeleton = index_source(TS_SOURCE, "store.ts")
    assert skeleton.language == "typescript"
    found = names(skeleton)
    assert "Store" in found and "makeStore" in found
    store = next(item for item in skeleton.items if item.name == "Store")
    assert "get" in [child.name for child in store.children]


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_rust_impl_methods():
    skeleton = index_source(RS_SOURCE, "session.rs")
    found = names(skeleton)
    assert found == ["Session", "Session", "new", "close", "run"]


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_verbose_render_has_indentation_and_spans():
    rendered = index_source(PY_SOURCE, "server.py").render(format="verbose")
    lines = rendered.splitlines()
    assert lines[0] == "server.py · 24 lines"
    assert any(line.startswith("  class Server @ L4-19") for line in lines)
    assert any(line.startswith("    def handle @ L10-13") for line in lines)
    shallow = index_source(PY_SOURCE, "server.py").render(max_depth=1, format="verbose")
    assert "handle" not in shallow and "class Server" in shallow


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_terse_render_drops_repeated_names_and_decoration():
    rendered = index_source(PY_SOURCE, "server.py").render()
    lines = rendered.splitlines()
    assert lines[:4] == [
        "server.py · 24 lines",
        "  c 4-19 Server",
        "    f 7-8 __init__",
        "    fa 10-13 handle  (request)",
    ]
    flat = " ".join(lines)
    assert "@ L" not in flat
    assert "def " not in flat
    assert "class Server class Server" not in flat


@pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")
def test_terse_render_round_trips_to_the_item_tree():
    for source, name in ((PY_SOURCE, "server.py"), (TS_SOURCE, "store.ts"), (RS_SOURCE, "s.rs")):
        skeleton = index_source(source, name)
        for style in ("terse", "lean"):
            assert parse_terse(skeleton.render(format=style)) == skeleton.tuples()


def test_terse_keeps_params_return_type_and_marks_a_cut_signature():
    source = textwrap.dedent(
        """\
        def filler(self, a=None):
            x = 1
            y = 2
            z = 3
            return x + y + z


        class Box(Base, metaclass=Meta):
            def get(self, name: str, default: Any = _MISSING) -> Any:
                x = 1
                y = 2
                z = 3
                return x + y + z

            async def put(self, *, where: Path | None = None) -> None:
                x = 1
                y = 2
                z = 3
                return x + y + z

            def huge(self, a: int, b: int, c: int, d: int, e: int, f: int, g: int, h: int, i: int,
                     j: int) -> int:
                x = 1
                y = 2
                z = 3
                return x + y + z
        """
    )
    lines = index_source(source, "box.py").render().splitlines()
    assert lines[0] == "box.py · 27 lines"
    assert lines[2] == "  c 8-26 Box  (Base,metaclass=Meta)"
    assert lines[3] == "    f 9-13 get  (name:str,default:Any=_MISSING)->Any"
    assert lines[4] == "    fa 15-19 put  (*,where:Path|None=None)"
    assert lines[5] == (
        "    f 21-26 huge  (a:int,b:int,c:int,d:int,e:int,f:int,g:int,h:int,i:int,j:int)->…"
    )


def test_lean_drops_parameter_types_but_keeps_the_return_type():
    source = textwrap.dedent(
        """\
        def f(self, name: str, count: int = 3) -> dict[str, int]:
            x = name
            y = count
            return {x: y}
        """
    )
    terse = index_source(source, "lean.py").render()
    lean = index_source(source, "lean.py").render(format="lean")
    assert "(name:str,count:int=3)->dict[str,int]" in terse
    assert "(name,count=3)->dict[str,int]" in lean
    assert "name:str" not in lean
    assert parse_terse(lean) == index_source(source, "lean.py").tuples()


def test_kind_tags_are_unique_so_every_line_reads_back():
    from ctxindex.skeleton import KIND_TAGS, TAG_KINDS

    assert len(TAG_KINDS) == len(KIND_TAGS)


def test_terse_lines_never_repeat_the_declaration():
    source = textwrap.dedent(
        """\
        class Env(_Base):
            def child(self) -> Env:
                a = 1
                b = 2
                return Env()

            async def get(self, name: str, default: Any = _MISSING) -> Any:
                a = 1
                b = 2
                return default
        """
    )
    rendered = index_source(source, "env.py").render()
    assert "class " not in rendered and "def " not in rendered and "@ L" not in rendered
    assert "  c 1-10 Env  (_Base)" in rendered


def test_render_rejects_an_unknown_format():
    with pytest.raises(ValueError):
        index_source(PY_SOURCE, "server.py").render(format="pretty")


def test_ast_fallback_matches_tree_sitter_shape():
    items = _python_ast(PY_SOURCE, "server.py")
    assert items is not None
    assert [item.name for item in items] == ["Server", "main"]
    assert [child.name for child in items[0].children] == ["__init__", "handle", "_read"]
    assert items[0].children[2].children[0].name == "inner"


def test_outline_fallback_nests_by_indent():
    source = textwrap.dedent(
        """\
        class A {
          get() {
            return 1;
          }
          put() {
            return 2;
          }
        }
        function b() {
          return 3;
        }
        """
    )
    items = _outline(source, "javascript")
    assert [item.name for item in items] == ["A", "b"]
    assert [child.name for child in items[0].children] == ["get", "put"]
    assert items[0].children[0].end == 4


def test_broken_python_does_not_crash():
    skeleton = index_source("def f(:\n    pass\n", "broken.py")
    assert skeleton.language == "python"
    assert skeleton.engine in ("tree-sitter", "outline")
    assert skeleton.render().startswith("broken.py")


def test_unknown_extension_is_empty_not_an_error():
    skeleton = index_source("whatever", "notes.txt")
    assert skeleton.language == "unknown"
    assert skeleton.items == []
    assert skeleton.render() == "notes.txt · 1 lines"


def test_spec_for_covers_common_languages():
    python = spec_for("a/b.py")
    tsx = spec_for("a/b.tsx")
    assert python is not None and python.language == "python"
    assert tsx is not None and tsx.language in ("typescript", "tsx")
    assert spec_for("a/b.unknownext") is None


def test_short_files_get_a_read_the_file_hint():
    tiny = "\n".join(f"def f{index}(): pass" for index in range(8))
    assert "read the file instead" in index_source(tiny, "tiny.py").render()
    assert "read the file instead" in index_source(tiny, "tiny.py").render(format="verbose")
    assert "read the file instead" not in index_source(long_source(), "long.py").render()


def test_skeleton_is_much_smaller_than_a_long_file():
    skeleton = index_source(long_source(), "long.py")
    assert estimate_tokens(skeleton.render()) * 4 < estimate_tokens(long_source())


def long_source() -> str:
    body = "\n".join(f"    value = x + {n}" for n in range(6))
    return "\n\n".join(f"def f{i}(x):\n{body}\n    return value" for i in range(30))


def test_estimate_tokens_is_bytes_over_four():
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("a" * 400) == 100


def test_cli_metrics_and_json(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(PY_SOURCE)
    assert main([str(target), "--metrics"]) == 0
    out = capsys.readouterr().out
    assert "tokens" in out and ".py" in out

    assert main([str(target), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["path"].endswith("mod.py")
    assert rows[0]["items"] >= 3
    assert rows[0]["skeleton_tokens"] > 0


def test_cli_prints_skeleton_by_default(tmp_path, capsys):
    target = tmp_path / "mod.py"
    target.write_text(PY_SOURCE)
    assert main([str(target)]) == 0
    out = capsys.readouterr().out
    assert "c 4-19 Server" in out
    assert main([str(target), "--format", "verbose"]) == 0
    assert "class Server @ L4-19" in capsys.readouterr().out


def test_cli_skips_long_files(tmp_path, capsys):
    target = tmp_path / "big.py"
    target.write_text(PY_SOURCE)
    assert main([str(target), "--metrics", "--max-lines", "5"]) == 0
    assert "class" not in capsys.readouterr().out


def test_cli_reports_nothing_to_index(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main([str(empty)]) == 1
    assert "nothing to index" in capsys.readouterr().err
