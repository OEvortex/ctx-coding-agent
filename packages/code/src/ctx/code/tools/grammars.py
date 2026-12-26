"""The arguments grammar of every built-in tool, written once.

A grammar here describes one tool's ``args`` object exactly: which keys may
appear, in what order, and with what types. ``gmm.md`` at the repository root
is the prose version, with the reasoning behind each choice.

Two consumers are meant to read this module, never a copy of it:

* **A decoder**, through ``ConstrainedSampling``: :func:`constrained` is what
  every tool class declares, and a provider that compiles Lark sends it, so the
  model cannot emit a call this grammar rejects.
* **A test**, through ``packages/code/tests/test_tool_grammars.py``: every
  grammar is compiled and fed both the calls it must accept and the ones it
  must refuse, so a grammar is checked by machine rather than by reading.

What a grammar deliberately does *not* do is replace the tools' pydantic
models. Those accept the aliases and coercions a decoder cannot profit from
(``file_path`` for ``path``, ``"500"`` for ``500``) because rejecting them
costs a turn; a grammar is the shape a well-behaved decoder emits, not a
stricter door to hold real calls to. Counting list items, checking that a path
exists, and shell or Python syntax stay runtime checks.
"""

from __future__ import annotations

from ctx.protocol.types import ConstrainedSampling

#: Whitespace between tokens, and the JSON scalars every grammar shares.
#: ``uint`` is what makes ``wait_ms: 45.5`` and ``wait_ms: -1`` unrepresentable:
#: a float or a minus sign is not a production.
_BASE = r"""
%ignore /[ \t\n\r]+/
str: /"(?:[^"\\\x00-\x1f]|\\(?:["\\\/bfnrt]|u[0-9a-fA-F]{4}))*"/
nonempty_str: /"(?:[^"\\\x00-\x1f]|\\(?:["\\\/bfnrt]|u[0-9a-fA-F]{4}))+"/
int: /-?(?:0|[1-9][0-9]*)/
uint: /(?:0|[1-9][0-9]*)/
num: /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/
bool: "true" | "false"
""".strip()


