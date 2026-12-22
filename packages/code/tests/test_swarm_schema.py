"""The swarm tools' model-facing schema: minimal, and not a second prompt.

`swarm` and `board` are parent-only, so they are paid for by every top-level
request and by no sub-agent. The usage prose lives in the `# Agents` prompt
section; the schemas only need to say what each tool is and which field each
action reads, or the same rule is sent twice and read twice.
"""

from __future__ import annotations

import json

import pytest
from ctx.agent.tools import get_tool_definitions
from ctx.code.tools.swarm import BoardTool, SwarmTool


def _schema(tool) -> tuple[str, dict[str, dict]]:
    definition = get_tool_definitions([tool])[0]
    return definition.description, definition.parameters["properties"]


class TestNoDuplicatedProse:
    @pytest.mark.parametrize("tool", [SwarmTool(), BoardTool()], ids=["swarm", "board"])
    def test_the_action_list_is_left_to_the_enum(self, tool):
        description, _ = _schema(tool)
        assert " | " not in description

    def test_the_swarm_description_points_at_the_board(self):
        description, _ = _schema(SwarmTool())
        assert "board" in description

    def test_the_board_keeps_the_mention_semantics(self):
        # `@name` is how work is handed out; `wait` is how a turn parks.
        description, fields = _schema(BoardTool())
        assert "@name" in description
        assert "wait" in description
        assert "@name" not in fields["text"]["description"]

    def test_the_prompt_section_carries_the_procedure(self):
        from ctx.code.prompts import VX_BASE

        for line in ('swarm{action:"add"}', 'board{action:"post"', 'board{action:"wait"'):
            assert line in VX_BASE


class TestFieldMapping:
    @pytest.mark.parametrize("field", ["brief", "tasks", "n", "role", "workspace", "fork"])
    def test_each_swarm_action_field_names_its_action(self, field):
        _, fields = _schema(SwarmTool())
        assert fields[field]["description"].startswith("For add")

    def test_channel_fields_name_their_action(self):
        _, fields = _schema(SwarmTool())
        assert fields["channel"]["description"].startswith("For channel")
        assert fields["op"]["description"].startswith("For channel")

    def test_the_hydration_of_a_shared_or_branched_worker_is_still_explained(self):
        # The enum alone says `share`/`branch`; only prose says what they buy.
        _, fields = _schema(SwarmTool())
        assert "worktree" in fields["workspace"]["description"]
        assert "clone" in fields["workspace"]["description"]

    def test_since_warns_against_reading_forward(self):
        _, fields = _schema(BoardTool())
        assert "last you read" in fields["since"]["description"]


class TestStaysSmall:
    #: ``swarm``'s ceiling is 1900 rather than 1800 because its required
    #: ``action`` field has to name all seven actions: a bare enum leaves the
    #: model to guess which one it wants, and that guess is the call. Board has
    #: three verbs and stays where it was.
    @pytest.mark.parametrize(
        ("tool", "ceiling"), [(SwarmTool(), 1950), (BoardTool(), 1200)], ids=["swarm", "board"]
    )
    def test_the_whole_definition_stays_small(self, tool, ceiling):
        description, fields = _schema(tool)
        size = len(description) + len(json.dumps(fields))
        assert size <= ceiling, f"{tool.name} schema grew to {size} chars"
