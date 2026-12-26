"""The tool-call grammars: compiled, and fed both good and bad calls.

A grammar is only worth what it refuses, so each one is checked from both
sides: the calls it must accept, and the malformed calls ``gmm.md`` says the
decoder must not be able to produce at all.
"""

import re
from pathlib import Path

import pytest
from ctx.code.tools import get_tools
from ctx.code.tools.grammars import _BASE, _TOOLS, GRAMMARS, constrained, grammar_for
from lark import Lark, UnexpectedInput

#: The prose beside the code: ``packages/code/docs/gmm.md``.
GMM = Path(__file__).parents[1] / "docs" / "gmm.md"

#: Tool -> (calls that must parse, calls that must not).
CASES: dict[str, tuple[list[str], list[str]]] = {
    "read": (
        [
            '{"path": "a.py"}',
            '{"path":"a.py","start_line":10}',
            '{"path": "a.py", "end_line": 20}',
            '{"path":"a.py","start_line":1,"end_line":9}',
        ],
        [
            '{"path":1}',
            '{"path":"a.py","start_line":"10"}',
            '{"path":"a.py","end_line":-5}',
            "{}",
            '{"path":"a.py","offset":3}',
        ],
    ),
    "search": (
        [
            '{"pattern":"foo"}',
            '{"mode":"files","pattern":"*.py"}',
            '{"pattern":["a","b"],"path":"src","literal":true}',
            '{"mode":"ast","pattern":"$X","glob":"*.py"}',
        ],
        [
            '{"mode":"Content","pattern":"x"}',
            '{"mode":"grep","pattern":"x"}',
            '{"pattern":null}',
            "{}",
            '{"pattern":"x","literal":"true"}',
        ],
    ),
    "bash": (
        [
            '{"command":"ls"}',
            '{"command":"ls","commentary":"list","wait_ms":5000}',
            '{"action":"run","command":"pytest"}',
            '{"action":"status","task_id":"j1"}',
            '{"action":"list"}',
            '{"action":"send_input","command":"y","task_id":"j2"}',
            '{"action":"kill"}',
        ],
        [
            "{}",
            '{"action":"list","command":"ls"}',
            '{"action":"send_input"}',
            '{"command":"ls","wait_ms":45.5}',
            '{"command":"ls","wait_ms":-1}',
            '{"action":"Run","command":"ls"}',
        ],
    ),
    "apply_patch": (
        [
            '{"ops":[{"op":"replace","path":"a","old_str":"x","new_str":"y"}]}',
            '{"ops":[{"op":"insert","path":"a","insert_line":0,"new_str":"x"},'
            '{"op":"create","path":"b","new_file_content":""}]}',
        ],
        [
            '{"ops":"nah"}',
            '{"ops":[{"op":"replace","path":"a","new_str":"y"}]}',
            '{"ops":[{"op":"create","path":"a","new_file_content":"x","insert_line":2}]}',
            '{"ops":[{"op":"insert","path":"a","insert_line":1}]}',
            '{"ops":[]}',
        ],
    ),
    "web": (
        ['{"query":"x"}', '{"query":"https://a","mode":"fetch"}'],
        ['{"query":"x","mode":"Search"}', '{"mode":"fetch"}', '{"mode":"fetch","query":"x"}'],
    ),
    "skill": (
        [
            '{"action":"list"}',
            '{"action":"load","name":"swarm"}',
            '{"name":"swarm"}',
            '{"name":"swarm","file":"docs/x.md"}',
        ],
        [
            '{"action":"list","name":"x"}',
            "{}",
            '{"action":"Load","name":"x"}',
            '{"action":"load"}',
        ],
    ),
    "ask_user": (
        [
            '{"questions":[{"question":"Proceed?"}]}',
            '{"questions":[{"question":"Pick","header":"Choice","options":["a",'
            '{"label":"b","description":"d","preview":"p"}],"multi_select":true}]}',
        ],
        [
            '{"questions":[]}',
            '{"questions":{"question":"x"}}',
            '{"questions":[{"question":""}]}',
            '{"questions":[{"options":["a"]}]}',
            '{"questions":[{"question":"x","options":[{"label":""}]}]}',
            '{"question":"x"}',
        ],
    ),
    "todo": (
        ['{"todos":["a",{"text":"b","status":"active"}]}', '{"todos":[{"text":"b"}]}'],
        [
            '{"todos":[]}',
            '{"todos":[{"text":"b","status":"in_progress"}]}',
            '{"todos":[{"text":""}]}',
        ],
    ),
    "index": (
        ['{"path":"src"}', '{"path":"a.py","focus":"run","at":12,"budget":500,"depth":2}'],
        ['{"path":"a.py","depth":-1}', '{"path":"a.py","at":"12"}', '{"focus":"x"}'],
    ),
    "run_python": (
        [
            '{"code":"1+1"}',
            '{"code":"print(1)","timeout_s":30,"reset":true,"commentary":"x"}',
            '{"code":"x","timeout_s":2.5}',
            '{"code":"1","cell":"load_rows","structured":true,"packages":["pyyaml>=6"]}',
            '{"code":"1","reset":["rows","hits"]}',
            '{"run_cell":"load_rows"}',
            '{"run_cell":"load_rows","code":"2"}',
            '{"delete_cell":"load_rows"}',
        ],
        ['{"code":"x","reset":"true"}', '{"commentary":"x"}', "{}", '{"packages":"pyyaml"}'],
    ),
    "swarm": (
        [
            '{"action":"add","brief":"b","n":2}',
            '{"action":"status"}',
            '{"action":"model","all":true}',
            '{"action":"add","tasks":null,"model":null,"channels":["a"],'
            '"workspace":"branch","role":"verifier"}',
        ],
        [
            '{"action":"Add","brief":"b"}',
            '{"brief":"b"}',
            '{"action":"add","n":"2"}',
            '{"action":"add","role":"boss"}',
        ],
    ),
    "board": (
        [
            '{"action":"post","text":"hi"}',
            '{"action":"wait","timeout":60,"mentions_only":false}',
            '{"action":"read","since":3,"limit":10}',
        ],
        ['{"action":"read","limit":"10"}', '{"text":"x"}', '{"action":"Post","text":"x"}'],
    ),
}


