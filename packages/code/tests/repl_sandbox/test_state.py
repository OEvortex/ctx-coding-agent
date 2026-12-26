"""The namespace renderer against values that fight back."""

from __future__ import annotations

import asyncio
import sys
import time
import types

import pytest
from ctx.code.tools.repl.sandbox import run
from ctx.code.tools.repl.sandbox.state import NameInfo, describe, describe_all, footer, table


class HostileRepr:
    def __repr__(self) -> str:
        raise RuntimeError("no repr for you")


class HostileStr:
    def __str__(self) -> str:
        raise RuntimeError("no str for you")

    def __repr__(self) -> str:
        return "<hostile str>"


class BadLen(dict):
    def __len__(self) -> int:
        raise RuntimeError("no len for you")


class CountedRepr:
    calls = 0

    def __repr__(self) -> str:
        type(self).calls += 1
        return "<counted>"


class Watched:
    """Counts every attribute access a renderer makes."""

    accesses = 0
    shape = (2, 3)

    def __getattribute__(self, item: str) -> object:
        if not item.startswith("__"):
            type(self).accesses += 1
        return object.__getattribute__(self, item)


class Lazy:
    """A stand-in for an object whose length would materialise gigabytes."""

    len_calls = 0
    iter_calls = 0
    item_calls = 0
    size_errors = 0

    def __len__(self) -> int:
        type(self).len_calls += 1
        raise MemoryError("materialised")

    def __iter__(self):
        type(self).iter_calls += 1
        return iter(range(3))

    def __getitem__(self, index: int) -> object:
        type(self).item_calls += 1
        raise IndexError(index)

    def __repr__(self) -> str:
        return "<lazy 2 GB table>"


class Proxy:
    """A foreign proxy: every missing attribute is the proxy again."""

    def __getattr__(self, item: str) -> Proxy:
        return self

    def __repr__(self) -> str:
        return "<proxy>"


class Echo:
    """A proxy whose every attribute, dunders included, is itself."""

    def __getattribute__(self, item: str) -> Echo:
        return self

    def __repr__(self) -> str:
        return "<echo>"


class BrokenItems(dict):
    def items(self):
        raise RuntimeError("no items for you")


class ShapeProperty:
    """A ``shape`` property is user code, so the renderer must not evaluate it."""

    calls = 0

    @property
    def shape(self):
        type(self).calls += 1
        raise AssertionError("evaluated a property")

    def __repr__(self) -> str:
        return "<ShapeProperty>"


def hostile_class() -> object:
    """A value whose ``__class__`` itself raises, so even isinstance() blows up."""

    class HostileClass:
        @property
        def __class__(self):
            raise RuntimeError("no class for you")

    return HostileClass()


class FrameLike:
    shape = (1200, 4)

    def __repr__(self) -> str:
        return "<FrameLike 1200x4>"


def nested(depth: int) -> list[object]:
    root: list[object] = []
    cursor = root
    for _ in range(depth):
        child: list[object] = []
        cursor.append(child)
        cursor = child
    return root


def test_describes_a_list_of_dicts() -> None:
    rows = [{"id": index, "name": f"n{index}"} for index in range(1200)]
    info = describe("rows", rows)
    assert info.kind == "value"
    assert info.type_name == "list"
    assert info.shape == "1200 items"
    assert info.size > 1200 * 8
    assert info.preview.startswith("[{'id': 0")
    assert len(info.preview) <= 60
    assert "\n" not in info.preview


def test_describes_scalars_strings_and_mappings() -> None:
    assert describe("n", 42).shape == ""
    assert describe("n", 42).preview == "42"
    assert describe("s", "abc").shape == "3 chars"
    assert describe("s", "abc").preview == "'abc'"
    assert describe("d", {"a": 1, "b": 2}).shape == "2 keys"
    assert describe("d", {"a": 1}).preview == "{'a': 1}"
    assert describe("e", {}).shape == "0 keys"
    assert describe("one", [1]).shape == "1 item"
    big = "x" * 10_000
    assert describe("big", big).shape == "10000 chars"
    assert len(describe("big", big).preview) <= 60


def test_describes_modules_functions_and_classes() -> None:
    module = types.ModuleType("json")
    assert describe("json", module).kind == "module"
    assert describe("json", module).preview == ""
    assert describe("len", len).kind == "callable"
    assert describe("len", len).preview == ""
    assert describe("int", int).kind == "class"
    assert describe("int", int).type_name == "int"
    assert describe("obj", object()).kind == "value"


