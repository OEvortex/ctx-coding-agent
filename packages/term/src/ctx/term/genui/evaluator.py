"""Evaluating a parsed program against ``$state``.

``_Evaluator`` walks the AST nodes the parser produced. ``_EvalMemo`` keeps a
definition's value across renders until one of its inputs (a ``$variable`` it
reads, or a definition it references) moves -- that is what makes a repaint
after a tap or a hover cheap. Actions (``@Set``, ``@Reset``, ...) evaluate to
``_ActionStep`` instead of running, so the host owns every side effect."""

from __future__ import annotations

from dataclasses import dataclass, field

from .analysis import _direct_refs_of, _has_nondet, _vars_of
from .functions import _FUNCTIONS
from .params import _COMPONENT_PARAMS, _FUNCTION_PARAMS, resolve_named_args
from .parser import _Program
from .values import _apply_cmp, _Binding, _is_number, _str, _truthy, _unwrap


@dataclass(frozen=True)
class _ActionStep:
    name: str
    args: tuple
    locals_snapshot: tuple  # sorted (name, value) pairs captured at render time


_ACTION_FUNCS = (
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
)


#: Cache marker for a definition currently being evaluated (a cycle reads null).
_IN_PROGRESS = object()


@dataclass
class _EvalMemo:
    """Definition values kept across renders until one of their inputs moves.

    A frame is re-evaluated whenever anything changes -- a streamed line, a
    slider step, a hover. Recomputing every definition each time is what made
    big programs crawl: an ``@Each`` building a year-by-year table costs far
    more than the one number a drag actually touched. A definition's value is
    a pure function of its own node, the ``$variables`` its expression reads
    and the definitions it references; :meth:`reusable` walks that graph once
    per pass to answer whether the cached value still stands.
    """

    defs: dict = field(default_factory=dict)
    values: dict[str, object] = field(default_factory=dict)
    nodes: dict[str, tuple] = field(default_factory=dict)
    snaps: dict[str, tuple[tuple, tuple]] = field(default_factory=dict)
    #: Per-pass answer for ``_dirty`` (also the cycle guard).
    dirty_pass: dict[str, bool] = field(default_factory=dict)

    def begin_pass(self, defs: dict) -> None:
        self.defs = defs
        self.dirty_pass.clear()

    def reusable(self, name: str, node: tuple, state: dict) -> bool:
        return not self._dirty(name, node, state)

    def _dirty(self, name: str, node: tuple, state: dict) -> bool:
        answer = self.dirty_pass.get(name)
        if answer is not None:
            return answer
        # Optimistic entry: a cycle in the definition graph reads as dirty, so
        # the cycle is re-evaluated the way it always was (it evaluates to null).
        self.dirty_pass[name] = True
        if name not in self.values or self.nodes.get(name) != node:
            return True
        if _has_nondet(node):
            # ``@Random``/``@Now`` and friends answer differently every time they
            # are asked, so a cached answer would freeze them.
            return True
        if _snap_of(node, state) != self.snaps.get(name):
            return True
        for ref in _direct_refs_of(node):
            target = self.defs.get(ref)
            if target is not None and self._dirty(ref, target, state):
                return True
        self.dirty_pass[name] = False
        return False

    def store(self, name: str, node: tuple, state: dict, value: object) -> None:
        self.nodes[name] = node
        self.snaps[name] = _snap_of(node, state)
        self.values[name] = value


def _snap_of(node: tuple, state: dict) -> tuple[tuple, tuple]:
    """What a definition read from the state: values plus their types.

    The types are tracked separately because ``1 == True == 1.0``: without
    them a host flipping ``$n`` from ``1`` to ``true`` would look unchanged
    and get the stale row back.
    """
    values = tuple(state.get(var) for var in sorted(_vars_of(node)))
    return values, tuple(type(value) for value in values)


