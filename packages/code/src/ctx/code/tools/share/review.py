"""The LLM review stage: is this session about the project, and is it safe?

Deterministic redaction and TruffleHog both work on *shape*. Neither can tell
that a session drifted into a private client's codebase, or that a sentence
names a counterparty. That is a judgment call, so it goes to a model.

A session is chunked because a long transcript does not fit one context window.
Each chunk is reviewed independently, then the chunk verdicts are aggregated
with the strictest answer winning: one chunk that says "not shareable" makes
the whole session not shareable.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .workspace import sha256_text, workspace_path

#: Rough characters per token, used to size chunks without a tokenizer.
CHARS_PER_TOKEN = 5
#: One chunk's budget, in tokens.
CHUNK_TOKEN_LIMIT = 100_000
CHUNK_CHAR_LIMIT = CHARS_PER_TOKEN * CHUNK_TOKEN_LIMIT
#: Bump when the prompt changes, so cached verdicts are not reused.
PROMPT_VERSION = 1
#: A single tool result is clipped to this before it enters the transcript.
TOOL_RESULT_MAX_CHARS = 2_000
#: A single JSON value is clipped to this.
JSON_VALUE_MAX_CHARS = 4_000

REVIEW_SUFFIX = ".review.json"

SYSTEM_PROMPT = """\
You review a transcript of a coding-agent session to decide whether it may be
published publicly as part of a dataset of agent traces.

You are given the project's own context files (README, AGENTS.md, and similar)
and one chunk of a redacted session transcript.

Answer three questions:

1. about_project -- is this session about the project described by the context
   files? "yes" if the work is clearly on that project, "no" if it is unrelated
   work that happened to be in the same directory, "mixed" if it does both.
2. shareable -- could this be published publicly without harm? "no" if it
   contains private business context, third-party names, credentials, personal
   data, or anything a maintainer would not want public. "manual_review" if you
   are unsure. "yes" only when it is clearly fine.
3. missed_sensitive_data -- does the transcript still appear to contain
   sensitive data that redaction missed? "yes", "no", or "maybe".

Reply with JSON only, no prose and no code fence:

