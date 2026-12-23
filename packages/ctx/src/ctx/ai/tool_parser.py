"""Tool call parser for handling text-embedded tool calls.

This module parses tool calls embedded in text content, supporting formats like:
- <function=name>...</function>
- <function name="name">...</function>
- With nested <parameter name="x">value</parameter> tags
- DeepSeek DSML ``invoke`` and ``parameter`` tags
"""

from __future__ import annotations

import json
import re
from typing import Any

_DSML_MARKER = r"(?:\|DSML\||\uFF5CDSML\uFF5C)"
_DSML_INVOKE_START = re.compile(rf"<{_DSML_MARKER}>?\s*invoke\b([^>]*)>")
_DSML_INVOKE_END = re.compile(rf"</{_DSML_MARKER}>?\s*invoke\s*>")
_DSML_PARAMETER = re.compile(
    rf"<{_DSML_MARKER}>?\s*parameter\b([^>]*)>(.*?)</{_DSML_MARKER}>?\s*parameter\s*>", re.DOTALL
)


def extract_tool_calls_from_text(content: str) -> list[dict[str, Any]]:
    """Extract tool calls embedded in text content.

    Supports formats:
    - <function=name>...</function>
    - <function name="name">...</function>
    - With nested <parameter name="x">value</parameter> tags
    - Self-closing: <function=name/> or <function name="name"/>

    Args:
        content: Text content that may contain embedded tool calls

    Returns:
        List of dicts: [{"name": "tool_name", "arguments": {...}}]
    """
    positioned_calls = _extract_function_tool_calls(content)
    positioned_calls.extend(_extract_dsml_tool_calls(content))
    positioned_calls.sort(key=lambda item: item[0])
    return [tool_call for _, tool_call, _ in positioned_calls]


def _extract_function_tool_calls(content: str) -> list[tuple[int, dict[str, Any], int]]:
    """Return legacy function-tag calls with their source spans."""
    positioned_calls: list[tuple[int, dict[str, Any], int]] = []

    # Match both self-closing and open/close tag pairs
    # Pattern for: <function=name ...> or <function name="name" ...>
    # Then either /> for self-closing or >...</function> for open/close

    # First, find all function tags (both self-closing and with content)
    # Match: <function=name ...> or <function name="name" ...>
    function_start_pattern = (
        r"<function(?:\s+name=[\"\']?([^\"\'\s/>]+)[\"\']?|=[\"\']?([^\"\'\s/>]+)[\"\']?)([^>]*)"
    )

    for match in re.finditer(function_start_pattern, content):
        name1 = match.group(1)  # function name="xxx" format
        name2 = match.group(2)  # function=xxx format
        attrs = match.group(3)  # Additional attributes

        tool_name = name1 or name2
        if not tool_name:
            continue

        # Find the full function tag (self-closing or with content)
        start_pos = match.start()

        # Check if self-closing
        if "/>" in content[start_pos : start_pos + 200]:  # Look ahead for />
            # Self-closing tag
            arguments = _parse_function_attributes(attrs)
            end_pos = content.find(">", start_pos) + 1
            positioned_calls.append(
                (start_pos, {"name": tool_name, "arguments": arguments}, end_pos)
            )
        else:
            # Find matching </function>
            end_tag = "</function>"
            end_pos = content.find(end_tag, start_pos)
            if end_pos == -1:
                continue

            # Extract body (content between > and </function>)
            tag_end = content.find(">", start_pos)
            if tag_end == -1:
                continue

            body = content[tag_end + 1 : end_pos]

            arguments = _parse_function_attributes(attrs)

            # Parse parameters from body
            if body:
                param_pattern = (
                    r"<parameter\s+name=[\"\']?([^\"\'\s/>]+)[\"\']?[^>]*>(.*?)</parameter>"
                )
                for param_match in re.finditer(param_pattern, body, re.DOTALL):
                    param_name = param_match.group(1)
                    param_value = param_match.group(2)
                    arguments[param_name] = param_value

            positioned_calls.append(
                (start_pos, {"name": tool_name, "arguments": arguments}, end_pos + len(end_tag))
            )

    return positioned_calls


