# Changelog

All notable changes to ctx-sdk are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Workspace snapshots and session rewind** — a new `ctx.git.snapshots` store captures the
  workspace tree at the start and end of each top-level model turn, recording the files a
  turn changed. `ExperimentalConfig.snapshots` (`experimental.snapshots` in the config) is
  off by default; when on, the agent records `SnapshotEntry` pairs on the session and the
  new `ctx.agent.session.rewind` helpers (`stage_undo`, `redo`) stage `RevertEntry` undo /
  redo records and restore files from the captured trees. The chat app exposes them as the
  experimental `/undo` and `/redo` commands.

- **Agentastic provider (free tier, guest or signed-in account)** — a new
  `ctx.ai.oauth.agentastic` module signs in with a real Agentastic account when
  one exists (env token, the Agentastic CLI's `auth.json`, or ctx's saved
  account) and otherwise runs the anonymous guest Supabase path, discovering the
  public anon key from Agentastic's signup bundle. It is registered in the
  provider catalog as `agentastic` (`openai-responses`, base
  `https://api.agentastic.ai/v1`), its `/models` reply is normalized by
  `normalize_agentastic_models` (drops inaccessible/out-of-catalog entries and
  maps `label`/`output_max_tokens`/`reasoning_efforts`), and the Responses
  transport stamps Agentastic's per-turn `client_metadata` (`x-codex-turn-metadata`,
  `session-id`/`thread-id`/`originator` headers) plus a real `session_id` so the
  gateway attributes the turn. `get_dynamic_api_key("agentastic")` resolves the
  live token; both the sync fetcher and the dynamic fetcher normalize its catalog
  and forward the provider's required `User-Agent` on the model fetch.

- **DeepSeek DSML tool calls in text content** — `extract_tool_calls_from_text`
  and `extract_text_and_tool_calls` now read DSML `<|DSML|invoke>` /
  `<|DSML|parameter>` blocks (fullwidth-bar spelling included) alongside the
  legacy `<function=...>` tags: several calls keep their source order,
  attributes may be quoted or bare, a parameter value is JSON when it parses
  and its raw text when `string="true"`, and only closed invocations are lifted
  out of the visible text, so an unterminated DSML block stays as ordinary
  response text. `has_text_tool_calls` sees DSML too, and the turn runner
  counts the text-embedded calls it queues.

- **More Responses request fields are wired through** — `GenerationConfig`
  now carries `response_schema`, `prompt_cache_key`, `parallel_tool_calls` and
  `service_tier`, and the Responses transport sends them as `text.format`
  (native JSON-schema structured output), `prompt_cache_key`,
  `parallel_tool_calls` and `service_tier`. A provider built from an
  `Agent(output_type=...)` or a named agent's `output_type` forwards that
  model's JSON schema, so the answer is constrained instead of only prompted.
  The Chat Completions transport forwards the schema, the session id as cache
  key, and `parallel_tool_calls: false` when `tools.parallel` is off.

- **Encrypted reasoning survives the blocking Responses path** — the
  non-streaming response loop kept only the summary text; it now keeps each
  reasoning item verbatim (`GenerationResponse.reasoning_items`) so a
  stateless `store:false` follow-up can replay its `encrypted_content`.

- **Rejected optional params are remembered per endpoint** — a gateway that
  400s on `temperature`, `top_p` or an unflattened tool schema made every call
  re-probe it: one round trip per rejected field before a token was generated.
  The OpenAI, Responses and Anthropic transports now share one rejection set
  keyed by `(base_url, provider, model, transport)` and pre-apply it
  (`_apply_rejected_params`), so the fallback dance runs once per endpoint.
  `reset_rejected_params()` forgets it (tests, or after an endpoint change).

### Changed
- **Internal cleanup across the `ctx` packages** — dead modules and zero-reference
  helpers were removed and duplicate helpers consolidated in the turn runner,
  prompt registry, provider hooks, OAuth resolution, plugin loader, and git
  helpers. Exported names and cross-package contracts are unchanged.

