# Changelog

All notable changes to vx are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- **Tool guidance now prefers builtin tools before `run_python`** — updated the
  system prompt (`# Tools` and `Calling tools:`) and the `run_python` tool
  description so models reach for builtin tools first and use `run_python` when
  Python can do the job better or when builtin tools cannot; the async tool API
  inside `run_python` remains documented for chaining tool calls.

### Added
- **Pure-Python `mini_ts` outline parser replaces `tree-sitter`** — removed the
  `tree-sitter` and `tree-sitter-language-pack` dependencies from `ctx-agent`
  (~11 MB saved on disk, zero native deps). Added `ctx.code.tools.index.mini_ts`
  with a `Node` tree outline parser, comment/string-aware brace and indent scope
  tracking, support for 25+ languages, automatic language detection (extension,
  shebang, content heuristics), and a runnable CLI that indexes a file or whole
  directory to JSON. Python files continue to use stdlib `ast`.
- **Mouse control for TUI pickers and overlapping surfaces** — the slash,
  history, model, mode and other pickers now route clicks and wheel movement
  through `ctx.term.menu.Menu`'s built-in hit testing. `VxApp` paints visible
  surfaces into a `ctx.term.mouse.Router` in z-order, so pointers over the
  transcript, terminal drawer, sidebar or menu reach the topmost surface under
  the cursor; menus no longer swallow events outside their own rectangle.
  Pickers use the decorator-friendly `ctx.term.menu.Picker` API for rendering,
  selection and callbacks, including model and permission-mode pickers.
- **Serve the TUI in a browser** — `ctx --web [--port N]` runs the full TUI
  through `ctx.term.web`: a stdlib WebSocket server streams the app's frames
  to an xterm.js page and feeds keystrokes back, with one fresh app session
  per browser connection. The app reads the web terminal without relying on a
  tty descriptor (the input reader polls it every 4 ms instead of
  `loop.add_reader`), so resize and keys behave as they do in the terminal.
- **`run_python` uses Code Mode-style tool hooks and catalog paths** — the tool
  namespace now carries descriptions/signatures, `search(...)` is available as a
  builtin beside `find_tool`/`tool_search`, and permission checks and tracing run
  through `ToolHooks` with stable call keys. Programs that access `tools`
  dynamically or alias it are refused before execution by the static tool scan.
- **A `run_python` call is now a live job you can watch and stop** — each run is
  published into the job registry as a `RunTrace` (`ctx.code.live`), so it gets a
  row in the sidebar, a line in the shell page and a drawer fed as it happens: the
  program, the output it prints, every tool call it makes and the exact text the
  model reads back. The shell page composes this trace (`ctx.code.tui.shell.trace`)
  instead of printing a grey tail, and its roster row now reads like the sidebar's
  Terminals list (`● python · … 1.2s ›`). Pressing `k` on the page stops the run
  cooperatively through `Job.stop_hook` → `Session.stop()`, not a signal. A second
  `run_python` while one is still executing is refused with a clear message rather
  than racing the namespace. Finished rows carry the cell number and how many
  names are live, so consecutive calls read as one running notebook.
- **Bash output is reduced to the lines that matter** — a new
  `ctx.code.tools.reduce` package (ported from the `.lab/rtklite` prototype)
  reduces captured command output before it reaches the model. Structured
  reducers cover pytest, cargo, npm/go test, git status/diff/log, ruff, mypy,
  rg/grep, ls/tree and table output; 19 declarative line-dropping filters ship
  in one `filter.json` (project overrides live at `.ctx/reduce-filters.json`).
  It is mounted as the built-in `reduce` plugin (`ctx.reduce` service) in the
  `base` bundle, so headless runs get it too, and is configured with `enabled`,
  `ledger` and `user_filters`.
- **The `web` tool fetches through Parallel instead of Jina Reader** —
  `mode="fetch"` now calls Parallel's keyless MCP `web_fetch` tool over one
  reused MCP session and returns only content: title, URL and excerpts per page
  (or the full page when asked), with ids, usage and warnings stripped and
  per-URL errors reported as a fetch-error block with the HTTP status. HTTP/HTTPS
  validation and the `MAX_FETCH_CHARS` cap are unchanged.

- **Mermaid diagrams in replies** — ```` ```mermaid ```` fences in assistant
  replies, recap cards and compaction summaries render as text flowcharts and
  sequence diagrams through `ctx.term.mermaid` (registered as a markdown fence
  renderer by `ctx.term.markdown`), instead of showing the raw source. A
  streaming reply matches the finished render prefix by prefix, and a reply
  that mixes a ```` ```genui ```` fence with mermaid renders both. The system
  prompt (`# Output`, both tiers) now tells the model that these fences are
  drawn and which diagram types are supported, so it reaches for them instead
  of ASCII art.

- **`/share` publishes sessions as Hugging Face Agent Traces** — the share
  commands mount the `share` plugin row in the `base` bundle and read the live
  runtime model for review. Sessions are read from `ctx.db`, redacted and
  reviewed, then uploaded as root-level STS-Format JSONL traces (`harness:
  ctx-agent`) with tool calls, tool results and timestamps in the Hub's native
  envelope, plus a static README declaring `viewer_mode: traces`,
  `format:agent-traces` and the `*.jsonl` config. Uploads use `aiohttp`, commit
  in size-limited batches, and keep incremental bookkeeping in a hidden manifest.
- **Share reports and progress use boxed cards** — `/share list`, `collect`,
  `grep` and `upload` render styled `ShareCard` blocks, and long actions show a
  live `ShareProgress` bar driven by the share pipeline's structured progress
  events with the footer activity kept in sync.

### Fixed
- **`/share` commands work and render visible output** — fixed the plugin
  lookup to use the plugin context and mounted the share row at boot.
- **Share collect finds stored sessions** — sessions now come from the `ctx.db`
  session/entry tables instead of the retired legacy JSONL logs.
