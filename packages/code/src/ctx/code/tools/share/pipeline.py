"""The pipeline: collect, scan, review, upload — in that order.

Each stage is a separate module; this one owns the sequencing and the
incremental bookkeeping. The rule throughout is that a stage never silently
passes: a missing TruffleHog binary, an unreviewed session, or a failed chunk
all surface as a reason a session is not uploadable.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .redactor import Redactor
from .review import (
    compute_review_key,
    deny_hash,
    hash_context_files,
    load_review,
    render_transcript,
    review_path,
    review_session,
    save_review,
)
from .secrets import build_literal_secrets, compute_secret_hash
from .trufflehog import report_path, save_report, scan_files, trufflehog_available
from .workspace import (
    LocalEntry,
    WorkspaceConfig,
    ensure_workspace_dirs,
    load_local_manifest,
    load_remote_manifest,
    read_config,
    redaction_key,
    save_local_manifest,
    sha256_file,
    sha256_text,
    workspace_path,
    write_config,
)

#: Context files handed to the reviewer when the caller names none.
DEFAULT_CONTEXT_FILES = ("README.md", "AGENTS.md")


class ReviewUnavailableError(RuntimeError):
    """No review provider is configured, so the LLM stage cannot run."""


@dataclass
class ProgressUpdate:
    """One progress tick from a long share run."""

    action: str = ""
    current: int = 0
    total: int = 0
    detail: str = ""


@dataclass
class CollectOptions:
    workspace: str
    env_file: str = "~/.zshrc"
    secrets: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    context_files: list[str] = field(default_factory=list)
    force: bool = False
    session: str = ""
    provider: str = ""
    model: str = ""
    thinking: str = ""
    parallel: int = 1
    no_images: bool = False
    #: An already-built provider, so the TUI can hand over the live one instead
    #: of the pipeline resolving a model from config.
    provider_obj: Any = None
    #: Status updates for long runs.
    on_progress: Callable[[ProgressUpdate], None] | None = None


@dataclass
class CollectStats:
    found: int = 0
    processed: int = 0
    new: int = 0
    changed: int = 0
    reused: int = 0
    skipped_remote: int = 0
    denied: int = 0
    with_secret_redactions: int = 0
    with_findings: int = 0
    blocked_by_scan: int = 0
    scan_unavailable: bool = False
    review_error: str = ""

    def lines(self) -> list[str]:
        out = [
            f"sessions found:            {self.found}",
            f"processed:                 {self.processed}",
            f"  new:                     {self.new}",
            f"  changed:                 {self.changed}",
            f"reused from cache:         {self.reused}",
            f"already on the hub:        {self.skipped_remote}",
            f"denied by pattern:         {self.denied}",
            f"with secret redactions:    {self.with_secret_redactions}",
            f"with scan findings:        {self.with_findings}",
            f"blocked by secret scan:    {self.blocked_by_scan}",
            f"secret scan available:     {'yes' if not self.scan_unavailable else 'no'}",
        ]
        if self.review_error:
            out.append(f"review skipped:            {self.review_error}")
        return out


def _emit(on_progress: Callable[[ProgressUpdate], None] | None, update: ProgressUpdate) -> None:
    if on_progress is None:
        return
    with suppress(Exception):
        on_progress(update)


def init_workspace(
    workspace: str, *, cwd: str, repo: str, no_images: bool = False
) -> WorkspaceConfig:
    """Create the workspace and record which project maps to which dataset."""
    ensure_workspace_dirs(workspace)
    config = WorkspaceConfig(cwd=cwd, repo=repo, no_images=no_images)
    write_config(workspace, config)
    return config


@dataclass
class SessionSource:
    """One stored session, with the same ``.name`` a legacy log would carry."""

    name: str
    entries: list[dict[str, Any]] = field(default_factory=list)
    origin: str = ""

    def __str__(self) -> str:
        return self.origin or self.name


def serialize_entries(entries: list[dict[str, Any]]) -> str:
    body = "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries)
    return body + "\n" if body else ""


def session_files(cwd: str) -> list[SessionSource | Path]:
    """Every session for one project, oldest first.

    Sessions live in ``ctx.db``; any legacy ``.jsonl`` log that has not been
    imported yet is read directly so nothing is missed.
    """
    from ctx.agent.session import Session
    from ctx.agent.session._legacy import import_legacy_sessions
    from ctx.core import store

    directory = Session.get_sessions_dir(cwd)
    if not directory.is_dir():
        return []
    import_legacy_sessions(directory)
    sources: list[SessionSource | Path] = []
    seen: set[str] = set()
    for row in reversed(store.list_sessions(directory.name)):
        path = str(row["path"])
        name = Path(path).name
        sources.append(SessionSource(name=name, entries=store.session_entries(path), origin=path))
        seen.add(name)
    for path in sorted(directory.iterdir()):
        if path.suffix == ".jsonl" and path.name not in seen:
            sources.append(path)
    return sources


def _source_hash(source: SessionSource | Path) -> str:
    if isinstance(source, Path):
        return sha256_file(source)
    return sha256_text(serialize_entries(source.entries))


def _source_entries(source: SessionSource | Path) -> list[dict[str, Any]]:
    if isinstance(source, Path):
        return read_entries(source)
    return list(source.entries)


def read_entries(path: Path) -> list[dict[str, Any]]:
    """The session's entries as plain dicts, skipping unparseable lines."""
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            entries.append(parsed)
    return entries


