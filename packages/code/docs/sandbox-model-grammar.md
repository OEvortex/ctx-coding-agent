# Writing Python for the `run_python` VM

`run_python` executes a program with real CPython in a persistent kernel process. Any
standard-library or installed third-party module works, including `os`, `subprocess`,
`socket` and `open()`. The host's session tools are exposed as async functions and under
a `tools.<name>` namespace.

## The contract

- A program is normal Python; the value of its **last expression** is returned. `None`
  if it ends on a statement. `_` holds the previous result.
- Top-level `await` works: `text = await read(path="a.py")` (also
  `await tools.read(path="a.py")`).
- Tool calls go through the same validation and permission gate as direct tool calls. A
  tool that would prompt the user is refused inside the script — call it directly.
- `tools` must be called statically as `tools.<path>(...)`; aliasing, subscripting or
  passing `tools` as a value is rejected before the program runs.
- `print(...)` is captured for the trace and the returned body; `text(value)` does the
  same. `image(ref)`, `exit()`, `store(key, value)` / `load(key)` round out the helpers.
- Names persist across calls until `del`, `reset(...)`, targeted reset, or a failed cell
  (which rolls the namespace back to before the run).
- Optional first line: `# @options: {"timeout_s": 30, "max_output_chars": 8000}`.
- `state()` prints every live name with type, shape, size, preview and cell provenance;
  `find_tool(...)` / `api(...)` / `search(...)` search the tool catalog.

## Discovery helpers

```python
api("read")                 # one tool's signature and description
api("slack")                # a namespace's tools
api({"query": "post message"})
search("read")              # ranked catalog matches
find_tool()                 # the whole catalog
ALL_TOOLS                   # [{name, description}, ...]
```

## Errors

Program failures return the Python traceback with the cell's source lines and carets,
for example:

```
Traceback (most recent call last):
  File "<cell:c1>", line 3, in <module>
    b["missing"]
     ~^^^^^^^^^^^
KeyError: 'missing'
```

A timeout or a stop request interrupts the running kernel cell and keeps its printed
output. A kernel that does not respond is killed and respawned, which resets the
namespace; the result says so.