- **Model-fetch specs register themselves per OAuth provider** — each provider's
  oauth module now builds its `ModelFetchSpec` through
  `ctx.ai.oauth._fetch.model()`, which registers it by slug when the module
  loads, and `builtin_spec()` imports that module on demand. The six
  `model-fetch-*` plugin rows and the duplicate `_builtin_specs` map are gone;
  `ctx.models` remains an optional per-composition override that wins over the
  provider's own spec.

- **The Responses transport sends the system prompt as `instructions`** — it
  used to ride as a `{role: system}` item inside `input`, which is not what the
  Responses API is for: the prompt was replayed as conversation history on
  every turn. System messages are now joined into the top-level `instructions`
  field. Gateways that reject it are not left without a prompt: the field is
  demoted back into `input` as a leading system item on the retry (and the
  learned demotion is replayed on later calls), so the fallback never silently
  drops the prompt. The blocking path also honors learned rejections now, not
  just the streaming one.

- **DeepAI headers stop re-probing the machine on every request** — the OS
  machine id (PowerShell + registry on Windows, `ioreg` on macOS) is now
  detected once per process (`DEEPAI_MACHINE_ID` is still read live so an
  override wins), and a check-in only takes a thread hop when it is actually
  due; the call proof runs inline since it is pure hashing.

- **Dynamic model catalogs are memoized** — `ctx.ai.dynamic_models.cache`
  caches the parsed provider catalog (and negative lookups) instead of decoding
  the sqlite payload on every model lookup, keyed on the store reader, and
  invalidates on write; `clear_catalog_cache()` drops it for tests or
  out-of-band writes. `prepare_for_run` for a model outside the static catalog
  dropped from ~155 ms to under 1 ms per call.

### Removed

- **Unreferenced git and harness helpers** — `ctx.git.gh_cli` (the unused `gh pr list`
  wrapper) and `ctx.git.git_branch` (unused branch reader) were removed, along with
  zero-reference helpers such as `ctx.agent.sdk.skills`,
  `update_available_binaries()`, `format_version()`, and `reset_config()`.

- **The `gh-app` extra is gone** — `cryptography` is a core dependency of
  `ctx-sdk`, so the extra only restated it. `pip install 'ctx-sdk[gh-app]'`
  still works as a plain install; the clear failure message now names
  `cryptography` itself.

- **Unused dev tooling is no longer installed** — `cito` (never referenced)
  and `pyright` (the typecheck is `ty`) left the root dev group, and a stale
  `# pyright: ignore` comment went with them.

- **`top_p`, `frequency_penalty` and `presence_penalty` are no longer sent by the Chat Completions transport** — gateways that reject them made every call pay a 400 round trip, and the defaults are what the models expect anyway. `GenerationConfig` still carries the fields for providers that do use them (Anthropic, Devin).

- **The Junie (JetBrains) OAuth provider** — it never worked end to end, so
  `ctx.ai.oauth.junie`, its `ProviderInfo` entry (ingrazzio base URL,
  `JUNIE_API_KEY`, GPT-6 Luna), its token/availability probes, its model fetcher
  and its `/login` row and flow are gone. Its two tests are removed with it.

### Added

- **`load_skills` caches its discovery** — every caller (prompt builder, skill
  tool, `/skills`, `/reload`) re-walked each skills directory and re-parsed every
  frontmatter: 58 ms cold, and the tool called it twice per lookup. Results are
  now memoized on a `(path, mtime, size)` fingerprint of every SKILL.md, so an
  added, edited or deleted skill is still picked up on the next call, at 1.3 ms
  warm.

- **`Session.get_branch` caches the active branch** — the property rebuilt the
  parent-link walk on every call, and `messages`, `token_totals`,
  `file_changes_summary` and `message_counts` each rebuilt it again: four full
  walks per model call. The branch is now cached and extended in place when an
  append continues it; a lineage rewrite (`move_to`, load) invalidates it.
  `messages` also builds from one walk instead of four.

