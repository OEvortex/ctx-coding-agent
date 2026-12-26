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

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .review import load_review, review_path
from .trufflehog import load_report, report_path
from .workspace import (
    LOCAL_MANIFEST_FILE,
    REMOTE_MANIFEST_FILE,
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
    workspace: str | Path, plan: UploadPlan, remote: dict[str, RemoteEntry], *, repo: str, cwd: str
) -> Path:
    """Copy approved files plus a fresh manifest and card into a staging dir."""
    staging = workspace_path(workspace, STAGING_DIR)
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    updated = dict(remote)
    for entry in plan.approved:
        source = workspace_path(workspace, "redacted", entry.file)
        shutil.copyfile(source, staging / entry.file)
        updated[entry.file] = RemoteEntry(
            file=entry.file,
            source_hash=entry.source_hash,
            redacted_hash=entry.redacted_hash,
            redaction_key=entry.redaction_key,
        )

    rows = [entry.to_dict() for entry in sorted(updated.values(), key=lambda e: e.file)]
    write_jsonl(staging / REMOTE_MANIFEST_FILE, rows)
    (staging / "README.md").write_text(
        _dataset_card(repo=repo, cwd=cwd, plan=plan), encoding="utf-8"
    )
    return staging


def upload_staged(repo: str, staging: str | Path, *, commit_message: str = "") -> None:
    """Push the staging directory as one commit through the Hub REST API."""
    from . import hub

    root = Path(staging)
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    message = commit_message or "ctx-share: upload approved sessions"
    try:
        hub.commit_files(repo, files, summary=message)
    except hub.HubError as exc:
        raise UploadUnavailableError(str(exc)) from exc


def download_remote_manifest(repo: str, workspace: str | Path) -> dict[str, RemoteEntry]:
    """Fetch the dataset's manifest, or an empty map when it does not exist yet."""
    from urllib.error import HTTPError, URLError

    from . import hub
    from .workspace import load_remote_manifest

    cache = workspace_path(workspace, "remote-manifest.jsonl")
    cache.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = hub.download_file(repo, REMOTE_MANIFEST_FILE)
    except HTTPError as exc:
        if exc.code == 404:
            cache.unlink(missing_ok=True)
            return {}
        if exc.code in (401, 403) and hub.resolve_token() is None:
            # A private or not-yet-created dataset reads as 401 without a token;
            # let the upload step report the missing token instead of planning.
            cache.unlink(missing_ok=True)
            return {}
        if exc.code in (401, 403):
            raise UploadUnavailableError(
                f"Hugging Face denied access ({exc.code}) to {repo} — check HF_TOKEN"
            ) from exc
        raise UploadUnavailableError(f"remote manifest unavailable ({exc.code})") from exc
    except (URLError, hub.HubError):
        cache.unlink(missing_ok=True)
        return {}
    cache.write_bytes(data)
    return load_remote_manifest(cache)


def _dataset_card(*, repo: str, cwd: str, plan: UploadPlan) -> str:
    lines = [
        "---",
        "pretty_name: coding agent session traces",
        "task_categories:",
        "- text-generation",
        "tags:",
        "- agent-traces",
        "- coding-agent",
        "- ctx-share",
        "language:",
        "- en",
        "- code",
        "license: other",
        "---",
        "",
        f"# Coding agent session traces for {repo}",
        "",
        "Redacted coding agent session traces collected while working on "
        f"`{cwd}`. Each `*.jsonl` file is one session, filtered to keep only "
        "sessions that passed deterministic redaction, a secret scan, and LLM "
        "review.",
        "",
        "## Redaction and review",
        "",
        "Sessions were processed with the `share` pipeline: exact-literal secret "
        "redaction, a TruffleHog scan of the redacted output, and an LLM review "
        "that decides whether a session is about the project and fit to publish.",
        "",
        "## Limitations",
        "",
        "This dataset is best-effort redacted. Agent transcripts can still "
        "contain sensitive or off-topic content. Use with appropriate caution.",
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