_TOOLS: dict[str, tuple[str, ...]] = {
    # One path, two optional bounds. The line numbers are integers, so a
    # quoted "40" cannot arrive.
    "read": (
        r'start: "{" "\"path\":" str read_opt* "}"',
        r'read_opt: "," "\"start_line\":" uint | "," "\"end_line\":" uint',
    ),
    # Three modes, one closed spelling each; `pattern` is a string or a real
    # array of them, never the null a JSON schema would allow.
    "search": (
        r'start: "{" search_mode? pattern search_opt* "}"',
        r'search_mode: "\"mode\":" search_kind ","',
        r'search_kind: "\"content\"" | "\"files\"" | "\"ast\""',
        r'pattern: "\"pattern\":" pattern_value',
        r"pattern_value: str | pattern_list",
        r'pattern_list: "[" str ("," str)* "]"',
        r'search_opt: "," "\"path\":" str | "," "\"glob\":" str | "," "\"literal\":" bool',
    ),
    # The action decides the body: `send_input` cannot arrive without a
    # command, `list` cannot arrive with one.
    "bash": (
        r'start: "{" bash_body "}"',
        r"bash_body: bash_bare | bash_run | bash_idle | bash_list | bash_input",
        r'bash_bare: "\"command\":" str bash_opt*',
        r'bash_run: "\"action\":" "\"run\"" "," "\"command\":" str bash_opt*',
        r'bash_idle: "\"action\":" bash_idle_action bash_opt*',
        r'bash_idle_action: "\"status\"" | "\"kill\""',
        r'bash_list: "\"action\":" "\"list\""',
        r'bash_input: "\"action\":" "\"send_input\"" "," "\"command\":" str bash_opt*',
        r'bash_opt: "," bash_field',
        r'bash_field: "\"commentary\":" str | "\"wait_ms\":" uint | "\"task_id\":" str',
    ),
    # Each op kind carries exactly its own keys: a `replace` without
    # `old_str`, or a `create` with an `insert_line`, is not a production.
    "apply_patch": (
        r'start: "{" "\"ops\":" "[" patch_op ("," patch_op)* "]" "}"',
        r"patch_op: replace_op | insert_op | create_op",
        r'replace_op: "{" "\"op\":" "\"replace\"" "," "\"path\":" str '
        r'"," "\"old_str\":" str "," "\"new_str\":" str "}"',
        r'insert_op: "{" "\"op\":" "\"insert\"" "," "\"path\":" str '
        r'"," "\"insert_line\":" uint "," "\"new_str\":" str "}"',
        r'create_op: "{" "\"op\":" "\"create\"" "," "\"path\":" str '
        r'"," "\"new_file_content\":" str "}"',
    ),
    "web": (
        r'start: "{" "\"query\":" str web_mode? "}"',
        r'web_mode: "," "\"mode\":" web_kind',
        r'web_kind: "\"search\"" | "\"fetch\""',
    ),
    # `list` takes no name, `load` needs one; the bare `{"name": ...}` call
    # (action defaulting to load) is the third production.
    "skill": (
        r'start: "{" skill_body "}"',
        r"skill_body: skill_list | skill_load",
        r'skill_list: "\"action\":" "\"list\""',
        r'skill_load: "\"action\":" "\"load\"" "," "\"name\":" str skill_file?'
        r' | "\"name\":" str skill_file?',
        r'skill_file: "," "\"file\":" str',
    ),
    # Nested, and the call that costs most when malformed: it stops the turn.
    # `questions` is an array with at least one non-empty question, and every
    # option carries a non-empty label.
    "ask_user": (
        r'start: "{" "\"questions\":" "[" question ("," question)* "]" "}"',
        r'question: "{" question_text question_rest "}"',
        r'question_text: "\"question\":" nonempty_str',
        r"question_rest: question_header? question_options? question_multi?",
        r'question_header: "," "\"header\":" str',
        r'question_options: "," "\"options\":" "[" option ("," option)* "]"',
        r'question_multi: "," "\"multi_select\":" bool',
        r'option: "{" "\"label\":" nonempty_str option_description? option_preview? "}"'
        r" | nonempty_str",
        r'option_description: "," "\"description\":" str',
        r'option_preview: "," "\"preview\":" str',
    ),
    # A closed status set, and a bare string as the smallest way to write a step.
    "todo": (
        r'start: "{" "\"todos\":" "[" todo ("," todo)* "]" "}"',
        r'todo: "{" "\"text\":" nonempty_str todo_status? "}"'
        r" | nonempty_str",
        r'todo_status: "," "\"status\":" todo_state',
        r'todo_state: "\"pending\"" | "\"active\"" | "\"done\"" | "\"blocked\""',
    ),
    "index": (
        r'start: "{" "\"path\":" str index_opt* "}"',
        r'index_opt: "," "\"focus\":" str | "," "\"at\":" uint '
        r'| "," "\"budget\":" uint | "," "\"depth\":" uint',
    ),
    # `code` is free-form on purpose; the envelope still rules out the
    # string-versus-boolean slips and a timeout written as a string. A named cell can
    # also be re-run or deleted without re-sending its code.
    "run_python": (
        r'start: "{" rp_body "}"',
        r'rp_body: "\"code\":" str rp_opt* | "\"run_cell\":" str rp_opt* '
        r'| "\"delete_cell\":" str rp_opt*',
        r'rp_opt: "," "\"commentary\":" str | "," "\"timeout_s\":" num '
        r'| "," "\"code\":" str | "," "\"reset\":" rp_reset | "," "\"cell\":" str '
        r'| "," "\"run_cell\":" str | "," "\"delete_cell\":" str '
        r'| "," "\"structured\":" bool | "," "\"packages\":" rp_str_list '
        r'| "," "\"max_tool_calls\":" uint | "," "\"max_output_chars\":" uint '
        r'| "," "\"memory_limit_mb\":" uint',
        r"rp_reset: bool | rp_str_list",
        r'rp_str_list: "[" str ("," str)* "]"',
    ),
    # Flat option lists on purpose: `add` needing a `brief` is a cross-field
    # rule for code. What the grammar fixes is the enum spellings and the types.
    "swarm": (
        r'start: "{" "\"action\":" swarm_action swarm_opt* "}"',
        r'swarm_action: "\"add\"" | "\"status\"" | "\"models\"" | "\"model\"" '
        r'| "\"kill\"" | "\"title\"" | "\"channel\""',
        r'swarm_opt: "," swarm_field',
        r'swarm_field: "\"name\":" str | "\"brief\":" str | "\"model\":" swarm_model '
        r'| "\"tasks\":" swarm_list | "\"n\":" swarm_uint | "\"title\":" str '
        r'| "\"role\":" swarm_role | "\"channels\":" swarm_list '
        r'| "\"workspace\":" swarm_workspace | "\"fork\":" str | "\"all\":" bool '
        r'| "\"channel\":" str | "\"op\":" swarm_op | "\"topic\":" str',
        r"swarm_model: str | null",
        r"swarm_list: str_list | null",
        r"swarm_uint: uint | null",
        r'null: "null"',
        r'str_list: "[" str ("," str)* "]"',
        r'swarm_role: "\"worker\"" | "\"verifier\"" | "\"narrator\""',
        r'swarm_workspace: "\"inherit\"" | "\"share\"" | "\"branch\""',
        r'swarm_op: "\"create\"" | "\"list\"" | "\"subscribe\"" '
        r'| "\"unsubscribe\"" | "\"archive\""',
    ),
    "board": (
        r'start: "{" "\"action\":" board_action board_opt* "}"',
        r'board_action: "\"post\"" | "\"read\"" | "\"wait\""',
        r'board_opt: "," board_field',
        r'board_field: "\"text\":" str | "\"since\":" uint | "\"channel\":" str '
        r'| "\"limit\":" uint | "\"mentions_only\":" bool | "\"timeout\":" uint',
    ),
}


def _grammar(lines: tuple[str, ...]) -> str:
    return _BASE + "\n" + "\n".join(lines) + "\n"


#: Tool name -> its ``args`` grammar in Lark.
GRAMMARS: dict[str, str] = {name: _grammar(lines) for name, lines in _TOOLS.items()}


def grammar_for(tool: str) -> str:
    """The grammar for ``tool``; ``KeyError`` when the tool has none."""
    return GRAMMARS[tool]


def constrained(tool: str) -> ConstrainedSampling:
    """``tool``'s grammar as a sampling constraint, ready for a tool class.

    The dialect is named and the provider is not: whether the endpoint at hand
    compiles Lark is ``ctx.ai.grammar_support``'s question, so the same
    declaration works for a gateway that compiles it today and a provider
    learned not to tomorrow.
    """
    return ConstrainedSampling(variants={"lark": grammar_for(tool)})