- **`subq` provider** — SubQ (`https://api.subq.ai/v1`) is now in
  `provider.yaml`: `openai_compat` family with `api: openai-responses`, so it
  leaves via the OpenAI Responses API (like `codex` and `junie`), keyed by
  `SUBQ_API_KEY`, with `fetch_models` against the public `/models` endpoint
  (`openmodelendpoint: true`) so its catalog appears in the model picker
  without a code change.

### Changed
- **Provider catalog updated** — replaced Gitlawb Opengateway with Twigpine at
  `https://api.twigpine.com/v1` (using `TWIGPINE_API_KEY`) and removed the Zyloo
  provider entry.

- **DeepAI moved out of `provider.yaml`** — its entry duplicated a provider
  that already ships an OAuth package in `ctx.ai.oauth.deepai`, while the other
  OAuth providers (`cline`, `codex`, `github-copilot`, `devin`, `junie`) are
  injected by `_get_builtin_oauth_providers`. It now follows the same path: the
  YAML entry is gone and the builtin dict declares its URL, `DEEPAI_API_KEY`,
  fallback models and `/models` fetching. It is also recognised by
  `is_oauth_provider` now, so its stored key is preferred over the env var like
  the other OAuth logins. The per-model `api: openai-responses` note from the
  YAML lives in the dynamic catalog (the `deepai` package's `catalog.py`).

- **DeepAI's billing lane is now 10** — the compiled lane (9) started
  answering `426 lane_version_unsupported`, which took DeepAI's model list and
  check-in down with it. Probing showed lane 10 is the only accepted value
  (11 and above are rejected, and the rejected app-version beacon makes no
  difference), so `LANE_VERSION` is `10`. Verified against the live upstream:
  `/models` returns 35 models again, `/theos` reports `lane_version=10`, and
  `subq-savant-1.4` completes a chat request.

- **The skill catalog is names only** — `formatted_skills` shipped every
  description into the system prompt (1,414 of its 2,121 tokens on a 23-skill
  install) and told upstream models they "MUST load" on partial relevance. It now
  emits `<available_skills>name, name, …</available_skills>` with the two calls
  that turn a name into context (`list`, then `load`), states that skills never
  override `<project_guidelines>`, and costs 204 tokens for the same 23 skills.
  The unused `formatted_skills_index` and its budget/round-robin helpers are
  gone; `formatted_skills` was the only catalog and the only trigger policy.


- **Browser sign-in for the DeepAI provider** — `deepai_login` runs the desktop
  app's PKCE flow (loopback callback on `127.0.0.1`, constant-time `state`
  compare, `exchange/v2` with a legacy fallback and the gateway's retry rules
  for `409`/`5xx`) and writes the resulting key to `~/.ctx/deepai_auth.json`.
  The sign-in origin is pinned to `api.deepai.org`, a malformed `account_id` or
  `legacy_account_ids` in the response is rejected before storage, and headless
  sessions get the URL printed instead of a browser.

- **DeepAI reasoning-effort tiers in the catalog** — models report
  `reasoning: true` but published no `reasoning_options`, so no
  `reasoning_effort` was ever sent and `/thinking` had nothing to offer. Tiers
  (`none`/`low`/`medium`/`high`/`xhigh`/`max`) are now declared during
  normalization. Catalogs carry `CATALOG_SCHEMA_VERSION`, so a snapshot written
  by an older build is refetched instead of serving the missing capabilities for
  the full 6h TTL.

- **`ctx.core.openurl`** — launching a browser detached from the TUI in one
  place (no hijacked tty, no leaked file descriptors), re-exported by
  `ctx.code.browser`.

- **One write path for nested config values** — ten `set_*` helpers in
  `ctx.core.config` repeated the same read/merge/write/reload body. They now
  share `_update_config_value`, and the unreferenced `config_get` /
  `config_set` pair is gone.

- **Provider conversions live once** — `anthropic_sdk` and `openai_sdk` carried
  byte-identical `_convert_user_message` copies; both now call
  `ctx.ai.providers.sanitize.convert_user_message`. Codex's token exchange and
  refresh share `_credentials_from_token_response`, and the mock provider's two
  identical `default_iter` generators are one `_default_scenario`.

