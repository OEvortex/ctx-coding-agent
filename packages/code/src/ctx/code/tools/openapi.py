"""Build ctx tools from an OpenAPI 3.x specification (opencode's ``OpenAPI.fromSpec``).

Each supported operation becomes a :class:`BaseTool` whose parameters are the path and
query parameters plus an optional JSON body. Authentication is injected by the caller as
headers, never shown to the model. Operations that need binary, form-encoded, or SSE
semantics are skipped and reported instead of being half-implemented.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from pydantic import Field, create_model

from ctx.agent.tools.base import BaseTool, ToolResult

_HTTP_METHODS = ("get", "post", "put", "patch", "delete")
_SCHEMA_TYPES: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list,
    "object": dict,
}


class OpenApiResult:
    def __init__(self, tools: list[BaseTool], skipped: list[str]) -> None:
        self.tools = tools
        self.skipped = skipped


def _identifier(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"op_{cleaned}"
    return cleaned


def _operation_name(operation: dict[str, Any], method: str, path: str) -> str:
    raw = str(operation.get("operationId") or f"{method}_{path}")
    return ".".join(_identifier(part) for part in raw.strip("/").split("/"))


def _is_binary(schema: dict[str, Any] | None) -> bool:
    if not isinstance(schema, dict):
        return False
    return schema.get("format") in {"binary", "byte"}


def _model_fields(
    parameters: list[dict[str, Any]], body_schema: dict[str, Any] | None
) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for param in parameters:
        if not isinstance(param, dict):
            continue
        location = param.get("in")
        if location not in ("path", "query", "header"):
            continue
        name = str(param.get("name") or "")
        if not name.isidentifier() or location == "header":
            continue
        schema = param.get("schema") or {}
        if _is_binary(schema):
            continue
        annotation = _SCHEMA_TYPES.get(str(schema.get("type")), Any)
        default: Any = ...
        if not param.get("required"):
            default = Field(default=schema.get("default"), description=param.get("description"))
        fields[name] = (annotation, default)
    if isinstance(body_schema, dict):
        properties = body_schema.get("properties")
        if isinstance(properties, dict) and properties:
            required = set(body_schema.get("required") or [])
            for name, schema in properties.items():
                if not isinstance(schema, dict) or not str(name).isidentifier():
                    continue
                annotation = _SCHEMA_TYPES.get(str(schema.get("type")), Any)
                default = (
                    ...
                    if name in required
                    else Field(
                        default=schema.get("default"), description=schema.get("description")
                    )
                )
                fields[name] = (annotation, default)
        elif body_schema.get("type") == "object" or not properties:
            fields["body"] = (dict, Field(default_factory=dict, description="JSON request body"))
    return fields


def _http_call(
    method: str, url: str, *, headers: dict[str, str], body: Any, timeout: float
) -> tuple[int, str]:
    data = None
    request_headers = dict(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(
        url, data=data, method=method.upper(), headers=request_headers
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", "replace")


def from_spec(
    spec: dict[str, Any],
    *,
    base_url: str = "",
    headers: dict[str, str] | None = None,
    headers_provider: Callable[[], dict[str, str]] | None = None,
    timeout: float = 30.0,
) -> OpenApiResult:
    """One tool per supported operation; unsupported ones land in ``skipped``."""
    tools: list[BaseTool] = []
    skipped: list[str] = []
    servers = spec.get("servers")
    root = base_url
    if not root and isinstance(servers, list) and servers:
        root = str((servers[0] or {}).get("url") or "")
    raw_paths = spec.get("paths")
    paths: dict[str, Any] = raw_paths if isinstance(raw_paths, dict) else {}

    def make_tool(operation: dict[str, Any], method: str, path: str, name: str) -> BaseTool | None:
        parameters = list(operation.get("parameters") or [])
        resolved = []
        for param in parameters:
            if isinstance(param, dict) and "$ref" in param:
                continue
            if isinstance(param, dict) and (param.get("schema") or {}).get("type") == "object":
                continue
            resolved.append(param)
        body_schema: dict[str, Any] | None = None
        request_body = operation.get("requestBody")
        if isinstance(request_body, dict):
            content = request_body.get("content") or {}
            if isinstance(content, dict) and "application/json" in content:
                body_schema = (content["application/json"] or {}).get("schema")
            elif content:
                return None
        fields = _model_fields(resolved, body_schema)
        params_model = create_model(f"{_identifier(name)}_params", **fields)
        summary = str(operation.get("summary") or operation.get("description") or name)
        path_params = {
            p["name"]
            for p in resolved
            if isinstance(p, dict) and p.get("in") == "path" and isinstance(p.get("name"), str)
        }
        query_names = {
            p["name"]
            for p in resolved
            if isinstance(p, dict)
            and p.get("in") == "query"
            and isinstance(p.get("name"), str)
            and p["name"].isidentifier()
        }
        body_field_names = (
            {
                k
                for k in (body_schema or {}).get("properties", {})
                if isinstance(k, str) and k.isidentifier()
            }
            if isinstance(body_schema, dict) and body_schema.get("properties")
            else {"body"}
        )

        async def execute(self: BaseTool, params_obj: Any, cancel_event: Any = None) -> ToolResult:
            values = params_obj.model_dump()
            url_path = path
            for key in path_params:
                if key in values:
                    url_path = url_path.replace(
                        "{" + key + "}", urllib.parse.quote(str(values[key]))
                    )
            query = {
                key: values[key]
                for key in query_names
                if key in values and values[key] is not None
            }
            body: Any = None
            if body_schema is not None:
                if body_schema.get("properties"):
                    body = {key: values[key] for key in body_field_names if key in values}
                else:
                    body = values.get("body")
            url = root.rstrip("/") + url_path
            if query:
                url += "?" + urllib.parse.urlencode(query, doseq=True)
            request_headers = dict(headers or {})
            if headers_provider is not None:
                request_headers.update(headers_provider())
            try:
                status, text = await asyncio.to_thread(
                    _http_call, method, url, headers=request_headers, body=body, timeout=timeout
                )
            except Exception as exc:  # noqa: BLE001 - the request failure is the tool result
                return ToolResult(success=False, result=f"{name}: {exc}")
            if status >= 400:
                return ToolResult(success=False, result=f"{name}: HTTP {status}: {text[:2000]}")
            structured = None
            with contextlib.suppress(ValueError):
                structured = json.loads(text)
            return ToolResult(success=True, result=text, structured=structured)

        tool_type = type(
            f"OpenApiTool_{_identifier(name)}",
            (BaseTool,),
            {"name": name, "params": params_model, "description": summary, "execute": execute},
        )
        return tool_type()

    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        for method in _HTTP_METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            name = _operation_name(operation, method, str(path))
            if name in {"run_python", "codemode"} or not name.replace(".", "_").isidentifier():
                skipped.append(f"{method.upper()} {path}: unusable operationId")
                continue
            tool = make_tool(operation, method, str(path), name)
            if tool is None:
                skipped.append(f"{method.upper()} {path}: unsupported request encoding")
                continue
            tools.append(tool)
    return OpenApiResult(tools, skipped)


__all__ = ["OpenApiResult", "from_spec"]
