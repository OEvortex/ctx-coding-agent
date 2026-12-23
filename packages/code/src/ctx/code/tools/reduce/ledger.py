"""The savings ledger: one JSON line per reduced command, and the summary rtk calls `gain`."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .text import estimate_tokens, human_bytes


def ledger_path() -> Path:
    override = os.environ.get("CTX_REDUCE_LEDGER")
    if override:
        return Path(override)
    from ctx.core.paths import get_config_dir

    return get_config_dir() / "reduce-gain.jsonl"


@dataclass
class Entry:
    command: str
    kind: str
    raw_bytes: int
    out_bytes: int
    exit_code: int
    duration_ms: int
    ts: float = field(default_factory=time.time)
    cwd: str = ""

    @property
    def raw_tokens(self) -> int:
        return estimate_tokens("x" * self.raw_bytes)

    @property
    def out_tokens(self) -> int:
        return estimate_tokens("x" * self.out_bytes)

    @property
    def saved_tokens(self) -> int:
        return max(0, self.raw_tokens - self.out_tokens)

    @property
    def saved_ratio(self) -> float:
        return self.saved_tokens / self.raw_tokens if self.raw_tokens else 0.0


def record(entry: Entry) -> None:
    path = ledger_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(entry)) + "\n")
    except OSError:
        return


def load(days: int | None = None) -> list[Entry]:
    path = ledger_path()
    if not path.is_file():
        return []
    cutoff = time.time() - days * 86400 if days else None
    entries: list[Entry] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            data = json.loads(line)
            entry = Entry(**{key: data[key] for key in Entry.__dataclass_fields__ if key in data})
        except (json.JSONDecodeError, TypeError, KeyError):
            continue
        if cutoff is None or entry.ts >= cutoff:
            entries.append(entry)
    return entries


def summarise(entries: list[Entry]) -> dict:
    raw = sum(entry.raw_tokens for entry in entries)
    saved = sum(entry.saved_tokens for entry in entries)
    commands: dict[str, dict[str, float]] = {}
    for entry in entries:
        bucket = commands.setdefault(entry.kind, {"runs": 0, "raw": 0, "saved": 0})
        bucket["runs"] += 1
        bucket["raw"] += entry.raw_tokens
        bucket["saved"] += entry.saved_tokens
    for bucket in commands.values():
        bucket["ratio"] = bucket["saved"] / bucket["raw"] if bucket["raw"] else 0.0
    return {
        "runs": len(entries),
        "raw_tokens": raw,
        "out_tokens": raw - saved,
        "saved_tokens": saved,
        "ratio": saved / raw if raw else 0.0,
        "commands": dict(sorted(commands.items(), key=lambda item: -item[1]["saved"])),
    }


def render_summary(
    entries: list[Entry], graph: bool = False, daily: bool = False, top: int = 12
) -> str:
    if not entries:
        return "ctx reduce: no runs recorded yet — run a command through the bash tool first"
    data = summarise(entries)
    lines = [
        f"ctx reduce gain — {data['runs']} commands",
        f"  raw   {data['raw_tokens']:>9,} tokens (~{human_bytes(data['raw_tokens'] * 4)})",
        f"  read  {data['out_tokens']:>9,} tokens",
        f"  saved {data['saved_tokens']:>9,} tokens  ({data['ratio'] * 100:.1f}%)",
        "",
        f"{'command':<24}{'runs':>6}{'saved':>10}{'%':>8}",
    ]
    for name, bucket in list(data["commands"].items())[:top]:
        runs = int(bucket["runs"])
        saved = int(bucket["saved"])
        lines.append(f"{name:<24}{runs:>6}{saved:>10,}{bucket['ratio'] * 100:>7.1f}%")
    if graph:
        lines.append("")
        lines.extend(render_graph(entries))
    if daily:
        lines.append("")
        lines.extend(render_daily(entries))
    return "\n".join(lines)


def render_graph(entries: list[Entry], days: int = 14) -> list[str]:
    buckets: dict[str, int] = {}
    for entry in entries:
        day = time.strftime("%Y-%m-%d", time.localtime(entry.ts))
        buckets[day] = buckets.get(day, 0) + entry.saved_tokens
    if not buckets:
        return []
    recent = sorted(buckets.items())[-days:]
    widest = max(value for _, value in recent) or 1
    out = ["saved per day"]
    for day, value in recent:
        bar = "█" * max(1, round(value / widest * 32))
        out.append(f"  {day}  {bar} {value:,}")
    return out


def render_daily(entries: list[Entry]) -> list[str]:
    buckets: dict[str, list[int]] = {}
    for entry in entries:
        day = time.strftime("%Y-%m-%d", time.localtime(entry.ts))
        bucket = buckets.setdefault(day, [0, 0, 0])
        bucket[0] += 1
        bucket[1] += entry.raw_tokens
        bucket[2] += entry.saved_tokens
    out = ["day          runs       raw     saved     %"]
    for day, (runs, raw, saved) in sorted(buckets.items()):
        ratio = saved / raw * 100 if raw else 0.0
        out.append(f"{day}  {runs:>5} {raw:>9,} {saved:>9,} {ratio:>5.1f}%")
    return out


def discover(entries: list[Entry], minimum_tokens: int = 400) -> str:
    """Commands that ran unfiltered and cost the most, i.e. the filters worth writing."""
    wasted: dict[str, int] = {}
    for entry in entries:
        if entry.kind in ("passthrough", "generic") and entry.raw_tokens >= minimum_tokens:
            wasted[entry.command] = wasted.get(entry.command, 0) + entry.raw_tokens
    if not wasted:
        return "ctx reduce discover: nothing unfiltered above the threshold"
    lines = ["unfiltered commands, most expensive first:"]
    for command, tokens in sorted(wasted.items(), key=lambda item: -item[1])[:15]:
        lines.append(f"  {tokens:>8,} tok  {command}")
    lines.append("")
    lines.append(
        'write a filter: .ctx/reduce-filters.json with {"filters": {"<name>": '
        '{"match_command": "^<cmd>"}}}'
    )
    return "\n".join(lines)
