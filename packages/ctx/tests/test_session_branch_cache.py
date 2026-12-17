from __future__ import annotations

import uuid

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


def test_pre_assistant_append_after_leaf_still_persists(tmp_path):
    """A leaf or checkpoint puts a session row on disk; later appends must land.

    Regression: the first-persist gate skipped every non-assistant entry until
    an assistant message arrived, even after the row already existed. The
    in-memory branch then outran the stored one and a reload came back with a
    different leaf.
    """
    # A unique id: the suite shares one ``ctx.db``, and ``session.id`` is
    # unique across it, so a fixed id collides on a second run.
    path = tmp_path / "session.jsonl"
    session = Session(uuid.uuid4().hex, str(tmp_path), session_file=path, persist=True)
    session.append_message(UserMessage(content="one"))
    session.append_runtime_checkpoint(partial_content=[], tool_results=[], text_so_far="x")
    session.move_to(session.get_branch()[0].id)
    session.append_message(UserMessage(content="branch two"))

    loaded = Session.load(path)
    assert loaded.leaf_id == session.leaf_id
    assert [e.id for e in loaded.get_branch()] == [e.id for e in session.get_branch()]
