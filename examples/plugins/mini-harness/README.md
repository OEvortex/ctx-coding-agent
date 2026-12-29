# mini-harness — a whole replacement harness in one plugin row

The ctx harness is composed from service rows: the loop (`ctx.agentLoop`), the
turn engine (`ctx.turnEngine`), the tool executor (`ctx.toolExecutor`), the
permission gate (`ctx.permissions`), compaction, prompts, sessions, tools. A
later row that provides the same service key replaces it — no fork, no monkey
patching.

This plugin replaces the agent loop itself: it provides `ctx.agentLoop` with a
tiny chat engine that streams the provider's reply as the same event stream the
TUI already paints (`AgentStartEvent` → `TurnStartEvent` → `TextDeltaEvent`s →
`TextEndEvent` → `TurnEndEvent` → `AgentEndEvent`). The whole harness is 150
lines in `plugin.py`, and once installed the app runs it instead of
`ctx.agent.loop.Agent`.

## Layout

```
examples/plugins/mini-harness/
├── ctx.plugin.json
├── plugin.py
├── README.md
└── tests/test_plugin.py
```

## Install and use it

```bash
ctx plugin install dir:"$PWD/examples/plugins/mini-harness"
vx
```

The plugin is mounted after the `base` bundle's `agent-loop` row and writes the
same `agentLoop` key, so the service table's last provider wins. Delete the
stock `agent-loop` row instead if you want the composition to carry no engine
of its own:

```yaml
# profile patch, or `vx --patch my-patch.yml`
- remove:
    - agent-loop
- insert:
    - id: mini-harness
      name: mini-harness
```

## What it does

- `MiniEngine` implements the engine contract the runtime expects: `run(query,
  images=, cancel_event=, steer_event=)` yielding the TUI events, a `config`
  the runtime fills with the model's limits, and `steer()`/`interject()` for
  follow-up turns.
- Turns are a plain loop: call `provider.stream(session.messages,
  system_prompt=…)`, forward `TextPart`/`ThinkPart` as delta events, persist the
  `AssistantMessage`, and stop on `StreamDone`/`StreamError`/cancellation.
- It runs no tools and no compaction — the point is the seam, not feature parity.
  Copy `plugin.py` and add a tool loop if you want a real replacement.

## Check and test it

```bash
ctx plugin check examples/plugins/mini-harness
ctx plugin test examples/plugins/mini-harness
uv run pytest examples/plugins/mini-harness/tests/test_plugin.py
```
