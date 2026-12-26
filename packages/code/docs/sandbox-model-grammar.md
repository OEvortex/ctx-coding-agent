# Writing Python for the ctx sandbox

The sandbox runs a subset of Python 3 written to a purpose-built interpreter. Guest
code never reaches the host interpreter: no `exec`, no `compile`, no reflection into
your process. What follows is the exact surface — anything not listed here either
raises `SandboxSyntaxError` before a single statement runs, or fails with a normal
Python error at runtime.

## The contract

- A snippet is a normal program: statements, then the value of its **last expression**
  is the result. `None` if the program ends on a statement.
- Host functions are exposed as tools and as namespaced `tools.<path>` entries
  (`await tools.orders.lookup(...)`). `search(...)`, `find_tool(...)` and
  `tool_search(...)` list ranked signatures without importing every tool.
- `await tool(...)` suspends the program and
  awaits a real coroutine on the caller's event loop, so concurrent work is real.
- `print(...)` is captured, not written to stdout.
- Values cross the boundary as plain Python: dicts, lists, strings, ints, floats,
  bools, `None`, and tuples become tuples.

```python
rows = [{"name": "a", "score": 3}, {"name": "b", "score": 1}]
rows.sort(key=lambda r: -r["score"])
[{"name": r["name"], "rank": i + 1} for i, r in enumerate(rows)]
# -> [{'name': 'a', 'rank': 1}, {'name': 'b', 'rank': 2}]
```

## Statements

| form | notes |
| --- | --- |
| `x = ...`, `a = b = ...`, `x += 1` | tuple/star unpacking: `a, *rest = [1, 2, 3]` |
| `x: int = 1` | annotation only, no runtime type checking |
| `if / elif / else` | also the `a if c else b` expression |
| `while c: ... else: ...` | `else` runs when the loop ends without `break` |
| `for x in it: ... else: ...` | `break`, `continue`, `else` all supported |
| `def f(a, b=2, *args, c=3, **kw): ...` | defaults, closures, recursion, decorators |
| `async def f(): ...` + `await x` | awaits tools, coroutines and `asyncio.sleep` |
| `async def f(): ... yield x` | async generators: `async for`, `async with`, `aiter`/`anext`, async comprehensions |
| `class C(Base): ...` | inheritance, multiple bases, `super()`, dunders, descriptors |
| `@property`, `@staticmethod`, `@classmethod` | getters only, no setters or deleters |
| `try / except / except X as e / else / finally` | `raise`, `raise X("msg")`, `assert` |
| `try / except* X as e` | exception groups; `ExceptionGroup("msg", [exc, …])` builds one |
| `match subject:` | `case` with literal, capture, `_`, `\|`, `[a, *rest]`, `{"k": v, **rest}`, `Cls(x=0)`, guards |
| `del name`, `del obj.attr`, `del d[key]` | names, attributes and items |
| `global x`, `nonlocal x` | rebinding an enclosing or module name |
| `with expr as name: ...` | `__enter__` / `__exit__` |
| `import m`, `import a.b`, `import m as n`, `from m import x`, `from m import *` | only the allowlisted modules below |
| `lambda x, y=1: x + y` | expressions only |
| `:=` | binds in the enclosing scope, including inside a comprehension |

## Expressions

Arithmetic `+ - * / // % ** @`, bitwise `& | ^ << >> ~`, comparisons `== != < <= > >=
in "not in" is "is not"` (chainable: `1 < x <= 9`), booleans `and or not`, conditional
expressions, calls with `*args` / `**kwargs` splats, subscripts with negative indexes
and slices (`s[::-2]`, `a[1:3]`, `m["k"]`), attribute access, list/tuple/set/dict
literals with unpacking (`[1, *rest]`, `{**a, "b": 2}`), comprehensions with multiple
`for`/`if` clauses, f-strings with nesting, conversion and format specs
(`f"{x:>{w}.2f}"`, `f"{x!r:>{w}}"`), `%` formatting, and `str.format` / `str` methods.

## Refused at parse time

These raise `SandboxSyntaxError` naming the construct, before anything runs:

| construct | message |
| --- | --- |
| `def f(a, /)` | `positional-only parameters are not supported` |
| relative imports | `relative imports are not supported` |
| `type X = int` | `type aliases are not supported in the sandbox` |

Supported instead: `match`/`case` (literal, capture, wildcard, `|`, sequence with
`*rest`, mapping with `**rest`, class patterns with keyword attributes and
`__match_args__`, guards), generator functions (`yield`, `yield from`, `next()`,
`send()`, `close()`; a generator expression evaluates eagerly into a list),
async generators (`async for`, `async with`, async comprehensions, `aiter`,
`anext`; `async for` also accepts host async iterables), `global`/`nonlocal`,
`del` on names, attributes and items, and `try`/`except*` with `ExceptionGroup`.

## Not present

`open`, `eval`, `exec`, `compile`, `globals`, `locals`, `vars`, `dir`, `input`,
`breakpoint`, `__import__`, and every dunder attribute (`obj.__class__`,
`f.__globals__`) are absent or refused. There is no `os`, `sys`, `subprocess`,
`socket`, `threading`, `pathlib`, `shutil`, `unittest`, `logging` or `argparse` —
anything that touches files, processes or the network goes through a tool.

## Builtins

