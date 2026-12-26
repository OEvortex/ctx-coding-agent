# gmm.md — the grammar of every tool call

Every malformed tool call is a wasted turn. A grammar makes the malformed call
unrepresentable: a decoder constrained by it can only emit text it accepts, so
`{"op": "replace", "path": ..., "new_str": ...}` without `old_str`, or a
`wait_ms` of `45.5`, is not a call the model can make at all.

Each grammar below describes one tool's `args` object, not the whole call — the
tool name is decided by the outer tool choice. The grammars live in one place
in code, `packages/code/src/ctx/code/tools/grammars.py`, and this file is the
prose around them. `packages/code/tests/test_tool_grammars.py` fails if the two
disagree, if a grammar stops compiling, or if a grammar starts accepting a call
listed here as impossible.

## Reading a grammar

The dialect is Lark, the one the tool definitions carry: `ConstrainedSampling`
puts the same text on the wire for any provider that opts in.

- `%ignore /[ \t\n\r]+/` — whitespace between tokens is insignificant; whitespace
  inside a string is part of the string.
- `str`, `nonempty_str`, `int`, `uint`, `num`, `bool` — the JSON scalars. `uint`
  has no minus sign and no fraction, which is what makes a negative `wait_ms` or
  a `depth` of `-1` unrepresentable rather than merely unlikely.
- An enum is spelled out — `"\"content\"" | "\"files\"" | "\"ast\""` — so
  `"Content"` and `"grep"` have no production.
- Keys appear in the order written. `*` in the notes marks a required field;
  everything else is optional and omissible.
- A key repeated twice is still accepted: JSON duplicate keys are legal text,
  and refusing them would cost a production for every pair of keys. The last
  one wins in the parser the args land in, as it always did.

## Shared terminals

```lark
%ignore /[ \t\n\r]+/
str: /"(?:[^"\\\x00-\x1f]|\\(?:["\\\/bfnrt]|u[0-9a-fA-F]{4}))*"/
nonempty_str: /"(?:[^"\\\x00-\x1f]|\\(?:["\\\/bfnrt]|u[0-9a-fA-F]{4}))+"/
int: /-?(?:0|[1-9][0-9]*)/
uint: /(?:0|[1-9][0-9]*)/
num: /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/
bool: "true" | "false"
```

## 1. `read`

`path`* and two line bounds. Nothing else is legal, so `start_line` as a
quoted string, `end_line` below zero, and the `offset`/`limit` spelling from
other editors are all unrepresentable. The aliases stay accepted by the tool
itself (see *Where these run*).

```lark
start: "{" "\"path\":" str read_opt* "}"
read_opt: "," "\"start_line\":" uint | "," "\"end_line\":" uint
```

## 2. `search`

`pattern` is required and is a string or a real array of strings — never the
`null` a JSON schema happily accepts. `mode`, when present, is one of three
spellings and comes first.

```lark
start: "{" search_mode? pattern search_opt* "}"
search_mode: "\"mode\":" search_kind ","
search_kind: "\"content\"" | "\"files\"" | "\"ast\""
pattern: "\"pattern\":" pattern_value
pattern_value: str | pattern_list
pattern_list: "[" str ("," str)* "]"
search_opt: "," "\"path\":" str | "," "\"glob\":" str | "," "\"literal\":" bool
```

## 3. `bash`

The action decides which fields are legal. Each body is its own production, so
`list` cannot carry a `command`, and `send_input` cannot arrive without one. The
bare `{"command": ...}` call is the same production as `action: "run"`.

```lark
start: "{" bash_body "}"
bash_body: bash_bare | bash_run | bash_idle | bash_list | bash_input
bash_bare: "\"command\":" str bash_opt*
bash_run: "\"action\":" "\"run\"" "," "\"command\":" str bash_opt*
bash_idle: "\"action\":" bash_idle_action bash_opt*
bash_idle_action: "\"status\"" | "\"kill\""
bash_list: "\"action\":" "\"list\""
bash_input: "\"action\":" "\"send_input\"" "," "\"command\":" str bash_opt*
bash_opt: "," bash_field
bash_field: "\"commentary\":" str | "\"wait_ms\":" uint | "\"task_id\":" str
```

## 4. `apply_patch`

Each op kind carries exactly its own keys. A `replace` without `old_str`, a
`create` carrying an `insert_line`, and `ops` as a string rather than an array
are all outside the language. This is the tool where the grammar pays for itself
most, and the one to constrain first.

