"""The small slice of the Hugging Face Hub REST API the share upload stage needs.

Uses the standard library's ``urllib.request`` (the same HTTP stack as the web
tool) instead of the optional ``huggingface_hub`` package: committing files to a
dataset and downloading one file are plain HTTPS requests.

- ``GET  /datasets/<repo>/resolve/<rev>/<path>`` — download a file.
- ``POST /api/datasets/<repo>/commit/<rev>`` — commit files, base64 JSON payload.
- ``POST /api/repos/create`` — create the dataset repo when it does not exist.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

HUB_URL = "https://huggingface.co"
USER_AGENT = "ctx-share"


class HubError(RuntimeError):
    """A Hub request failed or no token was available."""


def resolve_token() -> str | None:
    """The Hugging Face token from the environment or the standard token files."""
    for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_HUB_TOKEN"):
        value = os.environ.get(name)
        if value:
            return value.strip()
    for path in (
        Path.home() / ".cache" / "huggingface" / "token",
        Path.home() / ".huggingface" / "token",
    ):
        try:
            token = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if token:
            return token
    return None


def _request(
    method: str,
    url: str,
    *,
    token: str | None = None,
    data: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
) -> bytes:
    request_headers = {"User-Agent": USER_AGENT}
    if headers:
        request_headers.update(headers)
    if token:
        request_headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def download_file(repo: str, filename: str, *, revision: str = "main") -> bytes:
    """Download one file from a dataset repository."""
    quoted = urllib.parse.quote(filename, safe="/")
    url = f"{HUB_URL}/datasets/{repo}/resolve/{revision}/{quoted}"
    return _request("GET", url, token=resolve_token())


def commit_files(
    repo: str,
    files: Mapping[str, bytes],
    *,
    summary: str,
    description: str = "",
    revision: str = "main",
    create_repo: bool = True,
) -> dict[str, Any]:
    """Commit ``path -> bytes`` to a dataset repository in one revision."""
    token = resolve_token()
    if not token:
        raise HubError(
            "no Hugging Face token found; set HF_TOKEN or run `hf auth login` to upload"
        )
    lines = [
        json.dumps({"key": "header", "value": {"summary": summary, "description": description}})
    ]
    for path, content in files.items():
        lines.append(
            json.dumps(
                {
                    "key": "file",
                    "value": {
                        "path": path,
                        "content": base64.b64encode(content).decode("ascii"),
                        "encoding": "base64",
                    },
                }
            )
        )
    body = ("\n".join(lines) + "\n").encode("utf-8")
    url = f"{HUB_URL}/api/datasets/{repo}/commit/{revision}"
    headers = {"Content-Type": "application/x-ndjson"}
    try:
        raw = _request("POST", url, token=token, data=body, headers=headers, timeout=300.0)
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and create_repo:
            _create_repo(repo, token)
            try:
                raw = _request("POST", url, token=token, data=body, headers=headers, timeout=300.0)
            except urllib.error.HTTPError as retry_exc:
                raise HubError(_http_detail("commit failed", retry_exc)) from retry_exc
        else:
            raise HubError(_http_detail("commit failed", exc)) from exc
    except urllib.error.URLError as exc:
        raise HubError(f"commit failed: {exc.reason}") from exc
    try:
        parsed = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _create_repo(repo: str, token: str) -> None:
    organization, _, name = repo.rpartition("/")
    payload: dict[str, Any] = {"name": name or repo, "type": "dataset", "private": False}
    if organization:
        payload["organization"] = organization
    try:
        _request(
            "POST",
            f"{HUB_URL}/api/repos/create",
            token=token,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 409:
            return
        raise HubError(_http_detail("repo create failed", exc)) from exc
    except urllib.error.URLError as exc:
        raise HubError(f"repo create failed: {exc.reason}") from exc


def _http_detail(prefix: str, exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", "replace").strip()
    except OSError:
        body = ""
    return f"{prefix} ({exc.code}): {body[:400]}" if body else f"{prefix} ({exc.code})"


__all__ = ["HUB_URL", "USER_AGENT", "HubError", "commit_files", "download_file", "resolve_token"]