def _extract_dsml_tool_calls(content: str) -> list[tuple[int, dict[str, Any], int]]:
    """Parse complete DSML invocations without consuming incomplete text."""
    positioned_calls: list[tuple[int, dict[str, Any], int]] = []
    for start_match in _DSML_INVOKE_START.finditer(content):
        end_match = _DSML_INVOKE_END.search(content, start_match.end())
        if end_match is None:
            continue

        next_start = _DSML_INVOKE_START.search(content, start_match.end())
        if next_start is not None and next_start.start() < end_match.start():
            continue

        invoke_attributes = _parse_attributes(start_match.group(1))
        tool_name = invoke_attributes.get("name", "")
        if not tool_name:
            continue

        arguments: dict[str, Any] = {}
        body = content[start_match.end() : end_match.start()]
        for parameter_match in _DSML_PARAMETER.finditer(body):
            parameter_attributes = _parse_attributes(parameter_match.group(1))
            parameter_name = parameter_attributes.get("name", "")
            if not parameter_name:
                continue
            raw_value = parameter_match.group(2).strip()
            if parameter_attributes.get("string", "").lower() == "true":
                value: Any = raw_value
            else:
                try:
                    value = json.loads(raw_value)
                except json.JSONDecodeError:
                    value = raw_value
            arguments[parameter_name] = value

        positioned_calls.append(
            (start_match.start(), {"name": tool_name, "arguments": arguments}, end_match.end())
        )
    return positioned_calls


def _parse_function_attributes(attrs: str) -> dict[str, Any]:
    """Parse attributes from function tag."""
    return {
        key: value
        for key, value in _parse_attributes(attrs).items()
        if key not in ("name", "function")
    }


def _parse_attributes(attrs: str) -> dict[str, str]:
    """Parse quoted or unquoted markup attributes."""
    parsed: dict[str, str] = {}
    attr_pattern = r'(\w+)=(?:"([^"]*)"|\'([^\']*)\'|([^\s/>]+))'
    for attr_match in re.finditer(attr_pattern, attrs):
        parsed[attr_match.group(1)] = (
            attr_match.group(2) or attr_match.group(3) or attr_match.group(4) or ""
        )
    return parsed


def has_text_tool_calls(content: str) -> bool:
    """Check if content contains text-embedded tool calls.

    Args:
        content: Text content to check

    Returns:
        True if content contains supported text-embedded tool-call tags
    """
    if not content:
        return False
    return bool(re.search(r"<function[\s=]", content) or _DSML_INVOKE_START.search(content))


def normalize_tool_calls(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize tool calls to format compatible with ToolRegistry.

    Converts arguments dict to JSON string for compatibility with
    the existing tool execution pipeline.

    Args:
        tool_calls: List of tool call dicts with "name" and "arguments" keys

    Returns:
        Normalized list with arguments as JSON strings
    """
    normalized = []
    for tc in tool_calls:
        normalized.append(
            {"name": tc.get("name", ""), "arguments": json.dumps(tc.get("arguments", {}))}
        )
    return normalized


def extract_text_and_tool_calls(content: str) -> tuple[str, list[dict[str, Any]]]:
    """Extract both text content and tool calls from a mixed response.

    Args:
        content: Text that may contain embedded tool calls

    Returns:
        Tuple of (cleaned_text, tool_calls)
        - cleaned_text: Text with tool call tags removed
        - tool_calls: List of extracted tool calls
    """
    if not has_text_tool_calls(content):
        return content, []

    positioned_calls = _extract_function_tool_calls(content)
    dsml_calls = _extract_dsml_tool_calls(content)
    positioned_calls.extend(dsml_calls)
    positioned_calls.sort(key=lambda item: item[0])
    tool_calls = [tool_call for _, tool_call, _ in positioned_calls]

    # Remove recognized DSML calls before applying the legacy function cleanup,
    # keeping malformed or incomplete DSML visible as ordinary response text.
    cleaned = content
    for start, _, end in reversed(dsml_calls):
        cleaned = cleaned[:start] + cleaned[end:]
    cleaned = re.sub(r"<function[^>]*(?:/>|>.*?</function>)", "", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"\n\s*\n", "\n\n", cleaned).strip()  # Clean up extra newlines

    return cleaned, tool_calls