```lark
start: "{" "\"ops\":" "[" patch_op ("," patch_op)* "]" "}"
patch_op: replace_op | insert_op | create_op
replace_op: "{" "\"op\":" "\"replace\"" "," "\"path\":" str "," "\"old_str\":" str "," "\"new_str\":" str "}"
insert_op: "{" "\"op\":" "\"insert\"" "," "\"path\":" str "," "\"insert_line\":" uint "," "\"new_str\":" str "}"
create_op: "{" "\"op\":" "\"create\"" "," "\"path\":" str "," "\"new_file_content\":" str "}"
```

## 5. `web`

`query`* — a fetch without a URL is meaningless — and a `mode` that is absent or
exactly `"search"` or `"fetch"`.

```lark
start: "{" "\"query\":" str web_mode? "}"
web_mode: "," "\"mode\":" web_kind
web_kind: "\"search\"" | "\"fetch\""
```

## 6. `skill`

Two bodies: `list` takes nothing, `load` requires `name`, and the bare
`{"name": ...}` call is `load` with the default action.

```lark
start: "{" skill_body "}"
skill_body: skill_list | skill_load
skill_list: "\"action\":" "\"list\""
skill_load: "\"action\":" "\"load\"" "," "\"name\":" str skill_file? | "\"name\":" str skill_file?
skill_file: "," "\"file\":" str
```

## 7. `ask_user`

`questions`* is an array with at least one question, never a bare object and
never `[]`. Every question has a non-empty `question`, and every option has a
non-empty `label` — the code drops blank labels, but a grammar means they are
never emitted in the first place. The 1-9 option ceiling stays a runtime check.

```lark
start: "{" "\"questions\":" "[" question ("," question)* "]" "}"
question: "{" question_text question_rest "}"
question_text: "\"question\":" nonempty_str
question_rest: question_header? question_options? question_multi?
question_header: "," "\"header\":" str
question_options: "," "\"options\":" "[" option ("," option)* "]"
question_multi: "," "\"multi_select\":" bool
option: "{" "\"label\":" nonempty_str option_description? option_preview? "}" | nonempty_str
option_description: "," "\"description\":" str
option_preview: "," "\"preview\":" str
```

## 8. `todo`

`todos`* with a closed status set, and a bare string as the smallest way to
write a step.

```lark
start: "{" "\"todos\":" "[" todo ("," todo)* "]" "}"
todo: "{" "\"text\":" nonempty_str todo_status? "}" | nonempty_str
todo_status: "," "\"status\":" todo_state
todo_state: "\"pending\"" | "\"active\"" | "\"done\"" | "\"blocked\""
```

## 9. `index`

`path`*, then `focus`, `at`, `budget` and `depth`; the numbers are unsigned, so
a negative depth has no production.

```lark
start: "{" "\"path\":" str index_opt* "}"
index_opt: "," "\"focus\":" str | "," "\"at\":" uint | "," "\"budget\":" uint | "," "\"depth\":" uint
```

## 10. `run_python`

`code`* is free-form on purpose; the envelope only rules out the
string-versus-boolean slips and a `timeout_s` sent as a string. A mutual
exclusion with a subagent task belongs here once that flag lands: as two bodies,
`code` and `subagent_task` cannot appear in the same object.

```lark
start: "{" rp_body "}"
rp_body: "\"code\":" str rp_opt* | "\"run_cell\":" str rp_opt* | "\"delete_cell\":" str rp_opt*
rp_opt: "," "\"commentary\":" str | "," "\"timeout_s\":" num | "," "\"code\":" str | "," "\"reset\":" rp_reset | "," "\"cell\":" str | "," "\"run_cell\":" str | "," "\"delete_cell\":" str | "," "\"structured\":" bool | "," "\"packages\":" rp_str_list | "," "\"max_tool_calls\":" uint | "," "\"max_output_chars\":" uint | "," "\"memory_limit_mb\":" uint
rp_reset: bool | rp_str_list
rp_str_list: "[" str ("," str)* "]"
```

## 11. `swarm` and `board`

Both are action-discriminated with a flat option list: their cross-field rules
(`add` needs a `brief`, `wait` needs a non-zero `timeout` only if it should ever
give up) are better checked in code. What the grammar fixes is the enum
spellings and the number types, which is where the failures are.

