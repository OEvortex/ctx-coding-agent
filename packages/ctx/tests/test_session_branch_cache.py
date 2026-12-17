from __future__ import annotations

from ctx.agent.session import Session
from ctx.protocol.types import AssistantMessage, TextContent, UserMessage


def _session() -> Session:
    return Session("cache-test", "/tmp", persist=False)


def _text(text: str) -> AssistantMessage:
    return AssistantMessage(content=[TextContent(text=text)])


def test_append_extends_cached_branch():
    session = _session()
    session.append_message(UserMessage(content="one"))
    first = session.get_branch()
    cached = session._branch

    session.append_message(_text("two"))
    session.append_message(UserMessage(content="three"))
    branch = session.get_branch()

    assert session._branch is cached, "append should extend the cache in place"
    assert len(branch) == len(first) + 2
    assert branch[: len(first)] == first


def test_move_to_invalidates_cached_branch():
    session = _session()
    session.append_message(UserMessage(content="one"))
    session.append_message(_text("two"))
    head = session.get_branch()[-1]
    session.append_message(UserMessage(content="three"))

    session.move_to(head.id)
    assert session.get_branch()[-1].id == head.id

    session.move_to(None)
    assert session.get_branch() == []


def test_branch_rebuild_matches_walk():
    session = _session()
    for i in range(5):
        session.append_message(UserMessage(content=f"u{i}"))
        session.append_message(_text(f"a{i}"))
    branch = session.get_branch()
    session._branch = None
    assert session.get_branch() == branch


def test_has_assistant_tracked_for_first_persist_gate():
    session = _session()
    session.append_message(UserMessage(content="one"))
    assert not session._has_assistant
    session.append_message(_text("two"))
    assert session._has_assistant
