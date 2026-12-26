"""``share`` — publish redacted agent sessions to a Hugging Face dataset.

The pipeline is four gates, each catching what the previous one structurally
cannot:

1. **exact redaction** — known secret values, replaced by name
2. **deny patterns** — user regexes that block a session outright
3. **TruffleHog** — a scan of the *redacted* output for anything secret-shaped
4. **LLM review** — is this about the project, and is it fit to publish?

Only a session that passes all four is uploaded. The workspace keeps the state,
so a second run only processes what changed.

The modules are usable as plain functions; ``plugin`` mounts them on ``ctx`` as
the ``share`` service and registers the ``/share`` command.
"""

from __future__ import annotations

from .pipeline import (
    CollectOptions,
    CollectStats,
    ProgressUpdate,
    SessionSource,
    collect,
    grep_sessions,
    init_workspace,
    list_sessions,
    read_entries,
    redact_session,
    reject_session,
    resolve_context_files,
    review_pending,
    session_files,
)
from .redactor import Finding, RedactionResult, Redactor
from .review import (
    ChunkVerdict,
    SessionReview,
    aggregate,
    chunk_transcript,
    load_review,
    parse_verdict,
    render_transcript,
    review_path,
    save_review,
)
from .secrets import LiteralSecret, build_literal_secrets, compute_secret_hash
from .trufflehog import TruffleReport, load_report, report_path, scan_files, trufflehog_available
from .upload import (
    UploadPlan,
    UploadUnavailableError,
    download_remote_manifest,
    plan_upload,
    stage_upload,
    summarize,
    upload_staged,
)
from .workspace import (
    LocalEntry,
    RemoteEntry,
    WorkspaceConfig,
    ensure_workspace_dirs,
    load_local_manifest,
    load_reject_set,
    load_remote_manifest,
    read_config,
    redaction_key,
    save_local_manifest,
    sha256_file,
    sha256_text,
    workspace_path,
    write_config,
)

__all__ = [
    "ChunkVerdict",
    "CollectOptions",
    "CollectStats",
    "Finding",
    "LiteralSecret",
    "LocalEntry",
    "ProgressUpdate",
    "RedactionResult",
    "Redactor",
    "RemoteEntry",
    "SessionReview",
    "SessionSource",
    "TruffleReport",
    "UploadPlan",
    "UploadUnavailableError",
    "WorkspaceConfig",
    "aggregate",
    "build_literal_secrets",
    "chunk_transcript",
    "collect",
    "compute_secret_hash",
    "download_remote_manifest",
    "ensure_workspace_dirs",
    "grep_sessions",
    "init_workspace",
    "list_sessions",
    "load_local_manifest",
    "load_reject_set",
    "load_remote_manifest",
    "load_report",
    "load_review",
    "parse_verdict",
    "plan_upload",
    "read_config",
    "read_entries",
    "redact_session",
    "redaction_key",
    "reject_session",
    "render_transcript",
    "report_path",
    "resolve_context_files",
    "review_path",
    "review_pending",
    "save_local_manifest",
    "save_review",
    "scan_files",
    "session_files",
    "sha256_file",
    "sha256_text",
    "stage_upload",
    "summarize",
    "trufflehog_available",
    "upload_staged",
    "workspace_path",
    "write_config",
]