def test_describes_a_dataframe_like_shape() -> None:
    info = describe("df", FrameLike())
    assert info.shape == "1200 rows x 4 cols"
    assert info.preview == "<FrameLike 1200x4>"
    singleton = describe("df", type("Tiny", (), {"shape": (1, 1)})())
    assert singleton.shape == "1 row x 1 col"


def test_a_raising_repr_yields_an_empty_preview() -> None:
    info = describe("bad", HostileRepr())
    assert info.preview == ""
    assert info.kind == "value"
    assert info.type_name == "HostileRepr"
    assert describe("list", [HostileRepr()]).preview == "[…]"


def test_a_raising_len_does_not_escape() -> None:
    info = describe("bad", BadLen(a=1, b=2))
    assert info.kind == "value"
    assert info.shape == ""
    assert info.preview.startswith("{'a': 1")


def test_a_self_referential_list_terminates() -> None:
    loop: list[object] = []
    loop.append(loop)
    info = describe("loop", loop)
    assert info.shape == "1 item"
    assert len(info.preview) <= 60


def test_deep_nesting_does_not_recurse_into_the_renderer() -> None:
    deep = nested(5_000)
    info = describe("deep", deep)
    assert info.shape == "1 item"
    assert len(info.preview) <= 60
    assert info.preview.startswith("[")


def test_a_proxy_that_returns_itself_is_inspected_safely() -> None:
    assert describe("p", Proxy()).kind == "value"
    assert describe("p", Proxy()).preview == "<proxy>"
    echo = describe("e", Echo())
    assert echo.kind == "value"
    assert echo.type_name == "Echo"
    assert echo.preview == "<echo>"
    assert footer({"e": Echo()}).startswith("state: e=Echo")


def test_properties_are_never_evaluated() -> None:
    ShapeProperty.calls = 0
    info = describe("sp", ShapeProperty())
    assert ShapeProperty.calls == 0
    assert info.shape == ""
    assert info.preview == "<ShapeProperty>"


def test_a_raising_class_attribute_never_escapes() -> None:
    value = hostile_class()
    info = describe("weird", value)
    assert info.name == "weird"
    assert info.kind == "value"
    assert footer({"weird": hostile_class()}).startswith("state: weird")
    assert table({"weird": hostile_class()}).splitlines()[0].startswith("name")


def test_no_instance_attribute_access_is_performed() -> None:
    Watched.accesses = 0
    info = describe("w", Watched())
    assert Watched.accesses == 0
    assert info.shape == "2 rows x 3 cols"


def test_a_lazy_object_is_never_sized_or_iterated() -> None:
    Lazy.len_calls = Lazy.iter_calls = Lazy.item_calls = 0
    info = describe("big", Lazy())
    assert (Lazy.len_calls, Lazy.iter_calls, Lazy.item_calls) == (0, 0, 0)
    assert info.shape == ""
    assert info.size == sys.getsizeof(info and Lazy())
    assert 0 < info.size < 1_000_000
    assert info.preview == "<lazy 2 GB table>"


def test_repr_is_called_at_most_once_per_value() -> None:
    CountedRepr.calls = 0
    foot = footer({"c": CountedRepr()})
    assert CountedRepr.calls == 1
    assert "c=CountedRepr" in foot


@pytest.mark.parametrize(
    "value",
    [
        HostileRepr(),
        HostileStr(),
        BadLen(x=1),
        Proxy(),
        Echo(),
        ShapeProperty(),
        Lazy(),
        nested(2_000),
        object(),
        None,
        True,
        float("nan"),
        b"\x00" * 5_000,
        {1: HostileRepr(), "k": nested(50)},
        (len, int, types),
    ],
)
def test_footer_and_table_never_raise(value: object) -> None:
    line = footer({"v": value})
    assert line.startswith("state: ")
    assert len(line) <= 200
    rendered = table({"v": value}, width=60)
    assert rendered.startswith("name")
    assert all(len(row) <= 60 for row in rendered.splitlines())


def test_footer_is_empty_for_an_empty_namespace() -> None:
    assert footer({}) == ""
    assert table({}) == ""
    assert footer({"a": 1}, skip=["a"]) == ""
    assert table(BrokenItems(x=1)) == ""
    assert footer(BrokenItems(x=1)) == ""