- **Share upload no longer fails on Hub transport or binary pushes** — the Hub
  client speaks `aiohttp`, commits NDJSON in bounded batches, sends inline trace
  JSONL instead of a binary database, and surfaces Hub error statuses.
- **Share progress no longer freezes** — the viewport is touched at 20fps while
  a share action runs so the TUI ticker animates the spinner and elapsed clock.

### Changed
- **Pickers and TUI controls use typed enums and shared menu APIs** — code now uses the `ctx.term` enums for picker results, mouse actions, layout and rendering options instead of raw strings, and the picker dialogs share the updated `ctx.term.menu` helpers.
- **`run_python` now runs in a persistent CPython VM** — the in-process AST interpreter
  is gone; every program runs as real Python in a long-lived kernel process (full imports,
  filesystem, network and subprocess access), keeping the persistent namespace, named
  cells, `state:` footer, permission-gated async tool bindings, static `tools.<path>` scan
  and live trace. New: `# @options:` header, `text()`/`image()`/`exit()`, `store()`/`load()`,
  discovery globals (`api`, `searchTools`, `describeTool`, `describeNamespace`, `find_tool`,
  `tool_search`, `search`), real tracebacks with rollback on failure, `save`/`restore`
  snapshots, direct package installs without an approval prompt, and kernel prewarm so the
  first call does not pay process startup. `packages/ctx` wiring drops the package-approval
  turn prompt.
- **`/undo` and `/redo` rewind the last prompt** — experimental and hidden until
  `/settings` → experimental → snapshots is on. `/undo` branches the session back to before
  the last prompt, restores every file its turns changed from the turn snapshots, and puts
  the prompt back in the composer; `/redo` reverses it.
- **Every session's commands live on the `vx shell` page** — the sidebar's
  Terminals section (rows, fold and click-through) is removed; a session's jobs
  are listed by the shell page, opened with `down` at an empty composer. The
  panel now draws just the plan and the stats line, and the stale
  `sidebar_jobs_open` fold key is dropped on the next save. Foreground `bash`
  runs (`wait_ms=0`) now publish a transient job (`ctx.code.live.ForegroundRun`)
  too, so they stream their output into that page while they run and stay as
  history (bounded to `KEEP_FOREGROUND`) once finished, opening in the drawer
  like any background task. Their rows are display only: they post no notices,
  are hidden from `bash(action="list"|"status")` and cannot be fed input, and
  `k` on the page aborts the run through its cancel event.
- **The `@` file filter and the search fallback now respect ignore files** — a
  new `ctx.code.ignore` module (`IgnoreMatcher`, backed by `pathspec`) applies
  git's precedence: the global `core.excludesFile`, `.git/info/exclude`, then
  nested `.gitignore`, `.ignore` and `.rgignore` files, with deeper files and
  later lines winning and `!` negations re-including. The `@` menu no longer
  offers vendored trees, build output or local secrets, and the search tool's
  Python rung walks the same rules as the ripgrep rung instead of a hardcoded
  directory list. Parsed specs are cached on `(path, mtime, size)`, so re-walking
  on every keystroke stays cheap.
- **The tool guidance steers toward `run_python` for combined work** — the
  system prompt (`# Tools`, both tiers) and the `run_python` tool description now
  frame it as the way to do a whole step: whenever two or more tool results must
  be combined (filtered, counted, joined, read in a loop), write one program
  instead of chaining calls. `bash` is narrowed to commands whose output is short
  enough to read. A truncated run result keeps its head and tail (`… N chars
  omitted …`) instead of dropping the end, where a log's verdict lives.
- **`bash` reduces output before truncating it** — after a command exits its
  output passes through a structured reducer, else a matching filter, else a
  light fold of repeated lines, and only then the existing 2000-line / 50 KB
  cap. A reducer that raises, or a reduction that is not smaller, returns the
  raw output; when a meaningful amount was cut (≥512 bytes and ≥200 saved) the
  result ends with a `Full output:` pointer to a temp file, so nothing is
  hidden. Compound commands (pipes, `&&`, redirects, substitutions) skip the
  structured reducers.
- **The `index` tool's skeleton engine now ships inside `ctx-agent`** — the item
  tree, per-language specs and budget/focus/at/window views moved out of the
  standalone `ctx-index` package into `ctx.code.tools.index`, and
  `packages/index` is gone with its `ctxindex` console script and benchmark
  harness. `tree-sitter` and `tree-sitter-language-pack` became direct
  dependencies of `ctx-agent`. The tool's name, parameters, output format and
  17-language coverage are unchanged.
- **`ask_user` asks only for essential input, and every question goes through
  it** — the tool description and both prompt tiers now steer the model to pick
  a sensible default for routine preferences and reversible choices instead of
  asking, while any question that remains must go through `ask_user` with its
  choices, never a prose list, whether or not it is called essential. This
  narrows the earlier "ask for any user-only choice" framing.
- **The TUI renders through `ctx.term`'s public API** — transcript diffs, boxes
  and card feet, formatting humanisers and theme styles now come from
  `ctx.term.diff`, `ctx.term.chrome`, `ctx.term.formatting` and
  `theme.style` instead of private module imports, and the render tests follow
  the `NO_COLOR` spec.
- **`VX_CORE` now has a 15k-token budget to spend (about 55k chars) and uses
  it** — added blocks for planning, investigating, verifying, working with the
  user, searching well, running commands, git and common pitfalls, and enriched
  edits, done and output. It grew from 7.4k to 13.8k characters; the lite tier
  is unchanged at 3.4k. The budget test now guards 55,000 chars for core.
- **`VX_CORE` rewritten, tighter and closer to how the big CLIs brief an agent**
  — grounding context now says how to weigh it (guidelines over prompt, user over
  skill, skill over prompt); the loop adds persistence (finish authorized work,
  do not stop to ask when the next step is clear) and a compaction note (a
  summary does not end the task); the output block separates mid-work commentary
  from the final answer; safety notes that authorization persists once granted.
  Same block structure, 7.4k characters, still under the 10k guard.
