# The `run_python` VM

`run_python` runs a program as real Python in a long-lived CPython kernel process. There
is no capability allowlist: modules, the filesystem, network and subprocesses work
normally. The kernel is the boundary, and the host keeps its own actions — session tools
— behind the same permission gate as a direct call.

```
model ──run_python──▶ host tool ──JSON frames──▶ CPython kernel
                         ▲                          │
                         └──── tool_call / reply ───┘
```

## What the host owns

- **One kernel per conversation**, started asynchronously when the tool is wired so the
  first program does not pay process startup.
- **The namespace and notebook view**: names, functions, classes and imports persist in
  the kernel's `__main__` namespace across calls. Every call is recorded as a cell with
  provenance, so `state()` and the result footer show what is live and which cell
  defined it.
- **Named cells**: `cell="load_rows"` registers the source; `run_cell="load_rows"`
  re-runs or edits it; `delete_cell="load_rows"` drops it and the names it defined.
- **Tool bindings**: every session tool is an async function in the program
  (`text = await read(path='a.py')`) and under `tools.read(...)`. Calls cross to the
  host, run through pydantic validation and the permission gate, and are traced in the
  live `RunTrace`. A tool that would prompt the user is refused inside the script.
- **Discovery**: `api(...)`, `find_tool(...)`, `tool_search(...)`, `search(...)`,
  `ALL_TOOLS`, `describeTool(...)` and `describeNamespace(...)` list signatures from the
  live catalog without loading them into the chat.

## Program surface

- Top-level `await` and `return`; the last expression's value is the result, and `_`
  holds it for the next call.
- `print(...)` streams into the live trace and is returned (head + tail when long).
- `text(value)`, `image(ref)` (attached to the tool result), `exit()` (ends the cell
  successfully), `store(key, value)` / `load(key)` (JSON store persisted across calls;
  256 KiB per value, 1 MiB total).
- `state()` / `vars()` / `dir()` / `whos()` print the bounded `name kind type shape size
  preview cell` table; `reset(...)` drops names.
- An optional first line sets per-call budgets:
  `# @options: {"timeout_s": 30, "max_output_chars": 8000}`.
- Real tracebacks with line numbers and source, including frames into older cells.
  A failed or interrupted cell rolls the namespace back to its state before the run.

## Budgets

| Budget | Default | Notes |
| --- | --- | --- |
| `timeout_s` (or `timeout_ms`) | 300 s | Wall clock; interrupts the kernel; a hard block respawns it |
| `max_tool_calls` | 40 | Host tool calls; exceeding it fails with a per-tool histogram |
| `max_output_chars` | 40 000 | Result body, head + tail with an omission marker |
| `memory_limit_mb` | unset | `RLIMIT_AS` ceiling where the platform supports it |

`structured=True` returns the last value as JSON on the tool result as well. Tool calls
can run concurrently; `run_python` itself is one program at a time per session.

## Sessions

`Session.save()` snapshots picklable bindings (16 MiB per value) plus the store;
`restore()` brings them back, `unload(names)` drops bindings and `trim(max_names)` drops
the largest values first. Session tools are added to a session's tool result via
`packages/code/src/ctx/code/tools/repl/vm/session.py`.
