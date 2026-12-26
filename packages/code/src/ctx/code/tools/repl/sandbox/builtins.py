"""The snippet-visible builtins.

Anything that needs to call back into sandbox code (``sorted(key=…)``, ``min(key=…)``,
``super()``) is a :class:`~sandbox.interp.Builtin`, so the interpreter can run it as a generator
and see any ``await`` inside the callback.
"""

from __future__ import annotations

from ctx.code.tools.repl.sandbox.errors import Raised
from ctx.code.tools.repl.sandbox.interp import (
    EXC_TREE,
    BoundMethod,
    Builtin,
    BuiltinType,
    Class,
    ClassMethod,
    ExcClass,
    Function,
    GuestGenerator,
    Instance,
    Property,
    SnipException,
    StaticMethod,
    SuperProxy,
    TypeOf,
)


def _marker(wrapper):
    def mark(interp, args, kwargs):
        (fn,) = _arity(wrapper.__name__, args, kwargs, 1)
        return wrapper(fn)
        yield

    return mark


def make_builtins(interp) -> dict[str, object]:
    table: dict[str, object] = {}

    def builtin(name):
        def register(fn):
            table[name] = Builtin(name, fn)
            return fn

        return register

    def plain(name, fn):
        table[name] = fn

    def exc(name: str) -> ExcClass:
        return ExcClass(name, EXC_TREE.get(name, ("Exception",)))

    for name in EXC_TREE:
        table[name] = exc(name)

    plain("None", None)
    plain("True", True)
    plain("False", False)
    plain("NotImplemented", NotImplemented)
    plain("Ellipsis", Ellipsis)

    @builtin("print")
    def _print(i, args, kwargs):
        sep = kwargs.pop("sep", " ") or " "
        end = kwargs.pop("end", "\n")
        file = kwargs.pop("file", None)
        kwargs.pop("flush", None)
        if kwargs:
            raise Raised(
                "TypeError", f"print() got an unexpected keyword argument '{next(iter(kwargs))}'"
            )
        text = sep.join(i.to_str(item) for item in args) + ("" if end is None else end)
        if file is None:
            i.write(text)
        elif hasattr(file, "write"):
            file.write(text)
        else:
            raise Raised("TypeError", "print() file= must be a writable stream")
        return None
        yield

    @builtin("len")
    def _len(i, args, kwargs):
        (value,) = _arity("len", args, kwargs, 1)
        if isinstance(value, Instance):
            method = value.cls.lookup("__len__")
            if isinstance(method, Function):
                return (yield from i.run_function(method, [value], {}))
            raise Raised("TypeError", f"object of type '{value.cls.name}' has no len()")
        try:
            return len(value)
        except BaseException as exc:
            raise i.translate(exc) from None

    @builtin("str")
    def _str(i, args, kwargs):
        if kwargs:
            raise Raised("TypeError", "str() takes no keyword arguments")
        if not args:
            return ""
        return i.to_str(args[0])
        yield

    @builtin("repr")
    def _repr(i, args, kwargs):
        (value,) = _arity("repr", args, kwargs, 1)
        return i.repr(value)
        yield

    @builtin("format")
    def _format(i, args, kwargs):
        value, spec = _arity("format", args, kwargs, 2, defaults=[""])
        try:
            return format(value, spec)
        except BaseException as exc:
            raise i.translate(exc) from None
        yield

    @builtin("isinstance")
    def _isinstance(i, args, kwargs):
        value, classes = _arity("isinstance", args, kwargs, 2)
        return _is_instance(i, value, classes)
        yield

    @builtin("issubclass")
    def _issubclass(i, args, kwargs):
        left, right = _arity("issubclass", args, kwargs, 2)
        if not isinstance(left, (Class, ExcClass)):
            raise Raised("TypeError", "issubclass() arg 1 must be a class")
        return _is_subclass(left, right)
        yield

    @builtin("type")
    def _type(i, args, kwargs):
        (value,) = _arity("type", args, kwargs, 1)
        if isinstance(value, SnipException):
            return value.cls
        if isinstance(value, ExcClass):
            return TypeOf("type")
        return TypeOf(i.type_name(value))
        yield

    @builtin("sorted")
    def _sorted(i, args, kwargs):
        key = kwargs.pop("key", None)
        reverse = bool(kwargs.pop("reverse", False))
        if kwargs:
            raise Raised(
                "TypeError", f"sorted() got an unexpected keyword argument '{next(iter(kwargs))}'"
            )
        if len(args) != 1:
            raise Raised("TypeError", "sorted() takes exactly one positional argument")
        values = list(i.iterate(args[0]))
        if key is None:
            try:
                return sorted(values, reverse=reverse)
            except BaseException as exc:
                raise i.translate(exc) from None
        keys = []
        for item in values:
            keys.append((yield from i.call(key, [item], {}, None)))
        try:
            order = sorted(range(len(values)), key=lambda index: keys[index], reverse=reverse)
        except BaseException as exc:
            raise i.translate(exc) from None
        return [values[index] for index in order]

    @builtin("min")
    def _min(i, args, kwargs):
        return (yield from _extreme(i, args, kwargs, min, "<"))

    @builtin("max")
    def _max(i, args, kwargs):
        return (yield from _extreme(i, args, kwargs, max, ">"))

    @builtin("sum")
    def _sum(i, args, kwargs):
        items, start = _arity("sum", args, kwargs, 2, defaults=[0])
        total = start
        for item in i.iterate(items):
            total = i.binop("+", total, item)
        return total
        yield

    @builtin("any")
    def _any(i, args, kwargs):
        (items,) = _arity("any", args, kwargs, 1)
        return any(i.truthy(item) for item in i.iterate(items))
        yield

    @builtin("all")
    def _all(i, args, kwargs):
        (items,) = _arity("all", args, kwargs, 1)
        return all(i.truthy(item) for item in i.iterate(items))
        yield

    @builtin("map")
    def _map(i, args, kwargs):
        if len(args) < 2:
            raise Raised("TypeError", "map() requires a function and an iterable")
        func, *iterables = args
        columns = [list(i.iterate(item)) for item in iterables]
        length = min(len(column) for column in columns)
        results = []
        for index in range(length):
            row = [column[index] for column in columns]
            results.append((yield from i.call(func, row, {}, None)))
        return results

    @builtin("filter")
    def _filter(i, args, kwargs):
        func, items = _arity("filter", args, kwargs, 2)
        results = []
        for item in i.iterate(items):
            keep = (
                i.truthy(item)
                if func is None
                else i.truthy((yield from i.call(func, [item], {}, None)))
            )
            if keep:
                results.append(item)
        return results

    @builtin("zip")
    def _zip(i, args, kwargs):
        columns = [list(i.iterate(item)) for item in args]
        if not columns:
            return []
        return [tuple(row) for row in zip(*columns, strict=False)]

    @builtin("enumerate")
    def _enumerate(i, args, kwargs):
        start = kwargs.pop("start", None)
        items, positional = _arity("enumerate", args, kwargs, 2, defaults=[0])
        return (
            [(positional + index, item) for index, item in enumerate(i.iterate(items))]
            if start is None
            else [(start + index, item) for index, item in enumerate(i.iterate(items))]
        )
        yield

    @builtin("iter")
    def _iter(i, args, kwargs):
        (value,) = _arity("iter", args, kwargs, 1)
        if isinstance(value, GuestGenerator):
            if value.is_async:
                raise Raised("TypeError", "'async_generator' object is not iterable")
            return value
        if isinstance(value, Instance):
            method = i.find_method(value, "__iter__")
            if method is not None:
                return (yield from i.call(BoundMethod(method, value), [], {}, None))
        try:
            return iter(list(value)) if isinstance(value, (list, tuple, set)) else iter(value)
        except TypeError as exc:
            raise i.translate(exc) from None
        yield

    @builtin("next")
    def _next(i, args, kwargs):
        if not args:
            raise Raised("TypeError", "next() takes at least 1 argument")
        target = args[0]
        missing = object()
        default = args[1] if len(args) > 1 else missing
        if isinstance(target, GuestGenerator):
            if target.is_async:
                raise Raised("TypeError", "'async_generator' object is not an iterator")
            finished, payload = yield from i.advance_generator(target, None)
            if finished == "yield":
                return payload
            if default is not missing:
                return default
            raise Raised("StopIteration", "")
        try:
            return next(target)
        except StopIteration:
            if default is not missing:
                return default
            raise Raised("StopIteration", "") from None
        except TypeError as exc:
            raise i.translate(exc) from None
        yield

    @builtin("aiter")
    def _aiter(i, args, kwargs):
        (value,) = _arity("aiter", args, kwargs, 1)
        return (yield from i.async_iterator(value))

    @builtin("anext")
    def _anext(i, args, kwargs):
        if not args:
            raise Raised("TypeError", "anext() takes at least 1 argument")
        target = args[0]
        missing = object()
        default = args[1] if len(args) > 1 else missing

        def step():
            finished, payload = yield from i.async_next(target)
            if finished:
                return payload
            if default is not missing:
                return default
            raise Raised("StopAsyncIteration", "")

        return i.awaitable(step)
        yield

    @builtin("reversed")
    def _reversed(i, args, kwargs):
        (items,) = _arity("reversed", args, kwargs, 1)
        return list(reversed(list(i.iterate(items))))
        yield

    @builtin("list")
    def _list(i, args, kwargs):
        if kwargs:
            raise Raised("TypeError", "list() takes no keyword arguments")
        if not args:
            return []
        return list(i.iterate(args[0]))
        yield

    @builtin("tuple")
    def _tuple(i, args, kwargs):
        if not args:
            return ()
        return tuple(i.iterate(args[0]))
        yield

    @builtin("dict")
    def _dict(i, args, kwargs):
        result: dict = {}
        if args:
            source = args[0]
            if isinstance(source, dict):
                result.update(source)
            else:
                for pair in i.iterate(source):
                    keys = list(i.iterate(pair))
                    if len(keys) != 2:
                        raise Raised(
                            "ValueError", "dictionary update sequence element has wrong length"
                        )
                    result[keys[0]] = keys[1]
        result.update(kwargs)
        return result
        yield

    @builtin("set")
    def _set(i, args, kwargs):
        if not args:
            return set()
        return set(i.iterate(args[0]))
        yield

    @builtin("bool")
    def _bool(i, args, kwargs):
        if not args:
            return False
        return i.truthy(args[0])
        yield

    @builtin("int")
    def _int(i, args, kwargs):
        value, base = _arity("int", args, kwargs, 2, defaults=[None])
        try:
            return int(value) if base is None else int(value, base)
        except BaseException as exc:
            raise i.translate(exc) from None
        yield

    @builtin("float")
    def _float(i, args, kwargs):
        (value,) = _arity("float", args, kwargs, 1)
        try:
            return float(value)
        except BaseException as exc:
            raise i.translate(exc) from None
        yield

    @builtin("bytes")
    def _bytes(i, args, kwargs):
        value, encoding = _arity("bytes", args, kwargs, 2, defaults=[None, "utf-8"])
        if isinstance(value, str):
            return value.encode(encoding or "utf-8")
        return bytes(value)
        yield

    @builtin("hash")
    def _hash(i, args, kwargs):
        (value,) = _arity("hash", args, kwargs, 1)
        if isinstance(value, Instance):
            method = i.find_method(value, "__hash__")
            if method is not None:
                result = i.drive_once(i.call(BoundMethod(method, value), [], {}, None))
                return result
        try:
            return hash(value)
        except BaseException as exc:
            raise i.translate(exc) from None
        yield

    @builtin("getattr")
    def _getattr(i, args, kwargs):
        obj, name, default = _arity("getattr", args, kwargs, 3, defaults=[None, "__missing__"])
        try:
            value = yield from i.get_attr(obj, name)
            return value
        except Raised as exc:
            if exc.exc_type == "AttributeError" and default != "__missing__":
                return default
            raise
        yield

    @builtin("hasattr")
    def _hasattr(i, args, kwargs):
        obj, name = _arity("hasattr", args, kwargs, 2)
        try:
            yield from i.get_attr(obj, name)
        except Raised:
            return False
        return True
        yield

    @builtin("setattr")
    def _setattr(i, args, kwargs):
        obj, name, value = _arity("setattr", args, kwargs, 3)
        yield from i.set_attr(obj, name, value)
        return None
        yield

    @builtin("callable")
    def _callable(i, args, kwargs):
        (value,) = _arity("callable", args, kwargs, 1)
        return isinstance(value, Function | Builtin | Class | ExcClass | BoundMethod) or callable(
            value
        )
        yield

    @builtin("super")
    def _super(i, args, kwargs):
        frame = i.method_stack[-1] if i.method_stack else None
        if args:
            klass = args[0]
            receiver = args[1] if len(args) > 1 else None
        elif frame is not None:
            klass, receiver = frame
        else:
            raise Raised("RuntimeError", "super(): no arguments")
        if not isinstance(klass, Class):
            raise Raised("TypeError", "super() argument 1 must be a class")
        if isinstance(receiver, Class):
            return SuperProxy(0, receiver, klass)
        if not isinstance(receiver, Instance):
            raise Raised("TypeError", "super() argument 2 must be an object")
        if klass not in receiver.cls.mro:
            raise Raised("TypeError", "super(type, obj): obj must be an instance of type")
        return SuperProxy(receiver.cls.mro.index(klass) + 1, receiver, receiver.cls)
        yield

    for name, wrapper in (
        ("property", Property),
        ("staticmethod", StaticMethod),
        ("classmethod", ClassMethod),
    ):
        table[name] = Builtin(name, _marker(wrapper))

    for name in ("int", "float", "str", "bool", "list", "dict", "set", "tuple", "bytes"):
        existing = table[name]
        if isinstance(existing, Builtin):
            table[name] = BuiltinType(name, existing.fn)

    def _introspect(i, args, kind: str):
        """Print a REPL-style ``whos`` table: every live name, not a return value."""
        prefix = ""
        if args:
            if len(args) > 1:
                raise Raised("TypeError", f"{kind}() takes at most 1 argument")
            prefix = i.to_str(args[0])
        hook = getattr(i.sandbox, "inspect", None)
        if hook is None:
            namespace, provenance = {}, {}
        else:
            namespace, provenance = hook()
        from ctx.code.tools.repl.sandbox.state import table

        if prefix:
            namespace = {
                name: value for name, value in namespace.items() if name.startswith(prefix)
            }
        rendered = table(namespace, limit=max(len(namespace), 1), cells=provenance)
        i.write((rendered or "(no names)") + "\n")
        return None
        yield

    @builtin("state")
    def _state(i, args, kwargs):
        _arity("state", args, kwargs, 1, defaults=[""])
        return (yield from _introspect(i, args, "state"))

    @builtin("vars")
    def _vars(i, args, kwargs):
        _arity("vars", args, kwargs, 1, defaults=[""])
        return (yield from _introspect(i, args, "vars"))

    @builtin("dir")
    def _dir(i, args, kwargs):
        _arity("dir", args, kwargs, 1, defaults=[""])
        return (yield from _introspect(i, args, "dir"))

    @builtin("whos")
    def _whos(i, args, kwargs):
        _arity("whos", args, kwargs, 1, defaults=[""])
        return (yield from _introspect(i, args, "whos"))

    def _catalog(i, args, kwargs, kind: str):
        if len(args) > 3:
            raise Raised("TypeError", f"{kind}() takes at most 3 arguments")
        options = dict(kwargs)
        query = args[0] if args else options.pop("query", "")
        limit = args[1] if len(args) > 1 else options.pop("limit", 5)
        page = args[2] if len(args) > 2 else options.pop("page", 0)
        if options:
            raise Raised(
                "TypeError", f"{kind}() got an unexpected keyword argument '{next(iter(options))}'"
            )
        try:
            query_text = i.to_str(query)
            limit_number = max(1, min(20, int(limit)))
            page_number = max(0, int(page))
            hook = getattr(i.sandbox, "tool_catalog", None)
            if hook is not None:
                text = hook(query_text, limit_number)
            else:
                registry = getattr(i.sandbox, "registry", None)
                if registry is None:
                    return "tool search is not configured in this session"
                text = registry.search(query_text, limit_number, page_number)
        except Raised:
            raise
        except BaseException as exc:
            raise i.translate(exc) from None
        return text
        yield

    @builtin("find_tool")
    def _find_tool(i, args, kwargs):
        return (yield from _catalog(i, args, kwargs, "find_tool"))

    @builtin("tool_search")
    def _tool_search(i, args, kwargs):
        return (yield from _catalog(i, args, kwargs, "tool_search"))

    @builtin("search")
    def _search(i, args, kwargs):
        return (yield from _catalog(i, args, kwargs, "search"))

    @builtin("reset")
    def _reset(i, args, kwargs):
        if not args or kwargs:
            raise Raised("TypeError", "reset() needs names to drop, e.g. reset('rows', 'hits')")
        names = [i.to_str(arg) for arg in args]
        drop = getattr(i.sandbox, "drop_names", None)
        if drop is not None:
            drop(names)
        else:
            for name in names:
                i.env.vars.pop(name, None)
        return None
        yield

    for name, fn in (
        ("abs", abs),
        ("round", round),
        ("chr", chr),
        ("ord", ord),
        ("pow", pow),
        ("divmod", divmod),
        ("range", range),
        ("slice", slice),
    ):
        if name in ("range", "slice"):
            plain(name, fn)
        else:
            plain(name, _guard(interp, name, fn))

    return table


