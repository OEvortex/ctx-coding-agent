"""
Sanitize text content before sending to LLM APIs.

Lone Unicode surrogates (U+D800-U+DFFF) cause API errors with some providers.
This matches the common sanitizeSurrogates() behavior.
"""

import re

from ctx.ai.sdk.base import Message as SDKMessage
from ctx.protocol.types import ImageContent, TextContent, ToolResultMessage, UserMessage

_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def sanitize_surrogates(text: str) -> str:
    return _SURROGATE_RE.sub("\ufffd", text)


def convert_user_message(msg: UserMessage) -> SDKMessage:
    """Flatten a ctx user message into the SDK wire shape.

    Both SDK-backed providers send the same thing for a user turn, so the
    text/image split and the empty-content guard live here once.
    """
    if isinstance(msg.content, str):
        content = sanitize_surrogates(msg.content)
        if not content or content.isspace():
            raise ValueError("User message content cannot be empty or whitespace-only")
        return SDKMessage(role="user", content=content)

    parts: list[str] = []
    image_parts: list[str] = []
    for item in msg.content:
        if isinstance(item, TextContent):
            text = sanitize_surrogates(item.text)
            if text and not text.isspace():
                parts.append(text)
        elif isinstance(item, ImageContent):
            image_parts.append(f"data:{item.mime_type};base64,{item.data}")

    content = "\n".join(parts) if parts else ""
    if not content and not image_parts:
        raise ValueError("User message content cannot be empty or whitespace-only")

    return SDKMessage(role="user", content=content, image_parts=image_parts or None)


def convert_tool_result(msg: ToolResultMessage, *, include_error: bool = False) -> SDKMessage:
    """Flatten a ctx tool result into the SDK wire shape shared by providers."""
    text_parts = [item.text for item in msg.content if isinstance(item, TextContent)]
    has_images = any(isinstance(item, ImageContent) for item in msg.content)

    if text_parts:
        content = "\n".join(text_parts)
    elif has_images:
        content = "(see attached image)"
    else:
        content = "(no output)"

    metadata = {"tool_call_id": msg.tool_call_id}
    if include_error:
        metadata["is_error"] = msg.is_error
    return SDKMessage(role="tool", content=content, metadata=metadata)
