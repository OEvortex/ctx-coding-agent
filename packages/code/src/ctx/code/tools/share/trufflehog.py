"""The TruffleHog backstop: scan already-redacted output for surviving secrets.

Exact-literal redaction only knows the secrets it was told about. TruffleHog
covers the rest by pattern and, where a detector supports it, by actually
calling the provider to verify the credential. Any finding blocks the session,
so a hit never needs a human to decide whether it matters -- the report exists
for auditing, not for triage.

The binary is optional. When it is missing the scan reports ``unavailable``
rather than silently passing, so a caller can decide whether to proceed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Files per invocation: one process for a batch beats one process per file.
BATCH_SIZE = 50
#: A scan that has not finished in this long is a scan with the wrong input.
TIMEOUT_SECONDS = 300.0

REPORT_SUFFIX = ".trufflehog.json"


@dataclass
class TruffleFinding:
    detector: str
    status: str
    masked: str = ""
    line: int | None = None
    raw_sha256: str = ""
    decoder: str = ""
    verification_from_cache: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "detector": self.detector,
            "status": self.status,
            "masked": self.masked,
            "verification_from_cache": self.verification_from_cache,
        }
        if self.line is not None:
            out["line"] = self.line
        if self.raw_sha256:
            out["raw_sha256"] = self.raw_sha256
        if self.decoder:
            out["decoder"] = self.decoder
        return out


@dataclass
class TruffleReport:
    file: str
    redacted_hash: str
    findings: list[TruffleFinding] = field(default_factory=list)
    unavailable: bool = False
    error: str = ""

    @property
    def verified(self) -> int:
        return sum(1 for finding in self.findings if finding.status == "verified")

    @property
    def unverified(self) -> int:
        return sum(1 for finding in self.findings if finding.status == "unverified")

    @property
    def unknown(self) -> int:
        return sum(1 for finding in self.findings if finding.status == "unknown")

    @property
    def blocked(self) -> bool:
        """Any finding at all blocks the session, whatever its status."""
        return bool(self.findings)

    def to_dict(self) -> dict[str, Any]:
        detectors: list[str] = []
        for finding in self.findings:
            if finding.detector not in detectors:
                detectors.append(finding.detector)
        out: dict[str, Any] = {
            "file": self.file,
            "redacted_hash": self.redacted_hash,
            "findings": [finding.to_dict() for finding in self.findings],
            "summary": {
                "findings": len(self.findings),
                "verified": self.verified,
                "unverified": self.unverified,
                "unknown": self.unknown,
                "top_detectors": detectors[:5],
            },
        }
        if self.unavailable:
            out["unavailable"] = True
        if self.error:
            out["error"] = self.error
        return out


def trufflehog_available() -> bool:
    return shutil.which("trufflehog") is not None


def report_path(workspace: str | Path, name: str) -> Path:
    return Path(workspace) / "reports" / f"{name}{REPORT_SUFFIX}"


def save_report(path: str | Path, report: TruffleReport) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")


def load_report(path: str | Path) -> TruffleReport | None:
    file = Path(path)
    if not file.is_file():
        return None
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    findings = [
        TruffleFinding(
            detector=str(row.get("detector", "")),
            status=str(row.get("status", "unknown")),
            masked=str(row.get("masked", "")),
            line=row.get("line") if isinstance(row.get("line"), int) else None,
            raw_sha256=str(row.get("raw_sha256", "")),
            decoder=str(row.get("decoder", "")),
            verification_from_cache=bool(row.get("verification_from_cache", False)),
        )
        for row in data.get("findings", [])
        if isinstance(row, dict)
    ]
    return TruffleReport(
        file=str(data.get("file", "")),
        redacted_hash=str(data.get("redacted_hash", "")),
        findings=findings,
        unavailable=bool(data.get("unavailable", False)),
        error=str(data.get("error", "")),
    )


def scan_files(
    targets: list[tuple[str, Path, str]], *, timeout: float = TIMEOUT_SECONDS
) -> dict[str, TruffleReport]:
    """Scan ``(name, path, redacted_hash)`` triples, batched.

    Returns one report per name. When the binary is missing every report is
    marked ``unavailable`` instead of pretending the files are clean.
    """
    if not targets:
        return {}
    if not trufflehog_available():
        return {
            name: TruffleReport(file=name, redacted_hash=digest, unavailable=True)
            for name, _path, digest in targets
        }

    reports: dict[str, TruffleReport] = {}
    for start in range(0, len(targets), BATCH_SIZE):
        batch = targets[start : start + BATCH_SIZE]
        reports.update(_scan_batch(batch, timeout=timeout))
    return reports


def _scan_batch(batch: list[tuple[str, Path, str]], *, timeout: float) -> dict[str, TruffleReport]:
    by_path = {str(path): (name, digest) for name, path, digest in batch}
    args = [
        "trufflehog",
        "filesystem",
        "--json",
        "--no-update",
        "--no-verification-cache",
        *[str(path) for _name, path, _digest in batch],
    ]
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            name: TruffleReport(file=name, redacted_hash=digest, error=str(exc))
            for name, _path, digest in batch
        }

    found: dict[str, list[TruffleFinding]] = {name: [] for name, _path, _digest in batch}
    for line in done.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        source = str(
            event.get("SourceMetadata", {}).get("Data", {}).get("Filesystem", {}).get("file", "")
        )
        owner = by_path.get(source)
        if owner is None:
            continue
        found[owner[0]].append(_finding_from_event(event))

    return {
        name: TruffleReport(file=name, redacted_hash=digest, findings=found[name])
        for name, _path, digest in batch
    }


def _finding_from_event(event: dict[str, Any]) -> TruffleFinding:
    raw = str(event.get("Raw", ""))
    masked = raw[:6] + "***" + raw[-4:] if len(raw) > 12 else "***"
    status = "verified" if event.get("Verified") else "unknown"
    return TruffleFinding(
        detector=str(event.get("DetectorName", "")),
        status=status,
        masked=masked,
        decoder=str(event.get("DecoderName", "")),
        verification_from_cache=bool(event.get("VerificationFromCache", False)),
    )