- **TUI input and streaming performance** — typed input now paints the frame
  immediately after the last key in a batch instead of waiting for the next
  ticker tick (typing echo median 51 ms → 0.2 ms), the `@` path menu skips
  prompt scanning when no `@` is present, `ctx.core` event classes resolve once,
  and the footer caches its last-prompt and cwd lookups. Streaming assistant
  replies and the compaction card render markdown incrementally at line
  granularity, re-laying only the new tail of open fences, lists and items
  (streamed 12 KB code-block frame median 8.5 ms → 0.16 ms). The shell trace,
  swarm board, patch-preview and extension contributor paths avoid per-frame
  full scans and empty-list copies. Added `scripts/tui_perf.py`, a PTY and
  in-process performance harness, with tests under `packages/code/tests/`.

### Added
- **`vx gh-app` maintenance command** — GitHub App setup, status, tokens and
  repo push auth, run from `cli.py` without booting the TUI or plugin graph
  (alongside `vx attribution`).
- **AST search in the `search` tool** (`mode="ast"`) — pure-stdlib structural
  search for Python source with metavariables (`$X` one node, `$$$X` many),
  backed by `ast-grep` when it is installed, plus per-file Python AST matching.
- **Commit attribution, in `/settings` and as `vx attribution`** — a managed
  `commit-msg` hook appends a `Co-Authored-By` trailer (default
  `Jarvis <noreply@jarvis>`; override with `--trailer`) to commits made from an
  agent session, and chains any hook it replaced instead of clobbering it. The
  `/settings` row toggles it on or off and syncs the current repo's hook at once;
  `vx attribution status|install|remove` does the same from a shell. Off is a
  real removal (and a chained hook is restored), never just a flag.
- **`/settings` is filterable** — the picker was a scroll list capped at 6 rows,
  so a setting below the fold was easy to miss; typing now narrows it by name.
- **`skill(action="list")` is now how the model reads a description** — the
  catalog in the system prompt ships skill **names only**
  (`<available_skills>a, b, c</available_skills>`); `list` returns every name
  with a one-line description, and marks a `register_cmd: only` skill
  `(slash command only)` — the one kind the catalog leaves out, previously
  visible in `list` with no way to have known it existed.
- **`/login deepai` signs in through the browser** — the DeepAI entry now starts
  the same PKCE flow the desktop app uses rather than only accepting a pasted
  key: it opens `/deepai_code/desktop_auth/` with a `state`/`port`/
  `code_challenge`, takes the one-time code on `127.0.0.1:<port>/auth-callback`,
  and exchanges it at `exchange/v2` (legacy path on 404, `409`/`5xx` retried
  like the gateway). The `state` compare is constant-time, a malformed
  `account_id` is rejected before the key is stored, a headless session gets the
  URL printed, and the pasted-key path stays in the "API key" menu.
- **`/thinking` works on DeepAI models** — every DeepAI model reports
  `reasoning: true`, but the catalog published no `reasoning_options`, so
  `resolve_thinking_levels` offered only "default" and no `reasoning_effort` was
  ever sent. The tiers the upstream accepts (`none`/`low`/`medium`/`high`/
  `xhigh`/`max`) are now declared during catalog normalization, so the picker
  offers them and the wire carries the choice.
- **`skill` can list what is installed** — `skill(action="list")` returns every
  loadable skill with a one-line description. The catalog tells a model to fall
  back to that when it cannot find a match, and the tool had no such action, so
  the instruction was a dead end.

### Changed
- **The sidebar is opt-in** — the panel used to open itself the moment the agent
  had a plan, a running job or live stats, and stay until the user closed it.
  That column arrived unasked mid-turn and reflowed the transcript under the
  reader. It is now closed when a session starts and `alt+t` is the only thing
  that opens or closes it; a new plan, a finished task or a token counter no
  longer moves it. `Sidebar.has_content()` and the automatic
  `_sync_sidebar()` rule behind it are gone, and the panel's rows are still
  refreshed every frame so the next `alt+t` opens on current data.

### Changed
- **Token counts use the shared formatter** — the footer's count without a
  window, the model picker's context facts, the sidebar's tokens/sec and the
  compaction card each divided by 1000 themselves, so a 4M-token model read
  `4096k`. They now call `ctx.term.formatting.format_tokens`, which reads
  `4M`.

- **A patch's diff always prints in full** — an `apply_patch` diff was folded
  to a 10-row preview per patch with a `… N more rows (ctrl+o to view)` hint,
  and a multi-file patch spent that one budget in file order, so later files
  showed only a header. The diff is the record of what the tool changed, so it
  now prints every row of every file and no longer reacts to `ctrl+o`;
  `DIFF_PREVIEW_ROWS` and the per-block `preview_rows` budget are gone.
  `ctrl+o` still expands `!cmd` output and search hits.
- **Faster TUI frames** — the streaming settled-boundary scan resumes from the
  previous frame's boundary instead of rescanning the whole reply, per-block
  row layouts are memoized per width so resizing back to a width already drawn
  is a lookup, the swarm board and sidebar carry posts and finished calls
  forward instead of rebuilding every view, and the sidebar's terminals
  section renders once per frame instead of twice. Streaming rows and
  transcript resizes cost roughly 80% less, and swarm board frames about half.

### Removed
- **The REPL namespace UI plugin** — the `repl` TUI plugin that drew live
  `run_python` names above the composer (the `REPL · <cell> · N names` box) and
  the `REPL N` status segment is gone, along with its bundle wiring in `cli.py`,
  the `repl.publish`/`repl.clear` calls in `run_python.py`, and the snapshot
  publisher in `ctx.code.tools.repl`. The `run_python` sandbox engine under that
  package is untouched and still drives the tool.
- **The holiday snow plugin** — the seasonal `holidays` row (a December snow
  band with a "Merry Christmas" greeting above the composer) is gone, along
  with its tests and the `cli.py` registration that composed it.
