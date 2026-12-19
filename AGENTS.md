# Agent Guidelines

## Repo layout

- Repo root: `/home/vortex/Desktop/CODEBASE/Projects/Agent/VTX` (run commands from here).
- Workspace packages: `packages/ctx` (core), `packages/code` (ctx-code TUI), `packages/term` (terminal UI library), `packages/vx` (vx TUI).
- SDK base types such as `GenerationConfig` live under `ctx.ai.sdk` (for example `ctx.ai.sdk.base`); there is no `ctx.agent.sdk` package.

## Code Style

- Don't add trivial docstrings. Only add docstrings when explaining complex functionality.
- This project uses `uv`. Run `uv run ruff format .` after editing or creating any files.
- If generating and running a Python script, use `uv run python` instead of `python`.

## Testing

- If the user asks for e2e tests then run the ctx-tmux e2e test if available
- Never run the full test suite unless the user explicitly asks for it. It is slow and resource intensive.
- Test only those files that are relevant to the changes made. If you are unsure, ask the user for clarification.
- Don't run tests that are not relevant to the changes made. If you are unsure, ask the user for clarification.

## Tooling gotchas

- The `bash` tool runs commands under `zsh`: use `=` (not `==`) in `[ ... ]`/`[[ ... ]]` comparisons, and quote variables.
- Prefer a short single-purpose command or a small `uv run python` script over long `&&` chains and multi-step heredocs; when a heredoc fails midway, fix the failing assumption instead of re-running the whole chain.
- Before scripting against a module, confirm the API exists (`rg "def name" packages/...`); ad-hoc scripts have failed on assumed attributes like `DiffOutput.render` and assumed dict keys like `payload`/`seq`.
- Before `pytest <path>`, confirm the file exists (`rg --files | rg test_...`); runs against missing test files waste a turn.
- `apply_patch` ops must each include `path` plus the exact current search text; read the file first instead of guessing content or whitespace.

## Skills

- Ctx supports registering a skill as a slash command by setting `register_cmd: true` in the SKILL.md frontmatter. If a user asks for a "registered" skill, include this field.

## Committing code

- If the user tells you to commit code, look at all the changes and create multiple commits if needed based on logical groupings
- Follow commit message conventions: `docs:`, `feat:`, `fix:`, `build:`, etc. for the commit prefix

## Pushing

- If the user asks to push code, run these checks first, in this order, one at a time:
  1. `uv run ruff format .`
  2. `uv run ruff check .`
  3. `uv run ty check .`
  4. `uv run python -m pytest <paths for the test files relevant to the staged changes>`
- Never run the full test suite as part of a push check. Target only the test files that cover what changed; if you cannot tell which tests apply, ask the user.
- If any step fails, stop and report the warnings/errors back to the user, then ask for next steps. Only push when every step passes without issues.

## Codebase Search

- Do not use vortexa. Use `rg`/`grep` and read the relevant files instead.

## vx

- New vx UI/feature additions (for example ads or status-line items) should be implemented through plugins, not hard-coded in `app.py`.
- When Tag, publish to PyPI, and create GitHub release for Ctx with validation and rollback-safe steps, read `.agents/skills/ctx-release-publish/SKILL.md` and follow it.
- When E2E testing of ctx using tmux sessions; IMPORTANT: only trigger this skill when user asks for e2e testing of ctx, read `.agents/skills/ctx-tmux-test/SKILL.md` and follow it.
