"""Language specs: which tree-sitter nodes are items, and where a name and body live.

One table is shared by every language this tool indexes. A language entry names the node
types that *are* items (with the word the skeleton prints), the fields that hold a name and
a body, and node types that only wrap an item (`export_statement`, `decorated_definition`,
`section`) so the walk descends through them at the same depth.

`name_fields` are followed transitively, which is what makes C's declarator chain
(`function_definition -> function_declarator -> identifier`) and Java's
(`field_declaration -> variable_declarator -> identifier`) resolve to a real name instead of
the item's first source line.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Spec:
    language: str
    items: dict[str, str]
    name_fields: tuple[str, ...] = ("name", "declarator")
    body_fields: tuple[str, ...] = ("body",)
    descend: tuple[str, ...] = ()
    # node types that hold a value assigned to the item: `const f = () => {}`, `val x = 1`
    value_types: tuple[str, ...] = ("variable_declarator", "variable_declaration")
    # names that cannot come from the grammar at all (`companion object`, `subscript`)
    default_names: dict[str, str] = field(default_factory=dict)
    # kind refinements for grammars that reuse one node for several declarations
    kind_of: tuple[tuple[str, str], ...] = ()
    # decoys: `void push(...)` is a C++ method, not a field
    child_kind: tuple[tuple[str, str], ...] = ()
    # depth of the fallback name search, and which fields it must not look inside
    name_depth: int = 3
    receiver_fields: tuple[str, ...] = ()
    for_fields: tuple[str, ...] = ()
    # callee name -> kind, for test blocks whose definitions live inside a call
    call_items: dict[str, str] = field(default_factory=dict)
    # node types whose call-with-block is a definition (`get "/" do ... end` in Ruby)
    block_calls: tuple[str, ...] = ()
    # walk through ERROR nodes instead of dropping them (C/C++ prefer a sibling grammar)
    errors_descend: bool = True
    # members of a type are named differently from top-level definitions (C++ `fn` -> method)
    member_kind: dict[str, str] = field(default_factory=dict)
    # characters stripped from the front of a name (`$cache` -> `cache` in PHP)
    strip_name: str = ""
    # items that nest inside each other without a body field (markdown sections)
    members_from_self: bool = False
    # a heading's own text is its signature; printing it twice is noise
    signature: bool = True
    # names a grammar reports when a macro hid the real one (`fn namespace`)
    reserved_names: frozenset[str] = frozenset()
    # the name must come from a child of one of these types (markdown sections)
    name_from: tuple[str, ...] = ()


# `#ifdef` blocks wrap real definitions on every platform (C headers, C#, Swift, Gradle)
PREPROC = ("preproc_if", "preproc_ifdef", "preproc_else", "preproc_elif")

PYTHON = Spec(
    language="python",
    items={"class_definition": "class", "function_definition": "def"},
    descend=("decorated_definition", "block"),
)

JAVASCRIPT = Spec(
    language="javascript",
    items={
        "class_declaration": "class",
        "function_declaration": "function",
        "generator_function_declaration": "function",
        "method_definition": "method",
        "interface_declaration": "interface",
        "type_alias_declaration": "type",
        "enum_declaration": "enum",
        "lexical_declaration": "const",
        "variable_declaration": "var",
        "public_field_definition": "field",
        "field_definition": "field",
    },
    descend=(
        "export_statement",
        "expression_statement",
        "statement_block",
        "class_body",
        "ambient_declaration",
        "call_expression",
        *PREPROC,
    ),
    call_items={
        "describe": "suite",
        "suite": "suite",
        "it": "test",
        "test": "test",
        "Deno.test": "test",
    },
)

TYPESCRIPT = Spec(
    language="typescript",
    items={
        **JAVASCRIPT.items,
        "abstract_class_declaration": "class",
        "method_signature": "method",
        "property_signature": "property",
        "abstract_method_signature": "method",
        "internal_module": "namespace",
        "module_declaration": "module",
    },
    descend=(*JAVASCRIPT.descend, "interface_body", *PREPROC),
    call_items=JAVASCRIPT.call_items,
)

TSX = Spec(
    language="tsx",
    items=TYPESCRIPT.items,
    descend=TYPESCRIPT.descend,
    call_items=TYPESCRIPT.call_items,
)

RUST = Spec(
    language="rust",
    items={
        "function_item": "fn",
        "function_signature_item": "fn",
        "impl_item": "impl",
        "struct_item": "struct",
        "enum_item": "enum",
        "trait_item": "trait",
        "mod_item": "mod",
        "macro_definition": "macro",
        "const_item": "const",
        "static_item": "static",
        "type_item": "type",
        "union_item": "union",
    },
    name_fields=("name", "type"),
    body_fields=("body", "declaration_list"),
    descend=("declaration_list", "field_declaration_list", "enum_variant_list"),
    for_fields=("trait",),
)

GO = Spec(
    language="go",
    items={
        "function_declaration": "func",
        "method_declaration": "func",
        "type_spec": "type",
        "type_alias": "type",
        "method_elem": "method",
        "field_declaration": "field",
    },
    name_fields=("name", "type"),
    body_fields=("body", "type"),
    descend=("type_declaration", "field_declaration_list", "struct_type", "interface_type"),
    receiver_fields=("receiver",),
)

JAVA = Spec(
    language="java",
    items={
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
        "record_declaration": "record",
        "annotation_type_declaration": "@interface",
        "method_declaration": "method",
        "constructor_declaration": "ctor",
        "annotation_type_element_declaration": "method",
        "field_declaration": "field",
        "enum_constant": "const",
    },
    body_fields=("body", "constructor_body"),
    descend=("class_body", "interface_body", "enum_body", "enum_body_declarations", *PREPROC),
)

C_FAMILY = Spec(
    language="c",
    items={
        "function_definition": "fn",
        "struct_specifier": "struct",
        "union_specifier": "union",
        "enum_specifier": "enum",
        "type_definition": "typedef",
        "field_declaration": "field",
    },
    body_fields=(
        "body",
        "field_declaration_list",
        "struct_specifier",
        "union_specifier",
        "enum_specifier",
    ),
    value_types=("struct_specifier", "union_specifier", "enum_specifier"),
    descend=(
        "declaration",
        "declaration_list",
        "linkage_specification",
        "template_declaration",
        "field_declaration_list",
        *PREPROC,
    ),
    child_kind=(
        ("struct_specifier", "struct"),
        ("union_specifier", "union"),
        ("enum_specifier", "enum"),
        ("function_declarator", "method"),
    ),
    name_depth=3,
    errors_descend=False,
    reserved_names=frozenset({"namespace", "typedef", "class", "struct", "enum"}),
)

CPP = Spec(
    language="cpp",
    items={**C_FAMILY.items, "class_specifier": "class", "namespace_definition": "namespace"},
    body_fields=("body", "field_declaration_list"),
    descend=C_FAMILY.descend,
    child_kind=C_FAMILY.child_kind,
    member_kind={"fn": "method"},
    errors_descend=False,
    reserved_names=C_FAMILY.reserved_names,
)

RUBY = Spec(
    language="ruby",
    items={
        "class": "class",
        "module": "module",
        "method": "def",
        "singleton_method": "def",
        "singleton_class": "class",
    },
    body_fields=("body", "body_statement"),
    descend=("body_statement", "begin"),
    block_calls=("call",),
)

PHP = Spec(
    language="php",
    items={
        "class_declaration": "class",
        "interface_declaration": "interface",
        "trait_declaration": "trait",
        "enum_declaration": "enum",
        "function_definition": "function",
        "method_declaration": "method",
        "property_declaration": "property",
    },
    descend=("declaration_list", "namespace_definition", "enum_declaration_list"),
    strip_name="$",
)

BASH = Spec(
    language="bash", items={"function_definition": "function"}, descend=("compound_statement",)
)

KOTLIN = Spec(
    language="kotlin",
    items={
        "class_declaration": "class",
        "object_declaration": "object",
        "companion_object": "object",
        "function_declaration": "fun",
        "property_declaration": "val",
        "secondary_constructor": "ctor",
    },
    body_fields=("body", "class_body", "enum_class_body", "function_body"),
    descend=("class_body", "enum_class_body", *PREPROC),
    default_names={"companion_object": "Companion"},
    kind_of=(
        ("fun interface", "interface"),
        ("annotation class", "annotation"),
        ("enum class", "enum"),
        ("enum entry", "enum"),
        ("interface", "interface"),
        ("object", "object"),
        ("class", "class"),
    ),
)

SWIFT = Spec(
    language="swift",
    items={
        "class_declaration": "class",
        "protocol_declaration": "protocol",
        "function_declaration": "func",
        "protocol_function_declaration": "func",
        "protocol_property_declaration": "var",
        "property_declaration": "var",
        "init_declaration": "init",
        "deinit_declaration": "deinit",
        "subscript_declaration": "subscript",
        "typealias_declaration": "type",
        "associatedtype_declaration": "type",
    },
    body_fields=("body", "class_body", "protocol_body", "enum_class_body"),
    descend=("class_body", "protocol_body", "enum_class_body", *PREPROC),
    default_names={
        "subscript_declaration": "subscript",
        "init_declaration": "init",
        "deinit_declaration": "deinit",
    },
    kind_of=(
        ("extension", "extension"),
        ("actor", "actor"),
        ("struct", "struct"),
        ("enum", "enum"),
        ("class", "class"),
    ),
)

C_SHARP = Spec(
    language="csharp",
    items={
        "class_declaration": "class",
        "interface_declaration": "interface",
        "struct_declaration": "struct",
        "enum_declaration": "enum",
        "record_declaration": "record",
        "record_struct_declaration": "record",
        "method_declaration": "method",
        "constructor_declaration": "ctor",
        "destructor_declaration": "dtor",
        "property_declaration": "property",
        "event_field_declaration": "event",
        "delegate_declaration": "delegate",
    },
    body_fields=("body", "accessor_list"),
    descend=(
        "declaration_list",
        "namespace_declaration",
        "file_scoped_namespace_declaration",
        *PREPROC,
    ),
)

LUA = Spec(
    language="lua", items={"function_declaration": "function", "function_definition": "function"}
)

MARKDOWN = Spec(
    language="markdown",
    items={"section": "heading"},
    name_fields=("heading_content",),
    name_from=("atx_heading", "setext_heading"),
    descend=("block_quote", "document"),
    members_from_self=True,
    signature=False,
)

ZIG = Spec(
    language="zig",
    items={
        "function_declaration": "fn",
        "variable_declaration": "const",
        "container_field": "field",
    },
    body_fields=(
        "body",
        "struct_declaration",
        "enum_declaration",
        "union_declaration",
        "opaque_declaration",
    ),
)

BY_EXTENSION: dict[str, Spec] = {
    ".py": PYTHON,
    ".pyi": PYTHON,
    ".js": JAVASCRIPT,
    ".jsx": JAVASCRIPT,
    ".mjs": JAVASCRIPT,
    ".cjs": JAVASCRIPT,
    ".ts": TYPESCRIPT,
    ".mts": TYPESCRIPT,
    ".cts": TYPESCRIPT,
    ".tsx": TSX,
    ".rs": RUST,
    ".go": GO,
    ".java": JAVA,
    ".kt": KOTLIN,
    ".kts": KOTLIN,
    ".swift": SWIFT,
    ".cs": C_SHARP,
    ".rb": RUBY,
    ".php": PHP,
    ".sh": BASH,
    ".bash": BASH,
    ".zsh": BASH,
    ".c": C_FAMILY,
    ".h": C_FAMILY,
    ".cc": CPP,
    ".cpp": CPP,
    ".cxx": CPP,
    ".hh": CPP,
    ".hpp": CPP,
    ".lua": LUA,
    ".md": MARKDOWN,
    ".markdown": MARKDOWN,
    ".zig": ZIG,
}


# A header may be C or C++: when the grammar for its extension chokes, the sibling is tried.
ALTERNATES: dict[str, tuple[str, ...]] = {
    ".h": ("cpp",),
    ".hh": ("c",),
    ".hpp": ("c",),
    ".hxx": ("c",),
}

BY_LANGUAGE: dict[str, Spec] = {spec.language: spec for spec in BY_EXTENSION.values()}


def spec_for_language(language: str) -> Spec:
    return BY_LANGUAGE[language]


def suffix_of(path: str) -> str:
    return (path[path.rfind(".") :] if "." in path else "").lower()


def spec_for(path: str) -> Spec | None:
    return BY_EXTENSION.get(suffix_of(path))