- **`/undo` and `/redo`** — both stepped the transcript back and forward, but
  neither restored a file. File restore depended on `ctx.agent.snapshot`, which
  nothing ever fed (no caller of `record_turn_snapshot`), so every revert took
  the conversation-only path while the UI reported "Files restored".
  `ctx.agent.revert`, `ctx.agent.snapshot`, both command handlers, their
  `SLASH_COMMANDS` rows, the `NEEDS_RUNTIME` entries and the `commands.md`
  section are gone. Composer undo (ctrl+z / ctrl+y) is untouched.

### Fixed
- **Code blocks in replies are visibly syntax-highlighted** — the syntax
  palette in both built-in themes was effectively monochrome and the
  highlighter ignored function and operator slots, so fenced code in the
  transcript read as plain text; keywords, strings, numbers, comments,
  function names and operators now have distinct colours, and a mid-line `*`
  in C-style code no longer starts a comment.
- **Jobs report terminal state only after their output drains** — a job's
  status left `running` as soon as its process was reaped while readers were
  cut off after a fixed 0.3 s, so a status reply, a promotion or `tail()` could
  miss the last lines and `kill()` flipped to `stopped` before signalling. The
  readers now drain behind a grace period that restarts on each new line,
  `Job.drained` gates the terminal status, the final unterminated line is
  flushed and the log closed first, and a watcher that raises settles the job
  as failed instead of leaving it running.
- **`bash` no longer cares whether the model remembers `cwd`** — models kept
  prefixing commands with `cd <dir> && …` whatever the schema said: it is the
  only spelling their training knows, and it always worked, so every call
  copied the last. A leading literal `cd` is now folded into `cwd` at
  validation — absolute, relative, quoted and chained forms compose, while
  `cd -`, `$VAR`, globs, a mid-command `cd` and `send_input` text stay the
  shell's business — and the call display shows `… · in <dir>` instead of the
  `cd`. The rule also moved into the system prompt's `# Tool usage` section —
  the prose a model actually reads, not a field description it skims past.
- **`read` and `search` are routed to by name** — models reached for
  `grep`/`cat`/`sed`/`ls` in `bash` because nothing in the prompt named those
  spellings as the jobs `search` and `read` exist to do: the `# Tools` block
  said only "never read or search with bash", and the `# Tool usage` section
  that carries per-tool rules (`prompt_guidelines`) was empty for both tools.
  The block now maps each shell spelling to its tool, and `read`, `search`
  and `bash` each carry a guideline saying so; the block's other lines were
  trimmed to pay for it inside the prompt-size budget.
- **`vx -p` could not edit or run anything** — a headless run answered every
  `ToolApprovalEvent` with DENY, and ctx's default `permissions.mode: prompt`
  raises one for `bash` and `apply_patch`, so `vx -p "fix the failing test"`
  silently refused every mutating call. A headless run now uses auto mode and
  says so on stderr, because there is no dialog to answer.
- **"Yes, and don't ask again" granted nothing** — the second approval choice
  mapped to approve and called nothing else, so the same call re-prompted
  forever and `/permissions` always listed no grants. The prompt now offers the
  two choices it can honour: approve, or deny.
- **A second approval prompt orphaned the first** — parallel tool batches ask
  concurrently and each event overwrote `self._approval`, so the earlier
  future was never resolved and that tool hung until the whole turn was
  interrupted. Prompts now queue and the next one appears when the current is
  answered.
- **`/mode` ignored the arrow keys** — `_menu_key` handled up/down through
  `_menu_view()` before the `kind == "mode"` branch, and the mode picker
  carries a `ModePickerView` rather than `items`, so every press raised
  `KeyError` into a per-key `suppress`. The mode branch runs first now.
- **`!cmd` during a turn broke the run state** — `_handle_shell` took
  `_is_running`, `_run_started` and `_cancel_event` unconditionally, so Esc
  stopped the shell instead of the model and the next Enter started a second
  turn on the same session. A shell command now only takes the run state when
  no turn holds it.
- **`--agent`, `--agent-file` and `--no-agents` were ignored by the TUI** —
  all three were parsed and only the headless path read them, so
  `vx --agent reviewer` quietly started without one.
- **`apply_patch` rewrote a file's encoding and newlines** — `read_text()` /
  `write_text()` use the locale encoding and translate newlines, so editing one
  line of a CRLF file converted every line, a UTF-8 file on a cp1252 locale
  failed to decode, and a crash mid-write truncated the file. Edits now read
  bytes, decode UTF-8 (surrogate-escaping the rest), keep the file's newlines
  and mode, and land through a temp file plus `os.replace`.
- **`search` spent 20s and answered "no hits"** — once `rg` had produced more
  than the 8MB cap, `drain()` returned and left the process writing into a pipe
  nobody read, so it blocked until the deadline and the rung reported
  `timed_out` with an empty result. The cap now kills the backend and returns
  the matches it collected, marked `byte_capped`.
- **A diff could paint a file's escape sequences into the terminal** —
  `_escape_text` promised to strip control characters and only called
  `rstrip()`, so a file containing `ESC[2J` or an OSC title cleared or spoofed
  the screen while the width maths counted those bytes as zero cells.
- **`bash` left a temp log per truncated call, and could write half of it** —
  the untruncated output a result points at was written with one unchecked
  `os.write`, and nothing ever removed those files. It is written whole now,
  and yesterday's logs are swept on first use.
- **`apply_patch` could omit a created file's earlier changes from its diff** —
  when a patch created a file and then edited it again, the original empty state
  was not captured, so the final UI diff could show only the last operation.
  Missing files now use an empty baseline, and the diff reflects the final file
  content.
- **A narrow pane no longer wraps the frame** — the `Thinking` header was
  never clipped, so in a pane narrower than it the header drew past the edge
  and the whole frame wrapped under the composer; it is clipped now, and the
  sidebar's `N more…` rows line up with the item column instead of sitting a
  cell off.

