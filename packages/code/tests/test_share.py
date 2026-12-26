"""The share pipeline: redaction, workspace state, review aggregation, upload gate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from ctx.code.tools.share import (
    ChunkVerdict,
    CollectOptions,
    Redactor,
    SessionSource,
    aggregate,
    build_literal_secrets,
    chunk_transcript,
    compute_secret_hash,
    init_workspace,
    load_local_manifest,
    load_reject_set,
    load_review,
    parse_verdict,
    plan_upload,
    read_config,
    redact_session,
    redaction_key,
    reject_session,
    render_transcript,
    save_review,
    session_files,
)
from ctx.code.tools.share.review import SessionReview, review_path
from ctx.code.tools.share.workspace import LocalEntry, RemoteEntry, save_local_manifest

# -- secrets --------------------------------------------------------------


class TestBuildLiteralSecrets:
    def test_reads_exported_sensitive_names(self, tmp_path):
        env = tmp_path / "env.sh"
        env.write_text(
            "export OPENAI_API_KEY=sk-abcdef123456\n"
            "export PATH=/usr/bin\n"
            "export MY_TOKEN=tok-987654321\n"
        )
        secrets = build_literal_secrets(env, [])
        names = {secret.name for secret in secrets}
        assert "OPENAI_API_KEY" in names
        assert "MY_TOKEN" in names
        # PATH is not a sensitive name.
        assert "PATH" not in names

    def test_skips_short_values(self, tmp_path):
        env = tmp_path / "env.sh"
        env.write_text("export API_KEY=abc\n")
        assert build_literal_secrets(env, []) == []

    def test_plain_assignment_is_not_exported(self, tmp_path):
        env = tmp_path / "env.sh"
        env.write_text("API_KEY=sk-abcdef123456\n")
        assert build_literal_secrets(env, []) == []

    def test_literal_and_file_inputs(self, tmp_path):
        secrets_file = tmp_path / "secrets.txt"
        secrets_file.write_text("from-file-secret\n")
        secrets = build_literal_secrets(
            tmp_path / "missing", [str(secrets_file), "literal-secret"]
        )
        values = {secret.value for secret in secrets}
        assert "from-file-secret" in values
        assert "literal-secret" in values

    def test_longest_first(self, tmp_path):
        secrets = build_literal_secrets(tmp_path / "missing", ["sk-abc", "sk-abcdef123"])
        assert [secret.value for secret in secrets] == ["sk-abcdef123", "sk-abc"]

    def test_secret_hash_changes_with_the_set(self, tmp_path):
        first = compute_secret_hash(tmp_path / "missing", ["one-secret"])
        second = compute_secret_hash(tmp_path / "missing", ["two-secret"])
        assert first != second


# -- redaction ------------------------------------------------------------


class TestRedactor:
    def _redactor(self, tmp_path, *values: str) -> Redactor:
        return Redactor(build_literal_secrets(tmp_path / "missing", list(values)))

    def test_replaces_in_nested_strings(self, tmp_path):
        redactor = self._redactor(tmp_path, "sk-secret-value")
        entry = {
            "type": "message",
            "message": {
                "role": "user",
                "content": [{"type": "text", "text": "key sk-secret-value"}],
            },
        }
        result = redactor.redact_entry(entry)
        text = result.redacted["message"]["content"][0]["text"]
        assert "sk-secret-value" not in text
        assert "[REDACTED_SECRET_1]" in text
        assert result.has_secret_redactions

    def test_records_json_path(self, tmp_path):
        redactor = self._redactor(tmp_path, "sk-secret-value")
        entry = {"message": {"content": [{"type": "text", "text": "sk-secret-value"}]}}
        result = redactor.redact_entry(entry)
        assert result.findings[0].json_path == "$.message.content[0].text"

    def test_counts_every_occurrence(self, tmp_path):
        redactor = self._redactor(tmp_path, "sk-secret-value")
        entry = {"text": "sk-secret-value and sk-secret-value"}
        result = redactor.redact_entry(entry)
        assert result.findings[0].count == 2

    def test_numbers_and_booleans_untouched(self, tmp_path):
        redactor = self._redactor(tmp_path, "sk-secret-value")
        entry = {"count": 3, "ok": True, "nothing": None}
        result = redactor.redact_entry(entry)
        assert result.redacted == entry
        assert result.findings == []

    def test_image_removed_when_asked(self, tmp_path):
        redactor = Redactor([], no_images=True)
        entry = {"data": "A" * 300, "mimeType": "image/png"}
        result = redactor.redact_entry(entry)
        assert result.redacted["data"] == "[IMAGE_REMOVED]"
        assert result.findings[0].detector == "image"

    def test_image_preserved_and_flagged(self, tmp_path):
        redactor = Redactor([], no_images=False)
        entry = {"data": "A" * 300, "mimeType": "image/png"}
        result = redactor.redact_entry(entry)
        assert result.redacted["data"] == "A" * 300
        assert result.findings[0].manual_review

    def test_short_data_string_is_not_an_image(self, tmp_path):
        redactor = Redactor([], no_images=True)
        entry = {"data": "short", "mimeType": "image/png"}
        result = redactor.redact_entry(entry)
        assert result.redacted["data"] == "short"


class TestRedactSession:
    def test_writes_redacted_file_and_report(self, tmp_path):
        source = tmp_path / "session.jsonl"
        source.write_text(
            json.dumps({"type": "message", "text": "key sk-secret-value"})
            + "\n"
            + json.dumps({"type": "message", "text": "clean"})
            + "\n"
        )
        workspace = tmp_path / "ws"
        redactor = Redactor(build_literal_secrets(tmp_path / "missing", ["sk-secret-value"]))

        digest, count, findings, lines, had_secrets = redact_session(
            source, workspace=str(workspace), redactor=redactor
        )

        assert count == 2
        assert findings == 1
        assert lines == 1
        assert had_secrets
        assert digest.startswith("sha256:")
        redacted = (workspace / "redacted" / "session.jsonl").read_text()
        assert "sk-secret-value" not in redacted
        report = (workspace / "reports" / "session.jsonl.report.jsonl").read_text()
        assert "literal-secret" in report

    def test_unparseable_line_is_reported_not_dropped(self, tmp_path):
        source = tmp_path / "session.jsonl"
        source.write_text("{not json}\n")
        workspace = tmp_path / "ws"
        redactor = Redactor([])

        _digest, count, findings, lines, _had = redact_session(
            source, workspace=str(workspace), redactor=redactor
        )

        assert count == 0
        assert findings == 1
        assert lines == 1
        report = (workspace / "reports" / "session.jsonl.report.jsonl").read_text()
        assert "parse-error" in report

    def test_stored_session_source_redacts_entries(self, tmp_path):
        source = SessionSource(
            name="stored.jsonl",
            entries=[{"type": "message", "text": "key sk-secret-value"}],
            origin="/home/u/.ctx/sessions/proj/stored.jsonl",
        )
        workspace = tmp_path / "ws"
        redactor = Redactor(build_literal_secrets(tmp_path / "missing", ["sk-secret-value"]))

        digest, count, findings, lines, had_secrets = redact_session(
            source, workspace=str(workspace), redactor=redactor
        )

        assert count == 1
        assert findings == 1
        assert lines == 1
        assert had_secrets
        assert digest.startswith("sha256:")
        redacted = (workspace / "redacted" / "stored.jsonl").read_text()
        assert "sk-secret-value" not in redacted
        assert (workspace / "reports" / "stored.jsonl.report.jsonl").is_file()

    def test_session_files_reads_db_sessions_then_legacy_logs(self, tmp_path, monkeypatch):
        from ctx.agent.session import Session
        from ctx.core import store

        sessions_dir = tmp_path / "sessions" / "slug"
        sessions_dir.mkdir(parents=True)
        legacy = sessions_dir / "legacy.jsonl"
        legacy.write_text(json.dumps({"type": "message", "text": "old"}) + "\n")
        monkeypatch.setattr(
            Session, "get_sessions_dir", classmethod(lambda cls, cwd: sessions_dir)
        )
        monkeypatch.setattr(
            "ctx.agent.session._legacy.import_legacy_sessions", lambda directory: None
        )
        monkeypatch.setattr(
            store,
            "list_sessions",
            lambda slug: [
                {"path": "/sessions/slug/new.jsonl"},
                {"path": "/sessions/slug/old.jsonl"},
            ],
        )
        monkeypatch.setattr(
            store, "session_entries", lambda path: [{"type": "message", "text": path}]
        )

        found = session_files("/proj")

        assert [source.name for source in found] == ["old.jsonl", "new.jsonl", "legacy.jsonl"]
        assert isinstance(found[0], SessionSource)
        assert found[0].entries == [{"type": "message", "text": "/sessions/slug/old.jsonl"}]
        assert isinstance(found[-1], Path)


# -- workspace ------------------------------------------------------------


class TestWorkspace:
    def test_init_writes_config_and_dirs(self, tmp_path):
        workspace = tmp_path / "ws"
        init_workspace(str(workspace), cwd="/proj", repo="user/dataset")
        config = read_config(workspace)
        assert config.cwd == "/proj"
        assert config.repo == "user/dataset"
        for name in ("redacted", "reports", "review", "review-chunks", "images"):
            assert (workspace / name).is_dir()

    def test_redaction_key_changes_with_every_input(self):
        base = redaction_key("sha256:a", "sha256:b", False)
        assert base != redaction_key("sha256:c", "sha256:b", False)
        assert base != redaction_key("sha256:a", "sha256:d", False)
        assert base != redaction_key("sha256:a", "sha256:b", True)

    def test_local_manifest_round_trip(self, tmp_path):
        workspace = tmp_path / "ws"
        entry = LocalEntry(
            file="a.jsonl",
            source_file="/src/a.jsonl",
            source_hash="sha256:1",
            redaction_key="v1:x:y:keep-images",
            redacted_hash="sha256:2",
            entry_count=3,
            findings=1,
            lines_with_findings=1,
        )
        save_local_manifest(workspace, {"a.jsonl": entry})
        loaded = load_local_manifest(workspace)
        assert loaded["a.jsonl"] == entry

    def test_reject_set_round_trip(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        reject_session(str(workspace), "a.jsonl")
        assert load_reject_set(workspace) == {"a.jsonl"}

    def test_reject_from_image_path_finds_owning_session(self, tmp_path):
        workspace = tmp_path / "ws"
        workspace.mkdir()
        name = reject_session(str(workspace), "images/2026-01-01_abc.png")
        assert name == "2026-01-01_abc.jsonl"


# -- review ---------------------------------------------------------------


class TestChunking:
    def test_short_transcript_is_one_chunk(self):
        assert chunk_transcript("a\nb") == ["a\nb"]

    def test_empty_transcript_has_no_chunks(self):
        assert chunk_transcript("") == []

    def test_splits_on_line_boundaries(self):
        transcript = "\n".join("x" * 10 for _ in range(10))
        chunks = chunk_transcript(transcript, limit=35)
        assert len(chunks) > 1
        assert all(len(chunk) <= 35 for chunk in chunks)
        assert "\n".join(chunks) == transcript


class TestParseVerdict:
    def test_plain_json(self):
        verdict = parse_verdict('{"about_project": "yes", "shareable": "yes"}')
        assert verdict.about_project == "yes"
        assert verdict.shareable == "yes"

    def test_fenced_json(self):
        raw = '```json\n{"about_project": "no", "shareable": "no"}\n```'
        assert parse_verdict(raw).shareable == "no"

    def test_json_with_prose_around_it(self):
        raw = 'Here you go:\n{"about_project": "mixed", "shareable": "manual_review"}\nDone.'
        assert parse_verdict(raw).about_project == "mixed"

    def test_garbage_raises(self):
        with pytest.raises(ValueError):
            parse_verdict("no json here")


class TestAggregate:
    def test_strictest_answer_wins(self):
        verdicts = [
            ChunkVerdict(about_project="yes", shareable="yes", missed_sensitive_data="no"),
            ChunkVerdict(about_project="yes", shareable="no", missed_sensitive_data="no"),
        ]
        result = aggregate(verdicts)
        assert result.shareable == "no"

    def test_mixed_beats_yes(self):
        verdicts = [ChunkVerdict(about_project="yes"), ChunkVerdict(about_project="mixed")]
        assert aggregate(verdicts).about_project == "mixed"

    def test_maybe_beats_no(self):
        verdicts = [
            ChunkVerdict(missed_sensitive_data="no"),
            ChunkVerdict(missed_sensitive_data="maybe"),
        ]
        assert aggregate(verdicts).missed_sensitive_data == "maybe"

    def test_empty_is_conservative(self):
        result = aggregate([])
        assert result.shareable == "manual_review"
        assert result.missed_sensitive_data == "maybe"


class TestSessionReviewGate:
    def _review(self, **aggregate_fields) -> SessionReview:
        return SessionReview(
            file="a.jsonl",
            redacted_hash="sha256:x",
            review_key="k",
            context_files=[],
            context_hashes={},
            chunks=[],
            aggregate=ChunkVerdict(**aggregate_fields),
        )

    def test_approved_needs_all_three(self):
        assert self._review(
            about_project="yes", shareable="yes", missed_sensitive_data="no"
        ).approved

    def test_not_approved_when_shareable_is_manual(self):
        assert not self._review(
            about_project="yes", shareable="manual_review", missed_sensitive_data="no"
        ).approved

    def test_not_approved_when_sensitive_data_maybe(self):
        assert not self._review(
            about_project="yes", shareable="yes", missed_sensitive_data="maybe"
        ).approved

    def test_not_approved_when_off_topic(self):
        assert not self._review(
            about_project="no", shareable="yes", missed_sensitive_data="no"
        ).approved

    def test_review_round_trip(self, tmp_path):
        review = self._review(about_project="yes", shareable="yes", missed_sensitive_data="no")
        path = review_path(tmp_path, "a.jsonl")
        save_review(path, review)
        loaded = load_review(path)
        assert loaded is not None
        assert loaded.aggregate.shareable == "yes"
        assert loaded.approved


class TestRenderTranscript:
    def test_renders_roles_and_tool_calls(self):
        entries = [
            {
                "type": "message",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "looking"},
                        {"type": "toolCall", "name": "read", "arguments": {"path": "a.py"}},
                    ],
                },
            }
        ]
        text = render_transcript(entries)
        assert "assistant: looking" in text
        assert "read(" in text

    def test_skips_unknown_entry_types(self):
        assert render_transcript([{"type": "leaf"}]) == ""


# -- upload gate ----------------------------------------------------------


class TestPlanUpload:
    def _workspace(self, tmp_path) -> Path:
        workspace = tmp_path / "ws"
        init_workspace(str(workspace), cwd="/proj", repo="user/dataset")
        return workspace

    def _entry(self, name: str = "a.jsonl") -> LocalEntry:
        return LocalEntry(
            file=name,
            source_file=f"/src/{name}",
            source_hash="sha256:src",
            redaction_key="v1:src:sec:keep-images",
            redacted_hash="sha256:red",
            entry_count=1,
            findings=0,
            lines_with_findings=0,
        )

    def _approve(self, workspace: Path, name: str = "a.jsonl") -> None:
        review = SessionReview(
            file=name,
            redacted_hash="sha256:red",
            review_key="k",
            context_files=[],
            context_hashes={},
            chunks=[],
            aggregate=ChunkVerdict(
                about_project="yes", shareable="yes", missed_sensitive_data="no"
            ),
        )
        save_review(review_path(workspace, name), review)

    def test_approved_session_is_uploadable(self, tmp_path):
        workspace = self._workspace(tmp_path)
        save_local_manifest(workspace, {"a.jsonl": self._entry()})
        (workspace / "redacted" / "a.jsonl").write_text("{}\n")
        self._approve(workspace)

        plan = plan_upload(workspace, {})
        assert [entry.file for entry in plan.approved] == ["a.jsonl"]

    def test_missing_review_blocks(self, tmp_path):
        workspace = self._workspace(tmp_path)
        save_local_manifest(workspace, {"a.jsonl": self._entry()})
        (workspace / "redacted" / "a.jsonl").write_text("{}\n")

        plan = plan_upload(workspace, {})
        assert plan.missing_review == ["a.jsonl"]
        assert plan.approved == []

    def test_manual_reject_blocks(self, tmp_path):
        workspace = self._workspace(tmp_path)
        save_local_manifest(workspace, {"a.jsonl": self._entry()})
        (workspace / "redacted" / "a.jsonl").write_text("{}\n")
        self._approve(workspace)
        reject_session(str(workspace), "a.jsonl")

        plan = plan_upload(workspace, {})
        assert plan.rejected_manually == ["a.jsonl"]
        assert plan.approved == []

    def test_unchanged_remote_is_skipped(self, tmp_path):
        workspace = self._workspace(tmp_path)
        save_local_manifest(workspace, {"a.jsonl": self._entry()})
        (workspace / "redacted" / "a.jsonl").write_text("{}\n")
        self._approve(workspace)

        remote = {
            "a.jsonl": RemoteEntry(file="a.jsonl", source_hash="s", redacted_hash="sha256:red")
        }
        plan = plan_upload(workspace, remote)
        assert plan.unchanged == ["a.jsonl"]
        assert plan.approved == []

    def test_trufflehog_finding_blocks(self, tmp_path):
        workspace = self._workspace(tmp_path)
        save_local_manifest(workspace, {"a.jsonl": self._entry()})
        (workspace / "redacted" / "a.jsonl").write_text("{}\n")
        self._approve(workspace)
        (workspace / "reports" / "a.jsonl.trufflehog.json").write_text(
            json.dumps(
                {
                    "file": "a.jsonl",
                    "redacted_hash": "sha256:red",
                    "findings": [{"detector": "NpmToken", "status": "verified", "masked": "***"}],
                    "summary": {"findings": 1, "verified": 1, "unverified": 0, "unknown": 0},
                }
            )
        )

        plan = plan_upload(workspace, {})
        assert plan.blocked_by_trufflehog == ["a.jsonl"]
        assert plan.approved == []


# -- collect --------------------------------------------------------------


class TestCollect:
    def test_deny_pattern_skips_session(self, tmp_path, monkeypatch):
        from ctx.code.tools.share import pipeline

        project = tmp_path / "proj"
        project.mkdir()
        sessions = tmp_path / "sessions"
        sessions.mkdir()
        (sessions / "a.jsonl").write_text(
            json.dumps(
                {"type": "message", "message": {"role": "user", "content": "private-client"}}
            )
            + "\n"
        )
        monkeypatch.setattr(
            pipeline, "session_files", lambda cwd: sorted(sessions.glob("*.jsonl"))
        )

        workspace = tmp_path / "ws"
        init_workspace(str(workspace), cwd=str(project), repo="user/dataset")

        import asyncio

        stats = asyncio.run(
            pipeline.collect(
                CollectOptions(
                    workspace=str(workspace),
                    env_file=str(tmp_path / "missing"),
                    deny=["private-client"],
                )
            )
        )
        assert stats.denied == 1
        assert stats.processed == 0
        assert load_local_manifest(workspace) == {}

    def test_unchanged_session_is_reused(self, tmp_path, monkeypatch):
        from ctx.code.tools.share import pipeline

        project = tmp_path / "proj"
        project.mkdir()
        sessions = tmp_path / "sessions"
        sessions.mkdir()
        (sessions / "a.jsonl").write_text(json.dumps({"type": "message", "text": "clean"}) + "\n")
        monkeypatch.setattr(
            pipeline, "session_files", lambda cwd: sorted(sessions.glob("*.jsonl"))
        )

        workspace = tmp_path / "ws"
        init_workspace(str(workspace), cwd=str(project), repo="user/dataset")

        import asyncio

        options = CollectOptions(workspace=str(workspace), env_file=str(tmp_path / "missing"))
        first = asyncio.run(pipeline.collect(options))
        second = asyncio.run(pipeline.collect(options))

        assert first.processed == 1
        assert second.reused == 1
        assert second.processed == 0


class TestShareCommand:
    def test_list_reads_the_service_from_the_plugin_context(self, tmp_path):
        from ctx.code.commands.share import ShareCommands
        from ctx.code.tools.share.plugin import Config, ShareService

        class Runtime:
            def __init__(self):
                self.context = object()
                self.plugin_ctx = {"share": ShareService(Config(workspace=str(tmp_path / "ws")))}

        class App(ShareCommands):
            def __init__(self, runtime):
                self.runtime = runtime
                self.cwd = str(tmp_path)
                self.seen: list[tuple[str, str]] = []

            def _notice(self, body, *, topic="", tone="information", detail=""):
                self.seen.append((tone, body))

        app = App(Runtime())
        app._handle_share_command("list")
        assert app.seen and "no sessions" in app.seen[0][1]

    @pytest.mark.asyncio
    async def test_review_uses_the_live_runtime_model(self, tmp_path):
        from ctx.code.commands.share import ShareCommands

        seen: dict[str, object] = {}

        class Service:
            async def review(self, **kwargs):
                seen.update(kwargs)
                return 1

        class Runtime:
            def __init__(self):
                self.provider = object()
                self.model_provider = "agentastic"
                self.model = "agentastic:particle"
                self.thinking_level = "high"
                self.plugin_ctx = {"share": Service()}

        class Viewport:
            def add(self, block):
                pass

            def remove(self, block):
                pass

            def touch(self):
                pass

        class App(ShareCommands):
            def __init__(self, runtime, viewport: Any):
                self.runtime = runtime
                self.cwd = str(tmp_path)
                self.viewport = viewport
                self._activity = ""

            def _ok(self, body, *, topic=""):
                pass

            def _fail(self, body, *, topic=""):
                pass

            def _draw(self, *, force=False):
                pass

        runtime = Runtime()
        app = App(runtime, Viewport())
        await app._share_async("review")

        assert seen["provider_obj"] is runtime.provider
        assert seen["provider"] == "agentastic"
        assert seen["model"] == "agentastic:particle"
        assert seen["thinking"] == "high"

    @pytest.mark.asyncio
    async def test_review_shows_live_progress_notice(self, tmp_path):
        from ctx.code.commands.share import ShareCommands
        from ctx.code.tools.share import ProgressUpdate

        class Service:
            async def review(self, **kwargs):
                kwargs["on_progress"](
                    ProgressUpdate(action="review", current=1, total=2, detail="a.jsonl")
                )
                kwargs["on_progress"](
                    ProgressUpdate(action="review", detail="a.jsonl · chunk 1/3")
                )
                return 2

        class Viewport:
            def __init__(self):
                self.blocks: list[object] = []
                self.touched = 0

            def add(self, block):
                self.blocks.append(block)

            def remove(self, block):
                self.blocks.remove(block)

            def touch(self):
                self.touched += 1

        class Runtime:
            def __init__(self):
                self.plugin_ctx = {"share": Service()}

        class App(ShareCommands):
            def __init__(self, runtime, viewport: Any):
                self.runtime = runtime
                self.cwd = str(tmp_path)
                self.viewport = viewport
                self._activity = ""
                self.seen: list[tuple[str, str]] = []
                self.draws = 0

            def _ok(self, body, *, topic=""):
                self.seen.append(("ok", body))

            def _fail(self, body, *, topic=""):
                self.seen.append(("fail", body))

            def _draw(self, *, force=False):
                self.draws += 1

        viewport = Viewport()
        app = App(Runtime(), viewport)
        await app._share_async("review")

        assert app.draws >= 1
        assert viewport.touched >= 2
        assert viewport.blocks == []
        assert app._activity == ""
        assert app.seen == [("ok", "reviewed 2 session(s)")]

    def test_share_menu_is_filterable(self, tmp_path):
        from ctx.code.commands.share import ShareCommands

        class Config:
            workspace = str(tmp_path)

        class Service:
            def __init__(self):
                self.config = Config()

        class Runtime:
            def __init__(self):
                self.plugin_ctx = {"share": Service()}

        class App(ShareCommands):
            def __init__(self, runtime):
                self.runtime = runtime
                self.cwd = str(tmp_path)
                self.menu: dict[str, object] = {}

            def _open_menu(self, items, **kwargs):
                self.menu = {"items": items, **kwargs}

        app = App(Runtime())
        app._handle_share_command("")
        assert app.menu["filterable"] is True
        assert app.menu["noun"] == "Share"