{
  "about_project": "yes" | "no" | "mixed",
  "shareable": "yes" | "no" | "manual_review",
  "missed_sensitive_data": "yes" | "no" | "maybe",
  "flagged_parts": [{"reason": "...", "evidence": "..."}],
  "summary": "one or two sentences"
}
"""


@dataclass
class ChunkVerdict:
    about_project: str = "mixed"
    shareable: str = "manual_review"
    missed_sensitive_data: str = "maybe"
    flagged_parts: list[dict[str, str]] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "about_project": self.about_project,
            "shareable": self.shareable,
            "missed_sensitive_data": self.missed_sensitive_data,
            "flagged_parts": self.flagged_parts,
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChunkVerdict:
        flagged = [
            {"reason": str(row.get("reason", "")), "evidence": str(row.get("evidence", ""))}
            for row in data.get("flagged_parts", [])
            if isinstance(row, dict)
        ]
        return cls(
            about_project=str(data.get("about_project", "mixed")),
            shareable=str(data.get("shareable", "manual_review")),
            missed_sensitive_data=str(data.get("missed_sensitive_data", "maybe")),
            flagged_parts=flagged,
            summary=str(data.get("summary", "")),
        )


@dataclass
class ChunkRecord:
    index: int
    file: str
    chars: int
    verdict: ChunkVerdict | None = None
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "chunk_index": self.index,
            "chunk_file": self.file,
            "chars": self.chars,
        }
        if self.verdict is not None:
            out["result"] = self.verdict.to_dict()
        if self.error:
            out["error"] = self.error
        return out


@dataclass
class SessionReview:
    file: str
    redacted_hash: str
    review_key: str
    context_files: list[str]
    context_hashes: dict[str, str]
    chunks: list[ChunkRecord]
    aggregate: ChunkVerdict
    provider: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "context_files": self.context_files,
            "context_hashes": self.context_hashes,
            "provider": self.provider,
            "model": self.model,
            "redacted_hash": self.redacted_hash,
            "review_key": self.review_key,
            "prompt_version": PROMPT_VERSION,
            "chunk_count": len(self.chunks),
            "chunk_char_limit": CHUNK_CHAR_LIMIT,
            "chunks": [chunk.to_dict() for chunk in self.chunks],
            "aggregate": self.aggregate.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionReview:
        chunks = [
            ChunkRecord(
                index=int(row.get("chunk_index", 0)),
                file=str(row.get("chunk_file", "")),
                chars=int(row.get("chars", 0)),
                verdict=ChunkVerdict.from_dict(row["result"])
                if isinstance(row.get("result"), dict)
                else None,
                error=str(row.get("error", "")),
            )
            for row in data.get("chunks", [])
            if isinstance(row, dict)
        ]
        aggregate = data.get("aggregate")
        return cls(
            file=str(data.get("file", "")),
            redacted_hash=str(data.get("redacted_hash", "")),
            review_key=str(data.get("review_key", "")),
            context_files=[str(name) for name in data.get("context_files", [])],
            context_hashes={str(k): str(v) for k, v in (data.get("context_hashes") or {}).items()},
            chunks=chunks,
            aggregate=ChunkVerdict.from_dict(aggregate)
            if isinstance(aggregate, dict)
            else ChunkVerdict(),
            provider=str(data.get("provider", "")),
            model=str(data.get("model", "")),
        )

    @property
    def has_errors(self) -> bool:
        return any(chunk.error for chunk in self.chunks)

    @property
    def approved(self) -> bool:
        """The upload gate: all three answers must be unambiguous."""
        if self.has_errors:
            return False
        return (
            self.aggregate.shareable == "yes"
            and self.aggregate.missed_sensitive_data == "no"
            and self.aggregate.about_project != "no"
        )


def review_path(workspace: str | Path, name: str) -> Path:
    return workspace_path(workspace, "review", f"{name}{REVIEW_SUFFIX}")


def load_review(path: str | Path) -> SessionReview | None:
    file = Path(path)
    if not file.is_file():
        return None
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return SessionReview.from_dict(data)


def save_review(path: str | Path, review: SessionReview) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(review.to_dict(), indent=2) + "\n", encoding="utf-8")


def compute_review_key(
    redacted_hash: str,
    context_hashes: dict[str, str],
    *,
    provider: str,
    model: str,
    thinking: str,
    deny_hash: str,
) -> str:
    """Everything that changes the verdict, and nothing that does not."""
    parts = [
        f"prompt:{PROMPT_VERSION}",
        f"chunk:{CHUNK_CHAR_LIMIT}",
        f"redacted:{redacted_hash}",
        f"provider:{provider}",
        f"model:{model}",
        f"thinking:{thinking}",
        f"deny:{deny_hash}",
    ]
    for name in sorted(context_hashes):
        parts.append(f"ctx:{name}:{context_hashes[name]}")
    return sha256_text("\n".join(parts))


def hash_context_files(paths: list[Path]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in paths:
        try:
            hashes[path.name] = sha256_text(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return hashes


# -- transcript rendering -------------------------------------------------


def render_transcript(entries: list[dict[str, Any]]) -> str:
    """A readable transcript: roles, text, and clipped tool traffic."""
    lines: list[str] = []
    for entry in entries:
        kind = str(entry.get("type", ""))
        if kind == "message":
            lines.extend(_render_message(entry))
        elif kind == "compaction":
            summary = str(entry.get("summary", "")).strip()
            if summary:
                lines.append(f"[compaction] {_clip(summary, JSON_VALUE_MAX_CHARS)}")
        elif kind == "model_change":
            lines.append(f"[model] {entry.get('provider', '')}/{entry.get('modelId', '')}")
        elif kind == "thinking_level_change":
            lines.append(f"[thinking] {entry.get('thinkingLevel', '')}")
    return "\n".join(lines)


def _render_message(entry: dict[str, Any]) -> list[str]:
    message = entry.get("message")
    if not isinstance(message, dict):
        return []
    role = str(message.get("role", "unknown"))
    content = message.get("content")
    out: list[str] = []
    if isinstance(content, str):
        out.append(f"{role}: {_clip(content, JSON_VALUE_MAX_CHARS)}")
        return out
    if not isinstance(content, list):
        return out
    for part in content:
        if not isinstance(part, dict):
            continue
        kind = str(part.get("type", ""))
        if kind == "text":
            out.append(f"{role}: {_clip(str(part.get('text', '')), JSON_VALUE_MAX_CHARS)}")
        elif kind == "toolCall":
            args = json.dumps(part.get("arguments", {}), ensure_ascii=False)
            out.append(
                f"{role} -> {part.get('name', 'tool')}({_clip(args, TOOL_RESULT_MAX_CHARS)})"
            )
        elif kind == "toolResult":
            body = part.get("result", part.get("content", ""))
            out.append(f"tool result: {_clip(str(body), TOOL_RESULT_MAX_CHARS)}")
        elif kind == "image":
            out.append(f"{role}: [image]")
    return out


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def chunk_transcript(transcript: str, limit: int = CHUNK_CHAR_LIMIT) -> list[str]:
    """Split on line boundaries so a chunk never cuts a message in half."""
    if len(transcript) <= limit:
        return [transcript] if transcript else []
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in transcript.splitlines():
        if size + len(line) + 1 > limit and current:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


# -- the model call -------------------------------------------------------


async def review_chunk(
    provider: Any, context_text: str, chunk: str, *, max_tokens: int = 2_000
) -> ChunkVerdict:
    """One chunk, one verdict. Raises on a provider failure."""
    from ctx.protocol.types import StreamError, TextPart, UserMessage

    prompt = f"# Project context\n\n{context_text}\n\n# Session chunk\n\n{chunk}"
    stream = await provider.stream(
        [UserMessage(content=prompt)],
        system_prompt=SYSTEM_PROMPT,
        tools=None,
        thinking_level="off",
        max_tokens=max_tokens,
    )
    parts: list[str] = []
    failure = ""
    async for part in stream:
        if isinstance(part, StreamError):
            failure = part.error or "provider stream failed"
        elif isinstance(part, TextPart):
            parts.append(part.text)
    text = "".join(parts).strip()
    if not text:
        raise RuntimeError(failure or "the reviewer returned no text")
    return parse_verdict(text)


def parse_verdict(raw: str) -> ChunkVerdict:
    """The model's JSON, tolerating a code fence or surrounding prose."""
    trimmed = raw.strip()
    fenced = re.search(r"```(?:json)?\s*\n?(.*?)```", trimmed, re.DOTALL | re.IGNORECASE)
    candidates = [fenced.group(1).strip()] if fenced else []
    candidates.append(trimmed)
    balanced = _balanced_object(trimmed)
    if balanced:
        candidates.append(balanced)
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return ChunkVerdict.from_dict(data)
    raise ValueError("the reviewer did not return a JSON verdict")