### Removed
- **The sponsor banner row** — `ctx.code.tui.ad` drew a FreePi card whose gate
  returned `False` and whose fetch had been deleted, so the row published a
  service nothing could ever paint, and its 23 tests could not even be
  imported (`ImportError: cannot import name 'freepi'`). Gone with
  `tui/poll.py`, `tui-ad`'s test module, `ADS_ROW_ID` and the docs section that
  described it.
- **`ctx.code.hook`** — the `VxPermissionHook` bridge computed a `check()`,
  discarded the result, and was the only thing that made `PermissionRuntime`
  look like a gate. The mode still reaches ctx config, which is the real gate.
- **`PermissionRuntime`'s grant store, `check()`, `RuleDecision`,
  `PermissionResult`, `toggle_mode`, `mode_label`, `mode_description`** — a
  second permission system with no caller and no enforcement.
- **Dead helpers** — `app._compact` (duplicate of `/compact`),
  `_render_history_message`, `_cycle_agent`, `_handle_switch_command`,
  `_close_menu`, `_thinking_note`, `_get_sessions_dir`, `footer._token_count`,
  `footer.QuestionView`, `board.after_tail`, the duplicate `TUI_ROW_ID`
  definition, and `bash`'s ANSI-preserving colour copy that no caller read.

- **The sidebar tok/s measured the network, not the model** — DeepAI's lane
  buffers a response: a live turn of 2m28s delivered **zero** deltas, then
  flushed the whole answer in a few milliseconds, and the meter divided the
  turn's characters by that flush span. A ~200 tok/s model read as **34.1k
  tok/s**. The meter now recognises a flush (median gap under 10ms across the
  window) and reports the call's average instead, measures a window over a 0.2s
  floor so a two-delta burst cannot read as thousands, and quotes no windowed
  rate before four samples exist. Turn end costs a buffered turn from the
  request, not from the first token, which for a flush is the same millisecond.
- **`skill` no longer advertises an `action` field it does not have** — the
  system prompt taught `skill(action="load", name=…)`, but `SkillParams` had
  only `name` and `file`. Loading worked by luck (an unknown key is ignored),
  while anything else the model inferred from the prompt — `list`, `search` —
  failed validation and was retried blind. `action` is now real: `load` by
  default, `list` for the catalog.
- **`skill` accepts the name a model actually writes** — lookup was an exact,
  case-sensitive comparison, so `Swarm`, ` demo `, `skills/demo` and
  `demo/SKILL.md` all returned "No skill named …" with no way forward. Names are
  now matched case-insensitively, trailing slashes and `SKILL.md` stripped, and
  the skill directory's basename also accepted; a miss answers with the closest
  matches and everything that is loadable.
- **`skill(file=…)` stays inside the skill** — the path was joined onto the
  skill directory unchecked, so `../..` read any file on disk and returned it
  wrapped in `<skill_content>`, which reads as trusted instructions. Now a file
  outside the directory is refused by name.
- **Skill discovery is cached and the catalog no longer disagrees with the tool**
  — `load_skills` walked every skills directory and re-parsed every frontmatter
  on each call (58 ms cold), and the `skill` tool called it twice per lookup; it
  now memoizes on a `(path, mtime, size)` fingerprint of every SKILL.md, which
  still sees an add, edit or delete on the next call, at 1.3 ms warm. The prompt
  builder now merges packaged `builtin_skills` into the catalog the same way the
  tool resolves them, so a loadable name can no longer be unlisted.
- **A loaded skill body is capped** — 12k characters, with the result ending in
  the `read(path=…, start_line=…)` call that continues it. A 40k-character
  `SKILL.md` used to land in one tool result unannounced; `read` and `bash` have
  had caps all along.
- **The sidebar tok/s describes now instead of the whole turn** — tool-call
  deltas were never counted, so while the model streamed a tool call (often the
  bulk of a turn) the rate sagged toward zero and jumped when `usage` arrived,
  and the figure itself was `chars / 4 / seconds since first token` — a
  cumulative average that lagged every speed change and diluted bursts. A
  two-second sliding window over emitted text, thinking and tool arguments now
  reports 0.0 when the model has genuinely paused, and turn end still reconciles
  against `usage.output_tokens`.

### Changed
- **The skill catalog stopped carrying descriptions** — they were 1,414 of its
  2,121 tokens on a 23-skill install and competed with the task on every turn,
  which is what pushed the old preamble to "You MUST load it … err on the side
  of loading". Names plus `skill(action="list")` cost **204 tokens instead of
  2,121**, and the instruction is now "when the task clearly matches, never as a
  precaution". The catalog also says which side wins: a skill never overrides
  `<project_guidelines>`, and the more specific of two candidates is the one to
  load. Skills with `register_cmd: only` stay out of it, as before.
- **`skill` routes from `# Act`, and the prompt stopped teaching `background`** —
  `# Act` now names `skill` in its "Right tool" list, and the backgrounding
  bullet points at `bash(command=…, wait_ms=1)` instead of the `background=true`
  flag that was removed with its removal in b4da411, so the model no longer
  copies a parameter the schema rejects.
- **`bash` carries one payload field, not two, and no `background`** — `input`
  existed only for `action="send_input"` and duplicated what `command` already
  carried, so `command` is now "the command line, or with `send_input` the text
  to send". `background` duplicated `wait_ms`, which already decides when a run
  becomes a task (`wait_ms=1` starts one at once), so the boolean is gone with
  its "Started jN" wording. The schema is five properties instead of seven and
  the model-facing text drops 978 → 856 chars.
- **`bash` states each rule once** — the description repeated the `cwd` advice,
  the auto-promotion rule and the action list that the fields already carry, and
  promised a "terminal" id the tool rejects (the sidebar's terminals are drawer
  views of the same `jN` tasks). Description 566 → 390 chars, field text
  648 → 588.
- **`swarm` and `board` schemas stopped restating the prompt** — the `# Agents`
  section already says when to swarm and how to brief, post and park, so the
  descriptions now say only what each tool is and where to start, and the field
  text no longer repeats enums the JSON Schema already sends (`create | list |
  subscribe | …`, `inherit | share | branch`). `swarm` 674 → 496 tokens, `board`
  410 → 342; no tool, action or field changed. The tool budget for every
  top-level request drops 3,130 → 2,884 tokens.