def _guard(interp, name: str, fn):
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Raised:
            raise
        except BaseException as exc:
            raise interp.translate(exc) from None

    call.__name__ = name
    return call


def _arity(name: str, args: list, kwargs: dict, least: int, defaults: list | None = None):
    defaults = [None] * (least - len(defaults or [])) + list(defaults or [])
    if kwargs:
        raise Raised(
            "TypeError", f"{name}() got an unexpected keyword argument '{next(iter(kwargs))}'"
        )
    if len(args) > least:
        raise Raised("TypeError", f"{name}() takes at most {least} arguments")
    values = list(args) + defaults[len(args) :]
    return values if least != 1 else (values[0],)


def _extreme(interp, args, kwargs, choose, _op):
    key = kwargs.pop("key", None)
    if kwargs:
        raise Raised(
            "TypeError",
            f"{choose.__name__}() got an unexpected keyword argument '{next(iter(kwargs))}'",
        )
    if len(args) == 1:
        items = list(interp.iterate(args[0]))
        if not items:
            raise Raised("ValueError", f"{choose.__name__}() arg is an empty sequence")
        best = items[0]
        for item in items[1:]:
            if (yield from _better(interp, item, best, key, choose)):
                best = item
        return best
    if not args:
        raise Raised("TypeError", f"{choose.__name__} expected at least 1 argument")
    best = args[0]
    for item in args[1:]:
        if (yield from _better(interp, item, best, key, choose)):
            best = item
    return best


