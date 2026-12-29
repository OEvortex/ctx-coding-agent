# Tools

The built-in tools vx gives the model, from `DEFAULT_TOOLS` in `packages/code/src/ctx/code/tools/__init__.py`. `/tools` lists whatever is loaded: built-ins first, then tools contributed by extensions, agents and skills.

| Tool | What it does |
|---|---|
| `read` | Read files (with image support) and list directories |
| `apply_patch` | Edit files: replace / insert / create ops on exact text |
| `bash` | Run shell commands; a run outliving `wait_ms` continues as a job managed by `status`/`list`/`send_input`/`kill` actions |
| `web` | `mode="search"` queries the web; `mode="fetch"` reads a URL as markdown |
| `search` | Find text (`mode="content"`), filenames (`mode="files"`), or code structure (`mode="ast"`) — ripgrep, falling back through `git grep` to a Python walk, so it always answers |
| `index` | Show what a file or directory defines without reading it: types, functions and constants with line spans and compressed signatures; `focus` finds a definition by name, `at` prints the body of the item containing a line, `budget` caps the answer |
| `skill` | `action="load"` reads a skill's `SKILL.md` into context by name; `action="list"` names every loadable skill |
| `ask_user` | Stop mid-turn and ask the user 1-4 questions with options |
| `todo` | Publish the plan the sidebar draws |
| `run_python` | Run programs in one persistent sandbox namespace where the other tools are async functions; only the value returns, and each run streams into the shell page |
| `swarm` | Create and steer a swarm of parallel workers (see [swarm.md](swarm.md)) |
| `board` | Post to, read, or wait on the swarm's shared board |

## Parent-only tools

`swarm` and `board` are registered `parent_only` (`PARENT_ONLY` in `tools/__init__.py`): the top-level conversation gets them, but an agent vx dispatches does not, so helpers cannot start their own swarm or recurse. Swarm workers still get the ordinary coding tools.

Tools from extensions and agents (and skills that register tools) are added on top of this list at runtime; none of them are built in.

The argument grammar of each of these tools — the exact `args` shape a constrained decoder may emit — is in [gmm.md](gmm.md), and the grammars themselves are in `packages/code/src/ctx/code/tools/grammars.py`.
