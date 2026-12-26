"""The small slice of the Hugging Face Hub API the share upload stage needs.

Uses ``aiohttp`` for transport: the same async HTTP stack the rest of ctx uses.
- ``GET  /datasets/<repo>/resolve/<rev>/<path>`` — download a file.
- ``POST /api/datasets/<repo>/commit/<rev>`` — commit files, NDJSON payload.
- ``POST /api/repos/create`` — create the dataset repo when it does not exist.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

HUB_URL = "https://huggingface.co"
USER_AGENT = "ctx-share"


class HubError(RuntimeError):
    """A Hub request failed or no token was available."""


class HubHTTPError(HubError):
    """The Hub answered with an HTTP error status."""

    def __init__(self, status: int, url: str, body: str = "") -> None:
        self.status = status
        self.code = status
        self.url = url
        self.body = body
        detail = f": {body[:400]}" if body else ""
        super().__init__(f"HTTP {status}{detail}")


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


def _run(coro: Any) -> Any:
    """Run an aiohttp coroutine from sync code, even from inside a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result: list[Any] = []
    error: list[BaseException] = []

    def runner() -> None:
        try:
            result.append(asyncio.run(coro))
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller thread
            error.append(exc)

    thread = threading.Thread(target=runner)
    thread.start()
    thread.join()
    if error:
        raise error[0]
    return result[0]


async def _send(
    method: str,
    url: str,
    *,
    token: str | None = None,
    data: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
) -> bytes:
    import aiohttp

    request_headers = {"User-Agent": USER_AGENT}
    if headers:
        request_headers.update(headers)
    if token:
        request_headers["Authorization"] = f"Bearer {token}"
    try:
        async with (
            aiohttp.ClientSession() as session,
            session.request(
                method,
                url,
                data=data,
                headers=request_headers,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as response,
        ):
            body = await response.read()
            if response.status >= 400:
                raise HubHTTPError(response.status, url, body.decode("utf-8", "replace").strip())
            return body
    except HubHTTPError:
        raise
    except aiohttp.ClientError as exc:
        raise HubError(f"request failed: {exc}") from exc
    except TimeoutError as exc:
        raise HubError(f"request timed out after {timeout:.0f}s") from exc


def _request(
    method: str,
    url: str,
    *,
    token: str | None = None,
    data: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
) -> bytes:
    return _run(_send(method, url, token=token, data=data, headers=headers, timeout=timeout))


def _quote_path(path: str) -> str:
    safe = "/-._~"
    out: list[str] = []
    for char in path:
        if char.isalnum() or char in safe:
            out.append(char)
        else:
            out.extend(f"%{byte:02X}" for byte in char.encode("utf-8"))
    return "".join(out)


def download_file(repo: str, filename: str, *, revision: str = "main") -> bytes:
    """Download one file from a dataset repository."""
    quoted = _quote_path(filename)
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
    deleted: list[str] | None = None,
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
    for path in deleted or ():
        lines.append(json.dumps({"key": "deletedFile", "value": {"path": path}}))
    body = ("\n".join(lines) + "\n").encode("utf-8")
    url = f"{HUB_URL}/api/datasets/{repo}/commit/{revision}"
    headers = {"Content-Type": "application/x-ndjson"}
    try:
        raw = _request("POST", url, token=token, data=body, headers=headers, timeout=300.0)
    except HubHTTPError as exc:
        if exc.status == 404 and create_repo:
            _create_repo(repo, token)
            try:
                raw = _request("POST", url, token=token, data=body, headers=headers, timeout=300.0)
            except HubHTTPError as retry_exc:
                raise HubError(
                    f"commit failed ({retry_exc.status}): {retry_exc.body[:400]}"
                ) from retry_exc
        else:
            raise HubError(f"commit failed ({exc.status}): {exc.body[:400]}") from exc
    except HubError as exc:
        raise HubError(f"commit failed: {exc}") from exc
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
    except HubHTTPError as exc:
        if exc.status == 409:
            return
        raise HubError(f"repo create failed ({exc.status}): {exc.body[:400]}") from exc
    except HubError as exc:
        raise HubError(f"repo create failed: {exc}") from exc


__all__ = [
    "HUB_URL",
    "USER_AGENT",
    "HubError",
    "HubHTTPError",
    "commit_files",
    "download_file",
    "resolve_token",
]
