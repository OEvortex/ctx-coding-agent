"""Item trees for the non-Python languages, pinned against inline fixtures.

Each test asserts the exact shape — kind, name, line span, nesting — that the grammar walk
produces. The fixtures are small on purpose: a failure here names the node type that drifted.
"""

from __future__ import annotations

import textwrap

import pytest
from ctx.code.tools.index import index_source
from ctx.code.tools.index.skeleton import TREE_SITTER

pytestmark = pytest.mark.skipif(not TREE_SITTER, reason="tree-sitter not installed")


def shape(skeleton):
    def node(item):
        children = tuple(node(child) for child in item.children)
        return (item.kind, item.name, item.start, item.end, children)

    return tuple(node(item) for item in skeleton.items)


def tree(source, name):
    return shape(index_source(textwrap.dedent(source), name))


def test_typescript_classes_interfaces_and_arrow_consts():
    source = """\
        export interface Store<K, V> {
          get(key: K): V | undefined;
        }

        export abstract class Base<T> {
          protected cache = new Map<string, T>();
          private handler = (e: Event): void => {
            console.log(e);
          };
          abstract find(id: string): T;
          static create<U>(x: U): Base<U> {
            return null as any;
          }
        }

        export const add = (a: number) => a + 1;
        """
    assert tree(source, "a.ts") == (
        ("interface", "Store", 1, 3, (("method", "get", 2, 2, ()),)),
        (
            "class",
            "Base",
            5,
            14,
            (
                ("field", "cache", 6, 6, ()),
                ("field", "handler", 7, 9, ()),
                ("method", "find", 10, 10, ()),
                ("method", "create", 11, 13, ()),
            ),
        ),
        ("const", "add", 16, 16, ()),
    )


def test_tsx_uses_the_jsx_grammar():
    source = """\
        interface Props {
          items: string[];
        }

        export function List({ items }: Props) {
          return <ul>{items.map((i) => <li>{i}</li>)}</ul>;
        }

        export const Panel = (p: Props) => <div>{p.items.length}</div>;

        describe('Panel', () => {
          it('renders', () => {
            expect(1).toBe(1);
          });
        });
        """
    assert tree(source, "a.tsx") == (
        ("interface", "Props", 1, 3, (("property", "items", 2, 2, ()),)),
        ("function", "List", 5, 7, ()),
        ("const", "Panel", 9, 9, ()),
        ("suite", "Panel", 11, 15, (("test", "renders", 12, 14, ()),)),
    )


def test_javascript_methods_and_module_consts():
    source = """\
        export class Counter {
          count = 0;
          increment() {
            const local = 1;
            return local;
          }
        }

        function make() {
          return new Counter();
        }

        export const twice = (n) => n * 2;
        """
    assert tree(source, "a.js") == (
        (
            "class",
            "Counter",
            1,
            7,
            (("field", "count", 2, 2, ()), ("method", "increment", 3, 6, ())),
        ),
        ("function", "make", 9, 11, ()),
        ("const", "twice", 13, 13, ()),
    )


def test_rust_impls_traits_macros_and_attributes():
    source = """\
        use std::fmt;

        pub struct Point<T> {
            pub x: T,
        }

        impl<T: fmt::Display> fmt::Display for Point<T> {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                write!(f, "{}", self.x)
            }
        }

        pub trait Shape {
            fn area(&self) -> f64;
            fn name(&self) -> String {
                String::from("shape")
            }
        }

        macro_rules! square {
            ($x:expr) => { $x * $x };
        }

        #[cfg(test)]
        mod tests {
            #[test]
            fn works() {}
        }
        """
    assert tree(source, "a.rs") == (
        ("struct", "Point", 3, 5, ()),
        ("impl", "fmt::Display for Point", 7, 11, (("fn", "fmt", 8, 10, ()),)),
        ("trait", "Shape", 13, 18, (("fn", "area", 14, 14, ()), ("fn", "name", 15, 17, ()))),
        ("macro", "square", 20, 22, ()),
        ("mod", "tests", 24, 28, (("fn", "works", 26, 27, ()),)),
    )