### Fixed

- **A skill with no frontmatter `description` is no longer dropped** — discovery
  returned `None` for it, so the skill vanished from the prompt catalog, from
  `/skills` and from the `skill` tool with no explanation, which is exactly the
  case where an author needs one. It now loads, with a description taken from
  the first line of its body (or its name when the body is empty) and a warning
  that says why.

- **Appends after a leaf or checkpoint reach disk** — the first-persist gate
  skipped every entry until an assistant message arrived, even once a leaf, a
  checkpoint or an earlier assistant turn had already written the session row.
  The in-memory branch could then outrun the stored one, and `Session.load`
  came back with a different leaf and silently lost the most recent turn.
  Appends now persist whenever the session has been flushed at least once.

- **Writing a downloaded tool no longer stalls the event loop** — `_download_file`
  did a blocking `open`/write per 8 KiB chunk on the loop thread, and archive
  extraction ran there too; both now happen in `asyncio.to_thread`. The model
  catalog's refresh handler also dropped a redundant
  `except (URLError, Exception)` (the first name is an `Exception` subclass and
  was dead), keeping the broad catch its daemon thread requires.

### Removed

- **Turn snapshots and `/undo` file restoration** — `ctx.agent.snapshot` and
  `ctx.agent.revert` are gone. Snapshots needed `record_turn_snapshot` to run on
  every turn and nothing ever called it, so the shadow-git capture never
  happened, `plan()` always returned empty, and every revert silently fell back
  to a conversation-only rewind while reporting files as restored. With the
  dead path removed, so are the unused `GenerationSettings` dataclass and eight
  unreferenced `ctx.core.store` helpers (`vacuum`, `backup_to`, `stats`,
  `all_session_paths`, `session_entry_count`, `usage_file_total`,
  `clear_prompts`, `prune_session_usage`).

### Changed

- **The DeepAI provider is a package and no longer needs DeepAI Code
  installed** — the 1,698-line `ctx/ai/oauth/deepai.py` is now
  `ctx/ai/oauth/deepai/` (constants, errors, machine, credentials, http, lane,
  proof, checkin, endpoints, chatbody, catalog, hooks) with the public surface
  unchanged. Proof is generated in-process (`DEEPAI_PROOF=off|random`; `helper`
  mode degrades to `off`), the desktop secrets import and
  `get_deepai_native_path` are gone, and credentials come only from
  `DEEPAI_API_KEY` or `~/.ctx/deepai_auth.json`. The beacon app version moves to
  0.3.59 (lane stays 9); wire protocol, check-in cadence and the error taxonomy
  are unchanged.

### Changed

- **A skill has one kind: it is context and a command** — `register_cmd`
  (`true`/`only`), `cmd_info` and the derived `include_in_prompt` are gone from
  `Skill`, `_validate_skill`, the loader and the built-in copy. Every skill is
  injected into the prompt catalog and is reachable as `/<name>`, so a skill
  can no longer exist as a command without being in the catalog, or vice versa.
  `MAX_CMD_INFO_LENGTH` and its export are removed with them.

## [2.0.4] - 2026-12-10

### Fixed

- **Tool-schema compatibility across providers** — Anthropic and OpenAI
  transports flatten `oneOf` tool schemas and retry once after a provider
  rejects them, improving support for gateways that do not accept that schema
  construct.


### Changed

- **`cryptography` is now a core ctx-sdk dependency** — DeepAI's `DAS1`
  secrets decryption needs it at runtime, but it was only in the `gh-app`
  extra, so a plain install (e.g. the `vx` tool environment) silently lost
  native DeepAI credentials. It was already required by `gh-app`.