def _balanced_object(text: str) -> str:
    """The first complete ``{...}`` in ``text``, ignoring braces inside strings.

    A model that answers "Here you go: {...} Done." is common enough that
    slicing from the first brace to the last is not good enough -- the trailing
    prose has no brace, but a summary sentence might.
    """
    start = text.find("{")
    if start < 0:
        return ""
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return ""


def aggregate(verdicts: list[ChunkVerdict]) -> ChunkVerdict:
    """The strictest answer wins: one bad chunk condemns the session."""
    if not verdicts:
        return ChunkVerdict()

    about = "yes"
    if any(verdict.about_project == "no" for verdict in verdicts):
        about = "no"
    elif any(verdict.about_project == "mixed" for verdict in verdicts):
        about = "mixed"

    shareable = "yes"
    if any(verdict.shareable == "no" for verdict in verdicts):
        shareable = "no"
    elif any(verdict.shareable == "manual_review" for verdict in verdicts):
        shareable = "manual_review"

    missed = "no"
    if any(verdict.missed_sensitive_data == "yes" for verdict in verdicts):
        missed = "yes"
    elif any(verdict.missed_sensitive_data == "maybe" for verdict in verdicts):
        missed = "maybe"

    flagged: list[dict[str, str]] = []
    for verdict in verdicts:
        flagged.extend(verdict.flagged_parts)
    summaries = [verdict.summary for verdict in verdicts if verdict.summary]

    return ChunkVerdict(
        about_project=about,
        shareable=shareable,
        missed_sensitive_data=missed,
        flagged_parts=flagged[:20],
        summary=" ".join(summaries)[:1_000],
    )


async def review_session(
    provider: Any,
    *,
    name: str,
    redacted_hash: str,
    review_key: str,
    context_text: str,
    context_files: list[str],
    context_hashes: dict[str, str],
    transcript: str,
    chunk_dir: Path,
    provider_name: str = "",
    model_name: str = "",
    parallel: int = 1,
    on_progress: Callable[[Any], None] | None = None,
) -> SessionReview:
    """Review every chunk of one session and aggregate the verdicts."""
    pieces = chunk_transcript(transcript)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    records: list[ChunkRecord] = []
    for index, piece in enumerate(pieces):
        chunk_file = chunk_dir / f"{index:04d}.txt"
        chunk_file.write_text(piece, encoding="utf-8")
        records.append(ChunkRecord(index=index, file=str(chunk_file), chars=len(piece)))

    semaphore = asyncio.Semaphore(max(1, parallel))
    completed = 0
    total_chunks = len(records)

    def notify(detail: str) -> None:
        if on_progress is None:
            return
        from .pipeline import ProgressUpdate

        update = ProgressUpdate(action="review", detail=detail)
        with suppress(Exception):
            on_progress(update)

    if total_chunks:
        notify(f"{name} · {total_chunks} chunk(s)")

    async def run(record: ChunkRecord, piece: str) -> None:
        nonlocal completed
        async with semaphore:
            try:
                record.verdict = await review_chunk(provider, context_text, piece)
            except Exception as exc:  # noqa: BLE001 - one chunk must not sink the rest
                record.error = str(exc)
            completed += 1
            notify(f"{name} · chunk {completed}/{total_chunks}")

    await asyncio.gather(
        *(run(record, piece) for record, piece in zip(records, pieces, strict=True))
    )

    verdicts = [record.verdict for record in records if record.verdict is not None]
    return SessionReview(
        file=name,
        redacted_hash=redacted_hash,
        review_key=review_key,
        context_files=context_files,
        context_hashes=context_hashes,
        chunks=records,
        aggregate=aggregate(verdicts),
        provider=provider_name,
        model=model_name,
    )


def deny_hash(patterns: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(patterns)).encode("utf-8")).hexdigest()