def test_go_receivers_interfaces_and_groups():
    source = """\
        package demo

        type Server struct {
            Addr string
        }

        type Handler interface {
            Serve(x int) error
            Close()
        }

        type (
            Alias = int
            Other struct{ A int }
        )

        func (s *Server) Handle(w int) error {
            return nil
        }

        func New(addr string) *Server { return &Server{Addr: addr} }
        """
    assert tree(source, "a.go") == (
        ("type", "Server", 3, 5, (("field", "Addr", 4, 4, ()),)),
        ("type", "Handler", 7, 10, (("method", "Serve", 8, 8, ()), ("method", "Close", 9, 9, ()))),
        ("type", "Alias", 13, 13, ()),
        ("type", "Other", 14, 14, (("field", "A", 14, 14, ()),)),
        ("func", "Server.Handle", 17, 19, ()),
        ("func", "New", 21, 21, ()),
    )


def test_java_annotations_records_and_inherited_spans():
    source = """\
        package demo;

        @Entity
        public abstract class Repo<T> implements Closeable {
            private final List<T> items = new ArrayList<>();

            @Override
            public void close() throws Exception {}

            abstract T find(String id);

            static class Inner {
                void run() {}
            }
        }

        record Point(int x, int y) {
            int sum() { return x + y; }
        }
        """
    assert tree(source, "a.java") == (
        (
            "class",
            "Repo",
            3,
            15,
            (
                ("field", "items", 5, 5, ()),
                ("method", "close", 7, 8, ()),
                ("method", "find", 10, 10, ()),
                ("class", "Inner", 12, 14, (("method", "run", 13, 13, ()),)),
            ),
        ),
        ("record", "Point", 17, 19, (("method", "sum", 18, 18, ()),)),
    )


def test_c_declarator_chain_and_typedefs():
    source = """\
        #include <stdio.h>

        typedef struct point {
            int x;
            int y;
        } point_t;

        static int add(int a, int b) {
            return a + b;
        }

        void *make_thing(const char *name) {
            return NULL;
        }

        enum color { RED, GREEN };
        """
    assert tree(source, "a.c") == (
        ("struct", "point_t", 3, 6, (("field", "x", 4, 4, ()), ("field", "y", 5, 5, ()))),
        ("fn", "add", 8, 10, ()),
        ("fn", "make_thing", 12, 14, ()),
        ("enum", "color", 16, 16, ()),
    )


def test_cpp_namespaces_templates_and_methods():
    source = """\
        namespace outer {
        namespace inner {
        template <typename T>
        class Buffer {
        public:
            Buffer() {}
            void push(const T &v) { data_.push_back(v); }
            void clear();
        };
        }
        }

        template <typename T>
        T twice(T x) { return x + x; }
        """
    assert tree(source, "a.cpp") == (
        (
            "namespace",
            "outer",
            1,
            11,
            (
                (
                    "namespace",
                    "inner",
                    2,
                    10,
                    (
                        (
                            "class",
                            "Buffer",
                            4,
                            9,
                            (
                                ("method", "Buffer", 6, 6, ()),
                                ("method", "push", 7, 7, ()),
                                ("method", "clear", 8, 8, ()),
                            ),
                        ),
                    ),
                ),
            ),
        ),
        ("fn", "twice", 14, 14, ()),
    )


def test_csharp_namespaces_properties_and_records():
    source = """\
        using System;

        namespace Demo.Core
        {
            public abstract class Repo<T> : IRepo<T>
            {
                public int Count => _items.Count;

                public Repo(string name) { }

                public abstract T? Find(string id);

                public async Task<int> LoadAsync() { return 0; }
            }

            public record Point(int X, int Y) { }
        }
        """
    assert tree(source, "a.cs") == (
        (
            "class",
            "Repo",
            5,
            14,
            (
                ("property", "Count", 7, 7, ()),
                ("ctor", "Repo", 9, 9, ()),
                ("method", "Find", 11, 11, ()),
                ("method", "LoadAsync", 13, 13, ()),
            ),
        ),
        ("record", "Point", 16, 16, ()),
    )


def test_kotlin_kinds_objects_and_expression_bodies():
    source = """\
        package demo

        sealed interface Shape {
            fun area(): Double
        }

        data class Circle(val r: Double) : Shape {
            override fun area(): Double = 3.14 * r * r
            companion object {
                fun unit() = Circle(1.0)
            }
        }

        object Registry {
            fun add(x: Int) {}
        }
        """
    assert tree(source, "a.kt") == (
        ("interface", "Shape", 3, 5, (("fun", "area", 4, 4, ()),)),
        (
            "class",
            "Circle",
            7,
            12,
            (
                ("fun", "area", 8, 8, ()),
                ("object", "Companion", 9, 11, (("fun", "unit", 10, 10, ()),)),
            ),
        ),
        ("object", "Registry", 14, 16, (("fun", "add", 15, 15, ()),)),
    )


