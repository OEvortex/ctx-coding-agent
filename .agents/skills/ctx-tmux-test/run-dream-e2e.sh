#!/bin/bash

# E2E test for /dream in vx (ctx.code): slash-command picker entry, --dry-run
# preview, a full run with the confirmation menu, the no-new-sessions guard,
# --reset, usage output, and the filesystem/database side effects.
#
# Runs with an isolated HOME so the real user config/session db are untouched.

set -u

REPO_DIR=${REPO_DIR:-"$(cd "$(dirname "$0")/../../.." && pwd)"}
SESSION_NAME=${SESSION_NAME:-"ctx-dream-test"}
TEST_DIR=${TEST_DIR:-"/tmp/ctx-test-project"}
TEST_HOME=${TEST_HOME:-"/tmp/ctx-e2e-home"}
KEEP_E2E_HOME=${KEEP_E2E_HOME:-0}
MODEL=${MODEL:-"subq-savant-1.4"}
PROVIDER=${PROVIDER:-"deepai"}
WAIT_TIME=${WAIT_TIME:-35}
COMMAND_WAIT_TIME=${COMMAND_WAIT_TIME:-4}

cleanup() {
    tmux kill-session -t "$SESSION_NAME" 2>/dev/null || true
    if [ "$KEEP_E2E_HOME" != "1" ]; then
        rm -rf "$TEST_HOME"
    fi
}

capture() {
    tmux capture-pane -t "$SESSION_NAME" -p > "$1"
}

clear_input() {
    tmux send-keys -t "$SESSION_NAME" Escape
    sleep 0.4
    tmux send-keys -t "$SESSION_NAME" Escape
    sleep 0.4
    tmux send-keys -t "$SESSION_NAME" C-u
    sleep 0.4
}

run_command() {
    local command="$1"
    tmux send-keys -t "$SESSION_NAME" "$command"
    sleep 1
    tmux send-keys -t "$SESSION_NAME" Enter
    sleep "$COMMAND_WAIT_TIME"
}

trap cleanup EXIT

wait_for() {
    local pattern="$1" timeout="${2:-60}" waited=0
    while [ "$waited" -lt "$timeout" ]; do
        if tmux capture-pane -t "$SESSION_NAME" -p | grep -qE "$pattern"; then
            return 0
        fi
        sleep 1
        waited=$((waited + 1))
    done
    return 1
}

ctx_python() {
    (cd "$REPO_DIR" && HOME="$TEST_HOME" uv run python -)
}


echo "Setting up isolated e2e environment..."
cleanup
rm -rf "$TEST_DIR" "$TEST_HOME"
rm -f /tmp/ctx-test-dream*.txt
mkdir -p "$TEST_DIR" "$TEST_HOME/.ctx"

