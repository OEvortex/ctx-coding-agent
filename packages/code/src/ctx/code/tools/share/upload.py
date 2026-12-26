"""The upload stage: push approved sessions to a Hugging Face dataset.

This is the last gate, and it is deliberately the strictest. A session is
uploadable only when every earlier stage passed *and* the review said so
unambiguously. Anything missing review data stops the whole upload rather than
being quietly skipped, because a partial dataset is harder to reason about than
a refused one.

Uploads use the Hub REST API directly (:mod:`.hub`), so no optional client
package is needed; a token in ``HF_TOKEN`` (or the standard Hub token file)
authenticates the commit.
"""

from __future__ import annotations

import gzip
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .dataset import DATASET_DB, _read_jsonl, build_database, build_sts_trace, read_manifest
from .pipeline import ProgressUpdate
from .review import load_review, review_path
from .trufflehog import load_report, report_path
from .workspace import (
    LOCAL_MANIFEST_FILE,
    LocalEntry,
    RemoteEntry,
    load_local_manifest,
    load_reject_set,
    read_config,
    workspace_path,
    write_jsonl,
)

#: Where approved files are staged before the client sees them.
STAGING_DIR = "_upload_staging"


class UploadUnavailableError(RuntimeError):
    """The upload could not run: no Hub token, or the Hub rejected the request."""


@dataclass
class UploadPlan:
    """What would be uploaded, and why everything else would not."""

    approved: list[LocalEntry] = field(default_factory=list)
    rejected_by_review: list[str] = field(default_factory=list)
    rejected_manually: list[str] = field(default_factory=list)
    missing_review: list[str] = field(default_factory=list)
    missing_local: list[str] = field(default_factory=list)
    blocked_by_trufflehog: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return (
            len(self.approved)
            + len(self.rejected_by_review)
            + len(self.rejected_manually)
            + len(self.missing_review)
            + len(self.missing_local)
            + len(self.blocked_by_trufflehog)
            + len(self.unchanged)
        )


def plan_upload(workspace: str | Path, remote: dict[str, RemoteEntry]) -> UploadPlan:
    """Decide, per session, whether it may be uploaded."""
    local = load_local_manifest(workspace)
    rejected = load_reject_set(workspace)
    plan = UploadPlan()

    for name in sorted(local):
        entry = local[name]
        if name in rejected:
            plan.rejected_manually.append(name)
            continue

        redacted_file = workspace_path(workspace, "redacted", name)
        if not redacted_file.is_file():
            plan.missing_local.append(name)
            continue

        report = load_report(report_path(workspace, name))
        if report is not None and report.blocked:
            plan.blocked_by_trufflehog.append(name)
            continue

        review = load_review(review_path(workspace, name))
        if review is None:
            plan.missing_review.append(name)
            continue
        if not review.approved:
            plan.rejected_by_review.append(name)
            continue

        remote_entry = remote.get(name)
        if remote_entry is not None and remote_entry.redacted_hash == entry.redacted_hash:
            plan.unchanged.append(name)
            continue

        plan.approved.append(entry)

    return plan


