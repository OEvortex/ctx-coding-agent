# ctx-index

The skeleton engine behind vx's `index` tool, usable on its own:


A file's shape without its contents: every type, function and constant it defines, the line span
its body occupies, and a compressed signature. An agent that would spend 3,000 tokens reading a
whole file spends 269 on its skeleton — or 25 on the one definition it asked for.

```
$ ctxindex packages/code/src/ctx/code/app.py --depth 1 | head -6
packages/code/src/ctx/code/app.py · 3785 lines
  c 158-3784 VxApp  (_CommandBase)
    fa 369-417 run
    fa 419-442 _startup
    fa 515-603 _init_runtime
```

## Install and run

```
ctxindex <paths> [flags]
uv run --project .lab/ctxindex python -m ctxindex.bench <dir> [--ext .py] [--engine ast|tree-sitter]
```

**Output shape.** `<tag> <start>-<end> <name>  <signature>` — the tag is one letter (`c` class,
`f` def, `fa` async def, `n` fn, `m` method, `k` const, `v` var, `e` enum, `s` struct, `i` impl,
`t` trait, `I` interface, `h` heading, …), nesting is indentation, and the signature keeps parameter
names, types and the return type while dropping the keyword, the repeated name, `self` and
`-> None`. `--format lean` also drops parameter types; `--format verbose` restores the original
`class VxApp @ L158-3784  class VxApp(_CommandBase)`.

**Views** — the reason to have this at all:

| flag | answers | example |
|---|---|---|
| *(none)* | what is in this file | `ctxindex app.py` |
| `--budget 400` | the most valuable items that fit in 400 tokens, plus what was left out | `… +149 items (2790 tokens) — narrow with --focus or raise --budget` |
| `--focus MOUSE` | where is the definition matching a name (regex, case-insensitive), with ancestors | `fa 815-845 _genui_mouse` |
| `--at 816` | the body of the item containing a line, numbered | `fa _genui_mouse @ L815-845` + 25 lines |
| `--window 815-845` | any line range | numbered source |
| `--metrics` / `--json` | token and item counts per file / the same rows as JSON | |

`--focus` + `--at` is the whole workflow in two calls: 25 tokens to find it, ~350 to read it.

## Coverage

- **Python** — CPython's own `ast`: classes, functions (nested included), module constants and
  annotated class fields. Exact, no dependency, no grammar drift.
- **17 other languages** — tree-sitter grammars from `tree-sitter-language-pack`: TS/TSX, JS,
  Rust, Go, Java, C/C++, C#, Ruby, PHP, Kotlin, Swift, Lua, Zig, Bash, Markdown.
  `ctxindex/specs.py` is one table per language of which node types are items, which field holds
  the name, which holds the body, plus the wrappers to descend through (`export`, decorators,
  attributes, `impl`/`declaration_list`, Go receivers, Rust trait impls, Ruby DSL blocks, JS test
  wrappers).
- **Fallbacks** — a file that does not parse degrades to a line-based indentation outline.
  Nothing ever raises: `.cs`, `.tsx` and C++-hedged `.h` files all have real grammars now.

## Measured

`packages/` of this repo: 508 Python files, 5.1 MB. Numbers are medians of alternating runs on a
shared laptop, so treat them as ratios.

| | before the swarm | after |
|---|---|---|
| cold process (interpreter + import + first parse) | 47–49 ms | **24–38 ms** (grammar import is lazy) |
| in-process index, 508 files (A/B, same session) | 1,517 ms | **1,401 ms** |
| CLI over the corpus, fresh process | 1.96 s | **0.78 s** (~2.5x, process pool) |
| items found | 9,540 | **12,865** (constants and class fields included) |
| skeleton tokens, whole corpus | 218,807 | **137,005** (−37%) |
| skeleton vs source | 82.8% saved | **89.2% saved**, 269 tokens/file |
| one 3,785-line file | 11,438 B skeleton, ~140 ms | **7.0 KB skeleton, ~121 ms** |
| peak RSS | 46–50 MB | **43 MB** (19 MB after import) |
| tracemalloc peak while indexing | 13.4 MB | 13.4 MB (`ast` path) |

**Task-level check** — 12 real questions against this repo's files, each answered by a regex
found only in the right body:

| strategy | tokens | answered |
|---|---|---|
| read the whole file | 115,772 | 12/12 |
| skeleton + one 25-line window (2 calls) | 11,251 | 12/12 |
| `--focus` only (one call, names and spans) | 789 | 8/12 |
| `--focus` + `--at` (2 calls) | 3,433 | 12/12 |

Losslessness: the terse text parses back to the exact item tree — `(kind, name, start, end)` for
every item — on all 1,749 files of this repo plus the `maki` and `rtk` checkouts (0 mismatches).
Non-Python: 9,137 files across 15 repos, 0 crashes, 0 span violations; item counts went from
114,529 to 183,356 as the broken specs came back.

## How the four axes landed

- **Format** (Subagent 9): the old line restated itself — `class Env @ L41-93  class Env`. Tags,
  a bare span, and a signature that drops what the line already says cut 37% of the tokens with no
  information loss, verified by a round-trip parser.
- **Speed** (Subagent 10): lazy grammar import (−18/−24 ms of cold start), `os.scandir` instead of
  `rglob`, and a ≤6-process pool for 24+ files (`CTXINDEX_JOBS` overrides). The pool is the only
  thing that moves directory wall clock; a parse holds the GIL, so threads do nothing. It also
  proved tree-sitter's Python grammar is no faster than `ast` — engine switching buys nothing.
- **Retrieval** (Subagent 11): `--budget`, `--focus`, `--at`, `--window`. Budget never overruns
  (4,416 file×budget pairs checked, including `--budget 1`), and a focused answer costs 46 tokens
  on average against 12.8k for the file.
- **Grammars** (Subagent 12): `.cs` silently used the JavaScript outline (the grammar is `csharp`,
  not `c_sharp`), `.tsx` parsed with a grammar that has no JSX, C++ headers were read as C.
  Fixed, with per-language tests.

## Files

- `ctxindex/skeleton.py` — `Item`/`Skeleton`, `index_source`, the terse formatter, `parse_terse`
- `ctxindex/specs.py` — per-language node tables
- `ctxindex/retrieve.py` — budget, focus, `--at`, window views
- `ctxindex/cli.py` — flags, file scan, process pool
- `ctxindex/bench.py` — cold start, throughput, memory, token simulation, single-call cost
- `tests/` — 67 tests (core, retrieval views, per-language fixtures)

`estimate_tokens` is bytes/4; quote token numbers as ratios, not exact counts.

## Known limits

- Kinds are per-grammar rather than normalised (`fn` vs `func` vs `fun`), matching each community.
- Lua's `M.foo = function()` and PHP's `if (!function_exists(...))` wrappers are not itemised;
  macro-heavy C++ headers (`GTEST_API_ class X`) can still name the macro instead.
- Names truncate at 60 chars and signatures at 96.
- Item windows assume the answer lives inside the definition; a question about module-level wiring
  needs `--window` or the whole file.
