"""Non-inference upstream endpoints: usage summary, web search, service lookup."""

from __future__ import annotations

from typing import Any

from .constants import PATH_FIND_SERVICE, PATH_USAGE_SUMMARY, PATH_WEB_SEARCH, THEOS_TIMEOUT
from .credentials import DeepAICredentials
from .http import _request_json


def usage_summary(creds: DeepAICredentials, timeout: float = THEOS_TIMEOUT) -> dict[str, Any]:
    """``GET {origin}/get_usage_summary`` — account usage / credit summary."""
    return _request_json(
        creds, "GET", PATH_USAGE_SUMMARY, timeout=timeout, op="usage summary", root_path=True
    )


def web_search(creds: DeepAICredentials, payload: dict[str, Any], timeout: float = 30.0) -> Any:
    """``POST {origin}/deepai_code/web_search`` — upstream web search."""
    return _request_json(
        creds, "POST", PATH_WEB_SEARCH, body=payload, timeout=timeout, op="web search"
    )


def find_service(creds: DeepAICredentials, payload: dict[str, Any], timeout: float = 30.0) -> Any:
    """``POST {origin}/deepai_code/find_service`` — upstream service recommendation."""
    return _request_json(
        creds, "POST", PATH_FIND_SERVICE, body=payload, timeout=timeout, op="find service"
    )