### Removed
- **`Job.wait_ms`** — `REGISTRY.start(wait_ms=…)` stored it and nothing read it;
  the foreground wait it was named for now lives only in the tool schema.

- **`register_cmd`, `cmd_info` and `include_in_prompt`** — a skill is now one
  thing: it is in the prompt catalog and it is a `/<name>` command. The opt-in
  flag, the `only` mode, the slash-menu label and the `(slash command only)`
  marker are gone from the `Skill` model, the loaders, `_skill_command`, the
  `/` menu and the `skill` list, so there is no second class of skill that
  exists in one place but not the other. Frontmatter is `name`, `description`,
  `category`.
- **`ctrl+t`** — the key focused and cycled the transcript's interactive UI
  blocks, and it was the only way in, so the whole focus subsystem went with
  it (`_genui_focus`, `_genui_key`, `_genui_targets` and the focus setters).
  Mouse interaction with those blocks still works; it now hit-tests the block
  under the pointer directly instead of requiring keyboard focus.

### Added
- **`rea` and `clone-site` built-in skills** (`reverse-engineering/`) — `rea`
  is the fast-path reverse-engineering router (Electron/JS, native
  Mach-O/ELF/PE, Go/Rust/.NET/Flutter/WASM, APKs, SQLite, pcaps, firmware,
  websites); `clone-site` mirrors a public site with `wget` and then
  pretty-prints and reads its HTML/JS/CSS/TS/React to recover routes, API
  endpoints and logic. Both keep scratch work out of the repo.

### Added
- **`run_python` tool** — a Python program runs in `ctx-sandbox` where every other session tool is an async function (`await read(...)`, `await bash(...)`), so one answer can combine several tool results instead of pasting raw outputs into the conversation (`search`→`read`→summarise, for example). The model-facing schema is `code`, `commentary` and `timeout_s`; sandbox limits (8 s wall clock, 64 KB output, 40 tool calls) apply, and mutating, interactive and agent-spawning tools (`run_python` itself, `ask_user`, `swarm`, `board`) are refused inside the script — a script batches calls the session is already allowed to make, never a way around the permission gate.

## [2.0.3] - 2026-12-10

### Added

- **Tool-schema compatibility for patch operations** — provider transports now
  flatten unsupported `oneOf` schemas and retry once when a provider rejects the
  schema, preventing otherwise valid `apply_patch` calls from failing.

- **`alt+t` closes the sidebar** — a session-wide toggle for the whole panel,
  alongside `ctrl+g` which folds its sections. It is the only thing that closes
  the panel now: it opens when work appears and stays open (even after the plan
  or the tasks finish) until `alt+t` closes it.
- **`bash` status/kill/send_input default to the latest task** — omitting
  `task_id` acts on the most recent *running* task instead of erroring, so the
  model can read, answer or stop "the thing that is running" without first
  copying a `jN` out of `list`.
- **Drag the sidebar divider to resize it** — hold left-click on the rule and
  drag to set the panel width for the session (clamped so the transcript keeps
  at least 24 columns). The width resets with the session. While dragging, the
  transcript is rendered at its last width and reflowed once on release, so the
  edge tracks the pointer without re-wrapping the whole transcript per motion.
- **Live turn stats as a quiet footer line** — the foot of the sidebar shows
  `182 tok/s · 92%` (decode speed and prompt-cache hit), no header or bars. It
  streams while a turn runs (tps counts from a char estimate until the provider
  reports real usage) and keeps the last turn's numbers when idle; it disappears
  when there is nothing measured yet.
- **Queued prompts and mid-turn steering** — while a turn runs, a prompt you
  submit queues for after it (`↩`), shown as `▸ N queued (alt+q to view)` above
  the composer; `alt+q` expands the list. `alt+enter` instead steers the running
  turn (delivered before its next model call), and a hint line above the composer
  says which key does which.
- **`bash` takes a `cwd`** — run a command in another directory with `cwd=`
  instead of prefixing `cd … && …`; relative paths resolve against the session
  cwd, and a missing directory is refused. It applies to foreground runs, the
  foreground-then-background promotion, and `background=true` jobs alike.

### Changed

- **`apply_patch` ops are now a discriminated union; field aliases removed**
  — each op sets `"op": "replace" | "insert" | "create"` and the schema
  requires exactly that variant's fields (`old_str`+`new_str`,
  `insert_line`+`new_str`, or `new_file_content`), instead of one flat
  object with four optional fields where wrong combinations silently ran a
  different operation (a stray `new_file_content` overwrote the whole
  file). The guess-the-field-name aliases (`file_path`, `old`, `new`,
  `content`, …) and flattened key/value-pair `ops` shapes are gone — wrong
  shapes now fail validation naming the missing field. Descriptions also
  state first-occurrence replace, 1-based insert indexing, and
  create-overwrites semantics. The union is emitted as `anyOf`, not
  `oneOf` — several providers and grammar-compiled gateways reject
  `oneOf` in tool schemas outright — and the Chat/Responses/Anthropic
  transports flatten any remaining `oneOf` tool schemas and retry once
  when a provider 400s on them, instead of failing the turn.
- **Notices render as a gutter line** — a tone-coloured glyph behind a `│`
  rule, with the body after it. When a notice has more (a log tail, an error
  body) a right-aligned `▸ detail` chip folds it; `ctrl+o` expands it inline
  under the rule and flips the chip to `▾`.
- **A finished terminal lingers, then drops** — a task that exits stays in the
  Terminals list for a few seconds so its final state is readable, then drops;
  once nothing is running or lingering the section hides on its own. The
  registry still keeps finished jobs so `bash` status can read their output.
- **A finished plan leaves the panel on its own** — once the model closes the
  plan (every step done, or cleared) the PLAN section lingers a few seconds so
  the final state is readable, then hides. A new open plan brings it back; the
  panel itself stays open.
