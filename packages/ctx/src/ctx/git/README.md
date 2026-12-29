# ctx.git

Everything ctx needs from git and the GitHub API: a `Co-Authored-By` trailer on agent commits, GitHub App authentication for bot identity and push tokens, and content-addressed workspace snapshots for session rewind. Mutating worktree operations (stage, commit, push) stay in the bash tool; this package supplies attribution, credentials and snapshot trees.

`__init__.py` is a docstring with no re-exports, so **import from the submodules**, never from the package root:

- `ctx.git.attribution` - the managed `commit-msg` hook that signs commits with a trailer.
- `ctx.git.gh_app` - JWT minting, installation tokens, bot user identity, and per-repo push credentials.
- `ctx.git.snapshots` - content-addressed worktree snapshots in a private git store.

It is **not** a leaf: `gh_app` and `snapshots` read `ctx.core.paths.get_config_dir`, and `snapshots_enabled()` reads `ctx.core.config.get_config`, so it sits above `ctx.core`.

## Commit attribution

The trailer model leaves the human as author and appends a `Co-Authored-By:` line. Because an agent runs arbitrary `git commit` command lines, the injection point is a `commit-msg` hook; an existing hook is preserved as `commit-msg.pre-ctx` and chained.

```python
from ctx.git.attribution import install_hook, hook_status

install_hook()  # installs/updates the managed hook in the current repo
print(hook_status())  # 'installed' | 'not installed' | foreign-hook message
```

- `DEFAULT_TRAILER` is the static `Co-Authored-By: ctx-agent <ctx-agent@users.noreply.github.com>` line.
- `default_trailer()` signs with the configured GitHub App's `slug[bot]` identity when one is configured, and falls back to `DEFAULT_TRAILER` on any failure.
- `append_trailer(message, trailer=DEFAULT_TRAILER)` adds the trailer once as its own trailing paragraph (pure text helper; the hook itself uses `git interpret-trailers`).
- `install_hook(repo=None, trailer=DEFAULT_TRAILER)` writes the hook (`0755`), moving a foreign hook to `commit-msg.pre-ctx` first and refusing if that backup already exists. It rewrites the file only when its content changed.
- `remove_hook(repo=None)` removes ours and restores a chained hook; returns whether anything was removed.
- `is_managed(path)` checks for the marker line the hook contains.
- `repo_root(repo=None)`, `hooks_dir(repo)` and `hook_path(repo)` resolve paths (worktrees move the hooks directory out of `.git`, so `hooks_dir` asks git).
- Setting `CTX_ATTRIBUTION=0` makes the installed hook exit without touching the message.

`vx attribution status|install|remove` is the CLI wrapper in `ctx.code`; startup installs the hook based on the `/settings` toggle.

## GitHub App identity

`gh_app` signs bot commits so a ctx-made commit is attributed and verified as the App rather than as a raw token.

```python
from ctx.git.gh_app import committer_identity, GitHubAppConfig, is_configured

cfg = GitHubAppConfig.load()
if cfg is not None and is_configured():
    name, email, bot_id = committer_identity(cfg)
    # ('ctx-gh[bot]', '<id>+ctx-gh[bot]@users.noreply.github.com', <id>)
```

- `GitHubAppConfig` is the config dataclass: `app_id`, `app_slug`, `pem_path`, `commit_as_bot=True`, `push_remote_owner`, `push_remote_repo`. `.load(path=None)` reads the JSON config, returning `None` when the file is absent; `.save(path=None)` writes it with `chmod 0600`; `.pem` returns the RSA private key text.
- `is_configured()` is stricter than "the config file exists" - it also checks that the PEM is readable.
- `make_jwt(cfg)` mints a 10 minute RS256 JWT signed with the App key, `iss` set to the App ID and `iat` backdated 30 seconds to tolerate clock skew.
- `get_installation_token(cfg, owner, repo)` returns a 1 hour installation token, cached in-process and refreshed 5 minutes before the real expiry.
- `get_bot_user_id(cfg, jwt_token=None)` returns the numeric ID of the `slug[bot]` **machine account**, cached 1 hour in memory and 24 hours on disk keyed by App ID. This is the one that is easy to get wrong: using the App ID here produces an unverified commit with no `[bot]` badge.
- `committer_identity(cfg)` returns `(name, email, bot_user_id)` for that same machine account. `attribution.default_trailer()` is the consumer that turns it into a commit trailer.
- `parse_remote(url)` and `remote_owner_repo(path)` extract `(owner, repo)` from GitHub remote URLs (ssh, https and `ssh://` forms).
- `token_for(owner="", repo="")` returns a fresh installation token, falling back to the push target saved by `configure_repo` and then the cwd's `origin` remote.
- `configure_repo(path=None, *, owner="", repo="", token_command="ctx gh-app token")` saves the push target and installs a refreshing git credential helper (no token is written into `.git/config` or the remote URL).

`repo_root` is defined here in `attribution` and re-exported from `gh_app` for convenience. Config and the bot-id cache live under `get_config_dir() / "gh_app"`, normally `~/.ctx/gh_app/config.json` and `bot_user_id.json`. The config is written `0600`; the bot-id cache is not.

The CLI is `vx gh-app status|setup|configure-repo|token`.

## Workspace snapshots

`SnapshotStore` keeps one private bare-style git directory per workspace under `get_config_dir() / "snapshots" / <digest>`. A capture stages the worktree into that store's index (so the workspace's own `.gitignore` applies) and writes a tree object whose id names the file contents. The user's repository is never written to.

```python
from ctx.git.snapshots import SnapshotStore

store = SnapshotStore.for_workspace(".")
first = store.capture()  # tree id, or None when disabled/failed
second = store.capture()
store.changed_files(first, second)  # project-relative paths that differ
store.restore({"a.txt": first})  # check out a.txt from tree `first`
```

- `for_workspace(workdir)` caches one store per resolved workdir + config dir pair.
- `capture()` returns the tree id (`None` if git is missing or capture fails; failures are logged and disable the store).
- `changed_files(start, end)` returns paths whose contents differ between two trees.
- `restore(files)` validates every tree first, checks present paths out, and removes paths absent from their tree (so a pruned snapshot raises `SnapshotError` instead of deleting files).
- `prune(now=None)` drops old trees and unreachable loose objects, returning the object count removed; a capture prunes automatically at most once an hour. `SNAPSHOT_KEEP_DAYS` (7) and `SNAPSHOT_KEEP_RECENT` (50) bound what stays, and whole stores unused for `SNAPSHOT_WORKSPACE_MAX_AGE_DAYS` (30) are swept.
- `snapshots_enabled()` reads the `experimental.snapshots` config toggle; callers in `ctx.agent.loop` and `ctx.code` gate on it.

## Not here

Pushing, committing and diffing the user's repo stay in the bash tool. Session and project state are `ctx.agent`. The only network calls anywhere in this package are to `https://api.github.com` from `gh_app`. There is no credential vault - the PEM path lives in a JSON file and the key itself is wherever GitHub's manifest flow left it.