def _entry_rows(source: SessionSource | Path) -> list[tuple[int, dict[str, Any] | None, str]]:
    if isinstance(source, SessionSource):
        return [(number, entry, "") for number, entry in enumerate(source.entries, 1)]
    rows: list[tuple[int, dict[str, Any] | None, str]] = []
    for number, line in enumerate(
        source.read_text(encoding="utf-8", errors="replace").splitlines(), 1
    ):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict):
                raise ValueError("expected a JSON object")
        except (json.JSONDecodeError, ValueError) as exc:
            rows.append((number, None, str(exc)))
            continue
        rows.append((number, entry, ""))
    return rows


def redact_session(
    source: SessionSource | Path, *, workspace: str, redactor: Redactor
) -> tuple[str, int, int, int, bool]:
    """Redact one session, writing the output and its audit report.

    Returns ``(redacted_hash, entry_count, findings, lines_with_findings,
    has_secret_redactions)``.
    """
    redacted_path = workspace_path(workspace, "redacted", source.name)
    report_path_ = workspace_path(workspace, "reports", f"{source.name}.report.jsonl")
    redacted_path.parent.mkdir(parents=True, exist_ok=True)
    report_path_.parent.mkdir(parents=True, exist_ok=True)

    digest = sha256_text("")
    entry_count = 0
    findings = 0
    lines_with_findings = 0
    has_secret_redactions = False
    out_lines: list[str] = []
    report_lines: list[str] = []

    for number, entry, error in _entry_rows(source):
        if entry is None:
            report_lines.append(
                json.dumps(
                    {
                        "line_number": number,
                        "findings": [
                            {
                                "detector": "parse-error",
                                "severity": "high",
                                "jsonPath": "$",
                                "replacement": "",
                                "count": 1,
                                "detail": error,
                            }
                        ],
                    }
                )
            )
            lines_with_findings += 1
            findings += 1
            continue

        result = redactor.redact_entry(entry)
        serialized = json.dumps(result.redacted, ensure_ascii=False)
        out_lines.append(serialized)
        entry_count += 1

        if result.findings:
            lines_with_findings += 1
            findings += len(result.findings)
            if result.has_secret_redactions:
                has_secret_redactions = True
            report_lines.append(
                json.dumps(
                    {
                        "line_number": number,
                        "entry_type": entry.get("type"),
                        "entry_id": entry.get("id"),
                        "findings": [finding.to_dict() for finding in result.findings],
                    }
                )
            )

    body = "\n".join(out_lines)
    redacted_path.write_text(body + "\n" if body else "", encoding="utf-8")
    report_path_.write_text(
        "\n".join(report_lines) + ("\n" if report_lines else ""), encoding="utf-8"
    )
    digest = sha256_text(body + "\n" if body else "")
    return digest, entry_count, findings, lines_with_findings, has_secret_redactions


def resolve_context_files(cwd: str, names: list[str]) -> list[Path]:
    """The context files that exist, defaulting to README/AGENTS when none named."""
    wanted = names or [name for name in DEFAULT_CONTEXT_FILES if (Path(cwd) / name).is_file()]
    resolved: list[Path] = []
    for name in wanted:
        path = Path(name)
        if not path.is_absolute():
            path = Path(cwd) / name
        if path.is_file():
            resolved.append(path)
    return resolved


def matches_deny(name: str, entries: list[dict[str, Any]], patterns: list[str]) -> str:
    """The first deny pattern that matches the session, or an empty string."""
    if not patterns:
        return ""
    import re

    haystack = name + "\n" + render_transcript(entries)
    for pattern in patterns:
        try:
            if re.search(pattern, haystack, re.IGNORECASE):
                return pattern
        except re.error:
            continue
    return ""