- **A gap between the transcript and the sidebar rule** — the panel sits two
  columns off the transcript, so wrapped lines stop short of the divider instead
  of butting against it. Adjustable via `_RULE_GAP` in `app.py`.
- **The composer stops at the sidebar's rule** — when the panel is open the
  input bar and its rules are laid out to the transcript column instead of
  running full-width underneath the sidebar.
- **The panel's bottom hint line is gone** — the `ctrl+g fold · click ›` footer
  no longer eats a row; the chevrons and the `ctrl+g` / `alt+t` keys already say
  what is foldable.
- **Silent `except Exception: pass` now logs** — swallowed failures in the CLI,
  tools and TUI report at debug level (`exc_info=True`) instead of vanishing.
  `ruff`'s `S110`/`S112` now reject silent handlers, and `BLE001` requires every
  remaining broad catch to carry an explicit `# noqa: BLE001` justification.
- **Section headers carry an inline progress meter** — the PLAN header is now one
  line (`▾ PLAN ━━━━━━━━──────── 2/4`): the name, a filled/dim meter through the
  middle and the count on the right, replacing the header plus a full-width rule
  row. The active step renders bold so the current work stands out from the dim
  done/pending rows.
- **An empty panel shows a live dashboard** — with no plan and no tasks the
  sidebar centres a `● LIVE` / `○ IDLE` dot, the tok/s sparkline and the
  `182 tok/s · 92% cache` figures instead of a bare rule column with a lone
  footer line at the bottom.

### Fixed

