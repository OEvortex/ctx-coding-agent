# Skills

How vx discovers and registers skills: what ships inside the package, how ctx's skill loader picks them up, and how the model loads one. The frontmatter schema and on-disk discovery rules are ctx's; this page covers only what vx adds on top.

## What vx ships

`packages/code/src/ctx/code/__init__.py` runs one line at import:

```python
register_skills_package("ctx.code")
```

That tells ctx's skill system that the `vx` package owns a `builtin_skills/` directory. The call is eager on purpose: the loader builds the catalog during startup, before anything else in vx is imported, and a lazy registration would arrive after the catalog was built.

vx's bundled skills live at `packages/code/src/ctx/code/builtin_skills/<category>/<skill>/SKILL.md`. Three ship today:

| Skill | Category | Purpose |
|---|---|---|
| `swarm` | `meta` | The coordinator playbook for the swarm feature: how to split work, brief workers, keep the board moving, use channels, workspaces, forks, and models. See [swarm.md](swarm.md) |
| `clone-site` | `reverse-engineering` | Rebuild a public site's front end from the live page |
| `rea` | `reverse-engineering` | Reverse-engineer a binary or bundle back to readable source |

Every skill is both context and a command: typing `/swarm <task>` in vx renders the skill body through `render_skill_prompt` (`$ARGUMENTS` is replaced by the typed text) and runs it as a normal turn, and the skill is also named in `<available_skills>` so the model can load it with the `skill` tool unprompted. There is no opt-in flag and no second class of skill.

## How discovery works

vx does not implement its own discovery; it rides ctx's. `register_skills_package("ctx.code")` registers the package so ctx's `load_builtin_cmd_skills` walks `builtin_skills/` two levels deep (`<category>/<skill>/SKILL.md`) and merges the result into the prompt catalog behind the on-disk skills — a project or user skill with the same name wins.

The on-disk sources are ctx's, unchanged:

1. `<cwd>/.agents/skills/`, then each ancestor up to the git root
2. `~/.agents/skills/`
3. `<ctx config dir>/skills/` (normally `~/.ctx/skills/`), marked `bundled`

`sync_builtin_skills` copies registered package skills into `~/.ctx/skills/` on context load, so vx's `swarm` skill also appears there as a synced copy.

Frontmatter is parsed by ctx's loader: `name`, `description` (required), `category`. See `packages/ctx/src/ctx/agent/context/skills.py` for the full schema; vx changes none of it.

`/skills` in the TUI lists whatever `runtime.context.skills` holds, grouped by category with `local ·` prefixed to non-bundled project skills, and prints any `skill_warnings` first (`commands/system.py:140`).

## The `skill` tool

vx ships its own `SkillTool` (`tools/skill.py`) rather than reusing ctx's managing version. It is deliberately smaller: **load and list only**.

| Parameter | Meaning |
|---|---|
| `action` | `load` (default) reads `name`; `list` names every skill with a one-line description |
| `name` | Skill name as listed in `<available_skills>` |
| `file` | Optional path inside the skill directory, instead of `SKILL.md` |

The system prompt carries the **names only** (`<available_skills>a, b, c</available_skills>`), never the descriptions. Descriptions are the bulk of a catalog — 1.4k of its 2.1k tokens on a 23-skill install — and shipping them every turn invited loads on partial matches; one `skill(action="list")` call returns them, truncated to 110 chars each, so the prompt pays only for the skills a model actually chooses.

A loaded body is capped at 12k characters (`MAX_CONTENT_CHARS`); past that the result ends with the `read(path=…, start_line=…)` call that continues it.

`find_skill` resolves a name through `load_skills(cwd)` (project + global on-disk) merged with `load_builtin_cmd_skills()` (packaged `builtin_skills/` trees, including vx's). First match wins.

The result is a `<skill_content name="...">` block containing the frontmatter-stripped body, the skill's base directory ("relative paths in this skill are relative to that directory"), and up to 10 sibling files so scripts and references are discoverable. There are no `create`/`edit`/`delete` actions — authoring a skill is a file edit, which `apply_patch` covers.

## Slash-command skills

Every skill doubles as `/<name>`: `_skill_command` in `commands/__init__.py` matches the typed command against `context.skills`, renders the body with `render_skill_prompt`, adds a `UserTurn` row for `/<name> <args>`, and enqueues it as a prompt. This is the only skill path that costs a model turn without the model choosing it.

Skill commands are tried **after** built-ins and extension commands, so a skill can never shadow `/model`, `/board`, or an extension's command — those names are claimed first.

## Reloading

`/reload` rebuilds the context (`rt.reload_context()`), which re-runs skill discovery and re-syncs bundled skills, so adding or editing a `SKILL.md` needs no restart.

## See also

- [commands.md](commands.md) for the slash-command router
- [swarm.md](swarm.md) for the bundled `swarm` skill's feature
- `packages/ctx/src/ctx/agent/context/skills.py` for ctx's full skill schema and discovery
