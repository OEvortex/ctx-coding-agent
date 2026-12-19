"""The /dream consolidator: digests, the plan contract, and the command path."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from ctx.agent.session import Session
from ctx.code.app import VxApp, _graft_commands
from ctx.code.commands import CommandsMixin
from ctx.code.commands.dream import parse_dream_args, plan_sections
from ctx.code.tui import blocks
from ctx.core import dream, store
from ctx.protocol.types import TextPart
from ctx.term.terminal import Terminal

AGENTS = "# Repo\n- Run tests with `uv run pytest`.\n"


def msg(role: str, **fields: Any) -> dict[str, Any]:
    return {"type": "message", "id": f"e-{role}", "message": {"role": role, **fields}}


def session_entries(count: int = 5) -> list[dict[str, Any]]:
    entries = [
        msg("user", content="make the tests pass in packages/code"),
        msg(
            "assistant",
            content=[
                {"type": "text", "text": "Running pytest to see the failure."},
                {
                    "type": "tool_call",
                    "id": "c1",
                    "name": "bash",
                    "arguments": {"command": "uv run pytest -q"},
                },
            ],
        ),
        msg(
            "tool_result",
            tool_call_id="c1",
            tool_name="bash",
            content=[{"type": "text", "text": "ModuleNotFoundError: no module named foo"}],
            is_error=True,
        ),
        msg("assistant", content=[{"type": "text", "text": "Fixed by installing foo."}]),
        msg("user", content="great, thanks"),
    ]
    return entries[:count]


class TestDigest:
    def test_short_sessions_are_skipped(self):
        assert dream.digest_session("s1", session_entries(2)) is None

    def test_a_session_that_ran_dream_is_skipped(self):
        entries = [msg("user", content="/dream --dry-run"), *session_entries(3)]
        assert dream.digest_session("s1", entries) is None

    def test_the_digest_carries_errors_commands_and_paths(self):
        entries = [
            *session_entries(),
            msg(
                "assistant",
                content=[
                    {
                        "type": "tool_call",
                        "id": "c2",
                        "name": "read",
                        "arguments": {"path": "a/b.py"},
                    }
                ],
            ),
        ]
        digest = dream.digest_session("abcdef1234567890", entries, datetime.now(UTC))
        assert digest is not None
        assert "ModuleNotFoundError" in digest.digest
        assert "uv run pytest -q" in digest.digest
        assert "a/b.py" in digest.digest
        assert digest.tool_errors == 1

    def test_secrets_never_reach_the_digest(self):
        token = "sk-" + "a1b2c3d4e5f6g7h8i9j0k1l2"
        entries = [*session_entries(), msg("user", content=f"my key is {token}")]
        digest = dream.digest_session("s1", entries)
        assert digest is not None
        assert token not in digest.digest
        assert "[redacted credential]" in digest.digest

    def test_redaction_leaves_ordinary_code_alone(self):
        body = "def load(path: str) -> None:\n    return read(path)"
        assert dream.redact_secrets(body) == body


class TestProposal:
    def test_fenced_json_is_accepted(self):
        raw = (
            "Here you go:\n```json\n"
            + json.dumps(
                {
                    "keepBase": False,
                    "summary": "recorded the test command",
                    "changes": [
                        {
                            "scope": "project",
                            "path": "AGENTS.md",
                            "action": "add",
                            "summary": "record the test command",
                            "reason": "tests only passed after uv run pytest",
                        }
                    ],
                    "edits": [
                        {
                            "scope": "project",
                            "path": "AGENTS.md",
                            "action": "write",
                            "content": AGENTS,
                        }
                    ],
                }
            )
            + "\n```"
        )
        proposal = dream.parse_proposal(raw)
        assert proposal is not None
        assert proposal.summary == "recorded the test command"
        assert len(proposal.edits) == 1

    def test_keep_base_with_edits_is_rejected(self):
        raw = json.dumps(
            {
                "keepBase": True,
                "summary": "x",
                "changes": [
                    {
                        "scope": "project",
                        "path": "AGENTS.md",
                        "action": "add",
                        "summary": "x",
                        "reason": "x",
                    }
                ],
                "edits": [
                    {"scope": "project", "path": "AGENTS.md", "action": "write", "content": "x"}
                ],
            }
        )
        assert dream.parse_proposal(raw) is None

    def test_no_json_is_rejected(self):
        assert dream.parse_proposal("nothing to change") is None


class TestValidation:
    def surfaces(self, tmp_path: Path) -> tuple[dream.Surface, dream.Surface]:
        return dream.project_surface(tmp_path), dream.global_surface()

    def make(
        self, tmp_path: Path, edits: list[dict[str, Any]], *, existing: bool = False
    ) -> dream.Validation:
        project, glob = self.surfaces(tmp_path)
        changes = [
            {
                **edit,
                "action": (
                    "remove" if edit["action"] == "delete" else ("update" if existing else "add")
                ),
            }
            for edit in edits
        ]
        proposal = dream.Proposal(keep_base=False, summary="s", changes=changes, edits=edits)
        return dream.apply_and_validate(project, glob, {}, {}, proposal)

    def edit(self, rel: str, content: str, scope: str = "project") -> dict[str, Any]:
        return {
            "scope": scope,
            "path": rel,
            "action": "write",
            "content": content,
            "summary": "s",
            "reason": "r",
        }

    def test_agents_md_write_is_valid(self, tmp_path):
        check = self.make(tmp_path, [self.edit("AGENTS.md", AGENTS)])
        assert check.ok, check.errors
        assert check.after_project["AGENTS.md"] == AGENTS

    def test_a_path_outside_the_surface_is_refused(self, tmp_path):
        check = self.make(tmp_path, [self.edit("src/app.py", "print(1)")])
        assert not check.ok
        assert any("outside the editable surface" in e for e in check.errors)

    def test_agents_md_over_the_cap_is_refused(self, tmp_path):
        check = self.make(
            tmp_path, [self.edit("AGENTS.md", "x" * (dream.ALWAYS_ON_MAX_CHARS + 1))]
        )
        assert not check.ok
        assert any("over the" in e for e in check.errors)

    def test_a_skill_without_a_description_is_refused(self, tmp_path):
        content = "---\nname: lint\n---\n\nRun ruff.\n"
        rel = ".agents/skills/lint/SKILL.md"
        check = self.make(
            tmp_path,
            [
                self.edit(
                    "AGENTS.md", AGENTS + "- When linting, read `.agents/skills/lint/SKILL.md`\n"
                ),
                self.edit(rel, content),
            ],
        )
        assert not check.ok
        assert any("description" in e for e in check.errors)

    def test_a_valid_skill_gets_its_trigger_line_automatically(self, tmp_path):
        rel = ".agents/skills/lint/SKILL.md"
        content = "---\nname: lint\ndescription: lint the repo\n---\n\nRun ruff.\n"
        check = self.make(tmp_path, [self.edit("AGENTS.md", AGENTS), self.edit(rel, content)])
        assert check.ok, check.errors
        assert check.autotriggered["project"] == ["lint"]
        assert ".agents/skills/lint/SKILL.md" in check.after_project["AGENTS.md"]

    def test_missing_script_reference_is_refused(self, tmp_path):
        rel = ".agents/skills/lint/SKILL.md"
        content = "---\nname: lint\ndescription: lint\n---\n\nRun `scripts/check.sh`.\n"
        check = self.make(
            tmp_path, [self.edit("AGENTS.md", AGENTS + "- lint\n"), self.edit(rel, content)]
        )
        assert not check.ok
        assert any("scripts/check.sh" in e for e in check.errors)

    def test_an_existing_unmentioned_skill_is_left_alone(self, tmp_path):
        # A synced bundled skill (or one the user wrote) must not get a trigger
        # line injected into AGENTS.md, and its own shape must not gate a plan.
        project, glob = self.surfaces(tmp_path)
        existing = {
            "AGENTS.md": AGENTS,
            ".agents/skills/lint/SKILL.md": (
                "---\nname: lint\ndescription: lint\n---\n\nRun ruff.\n"
            ),
        }
        proposal = dream.Proposal(
            keep_base=False,
            summary="s",
            changes=[
                {
                    "scope": "project",
                    "path": "AGENTS.md",
                    "action": "update",
                    "summary": "s",
                    "reason": "r",
                }
            ],
            edits=[
                {
                    "scope": "project",
                    "path": "AGENTS.md",
                    "action": "write",
                    "content": AGENTS + "- Run tests.\n",
                }
            ],
        )
        check = dream.apply_and_validate(project, glob, existing, {}, proposal)
        assert check.ok, check.errors
        assert check.autotriggered["project"] == []
        assert "lint" not in check.after_project["AGENTS.md"]

    def test_an_existing_agents_md_cannot_be_emptied(self, tmp_path):
        project, glob = self.surfaces(tmp_path)
        proposal = dream.Proposal(
            keep_base=False,
            summary="s",
            changes=[
                {
                    "scope": "project",
                    "path": "AGENTS.md",
                    "action": "update",
                    "summary": "s",
                    "reason": "r",
                }
            ],
            edits=[{"scope": "project", "path": "AGENTS.md", "action": "write", "content": " "}],
        )
        check = dream.apply_and_validate(project, glob, {"AGENTS.md": AGENTS}, {}, proposal)
        assert not check.ok
        assert any("cannot be emptied" in e for e in check.errors)


class TestSave:
    def test_writes_backups_and_deletes(self, tmp_path):
        project = dream.project_surface(tmp_path / "repo")
        project.root.mkdir(parents=True)
        (project.root / "AGENTS.md").write_text("old")
        changes = [
            dream.FileChange(root=project.root, rel="AGENTS.md", before="old", after="new"),
            dream.FileChange(
                root=project.root, rel=".agents/skills/x/SKILL.md", before=None, after="skill"
            ),
        ]
        backup = tmp_path / "backups"
        dream.save_harness_changes(backup, [(changes, "project-abc")], datetime.now(UTC))
        assert (project.root / "AGENTS.md").read_text() == "new"
        saved = list(backup.rglob("AGENTS.md"))
        assert len(saved) == 1 and saved[0].read_text() == "old"
        assert not list(backup.rglob("SKILL.md"))

    def test_a_concurrent_change_rolls_back_the_applied_edits(self, tmp_path):
        root = tmp_path / "repo"
        root.mkdir()
        (root / "AGENTS.md").write_text("original")
        (root / "B.md").write_text("edited by someone else")
        changes = [
            dream.FileChange(root=root, rel="AGENTS.md", before="original", after="changed"),
            dream.FileChange(root=root, rel="B.md", before="other", after="tampered"),
        ]
        with pytest.raises(RuntimeError, match="changed during review"):
            dream.save_harness_changes(tmp_path / "b", [(changes, None)])
        assert (root / "AGENTS.md").read_text() == "original"


class TestPlan:
    def test_the_plan_names_the_change_and_its_reason(self):
        proposal = dream.Proposal(
            keep_base=False,
            summary="recorded the test command",
            changes=[
                {
                    "scope": "project",
                    "path": "AGENTS.md",
                    "action": "add",
                    "summary": "record test command",
                    "reason": "tests failed until uv run pytest",
                }
            ],
            edits=[],
        )
        sections = plan_sections(proposal, 2, {"project": ["lint"], "global": []})
        text = "\n".join(f"{label} {detail}" for _, rows in sections for label, detail in rows)
        assert "Add AGENTS.md" in text
        assert "tests failed until uv run pytest" in text
        assert "lint" in text
        assert "Reviewed 2 recent sessions" in text


class StubTerminal:
    _fd = -1

    def size(self) -> tuple[int, int]:
        return 24, 100

    def write(self, data: str) -> None:
        pass

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass


class FakeProvider:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list[dict[str, Any]] = []
        self.name = "fake"

    async def stream(self, messages: Any, **kwargs: Any) -> Any:
        self.calls.append({"messages": messages, **kwargs})

        async def gen():
            yield TextPart(text=self.reply)

        return gen()


@pytest.fixture
def isolated_ctx(tmp_path, monkeypatch):
    cfg = tmp_path / ".ctx"
    cfg.mkdir()
    monkeypatch.setattr("ctx.core.paths.get_config_dir", lambda: cfg)
    monkeypatch.setattr(store, "db_path", lambda: cfg / "ctx.db")
    monkeypatch.setattr(dream, "get_config_dir", lambda: cfg)
    monkeypatch.setattr("ctx.code.commands.dream.get_config_dir", lambda: cfg)
    return cfg


def proposal_json(content: str = AGENTS) -> str:
    return json.dumps(
        {
            "keepBase": False,
            "summary": "recorded the test command",
            "changes": [
                {
                    "scope": "project",
                    "path": "AGENTS.md",
                    "action": "add",
                    "summary": "record the test command",
                    "reason": "tests only passed after uv run pytest",
                }
            ],
            "edits": [
                {"scope": "project", "path": "AGENTS.md", "action": "write", "content": content}
            ],
        }
    )


def make_app(tmp_path: Path, provider: FakeProvider) -> VxApp:
    _graft_commands(VxApp, CommandsMixin)
    app = VxApp(cwd=str(tmp_path), terminal=cast(Terminal, StubTerminal()))
    app._ready = asyncio.Event()
    app._ready.set()
    app._draw = lambda *args, **kwargs: None
    app.runtime = cast(
        Any, SimpleNamespace(provider=provider, session=SimpleNamespace(id="current-session"))
    )
    return app


def seed_session(tmp_path: Path) -> SimpleNamespace:
    path = str(tmp_path / "sessions" / "tiny.jsonl")
    for i, entry in enumerate(session_entries()):
        store.put_entry(path, i, {**entry, "id": f"{entry['id']}-{i}"})
    return SimpleNamespace(
        id="session-1", path=path, modified=datetime.now(UTC) - timedelta(minutes=5)
    )


class TestApply:
    def test_approving_the_plan_writes_the_file_and_marks_reviewed(
        self, tmp_path, isolated_ctx, monkeypatch
    ):
        info = seed_session(tmp_path)
        monkeypatch.setattr(Session, "list", classmethod(lambda cls, cwd: [info]))
        app = make_app(tmp_path, FakeProvider(proposal_json()))

        async def run() -> None:
            app._handle_slash("/dream")
            await asyncio.sleep(0.1)
            menu = app._menu
            assert menu is not None
            yes = next(item for item in menu["items"] if item.value == "yes")
            menu["on_select"](yes)
            await asyncio.sleep(0.1)

        asyncio.run(run())
        assert (tmp_path / "AGENTS.md").read_text() == AGENTS
        assert dream.load_state(tmp_path).get("lastDreamAt")


class TestDryRun:
    def test_dry_run_shows_the_plan_and_writes_nothing(self, tmp_path, isolated_ctx, monkeypatch):
        info = seed_session(tmp_path)
        monkeypatch.setattr(Session, "list", classmethod(lambda cls, cwd: [info]))
        provider = FakeProvider(proposal_json())
        app = make_app(tmp_path, provider)

        async def run() -> None:
            app._handle_slash("/dream --dry-run")
            await asyncio.sleep(0.1)

        asyncio.run(run())
        plans = [b for b in app.viewport.blocks if isinstance(b, blocks.Sections)]
        assert plans and plans[0].title == "Dream plan"
        assert "dry run" in plans[0].detail
        assert not (tmp_path / "AGENTS.md").exists()
        assert dream.load_state(tmp_path) == {}
        assert provider.calls and provider.calls[0]["max_tokens"] == dream.DREAM_MAX_TOKENS
        assert "session-1" in provider.calls[0]["messages"][0].content

    def test_a_keep_base_reply_marks_the_folder_reviewed(
        self, tmp_path, isolated_ctx, monkeypatch
    ):
        info = seed_session(tmp_path)
        monkeypatch.setattr(Session, "list", classmethod(lambda cls, cwd: [info]))
        reply = json.dumps(
            {"keepBase": True, "summary": "nothing durable to keep", "changes": [], "edits": []}
        )
        app = make_app(tmp_path, FakeProvider(reply))

        async def run() -> None:
            app._handle_slash("/dream")
            await asyncio.sleep(0.1)

        asyncio.run(run())
        assert dream.load_state(tmp_path).get("lastDreamAt")
        assert not (tmp_path / "AGENTS.md").exists()

    def test_reset_clears_the_history(self, tmp_path, isolated_ctx):
        dream.mark_completed(tmp_path)
        assert dream.load_state(tmp_path)
        app = make_app(tmp_path, FakeProvider("{}"))
        app._handle_slash("/dream --reset")
        assert dream.load_state(tmp_path) == {}

    def test_usage_is_reported_for_unknown_arguments(self, tmp_path, isolated_ctx):
        assert parse_dream_args("--nope") == "usage"
        app = make_app(tmp_path, FakeProvider("{}"))
        app._handle_slash("/dream --nope")
        assert any(
            isinstance(b, blocks.Notice) and "usage: /dream" in b.body for b in app.viewport.blocks
        )