class _Evaluator:
    def __init__(self, program: _Program, state: dict, memo: _EvalMemo | None = None) -> None:
        self.program = program
        self.state = state
        self.memo = memo
        self.errors: set[str] = set()
        if memo is not None:
            memo.begin_pass(program.defs)

    def eval(self, node: tuple, local: dict | None = None, cache: dict | None = None) -> object:
        # Not ``local or {}``: an empty local dict is falsy, so that spelling
        # allocated a fresh dict on every single eval call.
        if local is None:
            local = {}
        if cache is None:
            cache = {}
        kind = node[0]
        if kind == "lit":
            return node[1]
        if kind == "var":
            return self.state.get(node[1])
        if kind == "arr":
            return [self.eval(item, local, cache) for item in node[1]]
        if kind == "obj":
            return {key: self.eval(val, local, cache) for key, val in node[1]}
        if kind == "ref":
            name = node[1]
            if name in local:
                return local[name]
            if name in cache:
                # A completed def (or the in-progress sentinel for a cycle).
                return None if cache[name] is _IN_PROGRESS else cache[name]
            target = self.program.defs.get(name)
            if target is None:
                self.errors.add(f"undefined reference: {name}")
                return None
            if self.memo is not None and self.memo.reusable(name, target, self.state):
                value = self.memo.values[name]
                cache[name] = value
                return value
            cache[name] = _IN_PROGRESS
            result = self.eval(target, {}, cache)
            cache[name] = result
            if self.memo is not None:
                self.memo.store(name, target, self.state, result)
            return result
        if kind == "get":
            return self._field(self.eval(node[1], local, cache), node[2])
        if kind == "index":
            return self._index(self.eval(node[1], local, cache), self.eval(node[2], local, cache))
        if kind == "un":
            value = self.eval(node[2], local, cache)
            if node[1] == "!":
                return not _truthy(value)
            return -value if _is_number(value) else None
        if kind == "tern":
            branch = node[2] if _truthy(self.eval(node[1], local, cache)) else node[3]
            return self.eval(branch, local, cache)
        if kind == "bin":
            return self._binary(node[1], node[2], node[3], local, cache)
        if kind == "comp":
            return ("__comp__", node[1], self._eval_args(node[1], node[2], local, cache))
        if kind == "func":
            return self._func(node[1], node[2], local, cache)
        return None

    def _eval_args(self, name: str, args: list[tuple], local: dict, cache: dict) -> list:
        args = resolve_named_args(name, args, _COMPONENT_PARAMS, "component", self.errors)
        out: list = []
        for arg in args:
            if arg[0] == "var":
                out.append(_Binding(arg[1], self.state.get(arg[1])))
            else:
                out.append(self.eval(arg, local, cache))
        return out

    def _func(self, name: str, args: list[tuple], local: dict, cache: dict) -> object:
        args = resolve_named_args(name, args, _FUNCTION_PARAMS, "function", self.errors)
        if name in _ACTION_FUNCS:
            snapshot = tuple(sorted(local.items(), key=lambda kv: kv[0]))
            return _ActionStep(name, tuple(args), snapshot)
        if name == "Each":
            if len(args) != 3:
                return None
            items = self.eval(args[0], local, cache)
            varname = self.eval(args[1], local, cache)
            if not isinstance(items, list) or not isinstance(varname, str):
                return None
            rows = []
            for item in items:
                inner = {**local, varname: item}
                rows.append(self.eval(args[2], inner, cache))
            return rows
        fn = _FUNCTIONS.get(name)
        if fn is None:
            self.errors.add(f"unknown function: @{name}")
            return None
        known = len(self.errors)
        values = [self.eval(arg, local, cache) for arg in args]
        if len(self.errors) > known:
            # An argument that could not be evaluated makes the call null, the
            # way a bad value does. Without this a nesting call quietly built a
            # value out of the hole (``@Concat`` dropped it) and the error was
            # left unread by every caller but the blank-page fallback.
            return None
        try:
            return fn(values)
        except Exception:  # a bad argument makes a call null, as in OpenUI 1.0  # noqa: BLE001
            return None

    def _field(self, obj: object, name: str) -> object:
        obj = _unwrap(obj)
        if isinstance(obj, dict):
            return obj.get(name)
        if isinstance(obj, list):
            return [row.get(name) if isinstance(row, dict) else None for row in obj]
        return None

    def _index(self, obj: object, index: object) -> object:
        obj = _unwrap(obj)
        if isinstance(obj, dict) and isinstance(index, str):
            return obj.get(index)
        if isinstance(obj, (list, str)) and _is_number(index):
            i = int(index)
            if -len(obj) <= i < len(obj):
                return obj[i]
        return None

    def _binary(self, op: str, left: tuple, right: tuple, local: dict, cache: dict) -> object:
        if op == "&&":
            return bool(
                _truthy(self.eval(left, local, cache)) and _truthy(self.eval(right, local, cache))
            )
        if op == "||":
            return bool(
                _truthy(self.eval(left, local, cache)) or _truthy(self.eval(right, local, cache))
            )
        left_v = _unwrap(self.eval(left, local, cache))
        right_v = _unwrap(self.eval(right, local, cache))
        try:
            if op == "+":
                if isinstance(left_v, str) or isinstance(right_v, str):
                    return _str(left_v) + _str(right_v)
                if _is_number(left_v) and _is_number(right_v):
                    return left_v + right_v
                return None
            if op in ("-", "*", "/", "%"):
                if not (_is_number(left_v) and _is_number(right_v)):
                    return None
                if op == "-":
                    return left_v - right_v
                if op == "*":
                    return left_v * right_v
                if op == "/":
                    return None if right_v == 0 else left_v / right_v
                return None if right_v == 0 else left_v % right_v
            if op == "==":
                return left_v == right_v
            if op == "!=":
                return left_v != right_v
            if _is_number(left_v) and _is_number(right_v):
                return _apply_cmp(float(left_v), float(right_v), op)
            if isinstance(left_v, str) and isinstance(right_v, str):
                return _apply_cmp(left_v, right_v, op)
            return None
        except Exception:  # noqa: BLE001
            return None