def test_footer_orders_values_then_callables_then_modules() -> None:
    namespace = {
        "json": types.ModuleType("json"),
        "helper": len,
        "rows": list(range(10)),
        "count": 7,
    }
    line = footer(namespace)
    assert line.startswith("state: ")
    assert line.index("rows=") < line.index("count=")
    assert line.index("count=") < line.index("helper=")
    assert line.index("helper=") < line.index("json=")
    assert line.endswith("· 4 names, " + line.rsplit(", ", 1)[-1])


def test_footer_reports_plural_names_and_a_total_size() -> None:
    assert footer({"x": 1}) == "state: x=int · 1 name, 28 B"
    line = footer({"big": b"x" * (2 * 1024 * 1024)})
    assert "1 name, 2.0 MB" in line
    assert footer({"small": 1, "other": 2}).endswith("2 names, 56 B")


def test_footer_is_capped_at_200_chars() -> None:
    namespace = {f"value_{index}": list(range(index + 1)) for index in range(40)}
    line = footer(namespace)
    assert line.startswith("state: ")
    assert len(line) <= 200
    assert line.endswith(f"· 40 names, {line.rsplit(', ', 1)[-1]}")
    assert line.count("=") <= 6


def test_footer_honours_limit() -> None:
    namespace = {f"v{index}": [index] for index in range(10)}
    assert footer(namespace, limit=2).count("=") == 2
    assert footer(namespace, limit=0).startswith("state:  · 10 names")


def test_table_has_a_header_and_honours_limit_and_width() -> None:
    namespace = {f"name_{index}": list(range(index + 1)) for index in range(60)}
    rendered = table(namespace, limit=5, width=88)
    lines = rendered.splitlines()
    assert lines[0].split() == ["name", "kind", "type", "shape", "size", "preview"]
    assert len(lines) == 6
    assert all(len(line) <= 88 for line in lines)
    assert table(namespace, limit=5).count("\n") == 5


def test_table_truncates_the_preview_and_tolerates_narrow_widths() -> None:
    rows = [{"id": index, "name": "x" * 40} for index in range(30)]
    rendered = table({"rows": rows}, width=70)
    assert rendered.splitlines()[1].endswith("…")
    assert all(len(line) <= 70 for line in rendered.splitlines())
    tiny = table({"rows": rows}, width=30)
    assert all(len(line) <= 30 for line in tiny.splitlines())
    assert tiny.splitlines()[0].startswith("name")


def test_describe_all_skips_names_and_keeps_order() -> None:
    namespace = {"b": 1, "a": [1, 2], "hidden": object(), "c": len}
    infos = describe_all(namespace, skip={"hidden"})
    assert [info.name for info in infos] == ["b", "a", "c"]
    assert all(isinstance(info, NameInfo) for info in infos)
    assert describe_all({}) == []


def test_describe_all_over_500_names_stays_fast() -> None:
    namespace: dict[str, object] = {
        f"name_{index}": (
            index
            if index % 3 == 0
            else [str(index)] * 5
            if index % 3 == 1
            else {"key": index, "other": str(index)}
        )
        for index in range(500)
    }
    start = time.perf_counter()
    infos = describe_all(namespace)
    elapsed = time.perf_counter() - start
    assert len(infos) == 500
    assert elapsed < 0.2, f"describe_all took {elapsed * 1000:.1f} ms"


def test_describes_values_a_sandbox_program_left_behind() -> None:
    code = (
        "import math\n"
        "class Point:\n"
        "    def __init__(self, x, y):\n"
        "        self.x = x\n"
        "        self.y = y\n"
        "def parse(text):\n"
        "    return text.split()\n"
        "p = Point(1, 2)\n"
        "[math, Point, parse, p]"
    )
    module, klass, function, instance = asyncio.run(run(code))
    assert describe("math", module).kind == "module"
    assert describe("math", module).type_name == "module"
    assert describe("Point", klass).kind == "class"
    assert describe("parse", function).kind == "callable"
    info = describe("p", instance)
    assert info.kind == "value"
    assert info.type_name == "Point"
    assert info.preview == "Point(x=1, y=2)"
    assert describe("Point", klass).type_name == "Point"
    line = footer({"math": module, "Point": klass, "parse": function, "p": instance})
    assert line.startswith("state: p=Point, Point=class, parse=function, math=module")