def _better(interp, item, best, key, choose):
    if key is None:
        return (
            interp.compare("<", item, best) if choose is min else interp.compare(">", item, best)
        )
    left = yield from interp.call(key, [item], {}, None)
    right = yield from interp.call(key, [best], {}, None)
    return interp.compare("<", left, right) if choose is min else interp.compare(">", left, right)


def _is_instance(interp, value, classes) -> bool:
    if isinstance(classes, tuple):
        return any(_is_instance(interp, value, item) for item in classes)
    if isinstance(classes, ExcClass):
        if isinstance(value, SnipException):
            return value.cls.is_a(classes.name)
        return False
    if isinstance(classes, TypeOf):
        name = interp.type_name(value)
        return classes.name == name or (classes.name == "int" and name == "bool")
    if isinstance(classes, Class):
        return isinstance(value, Instance) and classes in value.cls.mro
    if isinstance(classes, type):
        return isinstance(value, classes)
    raise Raised("TypeError", "isinstance() arg 2 must be a class or tuple of classes")


def _is_subclass(left, right) -> bool:
    if isinstance(right, tuple):
        return any(_is_subclass(left, item) for item in right)
    if isinstance(left, ExcClass) and isinstance(right, ExcClass):
        return left.is_a(right.name)
    if isinstance(left, Class) and isinstance(right, Class):
        return right in left.mro
    if isinstance(left, ExcClass) and isinstance(right, TypeOf):
        return right.name == "type"
    if isinstance(left, TypeOf) and isinstance(right, TypeOf):
        return left.name == right.name
    raise Raised("TypeError", "issubclass() arg 2 must be a class")
