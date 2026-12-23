"""Static checks and author hints for a genui-lang program.

``validate(source)`` returns a list of ``{"line", "message", "hint"}``
problems: parse errors with a plain-language hint, references that never
reach ``root``, non-literal ``$variable`` defaults, unknown components or
functions, and editable widgets whose first argument is not a ``$binding``.
It never raises and never evaluates the program."""

from __future__ import annotations

from .analysis import _collect_refs, _direct_refs, _vars_of
from .functions import _FUNCTIONS
from .params import _COMPONENT_PARAMS, _FUNCTION_PARAMS
from .parser import _ASSIGN_RE, _parse_program

#: ``Action([...])`` groups several steps for one button; it is handled by the
#: renderer and the runtime but takes no catalog slots, so it is not in
#: ``_COMPONENT_PARAMS`` and has to be named here or every multi-step action
#: would be reported as an unknown component.
_COMPONENT_NAMES = set(_COMPONENT_PARAMS) | {"Action"}
_ACTION_NAMES = {
    "Set",
    "Reset",
    "ToAssistant",
    "CopyToClipboard",
    "OpenUrl",
    "Reveal",
    "Export",
    "Prefill",
    "Ask",
    "Fetch",
}
_FUNCTION_NAMES = set(_FUNCTIONS) | _ACTION_NAMES | {"Each"}
_BINDING_COMPONENTS = {
    "Input",
    "TextArea",
    "Select",
    "SegmentedControl",
    "Slider",
    "Checkbox",
    "Toggle",
    "NumberStepper",
    "Rating",
    "MultiSelect",
    "RadioGroup",
    "DatePicker",
    "Tabs",
    "Steps",
}

_PARSE_HINTS = (
    ("unexpected end", "check for an unclosed bracket or quote"),
    ("not an assignment", "each statement should assign a name, e.g. `total = ...`"),
    ("trailing tokens", "check the expression for a stray value or missing comma"),
    ("expected", "check the punctuation around this expression"),
    ("bad character", "strings need quotes and operators need both sides"),
)


def _hint_for(message: str) -> str | None:
    for needle, hint in _PARSE_HINTS:
        if needle in message:
            return hint
    return None


def _is_literal(node: object) -> bool:
    if not isinstance(node, tuple) or not node:
        return False
    kind = node[0]
    if kind == "lit":
        return True
    if kind == "un" and node[1] in ("-", "!"):
        return _is_literal(node[2])
    if kind == "arr":
        return all(_is_literal(item) for item in node[1])
    if kind == "obj":
        return all(_is_literal(value) for _key, value in node[1])
    return False


def _binding_arg(name: str, args: list) -> object:
    params = _COMPONENT_PARAMS.get(name) or ()
    for arg in args:
        if isinstance(arg, tuple) and arg and arg[0] == "named" and params and arg[1] == params[0]:
            return arg[2]
    if args and isinstance(args[0], tuple) and args[0] and args[0][0] == "named":
        return None
    return args[0] if args else None


