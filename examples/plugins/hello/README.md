# hello — the worked example plugin

A complete, loadable plugin for the ctx plugin system. It demonstrates the whole
authoring surface on one small package:

- `ctx.plugin.json` — the manifest discovery reads;
- `plugin.py` — the entry module, exporting `PLUGIN`;
- a validated `config` (pydantic), a `ctx.hello` service, a tool, a slash
  command, and an event listener;
- teardown registered with `ctx.effect`, so disabling the plugin removes
  exactly what it added;
- tests that use the same harness the app uses.

## Layout

```
examples/plugins/hello/
├── ctx.plugin.json
├── plugin.py
├── README.md
└── tests/test_plugin.py
```

## Scaffold a fresh one

`ctx plugin new` writes the same folder structure and a starter plugin:

```bash
ctx plugin new ~/.ctx/plugins/goodbye --name goodbye --description "Say goodbye"
```

## Check it

Validates the manifest, entry module, that it imports, and its ctx requirement:

```bash
ctx plugin check examples/plugins/hello
```

## Test it

Mount the plugin on its own with its services pre-provided (same path as
`ctx plugin test`):

```bash
ctx plugin test examples/plugins/hello
# or, run the example's own pytest suite:
uv run pytest examples/plugins/hello/tests/test_plugin.py
```

## Install it

`dir:` installs a local folder into the profile's plugin root; `git:` and
`pypi:` sources work the same way:

```bash
ctx plugin install dir:"$PWD/examples/plugins/hello"
```

## Toggle it

```bash
ctx plugin list            # on/off state, version, source
ctx plugin off hello       # keep it installed, leave it out of the composition
ctx plugin on hello        # bring it back
ctx plugin sources         # where each installed plugin came from
```

## Try the service, tool and command

Once installed, other plugins, the agent, and the human all see its parts:

```python
hello = ctx.require("hello")   # the service
hello.greet("ctx")             # -> "Hello, ctx!"
```

```text
/hello ctx                     # the slash command
```

The agent gets the `hello` tool. Its config is a pydantic model validated when
the plugin mounts; the tests show it being overridden:

```python
result = test_plugin(folder, config={"greeting": "Hi", "punctuation": "!!"})
```