def stage_upload(
    workspace: str | Path,
    plan: UploadPlan,
    remote: dict[str, RemoteEntry],
    *,
    repo: str,
    cwd: str,
    on_progress: Callable[[ProgressUpdate], None] | None = None,
) -> Path:
    """Build the clean dataset database and card into a staging dir."""
    staging = workspace_path(workspace, STAGING_DIR)
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    updated = dict(remote)
    sessions: list[tuple[str, Path, str]] = []
    for entry in plan.approved:
        source = workspace_path(workspace, "redacted", entry.file)
        sessions.append((entry.file, source, entry.source_file))
        updated[entry.file] = RemoteEntry(
            file=entry.file,
            source_hash=entry.source_hash,
            redacted_hash=entry.redacted_hash,
            redaction_key=entry.redaction_key,
        )
        trace = build_sts_trace(entry.file, entry.source_file, _read_jsonl(source))
        (staging / entry.file).write_text(trace, encoding="utf-8")

    local = load_local_manifest(workspace)
    for name in plan.unchanged:
        entry = local.get(name)
        if entry is None:
            continue
        source = workspace_path(workspace, "redacted", name)
        if source.is_file():
            sessions.append((name, source, entry.source_file))

    if on_progress is not None:
        on_progress(
            ProgressUpdate(action="upload", total=len(sessions), detail=f"building {DATASET_DB}…")
        )
    build_database(
        sessions,
        out=staging / DATASET_DB,
        manifest=[entry for entry in sorted(updated.values(), key=lambda e: e.file)],
        on_progress=on_progress,
    )
    archive = staging / f"{DATASET_DB}.gz"
    with open(staging / DATASET_DB, "rb") as source, gzip.open(archive, "wb") as target:
        shutil.copyfileobj(source, target)
    (staging / DATASET_DB).unlink(missing_ok=True)
    (staging / "README.md").write_text(
        _dataset_card(repo=repo, cwd=cwd, plan=plan), encoding="utf-8"
    )
    return staging


def upload_staged(
    repo: str,
    staging: str | Path,
    *,
    commit_message: str = "",
    on_progress: Callable[[ProgressUpdate], None] | None = None,
) -> None:
    """Push the staging directory as one commit through the Hub REST API."""
    from . import hub

    root = Path(staging)
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    message = commit_message or "ctx-share: upload approved sessions"
    batches: list[dict[str, bytes]] = []
    current: dict[str, bytes] = {}
    size = 0
    limit = 2_000_000
    for name, data in files.items():
        if current and size + len(data) > limit:
            batches.append(current)
            current = {}
            size = 0
        current[name] = data
        size += len(data)
    if current or not batches:
        batches.append(current)
    total_files = len(files)
    sent = 0
    try:
        for index, batch in enumerate(batches, 1):
            if on_progress is not None:
                on_progress(
                    ProgressUpdate(
                        action="upload",
                        current=sent,
                        total=total_files,
                        detail=f"uploading batch {index}/{len(batches)} to {repo}…",
                    )
                )
            summary = message if len(batches) == 1 else f"{message} ({index}/{len(batches)})"
            hub.commit_files(repo, batch, summary=summary)
            sent += len(batch)
    except hub.HubError as exc:
        raise UploadUnavailableError(str(exc)) from exc
    if on_progress is not None:
        on_progress(
            ProgressUpdate(
                action="upload", current=total_files, total=total_files, detail="commit complete"
            )
        )


def download_remote_manifest(repo: str, workspace: str | Path) -> dict[str, RemoteEntry]:
    """Fetch the dataset's manifest, or an empty map when it does not exist yet."""
    from urllib.error import HTTPError, URLError

    from . import hub

    cache = workspace_path(workspace, "remote.db")
    cache.parent.mkdir(parents=True, exist_ok=True)

    def clear_cache() -> None:
        cache.unlink(missing_ok=True)
        workspace_path(workspace, "remote-manifest.jsonl").unlink(missing_ok=True)

    try:
        data = hub.download_file(repo, f"{DATASET_DB}.gz")
    except HTTPError as exc:
        if exc.code == 404:
            clear_cache()
            return {}
        if exc.code in (401, 403) and hub.resolve_token() is None:
            # A private or not-yet-created dataset reads as 401 without a token;
            # let the upload step report the missing token instead of planning.
            clear_cache()
            return {}
        if exc.code in (401, 403):
            raise UploadUnavailableError(
                f"Hugging Face denied access ({exc.code}) to {repo} — check HF_TOKEN"
            ) from exc
        raise UploadUnavailableError(f"remote manifest unavailable ({exc.code})") from exc
    except (URLError, hub.HubError):
        clear_cache()
        return {}
    try:
        cache.write_bytes(gzip.decompress(data))
    except OSError as exc:
        raise UploadUnavailableError(f"remote dataset is not a gzip db ({exc})") from exc
    manifest: dict[str, RemoteEntry] = {}
    for row in read_manifest(cache):
        manifest[row["file"]] = RemoteEntry(
            file=row["file"],
            source_hash=row["source_hash"],
            redacted_hash=row["redacted_hash"],
            redaction_key=row["redaction_key"],
        )
    write_jsonl(
        workspace_path(workspace, "remote-manifest.jsonl"),
        [entry.to_dict() for entry in manifest.values()],
    )
    return manifest


