"""The redaction engine: walk a session entry and replace known secrets.

The walk is structural rather than textual. A session is JSON Lines, so each
line is parsed, every string leaf is visited with its JSONPath, and only the
leaves change. That keeps the transcript valid JSON and makes the audit report
point at an exact location (``$.message.content[0].text``) instead of a byte
offset.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .secrets import LiteralSecret, count_occurrences

#: A string under a ``data`` key with a sibling ``mimeType`` and this many
#: characters is treated as an embedded image, not as text.
IMAGE_MIN_CHARS = 256

IMAGE_REMOVED = "[IMAGE_REMOVED]"
IMAGE_PRESERVED = "[PRESERVED_IMAGE]"


@dataclass
class Finding:
    """One replacement, recorded for the private audit report."""

    detector: str
    severity: str
    json_path: str
    replacement: str
    count: int = 1
    detail: str = ""
    manual_review: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "detector": self.detector,
            "severity": self.severity,
            "jsonPath": self.json_path,
            "replacement": self.replacement,
            "count": self.count,
        }
        if self.detail:
            out["detail"] = self.detail
        if self.manual_review:
            out["manual_review"] = True
        return out


@dataclass
class RedactionResult:
    redacted: dict[str, Any]
    findings: list[Finding] = field(default_factory=list)

    @property
    def has_secret_redactions(self) -> bool:
        return any(finding.detector == "literal-secret" for finding in self.findings)


class Redactor:
    """Replace known literal secrets throughout one session entry."""

    def __init__(self, secrets: list[LiteralSecret], *, no_images: bool = False) -> None:
        self.secrets = secrets
        self.no_images = no_images

    def redact_entry(self, entry: dict[str, Any]) -> RedactionResult:
        redacted, findings = self._redact_object(entry, "$")
        return RedactionResult(redacted=redacted, findings=findings)

    # -- the walk ---------------------------------------------------------

    def _redact_value(
        self,
        value: Any,
        json_path: str,
        parent_key: str | None = None,
        parent: dict[str, Any] | None = None,
    ) -> tuple[Any, list[Finding]]:
        if value is None or isinstance(value, (bool, int, float)):
            return value, []

        if isinstance(value, str):
            if self._is_image(value, parent_key, parent):
                return self._redact_image(value, json_path, parent or {})
            return self._redact_string(value, json_path)

        if isinstance(value, list):
            out: list[Any] = []
            findings: list[Finding] = []
            for index, item in enumerate(value):
                redacted, found = self._redact_value(item, f"{json_path}[{index}]")
                out.append(redacted)
                findings.extend(found)
            return out, findings

        if isinstance(value, dict):
            return self._redact_object(value, json_path)

        return value, []

    def _redact_object(
        self, value: dict[str, Any], json_path: str
    ) -> tuple[dict[str, Any], list[Finding]]:
        out: dict[str, Any] = {}
        findings: list[Finding] = []
        for key, child in value.items():
            child_path = f"{json_path}{_format_key(key)}"
            redacted, found = self._redact_value(child, child_path, key, value)
            out[key] = redacted
            findings.extend(found)
        return out, findings

    def _redact_string(self, text: str, json_path: str) -> tuple[str, list[Finding]]:
        result = text
        findings: list[Finding] = []
        for secret in self.secrets:
            count = count_occurrences(result, secret.value)
            if count == 0:
                continue
            result = result.replace(secret.value, secret.replacement)
            findings.append(
                Finding(
                    detector="literal-secret",
                    severity="critical",
                    json_path=json_path,
                    replacement=secret.replacement,
                    count=count,
                    detail=secret.name,
                )
            )
        return result, findings

    # -- images -----------------------------------------------------------

    @staticmethod
    def _is_image(value: str, parent_key: str | None, parent: dict[str, Any] | None) -> bool:
        return (
            parent_key == "data"
            and parent is not None
            and isinstance(parent.get("mimeType"), str)
            and len(value) > IMAGE_MIN_CHARS
        )

    def _redact_image(
        self, value: str, json_path: str, parent: dict[str, Any]
    ) -> tuple[str, list[Finding]]:
        mime = str(parent.get("mimeType", ""))
        if self.no_images:
            return IMAGE_REMOVED, [
                Finding(
                    detector="image",
                    severity="medium",
                    json_path=json_path,
                    replacement=IMAGE_REMOVED,
                    detail=mime,
                )
            ]
        # Kept, but flagged so the review stage knows to look at it.
        return value, [
            Finding(
                detector="image",
                severity="medium",
                json_path=json_path,
                replacement=IMAGE_PRESERVED,
                detail=mime,
                manual_review=True,
            )
        ]


def _format_key(key: str) -> str:
    if key.isidentifier():
        return f".{key}"
    return f"[{key!r}]"
