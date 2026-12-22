# ctx-sandbox

A pure-Python, dependency-free reimplementation of [Monty](https://github.com/pydantic/monty), pydantic's secure
Python sandbox for LLM-written code.

Monty is a Rust interpreter for a deliberate subset of Python 3.15: it runs untrusted snippets without giving them a
filesystem, an environment, a network, or an import system, and it reaches the host only through the functions the
host passes in. `ctx-sandbox` mirrors that public API (`Monty`, `MontySession`, `feed_run`, the exception hierarchy,
the snapshot types, the print collectors) on top of a from-scratch Python implementation: no runtime dependencies
beyond the standard library the code runs on, and no route from a snippet to that standard library except the curated
modules below.

```python
from sandbox import Monty

code = """
kcal = nutrition('chocolate bar')['kcal']
hours = kcal * 4184 / (bulb_watts * 3600)
print(f'a chocolate bar powers a {bulb_watts} W bulb for {hours:.1f} hours')
"""

with Monty() as pool:
    with pool.checkout() as session:
        session.feed_run(
            code,
            inputs={'bulb_watts': 10},
            external_lookup={'nutrition': lambda food: {'kcal': 230}},
        )
        #> a chocolate bar powers a 10 W bulb for 26.7 hours
```

## Status

Phase P0 (public contract), P1 (language core) and P2 (the reimplemented standard library) are implemented:
statements, expressions, functions and closures, generators, classes with `super()` and `@dataclass`, `match`,
exception tracebacks, f-strings, `with`, `eval`/`exec`, and an importable standard library.

Every module the reference implements is reachable except the five `rt/stdlib` lists as unsupported with a reason
(`annotationlib`, `gc`, `pydantic`, `_markupbase`, `html.parser`):

| Group | Modules |
| --- | --- |
| numbers | `math`, `statistics`, `decimal`, `random` |
| text | `re`, `string`, `textwrap`, `unicodedata`, `html`, `keyword`, `difflib`, `fnmatch`, `shlex`, `quopri`, `colorsys`, `this` |
| data | `json`, `csv`, `tomllib`, `base64`, `binascii`, `hashlib` |
| containers | `itertools`, `functools`, `collections`, `heapq`, `bisect`, `copy`, `operator` |
| time | `datetime`, `time`, `errno`, `stat`, `token`, `types`, `ast`, `sys` |
| platform | `io`, `_io`, `os.path`/`posixpath`, `typing`, `os`, `pathlib`, `asyncio` |

The host computes whatever is pure computation (so results are CPython's own), while anything that would need the
real machine is closed off: `os` filesystem calls, `pathlib` and `io.open` raise `NotImplementedError` naming phase P3
(virtual mounts), and `asyncio` names phase P4.

Host-function pause/resume is live: `feed_start` parks a feed at a host call or an undefined name, `resume`
answers it, and `dump` / `load_session` / `load_snapshot` replay a session or a suspension into a fresh one.
What remains — mounts and the virtual filesystem, resource-limit enforcement, async and type checking — raises
`NotImplementedError` naming the phase that covers it, in line with `docs/limitations/` in the Monty repository.

### What a dump is here

The reference serialises its worker's heap. A paused tree-walker is a parked thread and cannot be serialised, so a
sandbox dump is a **journal**: the feed sources, their inputs and every host answer already given. Restoring replays
that journal and stops on the recorded park, which is faithful because the sandbox is deterministic between host
calls — and restoring costs one replay of the feed's host calls rather than a heap load, growing with the session's
feed history instead of its live objects. Nothing host-side repeats: the journal answers before any callable runs.
Because the dump is JSON, a suspension holding a value JSON cannot carry — `bytes` in flight, say — refuses to dump
with `RuntimeError: cannot dump the session: …` and stays resumable in place.

## Behaviour notes

Everything the subset implements is meant to behave like CPython 3.15, and a differential harness run against CPython
pins that for expressions, classes, generators, `match`, exceptions and formatting. Where it deliberately does not,
the divergence is one the reference documents own, and `tests/test_divergences.py` pins each of them:

- **Augmented assignment is binary arithmetic**, with no in-place dunders (`docs/limitations/classes.md`), so
  `a += b` rebinds rather than mutating through `__iadd__`.
- **Method argument errors omit the class qualifier**: `__init__() missing 1 required positional argument: 'a'`
  (`classes.md`).
- **`assert` failures carry pytest-style messages**: `assert 2 == 5`, not an empty `AssertionError`
  (`assert.md`).
- **Default `repr` uses the bare class name**, `<Foo object at 0x..>`, and a bound method prints as `<bound method>`
  while `type(obj.method)` is `function` (`classes.md`).
- **`__dict__`, `__globals__`, `__code__` and `__subclasses__` are unreachable**, on instances and type objects alike;
  `__bases__` and `__mro__` are readable but only ever expose sandbox classes.
- **User-defined exception classes are refused** (`TypeError`, `exceptions.md`) because the exception set is fixed.
- **`compile`, `globals`, `__import__`, `vars`, `dir`, `input` and `breakpoint` do not exist** (`language.md`);
  `eval` and `exec` do, over the caller's namespaces (`eval_exec.md`).
- **Generators have no `close`, `throw` or `gi_*` attributes** (`generators.md`).
- **`__exit__` always receives `None`** as its traceback argument (`with.md`).

Module answers differ from the reference in two places: `this.s` is the decoded text rather than CPython's rot13
source, and `tomllib` reports `ValueError` where the reference reports `TOMLDecodeError`.
`sys.modules` is also a snapshot taken when `sys` is first imported, where the reference rebuilds it on every read.
`io`'s streams, `typing`'s markers and the `sys` snapshots are the port's own values, so nothing host-side is
reachable through them, but `typing` only records spellings (`typing.List[int]`, `int | None`) until phase P4 brings
the annotation machinery.

## Package layout

| Path | Contents |
| --- | --- |
| `src/sandbox/errors.py` | exception hierarchy, `Frame`, `SourceRange` |
| `src/sandbox/api.py` | `Monty`, `MontySession`, `MontyComplete` |
| `src/sandbox/parser/` | source → own IR (`ir.py`) and scope analysis (`scope.py`) |
| `src/sandbox/rt/` | the evaluator: frames, operators, classes, generators, builtins, formatting, suspension |
| `src/sandbox/rt/stdlib/` | the importable modules, one builder per module, over a shared facade |
| `NOTICE` | the PSF licence covering the `decimal`, `random` and `statistics` ports |
| `src/sandbox/snapshots.py` | serializable pause state |
| `src/sandbox/streams.py` | `CollectString` / `CollectStreams` |

The evaluator is a tree-walking interpreter over `sandbox.parser.ir.Node`, with explicit `Frame`/`Scope` objects so a
bytecode backend can replace the walker without touching the public API.

## Licence

`ctx-sandbox` is Apache-2.0 (see the repository's `LICENSE`), with one exception: the `math`,
`decimal`, `random` and `statistics` seam in `src/sandbox/rt/stdlib/maths.py` ports algorithm
bodies from CPython 3.14's `Lib/_pydecimal.py`, `Lib/random.py` and `Lib/statistics.py`, so those
sections carry the PSF License Version 2. [NOTICE](NOTICE) names every file with CPython-derived
code, the CPython version it came from and where the PSF licence text lives.