def validate(source: str) -> list[dict]:
    program = _parse_program(source)
    problems: list[dict] = []
    for error in program.errors:
        line: int | None = None
        message = error
        if error.startswith("line ") and ": " in error:
            head, _, rest = error.partition(": ")
            message = rest or error
            try:
                line = int(head[5:])
            except ValueError:
                line = None
        problems.append({"line": line, "message": message, "hint": _hint_for(message)})

    lines_of: dict[str, int] = {}
    for lineno, source_line in enumerate(source.splitlines(), 1):
        match = _ASSIGN_RE.match(source_line)
        if match:
            lines_of.setdefault(match.group(1), lineno)

    for key, line in program.duplicates:
        problems.append(
            {
                "line": line,
                "message": f"`{key}` is defined more than once",
                "hint": "rename one of them; the later definition wins",
            }
        )
    defs = program.defs
    if defs and "root" not in defs:
        problems.append(
            {
                "line": None,
                "message": "missing `root` definition",
                "hint": "add `root = ...` so there is something to render",
            }
        )
    elif defs:
        order = [key for key in program.order if not key.startswith("$")]
        if order and order[0] != "root":
            problems.append(
                {
                    "line": lines_of.get("root"),
                    "message": "`root` is not the first statement",
                    "hint": "write root first so the shell appears as soon as streaming starts",
                }
            )
        reachable = _collect_refs(defs["root"], defs) | {"root"}
        for key in program.order:
            if key.startswith("$") or key == "root":
                continue
            if key not in reachable:
                problems.append(
                    {
                        "line": lines_of.get(key),
                        "message": f"definition `{key}` is not reachable from root",
                        "hint": "reference it from root or remove it",
                    }
                )
        for key, node in defs.items():
            if key.startswith("$") and not _is_literal(node):
                problems.append(
                    {
                        "line": lines_of.get(key),
                        "message": f"`${key[1:]}` default must be a literal",
                        "hint": (
                            "declare it with a plain value and compute derived "
                            "values in a definition"
                        ),
                    }
                )

    declared_vars = {key[1:] for key in defs if key.startswith("$")}
    reported_vars: set[str] = set()
    for key, node in defs.items():
        line = lines_of.get(key)
        for var in sorted(_vars_of(node)):
            if var not in declared_vars and var not in reported_vars:
                reported_vars.add(var)
                problems.append(
                    {
                        "line": line,
                        "message": f"`${var}` is used but never declared",
                        "hint": f"add `${var} = <literal>` so it has a default value",
                    }
                )
        for ref in sorted(_direct_refs(node)):
            if ref not in defs:
                problems.append(
                    {
                        "line": line,
                        "message": f"undefined reference `{ref}`",
                        "hint": "define it or fix the name; it currently renders as nothing",
                    }
                )

    def check_named(
        item: object, kind: str, name: str, allowed: tuple[str, ...] | None, line: int | None
    ) -> None:
        if allowed is None:
            problems.append(
                {
                    "line": line,
                    "message": f"named arguments are not supported for {kind} `{name}`",
                    "hint": f"pass the arguments positionally to `{name}`",
                }
            )
            return
        label = item[1] if isinstance(item, tuple) and len(item) > 1 else ""
        if label not in allowed:
            problems.append(
                {
                    "line": line,
                    "message": f"unknown argument `{label}` for {kind} `{name}`",
                    "hint": "arguments: " + ", ".join(allowed),
                }
            )

    def walk(item: object, def_name: str | None) -> None:
        if isinstance(item, list):
            for part in item:
                walk(part, def_name)
            return
        if not isinstance(item, tuple) or not item:
            return
        kind = item[0]
        line = lines_of.get(def_name) if def_name else None
        if kind == "comp":
            name, args = item[1], item[2]
            if name not in _COMPONENT_NAMES:
                problems.append(
                    {
                        "line": line,
                        "message": f"unknown component `{name}`",
                        "hint": "check the component catalog in the prompt",
                    }
                )
            elif name in _BINDING_COMPONENTS:
                bound = _binding_arg(name, args)
                if bound is None or (isinstance(bound, tuple) and bound[0] != "var"):
                    problems.append(
                        {
                            "line": line,
                            "message": (f"`{name}` expects a `$variable` as its first argument"),
                            "hint": "pass a `$binding`, e.g. `" + name + "($value, ...)`",
                        }
                    )
            for arg in args:
                if isinstance(arg, tuple) and arg and arg[0] == "named":
                    check_named(arg, "component", name, _COMPONENT_PARAMS.get(name), line)
                    walk(arg[2], def_name)
                else:
                    walk(arg, def_name)
            return
        if kind == "func":
            fn_name = item[1]
            if fn_name not in _FUNCTION_NAMES:
                problems.append(
                    {
                        "line": line,
                        "message": f"unknown function `@{fn_name}`",
                        "hint": "use only the @functions listed in the prompt",
                    }
                )
            for arg in item[2]:
                if isinstance(arg, tuple) and arg and arg[0] == "named":
                    check_named(
                        arg, "function", "@" + fn_name, _FUNCTION_PARAMS.get(fn_name), line
                    )
        for part in item[1:]:
            walk(part, def_name)

    for key, node in defs.items():
        walk(node, key)
    return problems