- **Silent `except Exception: pass` now logs** — the OAuth, provider and agent
  paths that used to swallow a failure (`BaseProvider` stream close, provider
  catalog, model fetcher, credential probes, skill / `AGENTS.md` loading, SDK
  output validation) now log it at debug level with `exc_info=True` instead of
  hiding it. `ruff`'s `S110`/`S112` reject silent handlers and `BLE001` requires
  every remaining broad catch to carry an explicit `# noqa: BLE001` reason.

### Fixed

- **Junie model catalog no longer leaks a coroutine or returns unusable
  models** — `list_junie_models_sync()` evaluated `list_junie_models()` before
  `asyncio.run` raised inside a running loop, leaking a never-awaited
  coroutine (`RuntimeWarning`), and its urllib fallback returned the
  unfiltered listings (models the license answers `477` for) whenever the
  probe cache was cold. The wrapper now detects the running loop first and
  runs the async listing on a fresh loop in a helper thread, so both call
  contexts share the one probe-filtered path; the urllib fallback is gone.
- **System prompt keeps its initial git/env snapshot for the whole session**
  — rebuilds (tool promotion, model switch) re-rendered the git section
  (live `git status` subprocesses) and the env timestamp every time,
  churning the prompt prefix and busting provider prompt-cache reuse for
  the history behind it. The `git`/`env` sections now render once into a
  session-scoped snapshot (`section_snapshot` in `ctx.agent.prompts`)
  replayed verbatim on later rebuilds; the runtime clears it at session
  boundaries (new/load session, explicit context reload).
- **Binary Junie credential/cache files no longer crash their loaders** —
  `load_junie_credentials`, `_cached_license_free` and `_read_probe_cache`
  caught `json.JSONDecodeError` but not the `UnicodeDecodeError` that
  `read_text(encoding="utf-8")` raises first on non-UTF-8 bytes (e.g. byte
  `0x98` at position 4), so a corrupt auth file propagated instead of
  reading as absent. All three now catch `UnicodeDecodeError` too.
- **Streaming patch diffs now work on every provider** — Devin yielded
  tool-call fragments with no parsed snapshot (`partial_arguments=None`),
  and the TUI renders the `apply_patch` diff from snapshots only, so Devin
  showed no diff until the call ended while Chat/Responses/Anthropic
  streamed it live. Devin now computes partials with
  `ToolCallArgumentsStream` like the other providers (and finishes through
  its tolerant parser), and the turn runner derives a snapshot from the
  accumulated argument text whenever a provider omits one — covering
  batch-style `tool_calls` chunks and future transports that stream raw
  fragments only.
- **Session pruning no longer crashes on a naive timestamp** — a stored
  `modified` value without a timezone was compared to an aware `cutoff` and
  raised `TypeError`, aborting the prune for that bucket. Stored times are now
  read as UTC before the age check.

### Security

- **Hook `if_condition` runs through a whitelist, not `eval`** — the condition
  is parsed to an AST and evaluated against a fixed set of nodes (literals,
  context names, `and`/`or`/`not` and comparisons). Calls, attribute access and
  subscripts are refused, so a hostile condition such as
  `().__class__.__bases__[0].__subclasses__()` can no longer escape; an
  unsupported condition falls back to running the hook.

## [2.0.4] - 2026-12-06

### Added

- **`ctx.ai.oauth.freepi` mirrors free-pi-cli 0.6.30** — the credential file's
  `issuer` now sets the API origin (`FREEPI_BASE_URL` still overrides it), so a
  token minted for another deployment is used against the deployment that issued
  it. `fetch_freepi_ad()`, `fetch_freepi_me()` and `fetch_freepi_client_version()`
  expose the endpoints the CLI uses.
