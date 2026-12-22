# ctx-sandbox

A pure-Python, dependency-free Python sandbox for LLM-written code, built on a from-scratch
tree-walking interpreter with Monty's public API (`Monty`, `MontySession`, `feed_run`, the
exception hierarchy, snapshots and the print collectors).

The interpreter is its own: source is parsed with the stdlib `ast` module only as a reader, then
translated into the sandbox's own IR and evaluated by `rt/interpreter.py`. Snippets get no
filesystem, environment, network or host import system, and they reach the host only through the
functions the host passes in.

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

## Standard library

Pure-computation modules are imported from the host CPython and wrapped for the sandbox (types
become `NativeClass`, callables `NativeFunction`), so results and error messages are CPython's own:

| Group | Modules |
| --- | --- |
| numbers | `math`, `statistics`, `decimal`, `random` |
| text | `re`, `string`, `textwrap`, `unicodedata`, `html` (with `html.entities`, `html.parser`), `keyword`, `difflib`, `fnmatch`, `shlex`, `quopri`, `colorsys`, `this` |
| data | `json`, `csv`, `tomllib`, `base64`, `binascii`, `hashlib` |
| containers | `itertools`, `functools`, `collections`, `heapq`, `bisect`, `copy`, `operator` |
| time | `datetime`, `time`, `errno`, `stat`, `token`, `types`, `ast` |

Modules that touch the machine or the sandbox's own identity stay sandbox-native: `sys`
(sandbox identity, no host machine), `io`/`_io` (in-memory streams over the virtual filesystem),
`typing`, `annotationlib`, `builtins`, `asyncio` and `gc`. `dataclasses` is implemented by the
interpreter (`rt/dataclass.py`).

Blocked by default (the import gate raises `ModuleNotFoundError`): `os`, `os.path`, `posixpath`,
`pathlib`, `importlib`, `subprocess`, `socket`, `ssl`, `ctypes`, `multiprocessing`, `threading` and
`__future__`. `rt/stdlib/__init__.py` holds the allowlist (`HOST_MODULES`), the opt-in machine list
(`UNSAFE_HOST_MODULES`) and the blocklist (`BLOCKED`).

Machine-facing modules are available only when a session opts in:

```python
with Monty() as pool, pool.checkout(allow_host_modules=True) as session:
    session.feed_run("import os\nos.getcwd()")
```

`allow_host_modules=True` opens `os`, `os.path`/`posixpath` and `pathlib` (and teaches the type
checker about them); process/network modules stay closed.

Because host classes now cross into snippets, host-object interop is partial: operations that call
back into sandbox values from C (for example `collections.defaultdict(sandbox_callable)` or
`copy.deepcopy(sandbox_instance)`) raise instead of working, and `repr(type(x))` follows CPython's
qualified-class spelling.

## Runtime features

- Host-function pause/resume: `feed_start` parks a feed at a host call or undefined name,
  `resume` answers it, and `dump` / `load_session` / `load_snapshot` replay a session or a
  suspension into a fresh one.
- A dump is a **journal** of feed sources, inputs and host answers; restoring replays it and stops
  on the recorded park, because the sandbox is deterministic between host calls.
- Resource-limit enforcement, virtual filesystem mounts and asynchronous host futures are stubbed
  with `NotImplementedError`.

## Package layout

| Path | Contents |
| --- | --- |
| `src/sandbox/errors.py` | exception hierarchy, `Frame`, `SourceRange` |
| `src/sandbox/api.py` | `Monty`, `MontySession`, `MontyComplete` |
| `src/sandbox/parser/` | source → own IR (`ir.py`) and scope analysis (`scope.py`) |
| `src/sandbox/rt/` | the evaluator: frames, operators, classes, generators, builtins, formatting, suspension |
| `src/sandbox/rt/stdlib/` | the importable modules: `__init__.py` host allowlist, `builtin_mods.py` sandbox-native `sys`/`io`/`typing`/`annotationlib`, `aio.py` async scheduler |
| `src/sandbox/snapshots.py` | serializable pause state |
| `src/sandbox/streams.py` | `CollectString` / `CollectStreams` |

## Licence

`ctx-sandbox` is Apache-2.0 (see the repository's `LICENSE`). Host standard-library modules
imported at runtime remain under the PSF License Version 2; see [NOTICE](NOTICE).