async def collect(options: CollectOptions) -> CollectStats:
    """Redact, scan and review every changed session."""
    config = read_config(options.workspace)
    ensure_workspace_dirs(options.workspace)
    stats = CollectStats()

    files = session_files(config.cwd)
    if options.session:
        files = [path for path in files if options.session in path.name]
    stats.found = len(files)

    secrets = build_literal_secrets(options.env_file, options.secrets)
    secrets_hash = compute_secret_hash(options.env_file, options.secrets)
    redactor = Redactor(secrets, no_images=options.no_images or config.no_images)

    local = load_local_manifest(options.workspace)
    remote = load_remote_manifest(workspace_path(options.workspace, "remote-manifest.jsonl"))

    scan_queue: list[tuple[str, Path, str]] = []
    review_queue: list[tuple[str, str]] = []

    for index, source in enumerate(files, 1):
        name = source.name
        _emit(
            options.on_progress,
            ProgressUpdate(action="collect", current=index, total=len(files), detail=name),
        )
        source_hash = _source_hash(source)
        key = redaction_key(source_hash, secrets_hash, redactor.no_images)
        redacted_path = workspace_path(options.workspace, "redacted", name)

        existing = local.get(name)
        if (
            not options.force
            and existing is not None
            and existing.redaction_key == key
            and redacted_path.is_file()
            and report_path(options.workspace, name).is_file()
        ):
            stats.reused += 1
            continue

        remote_entry = remote.get(name)
        if not options.force and remote_entry is not None and remote_entry.redaction_key == key:
            stats.skipped_remote += 1
            continue

        entries = _source_entries(source)
        denied = matches_deny(name, entries, options.deny)
        if denied:
            stats.denied += 1
            continue

        digest, count, findings, lines, had_secrets = redact_session(
            source, workspace=options.workspace, redactor=redactor
        )
        if had_secrets:
            stats.with_secret_redactions += 1

        local[name] = LocalEntry(
            file=name,
            source_file=str(source),
            source_hash=source_hash,
            redaction_key=key,
            redacted_hash=digest,
            entry_count=count,
            findings=findings,
            lines_with_findings=lines,
        )
        stats.processed += 1
        if existing is None and remote_entry is None:
            stats.new += 1
        else:
            stats.changed += 1

        scan_queue.append((name, workspace_path(options.workspace, "redacted", name), digest))
        review_queue.append((name, digest))

    save_local_manifest(options.workspace, local)

    if scan_queue:
        _emit(
            options.on_progress,
            ProgressUpdate(
                action="collect", detail=f"scanning {len(scan_queue)} redacted session(s)…"
            ),
        )
        reports = scan_files(scan_queue)
        stats.scan_unavailable = not trufflehog_available()
        for name, _path, _digest in scan_queue:
            report = reports.get(name)
            if report is None:
                continue
            save_report(report_path(options.workspace, name), report)
            if report.findings:
                stats.with_findings += 1
            if report.blocked:
                stats.blocked_by_scan += 1

    if review_queue:
        try:
            await review_pending(options, review_queue, on_progress=options.on_progress)
        except ReviewUnavailableError as exc:
            # The deterministic work is already on disk and cached; only the
            # judgment stage is missing, so say so instead of failing the run.
            stats.review_error = str(exc)

    return stats


async def review_pending(
    options: CollectOptions,
    queue: list[tuple[str, str]] | None = None,
    *,
    on_progress: Callable[[ProgressUpdate], None] | None = None,
) -> int:
    """Review sessions that have no current verdict. Returns how many ran."""
    config = read_config(options.workspace)
    local = load_local_manifest(options.workspace)
    context_paths = resolve_context_files(config.cwd, options.context_files)
    context_hashes = hash_context_files(context_paths)
    context_text = "\n\n".join(
        f"# {path.name}\n\n{path.read_text(encoding='utf-8', errors='replace')}"
        for path in context_paths
    )
    deny_digest = deny_hash(options.deny)

    provider = (
        options.provider_obj if options.provider_obj is not None else _make_provider(options)
    )
    provider_name = options.provider or "default"
    model_name = options.model or "default"

    targets = (
        queue
        if queue is not None
        else [(name, entry.redacted_hash) for name, entry in local.items()]
    )
    ran = 0
    _emit(
        on_progress, ProgressUpdate(action="review", total=len(targets), detail="starting review…")
    )
    for index, (name, digest) in enumerate(targets, 1):
        _emit(
            on_progress,
            ProgressUpdate(action="review", current=index, total=len(targets), detail=name),
        )
        key = compute_review_key(
            digest,
            context_hashes,
            provider=provider_name,
            model=model_name,
            thinking=options.thinking,
            deny_hash=deny_digest,
        )
        existing = load_review(review_path(options.workspace, name))
        if existing is not None and existing.review_key == key:
            continue

        redacted_file = workspace_path(options.workspace, "redacted", name)
        if not redacted_file.is_file():
            continue
        transcript = render_transcript(read_entries(redacted_file))
        review = await review_session(
            provider,
            name=name,
            redacted_hash=digest,
            review_key=key,
            context_text=context_text,
            context_files=[path.name for path in context_paths],
            context_hashes=context_hashes,
            transcript=transcript,
            chunk_dir=workspace_path(options.workspace, "review-chunks", name),
            provider_name=provider_name,
            model_name=model_name,
            parallel=options.parallel,
            on_progress=on_progress,
        )
        save_review(review_path(options.workspace, name), review)
        ran += 1
    return ran


