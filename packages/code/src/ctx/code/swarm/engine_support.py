"""Helpers and the engine registry that sit around :mod:`ctx.code.swarm.engine`.

These are the module-level functions that used to live below the ``SwarmEngine``
class in ``engine.py``. They are re-exported from there, so existing import
sites (``from ctx.code.swarm.engine import engine_for``) keep working.

Nothing here may import :mod:`ctx.code.swarm.engine` at module level: ``engine``
imports this module, so that would be a cycle. The two functions that need the
engine class or its error import them lazily, at call time.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .engine import SwarmEngine


def resolve_api_and_base_url(
    model: str, provider: str | None, parent_base_url: str | None
) -> tuple[Any, str | None]:
    """``(api_type, base_url)`` for a worker's model, mirroring sub-agent dispatch."""
    from ctx.agent.runtime import default_base_url_for_api, default_base_url_for_provider
    from ctx.ai import get_model, resolve_provider_api_type
    from ctx.ai.dynamic_models import find_dynamic_model

    model_info = get_model(model, provider)
    if model_info:
        return model_info.api, parent_base_url or model_info.base_url
    dynamic = find_dynamic_model(model, provider)
    if dynamic is not None:
        return dynamic.api, parent_base_url or dynamic.base_url
    api_type = resolve_provider_api_type(provider)
    return (
        api_type,
        parent_base_url
        or default_base_url_for_provider(provider)
        or default_base_url_for_api(api_type),
    )


def _text_only_messages(source: Any, limit: int = 40, max_chars: int = 60_000) -> list[Any]:
    """A fork keeps the words, not the tool traffic that produced them."""
    from ctx.protocol.types import AssistantMessage, StopReason, TextContent, UserMessage

    try:
        messages = source.all_messages()
    except Exception:  # noqa: BLE001
        return []
    out: list[Any] = []
    budget = max_chars
    for message in messages[-limit:]:
        content = getattr(message, "content", None)
        if isinstance(content, str):
            text = content
        else:
            text = "".join(
                part.text
                for part in (content or [])
                if isinstance(part, TextContent) and getattr(part, "text", "")
            )
        text = text.strip()
        if not text:
            continue
        text = text[:budget]
        if not text:
            break
        budget -= len(text)
        role = getattr(message, "role", "user")
        if role == "assistant":
            out.append(
                AssistantMessage(content=[TextContent(text=text)], stop_reason=StopReason.STOP)
            )
        elif role == "user":
            out.append(UserMessage(content=text))
        if budget <= 0:
            break
    return out


async def _git(*args: str, cwd: str | None = None) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "git",
        "-c",
        "user.name=vx-swarm",
        "-c",
        "user.email=vx-swarm@localhost",
        *(("-C", cwd) if cwd else ()),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await proc.communicate()
    return proc.returncode or 0, out.decode("utf-8", "replace")


async def _git_root(cwd: str) -> str | None:
    code, out = await _git("rev-parse", "--show-toplevel", cwd=cwd)
    return out.strip() if code == 0 and out.strip() else None


def worker_tools(engine: SwarmEngine, member: str) -> list[Any]:
    """The tool surface a worker gets: coding tools plus this swarm's board."""
    from ctx.agent.tools import get_tool
    from ctx.code.tools.swarm import board_tools, worker_swarm_tool

    names = ("read", "search", "apply_patch", "bash", "web", "skill", "todo")
    catalog: list[Any] | None = None
    tools: list[Any] = []
    for name in names:
        tool = get_tool(name)
        if tool is None:
            # Headless runs build the tool list without registering it globally;
            # fall back to vx's own catalog so a worker always has its hands.
            if catalog is None:
                import ctx.code.tools as vx_tools

                catalog = vx_tools.get_tools()
            tool = next((t for t in catalog if t.name == name), None)
        if tool is not None:
            tools.append(tool)
    tools.append(worker_swarm_tool(engine, member))
    tools.extend(board_tools(engine, member))
    return tools


def _call_summary(event: Any) -> str:
    """One line for the board: which tool, and the first thing it names."""
    label = str(getattr(event, "tool_name", "") or "tool")
    detail = " ".join(str(getattr(event, "display", "") or "").split())
    return f"{label} {detail}".strip()[:120]


def _valid_channel(name: str) -> bool:
    return bool(name) and all(ch.isalnum() or ch in "-_" for ch in name) and name[0].isalnum()


def _clean_name(name: str) -> str:
    clean = "".join(
        ch
        for ch in (name or "").strip().lower().lstrip("@").replace(" ", "-")
        if ch.isalnum() or ch in "-_"
    )
    clean = clean.strip("-_")[:24]
    if not clean or not clean[0].isalnum():
        clean = f"worker-{uuid.uuid4().hex[:4]}"
    return clean


def default_swarm_dir(parent_ctx: Any) -> Path:
    from ctx.core.paths import get_config_dir

    session = getattr(parent_ctx, "session", None)
    key = getattr(session, "id", None) or str(getattr(parent_ctx, "cwd", "cwd"))
    safe = "".join(ch for ch in str(key) if ch.isalnum() or ch in "-_")[:16] or "swarm"
    return get_config_dir() / "swarms" / f"{safe}-{uuid.uuid4().hex[:6]}"


# -- registry ----------------------------------------------------------

_ENGINES: dict[str, SwarmEngine] = {}


def _engine_key(ctx: Any) -> str:
    session = getattr(ctx, "session", None)
    sid = getattr(session, "id", None)
    return f"session:{sid}" if sid else f"cwd:{getattr(ctx, 'cwd', '')}"


def engine_for(ctx: Any) -> SwarmEngine:
    """The swarm of this conversation, created on first use."""
    from .engine import SwarmEngine

    key = _engine_key(ctx)
    engine = _ENGINES.get(key)
    if engine is None or engine._closed:
        engine = SwarmEngine(ctx)
        _ENGINES[key] = engine
    return engine


def current_engine() -> SwarmEngine:
    """The swarm of the calling conversation; raises when there is no runtime."""
    from ctx.agent.dispatcher import get_context

    from .engine import SwarmError

    ctx = get_context()
    if ctx is None:
        raise SwarmError(
            "The swarm tools need a live conversation (no dispatcher context is installed)."
        )
    return engine_for(ctx)


def peek_engine(ctx: Any = None) -> SwarmEngine | None:
    """The conversation's swarm if one has started, never one created here.

    The board page calls this: opening a UI must not create a swarm directory as
    a side effect, so an empty page is the honest answer for "no swarm yet".
    """
    if ctx is None:
        from ctx.agent.dispatcher import get_context

        ctx = get_context()
    if ctx is None:
        return None
    return _ENGINES.get(_engine_key(ctx))


def forget_engine(ctx: Any) -> None:
    """Drop the cached engine (tests, and a closed session)."""
    _ENGINES.pop(_engine_key(ctx), None)


async def close_all_engines() -> None:
    """Close every registered swarm; the app calls this on session shutdown.

    Nothing else calls ``SwarmEngine.close``: without it a worker's provider
    client is never closed and its task is orphaned by the loop.
    """
    engines = list(_ENGINES.values())
    for engine in engines:
        with contextlib.suppress(Exception):
            await engine.close()
    for engine in engines:
        _ENGINES.pop(_engine_key(engine.parent), None)