def _dataset_card(*, repo: str, cwd: str, plan: UploadPlan) -> str:
    lines = [
        "---",
        "pretty_name: ctx-agent session traces",
        "task_categories:",
        "- text-generation",
        "tags:",
        "- ctx-agent",
        "- agent-traces",
        "- coding-agent",
        "- tool-use",
        "- sqlite",
        "language:",
        "- en",
        "- code",
        "license: other",
        "---",
        "",
        f"# ctx-agent session traces ({repo})",
        "",
        "Agent traces produced by **ctx-agent**, collected while working on "
        f"`{cwd}`. Each session is a Hugging Face Session Trace Simple Format "
        "(STS) JSONL file with `harness: ctx-agent`, so it opens directly in the "
        "Hub Agent Traces viewer.",
        "",
        "The same sessions are also available in the SQLite database "
        f"`{DATASET_DB}.gz` (`gunzip` it first), with clean `sessions` and "
        "`messages` tables for training.",
        "",
        "## Schema",
        "",
        "- `meta(k, v)` — dataset metadata (`harness = ctx-agent`)",
        "- `sessions(id, name, created, modified, model, provider, message_count, first_message)`",
        "- `messages(id, session_id, seq, parent_id, role, timestamp, content, "
        "tool_name, tool_call_id, tool_calls)`",
        "",
        "Each approved session keeps its user, assistant, and tool-result messages; "
        "runtime checkpoints, model-switch noise, and other internal entries are "
        "filtered out.",
        "",
        "## Loading",
        "",
        "```python",
        "import sqlite3",
        "",
        f'conn = sqlite3.connect("{DATASET_DB}")',
        'rows = conn.execute("SELECT role, content FROM messages ORDER BY session_id, seq")',
        "```",
        "",
        "## Redaction and review",
        "",
        "Sessions passed exact-literal secret redaction, a TruffleHog scan of the "
        "redacted output, and an LLM review confirming they are about the project "
        "and fit to publish.",
        "",
        "## Limitations",
        "",
        "This dataset is best-effort redacted. Agent transcripts can still contain "
        "sensitive or off-topic content. Use with appropriate caution.",
        "",
    ]
    return "\n".join(lines)


def summarize(plan: UploadPlan) -> str:
    """A short human-readable report of the plan."""
    return "\n".join(
        [
            f"total sessions:            {plan.total}",
            f"approved:                  {len(plan.approved)}",
            f"rejected by review:        {len(plan.rejected_by_review)}",
            f"rejected manually:         {len(plan.rejected_manually)}",
            f"blocked by secret scan:    {len(plan.blocked_by_trufflehog)}",
            f"missing review:            {len(plan.missing_review)}",
            f"missing redacted file:     {len(plan.missing_local)}",
            f"already uploaded:          {len(plan.unchanged)}",
        ]
    )


def write_plan_json(plan: UploadPlan, path: str | Path) -> None:
    payload = {
        "approved": [entry.file for entry in plan.approved],
        "rejected_by_review": plan.rejected_by_review,
        "rejected_manually": plan.rejected_manually,
        "blocked_by_trufflehog": plan.blocked_by_trufflehog,
        "missing_review": plan.missing_review,
        "missing_local": plan.missing_local,
        "unchanged": plan.unchanged,
    }
    Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


__all__ = [
    "LOCAL_MANIFEST_FILE",
    "STAGING_DIR",
    "UploadPlan",
    "UploadUnavailableError",
    "download_remote_manifest",
    "plan_upload",
    "read_config",
    "stage_upload",
    "summarize",
    "upload_staged",
    "write_plan_json",
]