# Isolated auth/config: copy the machine's provider credentials so the
# consolidator's model call can reach a provider, but never write back.
for f in "$HOME"/.ctx/*auth*.json "$HOME"/.ctx/deepai_machine.json; do
    [ -f "$f" ] && cp "$f" "$TEST_HOME/.ctx/$(basename "$f")"
done
if [ -f "$HOME/.ctx/config.yml" ]; then
    cp "$HOME/.ctx/config.yml" "$TEST_HOME/.ctx/config.yml"
fi
if [ -d "$HOME/.ctx/providers" ]; then
    cp -r "$HOME/.ctx/providers" "$TEST_HOME/.ctx/providers"
fi

cd "$TEST_DIR" || exit 1
git init -q . 2>/dev/null || true
printf '# Test Project\n' > README.md
printf 'def add(a, b):\n    return a + b\n' > math_utils.py
printf '{"name": "test"}\n' > config.json

# Seed two past sessions for this folder: a real tool failure, the command that
# fixed it, and the path that was touched. Enough evidence for a plan.
echo "Seeding past sessions in $TEST_HOME..."
ctx_python <<'PY'
from ctx.agent.session import Session
from ctx.protocol.types import (
    AssistantMessage,
    TextContent,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)

s = Session.create(cwd="/tmp/ctx-test-project")
s.append_message(UserMessage(content="run the tests for the math utils"))
s.append_message(
    AssistantMessage(
        content=[
            TextContent(text="Running pytest first."),
            ToolCall(id="c1", name="bash", arguments={"command": "uv run pytest -q"}),
        ]
    )
)
s.append_message(
    ToolResultMessage(
        tool_call_id="c1",
        tool_name="bash",
        content=[TextContent(text="ModuleNotFoundError: No module named 'pytest'")],
        is_error=True,
    )
)
s.append_message(
    AssistantMessage(
        content=[
            TextContent(text="pytest is not installed. Installing it into the env."),
            ToolCall(id="c2", name="bash", arguments={"command": "uv pip install pytest"}),
        ]
    )
)
s.append_message(
    ToolResultMessage(
        tool_call_id="c2",
        tool_name="bash",
        content=[TextContent(text="Installed 5 packages")],
    )
)
s.append_message(
    AssistantMessage(
        content=[
            TextContent(text="Tests pass now."),
            ToolCall(id="c3", name="read", arguments={"path": "math_utils.py"}),
        ]
    )
)
s.append_message(UserMessage(content="great, thanks"))
print("seeded session", s.id)
PY
ctx_python <<'PY'
from ctx.agent.session import Session
from ctx.protocol.types import (
    AssistantMessage,
    TextContent,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)

s = Session.create(cwd="/tmp/ctx-test-project")
s.append_message(UserMessage(content="lint the file"))
s.append_message(
    AssistantMessage(
        content=[
            TextContent(text="Trying ruff."),
            ToolCall(id="d1", name="bash", arguments={"command": "uv run ruff check ."}),
        ]
    )
)
s.append_message(
    ToolResultMessage(
        tool_call_id="d1",
        tool_name="bash",
        content=[TextContent(text="error: command not found: ruff")],
        is_error=True,
    )
)
s.append_message(
    AssistantMessage(content=[TextContent(text="Run it as `uv run ruff check .`.")])
)
s.append_message(UserMessage(content="ok"))
print("seeded session", s.id)
PY

rm -f /tmp/ctx-test-dream-seed.txt
ls "$TEST_HOME/.ctx/sessions" > /tmp/ctx-test-dream-seed.txt 2>&1 || true

echo "Starting vx in tmux from $TEST_DIR with HOME=$TEST_HOME..."
tmux new-session -d -s "$SESSION_NAME" -c "$TEST_DIR" \
    "HOME=$TEST_HOME uv run --project $REPO_DIR vx --provider $PROVIDER --model $MODEL"
sleep 6
capture /tmp/ctx-test-dream-0-startup.txt

# Test 1: the / picker lists /dream.
echo "Test 1: / picker lists /dream..."
tmux send-keys -t "$SESSION_NAME" '/'
sleep 2
tmux send-keys -t "$SESSION_NAME" 'dream'
sleep 1
capture /tmp/ctx-test-dream-1-commands.txt
clear_input

# Test 2: usage message for an unknown flag.
echo "Test 2: /dream with a bad flag prints usage..."
run_command '/dream --nope'
capture /tmp/ctx-test-dream-2-usage.txt

# Test 3: --dry-run shows the plan and writes nothing.
echo "Test 3: /dream --dry-run..."
tmux send-keys -t "$SESSION_NAME" '/dream --dry-run'
sleep 1
tmux send-keys -t "$SESSION_NAME" Enter
wait_for "Dream plan|no completed sessions" "$WAIT_TIME"
sleep 1
capture /tmp/ctx-test-dream-3-dry-run.txt
if [ -f "$TEST_DIR/AGENTS.md" ]; then
    echo "AGENTS_WRITTEN=yes" > /tmp/ctx-test-dream-3-files.txt
else
    echo "AGENTS_WRITTEN=no" > /tmp/ctx-test-dream-3-files.txt
fi
HOME="$TEST_HOME" uv run --project "$REPO_DIR" python - > /tmp/ctx-test-dream-3-state.txt 2>&1 <<'PY'
from ctx.core import dream
state = dream.load_state("/tmp/ctx-test-project")
print("state:", state)
PY

# Test 4: a real /dream shows the plan, asks, and writes on Enter (Yes).
echo "Test 4: /dream plan and confirmation..."
tmux send-keys -t "$SESSION_NAME" '/dream'
sleep 1
tmux send-keys -t "$SESSION_NAME" Enter
wait_for "Apply /dream changes\?|no new sessions" "$WAIT_TIME"
sleep 1
capture /tmp/ctx-test-dream-4-plan.txt
tmux send-keys -t "$SESSION_NAME" Enter
wait_for "saved /dream updates|no files changed|discarded" 30
sleep 1
capture /tmp/ctx-test-dream-5-applied.txt
if [ -f "$TEST_DIR/AGENTS.md" ]; then
    cp "$TEST_DIR/AGENTS.md" /tmp/ctx-test-dream-agents.txt
else
    echo "AGENTS_NOT_FOUND" > /tmp/ctx-test-dream-agents.txt
fi
find "$TEST_HOME/.ctx/dream-backups" -type f 2>/dev/null > /tmp/ctx-test-dream-5-backups.txt || true
HOME="$TEST_HOME" uv run --project "$REPO_DIR" python - > /tmp/ctx-test-dream-5-state.txt 2>&1 <<'PY'
from ctx.core import dream
state = dream.load_state("/tmp/ctx-test-project")
print("state:", state)
PY

# Test 5: a second run has no new sessions.
echo "Test 5: second /dream reports nothing new..."
tmux send-keys -t "$SESSION_NAME" '/dream'
sleep 1
tmux send-keys -t "$SESSION_NAME" Enter
wait_for "no new sessions" 30
sleep 1
capture /tmp/ctx-test-dream-6-again.txt

# Test 6: --reset clears history.
echo "Test 6: /dream --reset..."
tmux send-keys -t "$SESSION_NAME" '/dream --reset'
sleep 1
tmux send-keys -t "$SESSION_NAME" Enter
wait_for "cleared /dream history" 15
sleep 1
capture /tmp/ctx-test-dream-7-reset.txt
HOME="$TEST_HOME" uv run --project "$REPO_DIR" python - > /tmp/ctx-test-dream-7-state.txt 2>&1 <<'PY'
from ctx.core import dream
state = dream.load_state("/tmp/ctx-test-project")
print("state:", state)
PY

echo "Done. Captured outputs: /tmp/ctx-test-dream*.txt"