- **`/me` and `/client-version`** — read helpers for the account's standing
  (credits left of the day's allowance, dollar cap, tier, lane, refill time) and
  the client version document (`min`, `latest`, offered models).

### Changed

- **Ad requests carry the client the service was built for** — `/ads/next` now
  sends `x-client-version`, `x-client-os`, `x-client-arch`, `x-ad-layout: 2`,
  `x-turn-id`, `x-client-timezone`, `x-client-locale` and the base64url
  `x-ad-context` prompt context, capped at the 1 KB the server reads.
- **Impressions are acknowledged the CLI's way** — the Gravity `imp_url` is fired
  only for a `source: "gravity"` ad on a `trygravity.ai`/`.com` host, and
  `/ads/impression` is posted with `imp_fired` only after it actually fired.
- **`ensure_freepi_ad_impression` is now the TTL wrapper** over `fetch_freepi_ad`,
  so the ad-fetch and impression path has one implementation instead of two.
- **`ctx.ai.providers.openai_sdk`** passes the last user turn as creative
  targeting context on a FreePi turn.
- **`ctx.ai.provider_catalog`** reports `x-client-version` 0.6.30 and the pi
  user agent for FreePi.
- **FreePi models report the client's limits** — `/client-version` publishes no
  context or output sizes, so the `freepi` catalog now takes them from
  free-pi-cli 0.6.30's own table (`FREEPI_CONTEXT_WINDOWS`,
  `freepi_context_window()`): 420 000 for `particle` and the `deepseek-v4*` /
  `glm-5.3-flash` group, 262 144 for anything unnamed, and the CLI's
  32 768-token output cap — replacing models.dev's upstream figures
  (`particle` had been 1 048 576 / 131 072).

### Fixed

- **FreePi's ad-funded models no longer spend credits** — the server leaves a
  completion off the day's credit allowance only while its `User-Agent` is the
  pi SDK's, so `particle`, DeepSeek V4.1 Flash and the other
  `access: "free_unlimited"` models were billed from CTX while free-pi-cli ran
  them for nothing. The `freepi` provider now sends
  `pi (<os> <release>; <arch>)` from the new
  `ctx.ai.oauth.freepi.freepi_user_agent()`.
- **FreePi model metadata is read as published** — the catalog's `display_name`
  is the label and `free`/`access` say which models are free, but both parsers
  split the long `name` on its colon, listing `particle` as "limited time" with
  `is_free` false.

## [0.1.0] - 2026-11-24

### Added

- **Initial release** — ctx-sdk is the core agent harness extracted from the monolithic `vtx-coding-agent` package. It provides the agent loop, sessions, tools, plugin composition, MCP client, 65 LLM providers, and a Python SDK.
- **`ctx.protocol`** — leaf package: message, stream, and tool-contract types. Imports nothing from `ctx`.
- **`ctx.telemetry`** — leaf package: spans, processors, console and JSONL exporters.
- **`ctx.git`** — Git and GitHub integration: GitHub App auth, commit attribution, workspace snapshots. (It originally also shipped a `gh` CLI wrapper and a branch reader, since removed.)
- **`ctx.core`** — Agent events, permission gate, compaction, config schema and paths, theme registry.
- **`ctx.ai`** — The LLM layer: provider catalog, OAuth, SDK adapters, model catalog, tool parsing.
- **`ctx.agent`** — Product-neutral harness: loop, turn engine, sessions, tool registry, prompts, hooks, goals, SDK.
- **`ctx.mcp`** — Dependency-free MCP client with stdio, Streamable HTTP, and in-memory transports; OAuth sign-in for remote servers.
- **`ctx.codemode`** — Confined code-mode sandbox with enforced budgets (`max_tool_calls`, `max_output_tokens`, `memory_limit_bytes`).
- **`ctx.term`** (partial) — Product-neutral terminal UI primitives shared with ctx-term via `pkgutil.extend_path`.
- **Optional dependencies** — `[term]` for terminal UI building blocks, `[gh-app]` for GitHub App authentication.

### Changed

- **Monorepo split** — the harness was extracted from `vtx-coding-agent` and reorganized into ten focused packages under `ctx`. The dependency direction is `protocol`/`telemetry` → `core`, `git`, `ai` → `agent` → product packages.
- **One module path per concern** — all re-export shims and duplicate module paths were removed. Every name has a single home.
- **Lazy barrel imports** — `__init__.py` files now resolve lazily through PEP 562 `__getattr__`, cutting startup time roughly in half.
