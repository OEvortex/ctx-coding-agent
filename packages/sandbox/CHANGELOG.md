# Changelog

All notable changes to `ctx-sandbox` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Async generators: `async def` with `yield` returns an async generator object;
  `async for` (including `else`, `break` and `continue`), `async with`, async
  comprehensions, and `aiter`/`anext` builtins. `async for` also consumes host
  async iterables. Generator methods defined in class bodies are now recognised
  as generators.
- **A running program can be stopped, and no longer freezes the host** — the
  interpreter now breathes (`BREATH`) every few thousand statements, yielding to
  the event loop so a pure-compute program no longer blocks repaints, keystrokes
  or a stop request. `Sandbox.abort` is checked with the step budget, and
  `Session.stop()` sets it, so `run_python` can be aborted cooperatively from
  another thread instead of waiting out its clock. Synchronous drives
  (`eval_now`/`drive_once`) mark themselves inline and never carry a breath.

## [0.2.0]

### Added
- `Sandbox`: a reusable sandbox holding tools, limits (`Limits`) and an import
  allowlist, with `run(code, *, inputs=)` and `run_sync(code, *, inputs=)`.
- Module-level `run()` and `run_sync()` convenience wrappers.
- `Limits` dataclass: `seconds`, `max_steps`, `max_tool_calls`, `max_output`,
  `max_depth`, `max_sleep` — every budget is enforced and exceeding one raises
  `SandboxLimitError` (wall time → `SandboxTimeout`).
- Tool support: host callables exposed to guest code; `await tool(...)` suspends
  the guest and awaits the real coroutine on the caller's event loop.
- `interp.py`: suspending tree-walking evaluator over tuple IR (generators,
  `await`, classes with inheritance/`super()`/descriptors, f-strings,
  comprehensions, `try`/`except`/`finally`/`with`, closures, `*args`/`**kwargs`).
- `parsing.py`: CPython `ast` source → IR mapping with parse-time refusals
  (`match`, `global`/`nonlocal`, `yield`/generators, `async for`/`async with`,
  `except*`, relative imports, `del`, type aliases, positional-only params).
- `modules.py`: attribute-by-attribute import allowlist
  (`math`, `json`, `re`, `datetime`, `decimal`, `collections`, `itertools`,
  `string`, `random`, `hashlib`, `base64`, `statistics`, `textwrap`, `pprint`,
  `time`, `html`, `email.utils`, `functools`, `asyncio`).
- `builtins.py`: guest builtins, including callback builtins (`sorted(key=…)`,
  `min(key=…)`, `super()`) that run as generators and see `await` inside.
- `errors.py`: `SandboxError`, `SandboxSyntaxError`, `SandboxRuntimeError`,
  `SandboxLimitError`, `SandboxTimeout`, `SyntaxIssue`, `Raised`, `Frame`.
- New test suite (`tests/test_sandbox.py`) and `docs/`.
- pytest configuration (`testpaths = ["tests"]`) in `pyproject.toml`.

### Changed
- Rewrote the sandbox from the Monty-compatible, sync, pool-based API
  (`Monty`, `MontySession`, `feed_run`, snapshots, session dump/load/resume)
  to the async-first, single-snippet `Sandbox`/`run`/`run_sync` API.
- Version bumped `0.1.0` → `0.2.0`.
- `pyproject.toml`: description is now
  "A dependency-free, async, agent-friendly Python sandbox interpreter."; the
  `authors`, `homepage` and `repository` fields were dropped.

### Removed
- `api.py` (`Monty`, `MontySession`, `MontyComplete`), `checking/`, `parser/`,
  `rt/` (the whole runtime tree), `snapshots.py`, `streams.py`, `limits.py`,
  `convert.py` and the old test suite.
- The Monty exception hierarchy (`MontyError`, `MontySyntaxError`,
  `MontyRuntimeError`, `MontyTypingError`, `MontyConversionError`,
  `MontyConfigurationError`, `MontyCrashedError`, `MontyDisconnectError`,
  `MontyConnectError`, `MontyRefusedError`, `MontyShutdown`, `SourceRange`,
  `TracebackEntry`) and the `display(format=…)` rendering.
- Virtual filesystem mounts (`MountDir`), `io`/`_io` streams, host-module
  opt-in (`allow_host_modules`), `NOT_HANDLED`, `OsHandler`, `ResourceLimits`,
  `CollectStreams`/`CollectString` and remote-transport errors.
- The old public surface re-exported from `__init__.py` (`NOT_HANDLED`,
  `MountDir`, `OsHandler`, `ExcType`, `Monty`, `MontySession`, snapshots,
  stream collectors, resource limits).

## [0.1.0]
- Initial release: Monty-compatible, sync, pool-based Python sandbox with a
  tree-walking interpreter over its own IR, `Monty`/`MontySession`/`feed_run`,
  snapshot/session suspension and resumption, virtual filesystem mounts and the
  full Monty exception hierarchy.