def _parser(tool: str) -> Lark:
    return Lark(
        grammar_for(tool), parser="lalr", maybe_placeholders=False, propagate_positions=False
    )


@pytest.mark.parametrize("tool", sorted(GRAMMARS))
def test_every_grammar_compiles(tool: str):
    _parser(tool)


@pytest.mark.parametrize("tool", sorted(CASES))
def test_accepted_calls_parse(tool: str):
    parser = _parser(tool)
    good, _bad = CASES[tool]
    for call in good:
        parser.parse(call)


@pytest.mark.parametrize("tool", sorted(CASES))
def test_malformed_calls_do_not_parse(tool: str):
    parser = _parser(tool)
    _good, bad = CASES[tool]
    for call in bad:
        with pytest.raises(UnexpectedInput):
            parser.parse(call)


def test_every_tool_has_cases():
    assert sorted(CASES) == sorted(GRAMMARS)


def test_a_constraint_carries_the_grammar_by_dialect():
    constraint = constrained("apply_patch")
    assert constraint.for_dialect("lark") == GRAMMARS["apply_patch"]
    assert constraint.for_dialect("gbnf") is None


def test_the_shipped_tools_carry_their_grammar():
    tools = {tool.name: tool for tool in get_tools()}
    for name in GRAMMARS:
        sampling = tools[name].constrained_sampling
        assert sampling is not None, name
        assert sampling.for_dialect("lark") == GRAMMARS[name], name


def test_the_prose_shows_the_grammars_the_code_has():
    fences = [fence.strip() for fence in re.findall(r"```lark\n(.*?)```", GMM.read_text(), re.S)]
    expected = [_BASE, *("\n".join(lines) for lines in _TOOLS.values())]
    assert fences == [grammar.strip() for grammar in expected]