- **Browser launches no longer scribble on the TUI** — `webbrowser.open`
  spawned xdg-open/Chromium with the terminal's stdout/stderr inherited, so
  launcher diagnostics (Chromium's zygote `write: Broken pipe`) painted
  straight over the frame when a transcript link was clicked or a login
  opened the browser. Launches now go through `ctx.code.browser`, which
  detaches the child's stdio and session (honoring `$BROWSER` templates).
- **`/login` no longer dies on one provider's broken credential file** — the
  menu probes every provider's signed-in check before opening, and a loader
  raising (e.g. `UnicodeDecodeError` reading DeepAI's binary `DAS1` secrets
  file as UTF-8 in the 2.0.2 build: `can't decode byte 0x98 in position 4`)
  killed the command with `/login failed: …`. Each check now reads as
  signed-out on failure (logged at debug), so the picker always opens.
- **A single interrupt shows one `⊘ interrupted` notice** — the agent emits
  `InterruptedEvent` from more than one layer, so a ctrl+c could stack two or
  three identical notices. The panel now collapses them to one per run.
- **The credit-meter tests no longer depend on a hardcoded date** — the fixture's
  `refill_at` is a day ahead of "now" instead of a frozen literal, so the meter
  does not read as due once the calendar passes the old date.
- **The cache bar no longer fakes 100%** — the hit rate is
  `cache_read / (input + cache_read + cache_write)` from the last request. A
  provider that reports cache reads but omits the uncached prompt count gave a
  denominator of just the cached tokens, pinning it to 100%. That ambiguous
  sample is now skipped instead of drawn.

### Removed

- **The `/tree` command** — the in-session conversation-tree navigator and its
  backing runtime helpers (`navigate_tree`, `Session.get_tree`, and the entry
  boundary resolver) are gone. Rewinding is still `/undo` and `/redo`.

## [2.0.3] - 2026-12-06

### Changed

- **`footer.hint_row` takes `extra`** — a sequence of segments appended after the
  context meter and before the workspace identity, so a contributor can add to the
  statusline without patching the function. Empty segments cost no separator.
- **Bash runs a fresh process again** — the kept-open pty shell, `ctx.code.terminals`,
  the `t1` task ids and the `terminal` action are gone: every call is its own
  process tree, killed with the call, with `wait_ms` promoting it to a job
  (agy's `WaitMsBeforeAsync`) and `background=true` for anything that must
  outlive one. Stdout and stderr are separate streams again, so a failure can be
  labelled; `cd` and exports do not survive between calls, which is what a
  command line is for.
- **Fewer bash fields** — `daemon` (the same thing as `background`), `sandbox_network`,
  `timeout_notify` (a watcher nobody asked for) and `terminal` are gone.
- **No sandbox** — `ctx.code.sandbox`, the bwrap wrapper, `sandbox=true` and the
  `VX_BASH_SANDBOX` default are removed. `jobs` lost its `sandbox`/`network`
  plumbing with it.
- **One board tool** — `post_message`, `read_board` and `swarm_wait` are now one
  `board{action:"post"|"read"|"wait"}` tool. They were three schemas for one
  object, and the board is one conversation: posting, reading and parking are
  the same thing with a different verb. `wait` still parks the turn and still
  says so in the transcript, and it refuses to run without `since` rather than
  returning history as if it were news. The swarm went from five tools to three
  (`delegate_subagent`, `swarm`, `board`).

### Added

- **A patchable TUI** — `ctx.code.tui.ext` names every drawing point a plugin may
  rewrite: 24 seams (`footer.hint_row`, `footer.context_meter`, `sidebar.rows`,
  `panels.rule`, `blocks.tool_row`, `blocks.spacing`, `splash.paint`,
  `swarm.spinner`, `styles.sheet`, `width.resolve`, …) plus
  `patch_attr("module:attr")` for anything without one — class methods and plain
  values included. Three ops (`wrap`/`replace`/`observe`) apply in registration
  order, each returns a disposer, every accepted op repaints, and a patch that
  cannot be built or that raises falls back to the unpatched callable instead of
  taking the frame down.
- **Frame contributions** — `ctx.tui.frame_rows`, `ctx.tui.status_segment` and
  `ctx.tui.tick` let a row add rows above the composer, a statusline segment and a
  ticker pass without importing vx. They are handed an `ext.Frame` fact sheet
  (provider, model, room, last human turn) and decide for themselves whether a
  frame concerns them, which is what keeps provider-specific pixels out of
  `app.py`.
- **`tui-ext`, `ads` and `credits` rows** — vx contributes its own rows to the
  harness's `tui` bundle at boot, so a profile that stacks `tui` has `ctx.tui`,
  `ctx.ads` and `ctx.credits` available to every row above them.
- **FreePi sponsor card** — while the turn is served by FreePi, the frame draws
  free-pi-cli's `pi-ads` card above the input bar: five rows, the `AD ░▒▓` label, a
  bold headline, the body, a right-aligned `▸ cta`, every row an OSC-8 link to the
  creative's `click_url`. Below 60 columns or 20 rows it folds to the CLI's
  one-line `AD ▚ …` form, and the ticket for the ad that actually **painted** rides
  the next FreePi request as `x-freepi-ad-token`, once. An empty slot draws nothing
  and says why in `Banner.note`.
- **FreePi credit meter** — the statusline carries `4k/4k cr` (or the dollar cap
  when credits are not reported) from `GET /me`, and says `refills 42m` inside the
  last hour; the day rolling over forces a fresh read instead of ageing
  yesterday's numbers.
- **`ctx.code.tui.freepi`** — one gate for both: the provider must be FreePi *and*
  the model must be one it serves, answered from FreePi's own catalog and falling
  back to the provider's word only for an id no catalog knows.
- **`docs/tui-plugins.md`** — the seams, the three ops, frame contributions, the
  sponsor card and the credit meter, with the run-and-snapshot recipe.
- **Sub-agents** — the `delegate_subagent` tool runs one isolated agent (own
  session and tools) for a self-contained side task and returns its final text,
  in the foreground or as a background task. Dispatch machinery stays in the
  ctx harness (`ctx.agent.subagent`).
- **Swarms** — `swarm` and `board` tools plus
  `ctx.code.swarm`: several real agents working in parallel, each its own conversation,
  coordinating through one append-only board (`board.jsonl`, `members.json`,
  `channels.json` in `~/…/swarms/<id>/`). Members park in `board{action:"wait"}`
  (free, no
  polling) and wake on `@name` / `@#channel` / `@all` posts; `status` reports
  waiting/working/stopped/killed, and `kill` is final. Workers get the coding
  tools minus the conversation-only ones, auto-approve their own tool prompts,
  and are capped at 8 live members.
- **Swarm channels** — `swarm{action:"channel"}` creates work areas
  (create/list/subscribe/unsubscribe/archive). Everyone is in `#main`; a worker
  follows `#main` plus its areas and only sees those, so unrelated work stops
  waking it. `board{action:"post", channel}`, `board{action:"read", channel:"*"}` and `@#area`
  calls complete the split.
- **Worker workspaces and forks** — `add{workspace:"share"|"branch"}` gives a
  worker its own `git worktree` (share) or clone (branch), deleted by `kill`;
  `add{fork:"<member>"|"coordinator"}` seeds it with an existing conversation's
  words. `add{role:"verifier"}` marks report-only members, and workers can add,
  kill and re-model their own helpers.
- **Swarm models** — `swarm{action:"models"}` lists what `add` accepts;
  `swarm{action:"model"}` switches a member's model, applied at its next turn so
  it keeps its conversation.
- **The swarm board** — `left` on an empty composer (or `alt+s`, or `/board`)
  opens a page that draws the room: a header counting working/waiting/idle/killed
  and naming the board head, a channel strip, a roster where every member is a
  card with its model, channel, workspace and what it is doing right now, and the
  board feed underneath, bottom-anchored and filtered by channel. `⏎` on a member
  turns the right column into that member's own panel — its activity and its
  posts — so "what is this one doing" never means scrolling. `ctx.code.tui.swarm` holds
  the page; it reads a `SwarmView` snapshot, so it draws and is tested without a
  model. An empty conversation says how to start a swarm instead of showing a
  fake one.
- **Worker permissions** — with the board open, a worker's tool call is put to you
  on the page (`◆ needs you` at the top of the roster, the exact command, and
  `approve once / allow for this swarm / deny`), and the worker waits for the
  answer instead of approving itself. Closing the board denies whatever it was
  showing and hands the workers back to their own judgement; `swarm.approval_hook`
  is the seam, and a hook that fails or answers nothing never strands a worker.
- **Built-in skills, shipped in the package** — `vx/builtin_skills/` is
  registered into the harness by `register_skills_package("ctx.code")` at import, the
  same mechanism `ctx.code` uses: ctx copies the tree into `~/.ctx/skills` for
  reading and merges it into the prompt catalog and the `/` commands, so a skill
  arrives with the install and a project or user skill of the same name shadows
  it. There is no `pip`-less side door and nothing to put in a repo.
- **`/swarm` skill** — `builtin_skills/meta/swarm/SKILL.md` documents the
  coordinator loop (size the swarm, brief each worker, hand out work with
  `@name`, verify, answer `needs you`), takes the task as `$ARGUMENTS`, and
  registers as the `/swarm` command with the blurb "run several agents at once".

## [0.1.0] - 2026-11-24

### Added

- **Initial release** — vx is a minimal branded coding agent built on the [ctx-sdk](https://pypi.org/project/ctx-sdk/) harness and [ctx-agent](https://pypi.org/project/ctx-agent/) product. It provides the `vx` console script with the same flags and behavior as `ctx`, but with its own branding and terminal UI.
- **`vx` CLI** — drop-in replacement for `ctx` with identical flags: `--model`, `--provider`, `--prompt`, `--api-key`, `--base-url`, `--continue`, `--resume`, `--extension`, `--agent`, `--profile`, etc.
- **Branding** — italic wordmark `𝒗x` and standalone program name, version, and welcome screen.
- **Dependencies** — depends on `ctx-sdk>=0.1.0` and `ctx-agent>=0.1.0` for the full agent harness and coding agent functionality.

### Changed

- **Monorepo split** — vx was extracted from the monolithic `vtx-coding-agent` package as a lightweight branded entry point. The heavy lifting is delegated to ctx-sdk and ctx-agent.