```lark
start: "{" "\"action\":" swarm_action swarm_opt* "}"
swarm_action: "\"add\"" | "\"status\"" | "\"models\"" | "\"model\"" | "\"kill\"" | "\"title\"" | "\"channel\""
swarm_opt: "," swarm_field
swarm_field: "\"name\":" str | "\"brief\":" str | "\"model\":" swarm_model | "\"tasks\":" swarm_list | "\"n\":" swarm_uint | "\"title\":" str | "\"role\":" swarm_role | "\"channels\":" swarm_list | "\"workspace\":" swarm_workspace | "\"fork\":" str | "\"all\":" bool | "\"channel\":" str | "\"op\":" swarm_op | "\"topic\":" str
swarm_model: str | null
swarm_list: str_list | null
swarm_uint: uint | null
null: "null"
str_list: "[" str ("," str)* "]"
swarm_role: "\"worker\"" | "\"verifier\"" | "\"narrator\""
swarm_workspace: "\"inherit\"" | "\"share\"" | "\"branch\""
swarm_op: "\"create\"" | "\"list\"" | "\"subscribe\"" | "\"unsubscribe\"" | "\"archive\""
```

```lark
start: "{" "\"action\":" board_action board_opt* "}"
board_action: "\"post\"" | "\"read\"" | "\"wait\""
board_opt: "," board_field
board_field: "\"text\":" str | "\"since\":" uint | "\"channel\":" str | "\"limit\":" uint | "\"mentions_only\":" bool | "\"timeout\":" uint
```

## What is deliberately not in a grammar

- **Semantic counts.** `ask_user`'s 1-9 options, `todo`'s maximum item count, a
  `wait_ms` ceiling. Decoders enforce shape, not cardinality; those stay
  validators.
- **Path existence.** No grammar knows the filesystem. `read` on a missing file
  still fails at runtime, with a real message.
- **Shell syntax.** `command` is a free string on purpose; a grammar that tried
  to constrain shell would produce unusable output.
- **Python.** `code` is the tool's whole point.
- **Cross-tool rules.** "Do not call `apply_patch` and `read` in one turn" is
  turn-level policy, not one call's grammar.

## Where these run

**A decoder, where the provider takes one.** Every tool above declares its
grammar on the class — `constrained_sampling = constrained("apply_patch")` — so
the grammar travels with the tool and no provider carries a copy. `variants` is
keyed by *dialect* (`lark`), never by provider: a grammar in the wrong wire
format is a request that fails or, worse, parses.

Whether *this* endpoint compiles Lark is detected rather than declared, in three
steps, cheapest first (`ctx.ai.grammar_support`):

1. **Declared.** `supports_grammar: true` or `false` on a provider entry in
   `provider.yaml` is authoritative. Unset means "not stated".
2. **Learned.** An endpoint that answers 400 while naming the grammar is
   remembered for the life of the process; the request is re-sent without it
   (`ctx.ai.sdk.openai`), and later calls skip it. Only an error that names
   `grammar`, `structured_output` or `guided_` counts, so an unrelated 400 never
   costs the grammars.
3. **Unknown.** Otherwise the grammar is sent: free where it compiles, one
   retried request where it does not.

Declaring `true` is the only way to state that a gateway really compiles, and it
matters: a server that accepts the field and ignores it is indistinguishable
from one that enforces it, so silent non-enforcement looks exactly like
enforcement. Everything else is learned at the first refusal.

**A test, always.** `test_tool_grammars.py` compiles every grammar with Lark,
feeds it the calls this file says must parse and the ones it says must not, and
checks the twelve shipped tools carry their grammar.

**Not the argument validator — yet, and deliberately.** The pydantic models are
looser than these grammars on purpose: `read` takes `file_path`, `todo` takes
`in progress`, `bash` takes `"500"`, because a real model sends those and a
rejection costs a turn. A grammar used as the validator would refuse exactly the
tolerance that exists to save turns. Constrain the decoder; leave the door to
runtime calls as wide as it is. The same reason keeps `apply_patch`'s
`_parse_ops_text` path: it is the net for providers that ignore grammars.

## Against the first draft

The grammars here are the draft's, with four fixes a compiler found:

- `read`'s `bounds` and `path_extra` were the same production, so a key could
  repeat; both are now unsigned and a repeat is harmless.
- `bash`'s `list_body` restated the `action` its parent rule already consumed,
  and `str_field?` was an empty production; there is one body per action now.
- `nonempty_str` had an unescaped `]` and an escape alternative that allowed a
  bare backslash; both are spelled out against JSON's own escape rules.
- `web`'s `mode` and `skill`'s action bodies became their own productions so an
  absent value and an absent key are the same thing.
