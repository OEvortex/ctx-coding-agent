# ctx-pymonty

A pure-Python, dependency-free reimplementation of [Monty](https://github.com/pydantic/monty), pydantic's secure
Python sandbox for LLM-written code.

Monty is a Rust interpreter for a deliberate subset of Python 3.15: it runs untrusted snippets without giving them a
filesystem, an environment, a network, or an import system, and it reaches the host only through the functions the
host passes in. `ctx-pymonty` mirrors that public API (`Monty`, `MontySession`, `feed_run`, the exception hierarchy,
the snapshot types, the print collectors) on top of a from-scratch Python implementation: no runtime dependencies, no
`exec`, no `eval`, no builtin `compile`.

```python
from pymonty import Monty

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

Phase P0 (public contract) and P1 (language core) are implemented: statements, expressions, functions and closures,
generators, classes with `super()` and `@dataclass`, `match`, exception tracebacks, f-strings and `with`.

Later phases — the reimplemented standard library, mounts and the virtual filesystem, host-function pause/resume,
resource-limit enforcement, async, and type checking — raise `NotImplementedError` naming the phase that covers them,
in line with `docs/limitations/` in the Monty repository.

## Package layout

| Path | Contents |
| --- | --- |
| `src/pymonty/errors.py` | exception hierarchy, `Frame`, `SourceRange` |
| `src/pymonty/api.py` | `Monty`, `MontySession`, `MontyComplete` |
| `src/pymonty/parser/` | source → own IR (`ir.py`) and scope analysis (`scope.py`) |
| `src/pymonty/rt/` | the evaluator: frames, operators, classes, generators, builtins, formatting |
| `src/pymonty/snapshots.py` | serializable pause state |
| `src/pymonty/streams.py` | `CollectString` / `CollectStreams` |

The evaluator is a tree-walking interpreter over `pymonty.parser.ir.Node`, with explicit `Frame`/`Scope` objects so a
bytecode backend can replace the walker without touching the public API.
