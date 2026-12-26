# ctx-sandbox

A small, dependency-free Python sandbox for running model-written code. It is a
tree-walking interpreter for a practical subset of Python, written in plain
Python, with no third-party runtime dependencies and no use of `exec`,
`compile`, or `eval` on guest source.

```python
import asyncio
from ctx.code.tools.repl.sandbox import Sandbox

async def main():
    sandbox = Sandbox()
    print(await sandbox.run("sum(n * n for n in range(5))"))  # 30

asyncio.run(main())
```

## Why it exists

Agents write Python to get work done: small scripts that compute, reshape data,
compile a regular expression, call a tool. Running that code with the host
interpreter means giving it the host. This package evaluates it instead, in a
namespace built for the purpose, with budgets on the things that run away:
steps, wall time, output size and tool calls.

## Design

- **Async first.** `await tool(...)` suspends the guest program and awaits a real
  coroutine on the caller's event loop, so model code can talk to the world
  without blocking anything. `run_sync` exists for scripts and tests.
- **Suspendable.** The interpreter is a chain of generators. Every statement and
  expression steps through a driver that ticks budgets, yields at tool
  boundaries and stays interruptible by wall-clock limits.
- **Parsed, not compiled.** Guest source goes through CPython's `ast.parse` and
  is mapped onto private IR tuples that the evaluator walks. Parsing only reads
  text; nothing is ever compiled or executed by the host.
- **No host reflection.** Values carry their own type names, dunder access on
  host objects is refused, and only an allowlist of modules is importable.
  Host objects are reachable solely through a fixed member allowlist.
- **Small surface, real semantics.** Classes with inheritance, `super()`,
  properties, `classmethod`/`staticmethod`, generators-free comprehensions,
  f-strings, exceptions with `try`/`except`/`finally`/`else`, `with`,
  decorators, closures, `*args`/`**kwargs`, `match` statements, generators
  (`yield`, `yield from`, `send`), `global`/`nonlocal`, `del`, `except*` with
  exception groups, and chained comparisons behave as they do in Python.

## Language coverage

Supported: assignment and augmented assignment, `if`/`elif`/`else`, `while` with
`else`, `for` with `else`, `break`/`continue`, functions (including defaults,
`*args`, `**kwargs`, closures and recursion), `async def` with `await`,
generator functions (`yield`, `yield from`, `next()`, `send()`, `close()`),
async generators (`async for`, `async with`, async comprehensions, `aiter`,
`anext`),
`match` with literal, capture, wildcard, `|`, sequence, mapping, class and guard
patterns, lambdas, classes (inheritance, multiple bases, `super()`, descriptors,
dunder methods, `__match_args__`), `try`/`except`/`except as`/`else`/`finally`,
`try`/`except*` with `ExceptionGroup`, `raise`, `assert`, `with`, `del` on names,
attributes and items, `global`/`nonlocal`, `import` and `from ... import`,
list/set/dict/tuple literals with unpacking, comprehensions with multiple `for`
and `if` clauses, f-strings with conversion and format specs, `%` formatting,
slicing with steps, the walrus operator and `import as`.

Refused at parse time with a clear message: relative imports, type aliases, and
positional-only parameters. The refusal happens before any evaluation, so a
model gets a precise reason instead of a traceback.

## Tool namespaces, catalog and hooks

Tools can be nested records, and every entry has a metadata `ToolSpec` (description,
signature, `idempotent`, `durable`) that the model can discover without loading the
whole catalog:

```python
from ctx.code.tools.repl.sandbox import Sandbox, ToolSpec

sandbox = Sandbox(tools={
    "orders": {"lookup": ToolSpec(name="orders.lookup", fn=lookup, description="Look up an order")}
})
await sandbox.run("await tools.orders.lookup('o1')")
await sandbox.run("search('order')")      # ranked signatures, paged with page=
```

`ToolHooks` run around every admitted call with a `<run>:<call>` key:

```python
from ctx.code.tools.repl.sandbox import ToolHooks

hooks = ToolHooks(
    before=lambda inv: authorize(inv.path, inv.kwargs),   # raising denies the call
    after=lambda inv, outcome: record(inv.key, outcome.status),
)
```

`scan_tools(code)` extracts static `tools.<path>` references and refuses dynamic
subscript, alias or reassignment forms. `Sandbox.execute(code)` returns a structured
`ExecutionResult` (`ok`, `value`, `error.kind`, `logs`, `tool_calls`) instead of
raising, and `Sandbox.registry` exposes the tool catalog.

## Modules

An allowlist, attribute by attribute:

