# This sandbox vs pydantic-monty 1.7.0

Measured, not asserted: every row below comes from running the same program through both
engines on this machine (`pydantic_monty` 1.7.0 in a scratch venv, `packages/sandbox` in
this repo), or from reading the installed package's public API.

## Language surface

| feature | sandbox | monty 1.7.0 |
| --- | --- | --- |
| `match` / `case` | **supported** | **supported** |
| `global`, `nonlocal` | **supported** | **supported** |
| `del` on names, attributes and items | **supported** | refused |
| `yield` / `yield from` generators | **supported** | refused |
| `except*` / exception groups | **supported** | refused |
| positional-only `def f(a, /)` | refused | **supported** |
| `type X = int` aliases | refused | refused |
| `@property`, `@classmethod`, `@staticmethod` | **supported** | refused (`method decorators`) |
| `super()` | **supported** | refused (`NameError: super`) |
| nested class bodies (`class A: class B`) | **supported** | refused (`class bodies containing …`) |
| `async def` + `await` on a host coroutine | **supported** | needs Monty's own external-future protocol |
| dunder access (`obj.__class__`) | refused | refused |
| classes, inheritance, dunders, closures, decorators | supported | supported |
| f-strings (nested, conversion, spec) | supported | supported |
| walrus, genexps, comprehensions, slices, starred calls, dict unpack | supported | supported |
| `try`/`except`/`else`/`finally`, `with`, `assert`, `raise` | supported | supported |
| `type(x).__name__` | refused (use `type(x).name`) | supported |
| `dataclasses` | absent | supported |

Re-measured after match, generators, `del`, `global`/`nonlocal` and `except*` landed:
the engines now agree on far more of the corpus, and the remaining differences are
`@property`/`super()`/nested class bodies (this sandbox), `dataclasses`/`os`/`sys`/`typing`
and positional-only parameters (monty), and `__class__` (refused by both).

## Modules

| module | sandbox | monty |
| --- | --- | --- |
| `json`, `re`, `math`, `datetime`, `collections`, `itertools`, `statistics`, `hashlib`, `decimal`, `random`, `base64`, `time`, `functools`, `asyncio` | yes | yes |
| `textwrap`, `pprint`, `html`, `html.entities`, `email.utils` | **yes** | absent |
| `os`, `sys`, `typing` | absent | **yes** |
| `dataclasses` | absent | **yes** |
| `io`, `subprocess`, `pathlib` | absent | absent (`pathlib` only with a mount) |
| `open()` | absent | **yes**, inside a policy |

## Platform capability

| capability | sandbox | monty 1.7.0 |
| --- | --- | --- |
| isolation boundary | in-process interpreter; no host objects, allowlisted members only | **subprocess worker pool** (process boundary) |
| asynchronous host calls | `await tool(...)` on the caller's event loop, plain coroutines | `external_lookup` / `ExternalFuture` protocol, `AsyncMonty` |
| pause and resume mid-program | no | **`feed_start` → `FunctionSnapshot` with `resume()`, `dump()`** |
| serializable session state | no | **`dump()` / `load_session` / `load_snapshot`** |
| static type checking of guest code | no | **`type_check=True` → `MontyTypingError` with mypy-style diagnostics** |
| virtual filesystem | no (no `open`, no `pathlib`) | **`OSAccess` + `MemoryFile` / `CallbackFile`, read and write** |
| host directory mounts | no | **`MountDir(host_path=…, virtual_path=…, mode=…)`** |
| remote execution | no | `AsyncMontyRemote`, `AsyncMontyWebsocket` |
| limits | steps, seconds, output bytes, tool calls, recursion depth, sleep cap | `max_feed_duration_secs`, `max_turn_duration_secs`, `max_memory`, `max_recursion_depth`, `max_suspensions`, `max_total_sleep_secs` |
| telemetry | no | `instrument_telemetry` |
| runtime dependencies | none | Rust extension (prebuilt wheels) |
| size on disk | **98 KB of `.py`** | 11.4 MB (11.1 MB `_monty.so`) |

## Speed (median of 5, same workload)

| program | sandbox | monty |
| --- | --- | --- |
| empty program | **0.08 ms** | 0.21 ms |
| regex over 9 KB | **0.60 ms** | 1.39 ms |
| string/f-string loop, 500 iterations | 5.5 ms | **1.09 ms** |
| arithmetic loop, 2000 iterations | 11.2 ms | **0.61 ms** |
| `fib(15)` | 29.2 ms | **1.06 ms** |

Work the host does (regex, JSON, hashing, string ops) is at parity or faster because
there is no FFI hop. Work the interpreter does (loops, calls, arithmetic) is 5–27× slower
than the Rust engine.

## If the gaps matter, in cost order

| gap | rough cost | note |
| --- | --- | --- |
| `type(x).__name__` | minutes | alias on the type object |
| `global` / `nonlocal` | small | one flag per function frame |
| positional-only parameters | trivial | accept and ignore the marker |
| `enumerate`-style keyword coverage | small | mostly done |
| `match` statements | largest single feature | pattern compilation plus a binder |
| `dataclasses` | moderate | needs annotation capture on class bodies |
| snapshots (pause/resume/dump) | large | the interpreter is a generator chain, so suspension points exist; serializing one does not |
| type checking | out of scope | needs a grader |
| virtual filesystem / mounts | deliberate omission | a guest with `open` can read the host; add only behind an explicit policy object |

The two designs answer different questions. Monty is a process-isolated Rust runtime with
a rich host protocol and a resumable execution model. This package is a 98 KB pure-Python
interpreter whose whole security story is "the guest never touches the host", sized to be
read end to end and to run anywhere Python does.