def _make_provider(options: CollectOptions) -> Any:
    """A provider for the review call, from the user's configured model.

    Raises :class:`ReviewUnavailableError` when no provider is configured, so the
    caller can finish the deterministic stages and report the gap instead of
    losing the redaction work to an exception.
    """
    from ctx.agent.runtime import create_provider
    from ctx.ai import get_model, resolve_provider_api_type
    from ctx.ai.base import ProviderConfig, resolve_api_key

    try:
        model = get_model(options.model or "", options.provider or None)
        if model is None:
            raise ValueError("unknown model")
        api_type = resolve_provider_api_type(model.provider or options.provider or None)
        key = resolve_api_key(None, base_url=model.base_url, auth_mode="auto")
        config = ProviderConfig(
            provider=model.provider,
            model=model.id,
            base_url=model.base_url,
            api_key=key,
            thinking_level=options.thinking or "high",
            thinking_level_map=model.thinking_level_map,
        )
        return create_provider(api_type, config)
    except Exception as exc:
        raise ReviewUnavailableError(
            f"no review provider is configured ({exc}); pick a model with /model "
            "and run /share review again"
        ) from exc


def list_sessions(workspace: str, *, uploadable_only: bool = False) -> list[dict[str, Any]]:
    """The workspace's sessions with their verdicts, for `share list`."""
    from .upload import plan_upload

    local = load_local_manifest(workspace)
    remote = load_remote_manifest(workspace_path(workspace, "remote-manifest.jsonl"))
    plan = plan_upload(workspace, remote)
    approved = {entry.file for entry in plan.approved}

    rows: list[dict[str, Any]] = []
    for name in sorted(local):
        if uploadable_only and name not in approved:
            continue
        review = load_review(review_path(workspace, name))
        rows.append(
            {
                "file": name,
                "entries": local[name].entry_count,
                "findings": local[name].findings,
                "uploadable": name in approved,
                "shareable": review.aggregate.shareable if review else "unreviewed",
                "about_project": review.aggregate.about_project if review else "unreviewed",
                "summary": review.aggregate.summary if review else "",
            }
        )
    return rows


def grep_sessions(
    workspace: str, pattern: str, *, ignore_case: bool = True
) -> list[tuple[str, int, str]]:
    """Search only the uploadable sessions. Returns ``(file, line, text)``."""
    import re

    from .upload import plan_upload

    remote = load_remote_manifest(workspace_path(workspace, "remote-manifest.jsonl"))
    plan = plan_upload(workspace, remote)
    flags = re.IGNORECASE if ignore_case else 0
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        raise ValueError(f"bad pattern: {exc}") from exc

    hits: list[tuple[str, int, str]] = []
    for entry in plan.approved:
        path = workspace_path(workspace, "redacted", entry.file)
        if not path.is_file():
            continue
        for number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            if regex.search(line):
                hits.append((entry.file, number, line[:400]))
    return hits


def reject_session(workspace: str, target: str) -> str:
    """Mark a session (or the session owning an image) as never uploadable."""
    from .workspace import add_reject

    name = Path(target).name
    if not name.endswith(".jsonl"):
        stem = name.split(".")[0]
        name = f"{stem}.jsonl"
    add_reject(workspace, name)
    return name


__all__ = [
    "CollectOptions",
    "CollectStats",
    "ProgressUpdate",
    "SessionSource",
    "collect",
    "grep_sessions",
    "init_workspace",
    "list_sessions",
    "read_entries",
    "redact_session",
    "reject_session",
    "resolve_context_files",
    "review_pending",
    "session_files",
]