| module | reachable names |
| --- | --- |
| `math` | the numeric and trig helpers, plus `pi`, `e`, `tau`, `inf`, `nan` |
| `json` | `dumps`, `loads` (`load`/`dump` raise: no file objects) |
| `re` | `compile`, `search`, `match`, `fullmatch`, `findall`, `finditer`, `sub`, `subn`, `split`, `escape`, flags |
| `datetime` | `date`, `datetime`, `time`, `timedelta`, `timezone`, `UTC` |
| `decimal` | `Decimal`, `getcontext` |
| `collections` | `Counter`, `defaultdict`, `OrderedDict`, `deque`, `namedtuple`, `ChainMap` |
| `itertools` | `chain`, `islice`, `count`, `repeat`, `product`, `combinations`, `permutations`, `groupby`, `accumulate`, `zip_longest`, `takewhile`, `dropwhile`, `filterfalse`, `starmap`, `tee`, `pairwise` |
| `string` | `ascii_letters`, `digits`, `hexdigits`, `printable`, `punctuation`, `whitespace`, `capwords` |
| `random` | `random`, `randint`, `randrange`, `choice`, `choices`, `shuffle`, `sample`, `uniform`, `seed`, `gauss` |
| `hashlib` | `sha256`, `sha1`, `sha512`, `md5`, `new` |
| `base64` | `b64encode`, `b64decode`, `urlsafe_b64encode`, `urlsafe_b64decode`, `b32encode`, `b32decode` |
| `statistics` | `mean`, `median`, `mode`, `fmean`, `stdev`, `pstdev`, `variance`, `pvariance`, `fsum`, `multimode`, `quantiles` |
| `textwrap` | `fill`, `wrap`, `shorten`, `dedent`, `indent` |
| `pprint` | `pformat`, `pprint` |
| `time` | `time`, `monotonic`, `perf_counter`, `strftime`, `gmtime`, `localtime`, `mktime`, `sleep` |
| `html` | `escape`, `unescape` |
| `html.entities` | `html5` |
| `email.utils` | `parseaddr`, `formataddr` |
| `functools` | `reduce` |
| `asyncio` | `sleep`, `gather` |

Anything else raises `ModuleNotFoundError`, and an unlisted attribute of a listed
module raises `AttributeError`.

## Limits

```python
from ctx.code.tools.repl.sandbox import Limits, Sandbox

sandbox = Sandbox(limits=Limits(seconds=5.0, max_steps=200_000, max_output=64_000, max_tool_calls=20))
```

The interpreter hands the event loop one turn every 4,096 statements, so a program that
only computes cannot freeze the host that is running it: keys still arrive, the UI still
paints, and `session.stop()` lands at the next step instead of at the end of the budget.

`Limits` bounds interpreter steps (the default counts comparisons, calls and loop
iterations, so cost is roughly linear in work done), wall-clock time, captured
output, loop iterations, recursion depth and tool calls. Exceeding one raises
`SandboxLimitError` with the limit that fired.

## Tools

A tool is any Python callable you expose to guest code; `await`ing it suspends
the program and awaits the real coroutine:

```python
async def fetch(url: str) -> str:
    return f"<!doctype html><title>{url}</title>"

sandbox = Sandbox(tools={"fetch": fetch})
await sandbox.run("page = await fetch('https://example.com')\npage")
```

Tool results come back as ordinary guest values; host objects are converted on
the way in and out. Failures inside a tool surface as catchable guest
exceptions.

## Persistent sessions

A `Sandbox` starts every `run` with a fresh namespace. A `Session` keeps one
interpreter and one environment alive instead, so names survive between calls —
the model that wrote `rows = await read(...)` in one call still has `rows` in the
next:

```python
from ctx.code.tools.repl.sandbox import Limits, Sandbox, Session

session = Session(Sandbox(tools={"search": search}))
await session.run("rows = [1, 2, 3]")
await session.run("len(rows)")            # 3
session.names()                           # ['rows']
await session.run("undefined")            # raises; `rows` is still there
session.reset()                           # ['rows']
```

Per-run budgets keep their meaning: steps, tool calls, the deadline, printed
output and the last value all reset at the start of each call, exactly as
`Sandbox.run` starts a fresh interpreter. The namespace itself is the thing that
persists, and is never pruned by default: names stay live until `del`, `reset` or
a targeted cell deletion. An explicit `max_namespace_bytes` on `Session` opts into
a budget, and anything it drops is reported in `session.evicted`.

`session.cells()` records one `Cell` per call (code, status, the names it added
and changed, a value preview, printed output), and `session.history()` renders
them as one line each. Named cells (`session.run(code, cell_name="load_rows")`)
can be re-run or edited with `session.run_cell(...)` and removed with
`session.delete_cell(...)`; `session.provenance()` maps each live name to the
cell that defined it, and `state()` inside the sandbox prints the full table.

`sandbox.state` turns a namespace into something a model can read:
`describe(name, value)` for one name, `describe_all` for the lot, `footer` for the
one-line `state: rows=1200 items · 5 names, 194 KB` summary a tool can append to
every result, and `table` for an aligned listing. Both never raise — hostile
`__repr__`, `__len__` and attribute access are contained, and no object is ever
iterated or materialised beyond a short sample.

## Errors

`sandbox.errors` exposes `SandboxSyntaxError`, `SandboxRuntimeError` and
`SandboxLimitError`. A guest `raise` carries the guest type name and message, so
callers can distinguish `ZeroDivisionError` from a tool failure without parsing
text.

## Layout

| File | Bytes | Role |
| --- | --- | --- |
| `interp.py` | ~50 KB | evaluator, objects, attributes, calls |
| `builtins.py` | ~16 KB | guest builtins |
| `parsing.py` | ~13 KB | `ast` to IR mapping and refusal checks |
| `modules.py` | ~6 KB | module allowlist |
| `__init__.py` | ~7 KB | `Sandbox`, `Limits`, driver, `run`/`run_sync` |
| `session.py` | ~13 KB | `Session`: one namespace across calls, cells, budget |
| `state.py` | ~17 KB | `describe`/`footer`/`table`: a namespace a model can read |
| `errors.py` | ~2.5 KB | error types |

Around 124 KB of source in total. Tests live in `tests/` and run with
`python -m pytest` from this directory.
