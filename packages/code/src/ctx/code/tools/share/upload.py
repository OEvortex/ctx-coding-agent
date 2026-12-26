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
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from .dataset import _read_jsonl, build_sts_trace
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
)

#: Where approved files are staged before the client sees them.
STAGING_DIR = "_upload_staging"
MANIFEST_FILE = ".share-manifest"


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
    total = len(plan.approved)
    for index, entry in enumerate(plan.approved, 1):
        source = workspace_path(workspace, "redacted", entry.file)
        updated[entry.file] = RemoteEntry(
            file=entry.file,
            source_hash=entry.source_hash,
            redacted_hash=entry.redacted_hash,
            redaction_key=entry.redaction_key,
        )
        if on_progress is not None:
            on_progress(
                ProgressUpdate(
                    action="upload", current=index, total=total, detail=f"writing {entry.file}"
                )
            )
        trace = build_sts_trace(entry.file, entry.source_file, _read_jsonl(source))
        (staging / entry.file).write_text(trace, encoding="utf-8")

    manifest_rows = [entry.to_dict() for entry in sorted(updated.values(), key=lambda e: e.file)]
    (staging / MANIFEST_FILE).write_text(
        json.dumps(manifest_rows, indent=2) + "\n", encoding="utf-8"
    )
    (staging / "README.md").write_text(_dataset_card(), encoding="utf-8")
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
    for old in ("manifest.json",):
        with suppress(hub.HubError):
            hub.commit_files(repo, {}, summary=f"ctx-share: remove {old}", deleted=[old])
    if on_progress is not None:
        on_progress(
            ProgressUpdate(
                action="upload", current=total_files, total=total_files, detail="commit complete"
            )
        )


def download_remote_manifest(repo: str, workspace: str | Path) -> dict[str, RemoteEntry]:
    """Fetch the dataset's manifest, or an empty map when it does not exist yet."""
    from . import hub

    cache = workspace_path(workspace, "remote-manifest.jsonl")
    cache.parent.mkdir(parents=True, exist_ok=True)

    def clear_cache() -> None:
        cache.unlink(missing_ok=True)

    try:
        data = hub.download_file(repo, MANIFEST_FILE)
    except hub.HubHTTPError as exc:
        if exc.status == 404:
            clear_cache()
            return {}
        if exc.status in (401, 403) and hub.resolve_token() is None:
            # A private or not-yet-created dataset reads as 401 without a token;
            # let the upload step report the missing token instead of planning.
            clear_cache()
            return {}
        if exc.status in (401, 403):
            raise UploadUnavailableError(
                f"Hugging Face denied access ({exc.status}) to {repo} — check HF_TOKEN"
            ) from exc
        raise UploadUnavailableError(f"remote manifest unavailable ({exc.status})") from exc
    except hub.HubError:
        clear_cache()
        return {}
    cache.write_bytes(data)
    manifest: dict[str, RemoteEntry] = {}
    try:
        rows = json.loads(data.decode("utf-8", "replace"))
    except ValueError:
        rows = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict) or not row.get("file"):
                continue
            manifest[str(row["file"])] = RemoteEntry(
                file=str(row["file"]),
                source_hash=str(row.get("source_hash", "")),
                redacted_hash=str(row.get("redacted_hash", "")),
                redaction_key=str(row.get("redaction_key", "")),
            )
    return manifest


def _dataset_card() -> str:
    return """---
pretty_name: ctx-agent session traces
viewer_mode: traces
tags:
- ctx-agent
- agent-traces
- format:agent-traces
- traces
- coding-agent
- tool-use
language:
- en
- code
license: other
configs:
- config_name: default
  default: true
  data_files:
  - split: train
    path:
    - '*.jsonl'
---

# ctx-agent session traces

Redacted coding-agent sessions collected with **ctx-agent**.

## Install ctx-agent

```bash
uv tool install ctx-agent
# or: pipx install ctx-agent / pip install ctx-agent

ctx
```

## Format

Each `.jsonl` file is one session in the Hugging Face Session Trace Simple
Format (STS):

- a single `session` header line with `"harness": "ctx-agent"`;
- followed by `message` lines for `user`, `assistant`, and `tool` turns;
- assistant tool calls use `toolCalls` with `function.name` and
  `function.arguments`;
- tool results use role `tool` with `toolCallId`, linking them to the call.

Internal runtime entries — checkpoints, model-switch events, and other
non-message bookkeeping — are filtered out.

## Redaction and review

Sessions passed three checks before publication:

1. exact-literal secret redaction;
2. a TruffleHog scan of the redacted output;
3. an LLM review confirming the session is about the project and fit to
   publish.

## Loading

```python
import json
from pathlib import Path

for path in Path(".").glob("*.jsonl"):
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    header = lines[0]
    messages = [line["message"] for line in lines if line.get("type") == "message"]
```

## Limitations

Redaction and review are best-effort. Agent traces can contain code, commands,
and file paths encountered during a session. Review the dataset contents before
using it in a sensitive context.
"""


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
