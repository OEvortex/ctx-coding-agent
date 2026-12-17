"""Static analysis of a parsed definition node.

Which ``$variables`` it reads, which definitions it references (transitively,
or only directly), and whether it asks for something nondeterministic. The
evaluator's memo and ``GenUI.is_complete`` build on these walks; the answers
are cached per node because a parse node never changes."""

from __future__ import annotations

from .functions import _NONDET_FUNCS


def _collect_vars(node: tuple, out: set | None = None) -> set:
    out = set() if out is None else out
    if isinstance(node, tuple):
        if node and node[0] == "var" and len(node) > 1 and isinstance(node[1], str):
            out.add(node[1])
        for part in node[1:]:
            _collect_vars(part, out)
    elif isinstance(node, list):
        for part in node:
            _collect_vars(part, out)
    return out


def _direct_refs(node: tuple, bound: frozenset = frozenset()) -> set:
    """Definition names this node reads itself (unlike ``_collect_refs``, the
    walk does not descend into the definitions those names resolve to).
    ``@Each`` loop variables stay shadowed, the same way evaluation binds them.
    """
    found: set = set()

    def walk(item: object, active: frozenset) -> None:
        if isinstance(item, list):
            for part in item:
                walk(part, active)
            return
        if not isinstance(item, tuple) or not item:
            return
        if item[0] == "func" and len(item) > 2 and item[1] == "Each" and len(item[2]) == 3:
            walk(item[2][0], active)
            varname = item[2][1]
            inner = active | {varname[1]} if varname[0] == "lit" else active
            walk(item[2][2], inner)
            return
        if item[0] == "ref" and len(item) > 1:
            if item[1] not in active:
                found.add(item[1])
            return
        for part in item[1:]:
            walk(part, active)

    walk(node, bound)
    return found


# AST walks are pure functions of an immutable parse node, so the answers are
# cached per node -- the same node object serves every frame of the stream and
# every hover repaint. Each entry keeps its key object alive, which is what
# makes keying on ``id`` safe; the tables are cleared once they grow past the
# bound, and older nodes are freed with them.
_AST_CACHE_MAX = 2048
_VARS_CACHE: dict[int, tuple[object, frozenset]] = {}
_REFS_CACHE: dict[int, tuple[object, frozenset]] = {}
_NONDET_CACHE: dict[int, tuple[object, bool]] = {}


def _vars_of(node: tuple) -> frozenset:
    hit = _VARS_CACHE.get(id(node))
    if hit is not None and hit[0] is node:
        return hit[1]
    names = frozenset(_collect_vars(node))
    if len(_VARS_CACHE) >= _AST_CACHE_MAX:
        _VARS_CACHE.clear()
    _VARS_CACHE[id(node)] = (node, names)
    return names


def _direct_refs_of(node: tuple) -> frozenset:
    hit = _REFS_CACHE.get(id(node))
    if hit is not None and hit[0] is node:
        return hit[1]
    names = frozenset(_direct_refs(node))
    if len(_REFS_CACHE) >= _AST_CACHE_MAX:
        _REFS_CACHE.clear()
    _REFS_CACHE[id(node)] = (node, names)
    return names


def _has_nondet(node: tuple) -> bool:
    hit = _NONDET_CACHE.get(id(node))
    if hit is not None and hit[0] is node:
        return hit[1]
    found = False
    stack: list = [node]
    while stack and not found:
        item = stack.pop()
        if isinstance(item, tuple):
            if item and item[0] == "func" and len(item) > 1 and item[1] in _NONDET_FUNCS:
                found = True
                break
            stack.extend(item[1:])
        elif isinstance(item, list):
            stack.extend(item)
    if len(_NONDET_CACHE) >= _AST_CACHE_MAX:
        _NONDET_CACHE.clear()
    _NONDET_CACHE[id(node)] = (node, found)
    return found


def _collect_refs(node: tuple, defs: dict, bound: frozenset = frozenset()) -> set:
    """Names reachable from *node* through definitions (``@Each`` vars excluded)."""
    found: set = set()
    seen: set = set()

    def walk(item: object, active: frozenset) -> None:
        if isinstance(item, list):
            for part in item:
                walk(part, active)
            return
        if not isinstance(item, tuple) or not item:
            return
        if item[0] == "func" and len(item) > 2 and item[1] == "Each" and len(item[2]) == 3:
            walk(item[2][0], active)
            varname = item[2][1]
            inner = active | {varname[1]} if varname[0] == "lit" else active
            walk(item[2][2], inner)
            return
        if item[0] == "ref" and len(item) > 1 and item[1] not in active:
            found.add(item[1])
            if item[1] not in seen and item[1] in defs:
                seen.add(item[1])
                walk(defs[item[1]], active)
            return
        for part in item[1:]:
            walk(part, active)

    walk(node, bound)
    return found