def test_swift_extensions_protocols_and_properties():
    source = """\
        import Foundation

        protocol Repo {
            func find(id: String) -> Int?
            var count: Int { get }
        }

        extension Repo {
            func isEmpty() -> Bool { return count == 0 }
        }

        struct Point {
            let x: Int
            func distance() -> Double { return 0 }
        }
        """
    assert tree(source, "a.swift") == (
        ("protocol", "Repo", 3, 6, (("func", "find", 4, 4, ()), ("var", "count", 5, 5, ()))),
        ("extension", "Repo", 8, 10, (("func", "isEmpty", 9, 9, ()),)),
        ("struct", "Point", 12, 15, (("var", "x", 13, 13, ()), ("func", "distance", 14, 14, ()))),
    )


def test_ruby_singletons_blocks_and_nesting():
    source = """\
        module Demo
          class Store
            def initialize(items = [])
              @items = items
            end

            def self.build(*xs)
              new(xs)
            end
          end
        end

        get "/health" do
          "ok"
        end
        """
    assert tree(source, "a.rb") == (
        (
            "module",
            "Demo",
            1,
            11,
            (
                (
                    "class",
                    "Store",
                    2,
                    10,
                    (("def", "initialize", 3, 5, ()), ("def", "build", 7, 9, ())),
                ),
            ),
        ),
        ("block", 'get "/health"', 13, 15, ()),
    )


def test_php_traits_interfaces_and_properties():
    source = """\
        <?php
        namespace Demo;

        interface Repo {
            public function find(string $id): ?object;
        }

        trait HasCache {
            protected array $cache = [];
            public function cached(string $k): mixed { return null; }
        }

        final class Memory implements Repo {
            public static function make(): static { return new static(); }
            public function find(string $id): ?object { return null; }
        }
        """
    assert tree(source, "a.php") == (
        ("interface", "Repo", 4, 6, (("method", "find", 5, 5, ()),)),
        (
            "trait",
            "HasCache",
            8,
            11,
            (("property", "cache", 9, 9, ()), ("method", "cached", 10, 10, ())),
        ),
        (
            "class",
            "Memory",
            13,
            16,
            (("method", "make", 14, 14, ()), ("method", "find", 15, 15, ())),
        ),
    )


def test_bash_both_function_forms():
    source = """\
        #!/usr/bin/env bash
        set -euo pipefail

        deploy() {
          echo "$1"
        }

        function rollback {
          echo rollback
        }
        """
    assert tree(source, "a.sh") == (
        ("function", "deploy", 4, 6, ()),
        ("function", "rollback", 8, 10, ()),
    )


def test_lua_dot_and_colon_methods():
    source = """\
        local M = {}

        function M.new(opts)
          return setmetatable({}, M)
        end

        function M:render(text)
          print(text)
        end

        return M
        """
    assert tree(source, "a.lua") == (
        ("function", "M.new", 3, 5, ()),
        ("function", "M:render", 7, 9, ()),
    )


def test_zig_containers_and_test_blocks():
    source = """\
        const std = @import("std");

        pub fn add(a: i32, b: i32) i32 {
            return a + b;
        }

        pub const Point = struct {
            x: i32,

            pub fn distance(self: Point) i32 {
                return self.x;
            }
        };
        """
    assert tree(source, "a.zig") == (
        ("const", "std", 1, 1, ()),
        ("fn", "add", 3, 5, ()),
        ("const", "Point", 7, 13, (("field", "x", 8, 8, ()), ("fn", "distance", 10, 12, ()))),
    )


def test_markdown_headings_nest_by_level():
    source = """\
        # Title

        Text.

        ## Install

        ```
        uv run
        ```

        ### Flags

        Text.
        """
    assert tree(source, "a.md") == (
        (
            "heading",
            "Title",
            1,
            14,
            (("heading", "Install", 5, 14, (("heading", "Flags", 11, 14, ()),)),),
        ),
    )