```
abs all any bool bytes callable chr classmethod dict divmod enumerate filter float
format getattr hasattr hash int isinstance issubclass iter len list map max min next
ord pow print property range repr reversed round set setattr slice sorted staticmethod
str sum super tuple type zip aiter anext
```

`getattr`/`setattr`/`hasattr` reach non-underscore members only. `type(x).name` gives the
guest type name as a string (there is no `type(x).__name__`).

Exceptions available for `raise` and `except`: `Exception`, `BaseException`,
`ArithmeticError`, `AssertionError`, `AttributeError`, `FileNotFoundError`,
`FloatingPointError`, `ImportError`, `ModuleNotFoundError`, `IndexError`, `KeyError`,
`KeyboardInterrupt`, `LookupError`, `MemoryError`, `NameError`,
`NotImplementedError`, `OSError`, `OverflowError`, `PermissionError`,
`RecursionError`, `RuntimeError`, `StopAsyncIteration`, `StopIteration`, `SystemExit`, `TimeoutError`,
`TypeError`, `UnboundLocalError`, `ValueError`, `ZeroDivisionError`.

## Modules

`math`, `json` (`dumps`, `loads`), `re`, `datetime`, `decimal`, `collections`,
`itertools`, `string`, `random`, `hashlib`, `base64`, `statistics`, `textwrap`,
`pprint`, `time`, `html` (`escape`, `unescape`), `html.entities` (`html5`),
`email.utils` (`parseaddr`, `formataddr`), `functools` (`reduce`), and `asyncio`
(`sleep`, `gather`). Any other module raises `ModuleNotFoundError`, and an unlisted
attribute of a listed module raises `AttributeError`. `json.load` / `json.dump` exist
only to explain that file objects are unavailable.

## Errors, limits and tools

- `SandboxSyntaxError(message, line)` — refused or invalid source.
- `SandboxRuntimeError(exc_type, message)` — an uncaught guest exception; `exc_type` is
  the guest type name, so `ZeroDivisionError` reads the same as it does in Python.
- `SandboxLimitError` — a budget fired: steps, wall-clock seconds, output bytes, loop
  iterations, recursion depth or tool calls. Budgets are the only reason a snippet
  stops on its own.
- A tool that raises surfaces as the guest counterpart of the host exception
  (`RuntimeError` from a failed request, `ValueError` for bad arguments). Catch it with
  `except Exception as exc:` and degrade gracefully; unknown host types arrive as
  `Exception`.

Awaiting is only legal for tools, `asyncio.sleep`, `asyncio.gather`, `anext`,
coroutines and async protocol methods. `await` inside a `__repr__`, `__bool__` or
`__str__` is refused.

## Recipes

Sorting and shaping records:

```python
people = [{"name": "ada", "age": 36}, {"name": "bo", "age": 19}]
people.sort(key=lambda p: (-p["age"], p["name"]))
adults = [p["name"] for p in people if p["age"] >= 18]
adults
```

JSON round trip:

```python
import json
payload = {"items": [{"id": i, "ok": i % 2 == 0} for i in range(4)]}
text = json.dumps(payload, indent=2)
(len(text), json.loads(text)["items"][1]["ok"])
```

Regex extraction:

```python
import re
log = "ERROR disk full\nINFO ok\nERROR timeout"
[m.group(1) for m in re.finditer(r"ERROR (.+)", log)]
```

Exact money:

```python
from decimal import Decimal
total = sum(Decimal(x) for x in ["19.99", "4.50", "0.01"])
f"${total:.2f}"
```

Counting:

```python
from collections import Counter
Counter("a b a c a b".split()).most_common(2)
```

A small class with a property and a dunder:

```python
class Row:
    def __init__(self, name, score):
        self.name = name
        self.score = score

    @property
    def grade(self):
        return "pass" if self.score >= 3 else "fail"

    def __repr__(self):
        return f"Row({self.name!r}, {self.score})"

rows = [Row("a", 3), Row("b", 1)]
[str(r) for r in rows], [r.grade for r in rows]
```

Retrying a tool:

```python
for attempt in range(3):
    try:
        value = await fetch(f"https://api.example.com/page/{attempt}")
        break
    except Exception as exc:
        last = exc
else:
    value = f"gave up after 3 tries: {last}"
value
```

Two tools at once:

```python
first = await fetch("https://a.example.com")
second = await fetch("https://b.example.com")
[first, second]
```

A context manager:

```python
class Guard:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        self.log.append("enter")
        return self

    def __exit__(self, *exc):
        self.log.append("exit")
        return False

log = []
with Guard(log) as g:
    log.append("body")
log
```

## Gotchas that cost a retry

- `list.sort(key=...)` and `sorted(key=...)` both accept guest functions; a guest
  callable handed to a host method cannot `await` inside.
- Generator *expressions* work but evaluate eagerly into a list: `sum(x for x in ...)` is fine.
  Async generator expressions (`x async for x in agen()`) are eager lists too.
- No `del`, no mutating dict size while iterating it, no `setdefault` on a missing key
  while `pop`ing in the same expression.
- Slice assignment (`a[1:2] = [...]`) is unsupported; build a new list.
- Strings are immutable and `bytes` stay `bytes`: convert with `str(...)` /
  `.decode()` deliberately.
- `print` output is captured in order; use `sep=`/`end=` rather than concatenation for
  readable logs.
- Every budget is real: a `while True` loop, a runaway recursion or 10 MB of printed
  output ends the snippet with `SandboxLimitError`. Write loops with a bound.
