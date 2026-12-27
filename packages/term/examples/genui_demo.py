"""Interactive genui demo: stream a reply, then drive its widgets by hand.

A reply that is prose plus one ```` ```genui ```` fence is fed through the same
runtime the agent uses, character by character, and then handed over: click a
slider to jump to that year, drag to scrub, wheel a control to step it, wheel
or PgUp/PgDn the page to scroll, Tab and the arrows to drive it from the
keyboard, Esc to leave. No model, no API key, no network.

    uv run python packages/term/examples/genui_demo.py
    uv run python packages/term/examples/genui_demo.py --static 80
    uv run python packages/term/examples/genui_demo.py --speed 3 --source reply.txt

``--static`` paints the finished frame and exits -- that is also what happens
on its own when stdout is not a terminal, except that the fallback strips the
styling because a pipe is not a terminal to paint.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time
from dataclasses import dataclass, field

from ctx.term import ansi, markdown, terminal
from ctx.term import keys as keys_mod
from ctx.term.genui import GenUI, extract_segments
from ctx.term.mouse import parse_mouse

#: How long the reply takes to stream at ``--speed 1``.
STREAM_SECONDS = 6.0
#: Scroll rows per wheel notch and per PgUp/PgDn.
SCROLL_STEP = 3
QUIT_KEYS = frozenset({"esc", "ctrl+c", "q"})

#: What the demo host answers a ``@Fetch("commits", ...)`` with. A real host
#: would call git or an API here; the point is the round trip, not the source.
SAMPLE_COMMITS = [
    {"sha": "4f2a1c9", "author": "ada", "subject": "Add the wizard step model"},
    {"sha": "9be03d5", "author": "linus", "subject": "Fix the fetch loading row"},
    {"sha": "c71e884", "author": "grace", "subject": "Teach the prompt about @Fetch"},
]

REPLY = """\
Here is a savings plan you can drive: drag the sliders, pick a risk band, and
every number below recomputes from your inputs. Nothing here calls a model --
it is one genui program streamed into your terminal.

```genui
root = Card([head, body, note, actions], "outline", 1, 2)
$years = 20
$monthly = 500
$rate = 7
$risk = "balanced"
$account = "pension"
$taxfree = true
$name = "friend"
$mode = "compounded"
head = Row([
  Title("A " + @Plural($years, "year") + " plan, " + $name, "lg"),
  Badge("live", "success")
], 2, "center", "between")
body = Col([slider, monthly, risk_row, account_row, mode_select,
  tax_row, name_row, presets, stats, projection, growth, table_rows], 1)
slider = Slider($years, 1, 40, 1, "Years", " yr")
monthly = Slider($monthly, 50, 3000, 50, "Monthly deposit", " $")
risk_row = SegmentedControl($risk, [
  {value: "cautious", label: "Cautious"},
  {value: "balanced", label: "Balanced"},
  {value: "bold", label: "Bold"}
])
account_row = RadioGroup($account, [
  {value: "pension", label: "Pension", description: "Locked until retirement"},
  {value: "brokerage", label: "Brokerage", description: "Accessible any time"}
], "Account", "cards")
mode_select = Select($mode, [
  {value: "compounded", label: "With compounding"},
  {value: "deposit", label: "Deposits only"}
], "Projection")
tax_row = Checkbox($taxfree, "Tax-free wrapper")
name_row = Input($name, "Your name", "text", "Who is saving?")
presets = Row([
  Pressable([Text("Small and steady", "sm")], @Set($monthly, 200), $monthly == 200, 1),
  Pressable([Text("Max it out", "sm")], @Set($monthly, 3000), $monthly == 3000, 1)
], 2)
deposited = $monthly * 12 * $years
compounded = @Round(deposited * @Pow(1 + $rate / 100, $years))
projected = $mode == "compounded" ? compounded : deposited
stats = Row([
  Stat("Deposited", @Format(deposited, "currency", 0)),
  Stat("Projected", @Format(projected, "currency", 0),
    @Round(projected / @Max(1, deposited) * 100 - 100)),
  Stat("Risk", @Capitalize($risk))
], 2, "center", "between")
projection = ProgressBar(@Clamp($monthly / 3000 * 100, 0, 100), 100,
  "Deposit against the maximum", true)
growth = Chart("line", @Each(@Range(0, 6), "i", {
  year: $years * i / 5,
  balance: @Round(deposited * i / 5 * @Pow(1 + $rate / 100, $years * (1 - i / 5)))
}), "year", ["balance"], "currency", false, 5)
table_rows = Table(["At year", "Deposited", "Projected"], @Each(@Range(1, 4), "k", [
  @Round($years * k / 3),
  @Format(deposited * k / 3, "currency", 0),
  @Format(@Round(deposited * k / 3 * @Pow(1 + $rate / 100, $years * k / 3)), "currency", 0)
]))
note = Callout("info", "Try it", [
  Text("Click a slider to jump to that year, drag to scrub.", "sm"),
  Text("Wheel a control to step it; Tab and the arrows do the same.", "sm")
])
per_month = @Format($monthly, "currency", 0)
summary = @Concat([
  "Saving ", per_month, " a month for ", @Plural($years, "year"),
  " projects ", @Format(compounded, "currency", 0)
])
actions = Row([
  Button("Ask for a plan",
    @ToAssistant("Build me a savings plan",
      {years: $years, monthly: $monthly, risk: $risk}),
    "solid", "primary"),
  Button("Copy summary", @CopyToClipboard(summary), "outline", null, "sm", "copy"),
  IconButton("plus", @Set($monthly, @Clamp($monthly + 100, 50, 3000)), "Add 100")
], 2)
```

The plan is yours to change: every figure above is computed from the
controls, and nothing here needed a model or a network round trip.

Two more pages show what a program can do beyond arithmetic: a wizard that
walks you through a few steps, and a panel that asks the *host* for data.

```genui
root = Card([wizard_head, wizard, wizard_buttons], "outline", 1, 2)
$step = 1
$name = ""
$plan = "team"
$seats = 3
$notes = ""
wizard_head = Row([
  Title("Set up a workspace", "md"),
  Badge(@Concat(["step ", $step, " of 3"]), "info")
], 2, "center", "between")
wizard = Steps($step, [
  Step("Who is it for", [Input($name, "Your name", "text", "e.g. Ada")],
    "The name shown on the shared workspace"),
  Step("Pick a plan", [SegmentedControl($plan, [
    {value: "solo", label: "Solo"},
    {value: "team", label: "Team"},
    {value: "scale", label: "Scale"}
  ]), Slider($seats, 1, 50, 1, "Seats", " seats")],
    "A plan and how many people join"),
  Step("Anything else", [TextArea($notes, "Notes", "Optional context…", 3)],
    "Notes the team sees on day one")
])
back = Button("Back", @Set($step, @Clamp($step - 1, 1, 3)),
  "ghost", null, "sm", "arrow-left", $step == 1)
next = Button("Next", @Set($step, @Clamp($step + 1, 1, 3)),
  "solid", "primary", "sm", "arrow-right", $step == 3)
wizard_buttons = Row([back, next], 2, "center", "between")
```

The wizard keeps `$step` in the namespace: Back and Next are ordinary
`@Set` actions, and only the current step paints its own children.

```genui
root = Card([repo_head, commits_query, reload_row, summary], "outline", 1, 2)
$commits = []
$loaded = false
repo_head = Row([Title("Recent commits", "md"),
  Badge("needs the host", "warning")], 2, "center", "between")
commits_query = Query("commits", Text("Asking the host for commits…", "sm"),
  $loaded ? committed_table : Text("No data yet - press Load.", "sm"))
committed_table = Table(["sha", "author", "subject"],
  @Each($commits, "c", [c.sha, c.author, c.subject]))
reload_row = Row([
  Button("Load commits", Action([
    @Set($loaded, true),
    @Fetch("commits", $commits)
  ]), "solid", "primary", "sm", "refresh"),
  Button("Clear", @Reset($commits, $loaded), "outline", null, "sm", "trash")
], 2)
loaded_note = @Plural(@Count($commits), "commit") + " loaded"
summary = Text($loaded ? loaded_note : "Nothing fetched yet", "sm")
```

The commits table is not computed by the page: `@Fetch` asks the host by name,
and the demo answers with sample data so the loading row, the table and the
error path are all observable without a network.
"""


@dataclass
class Stream:
    """One genui segment's live state, and how much of it has been fed."""

    ui: GenUI = field(default_factory=GenUI)
    fed: int = 0
    last: list[str] = field(default_factory=list)

    def feed(self, text: str) -> None:
        if len(text) > self.fed:
            self.ui.feed(text[self.fed :])
            self.fed = len(text)


@dataclass
class Span:
    """Where one genui program sits in the painted rows."""

    start: int
    end: int
    stream: Stream


def frame(
    source: str, shown: int, cols: int, streams: list[Stream], *, interactive: bool
) -> tuple[list[str], list[Span]]:
    """Rows for ``source[:shown]``, and the spans of the programs it painted."""
    rows: list[str] = []
    spans: list[Span] = []
    index = 0
    for segment in extract_segments(source[:shown]):
        if segment.kind == "text":
            prose = segment.text.strip("\n")
            if not prose.strip():
                continue
            if rows:
                rows.append("")
            rows.extend(markdown.render(prose, cols))
            continue
        while len(streams) <= index:
            streams.append(Stream())
        stream = streams[index]
        index += 1
        stream.feed(segment.text)
        if rows:
            rows.append("")
        start = len(rows)
        rows.extend(_render(stream, cols, interactive=interactive and segment.closed))
        spans.append(Span(start, len(rows), stream))
    while rows and not rows[-1]:
        rows.pop()
    return rows, spans


def _render(stream: Stream, cols: int, *, interactive: bool) -> list[str]:
    """A program's rows, blank while a streamed line is still half-arrived.

    ``genui/parser.py`` raises ``ValueError`` when the buffer being streamed
    ends inside a string that sits on a continuation line of a multi-line
    expression, instead of skipping the half-written line. A live demo cannot
    paint that frame, so it keeps the last one that parsed and picks the
    program up again on the next chunk; once the reply is complete this never
    triggers, so a real error in a finished program still surfaces.
    """
    try:
        rows = stream.ui.render(cols, interactive=interactive)
    except ValueError:
        return list(stream.last)
    stream.last = list(rows)
    return rows


def _start(total: int, height: int, scroll: int) -> int:
    """First row painted for ``scroll`` rows above the bottom."""
    return max(0, total - height - scroll)


def paint(term: terminal.Terminal, rows: list[str], height: int, cols: int, scroll: int) -> None:
    """Draw ``rows`` from the top, ``scroll`` rows up from the bottom.

    Each row is cleared *before* it is painted: a trailing ``K`` would erase
    the row's last cell, because that is where the cursor ends up after a row
    that fills the width.
    """
    start = _start(len(rows), height, scroll)
    parts: list[str] = []
    for offset in range(height):
        index = start + offset
        text = ansi.clip(rows[index] if index < len(rows) else "", cols)
        parts.append(f"\x1b[{offset + 1};1H\x1b[K{text}")
    term.write("".join(parts) + "\x1b[J")


def _static_rows(source: str, cols: int) -> list[str]:
    rows, _ = frame(source, len(source), cols, [], interactive=True)
    return rows


def _no_tty(source: str) -> int:
    """Say what happened and paint a plain-text frame; nothing to drive."""
    print("genui demo: stdout is not a terminal, painting the finished frame", file=sys.stderr)
    print("\n".join(ansi.strip_ansi(row) for row in _static_rows(source, 80)))
    return 0


def _size(term: terminal.Terminal) -> tuple[int, int]:
    height, width = term.size()
    return max(6, height), max(20, width)


def _stream(
    term: terminal.Terminal,
    source: str,
    decoder: keys_mod.KeyDecoder,
    streams: list[Stream],
    speed: float,
) -> bool:
    """Type the reply out; False when the user quit or the stream was skipped."""
    per_second = max(1.0, len(source) / (STREAM_SECONDS / max(speed, 0.01)))
    started = time.monotonic()
    while True:
        height, cols = _size(term)
        shown = min(len(source), int((time.monotonic() - started) * per_second))
        rows, _ = frame(source, shown, cols, streams, interactive=False)
        paint(term, rows, height, cols, 0)
        if shown >= len(source):
            return True
        # Feed the decoder even with nothing pending: a lone Escape is held
        # for its grace period and only surfaces on the next feed.
        events = decoder.feed(term.read_available())
        if events:
            # Any other key finishes the stream at once: nobody wants to watch
            # the typing twice.
            return events[0] not in QUIT_KEYS
        if term.eof:
            return False
        time.sleep(0.016)


def _answer_fetches(ui: GenUI) -> None:
    """Be the host for this demo: answer each ``@Fetch`` with sample data.

    The runtime never touches the network. It drains a ``{"kind": "fetch"}``
    action naming a source, and the host answers through ``resolve_fetch`` (or
    ``fail_fetch``). The demo knows one source, ``commits``, and refuses the
    rest loudly so a typo in a program is visible instead of hanging.
    """
    for action in ui.drain_actions():
        if action.get("kind") != "fetch":
            continue
        source = action.get("text", "")
        if source == "commits":
            ui.resolve_fetch(source, SAMPLE_COMMITS)
        else:
            ui.fail_fetch(source, f"no source named {source!r} in this demo")


def _route_key(event: str, spans: list[Span]) -> None:
    """Give a key to the first program that consumes it."""
    for span in spans:
        if span.stream.ui.handle_key(event):
            _answer_fetches(span.stream.ui)
            return


def _scroll_by(event: str, height: int) -> int | None:
    """Rows a page key moves, or ``None`` for any other key."""
    if event == "pageup":
        return max(1, height - 2)
    if event == "pagedown":
        return -max(1, height - 2)
    return None


def _dispatch(event: str, rows: int, height: int, spans: list[Span], scroll: int) -> int | None:
    """One event; the scroll to paint next, or ``None`` to quit."""
    if event in QUIT_KEYS:
        return None
    page = _scroll_by(event, height)
    if page is not None:
        return scroll + page
    parsed = parse_mouse(event)
    if parsed is None:
        _route_key(event, spans)
        return scroll
    action, row, col = parsed.action, parsed.row, parsed.col
    index = _start(rows, height, scroll) + row
    for span in spans:
        if span.start <= index < span.end:
            if span.stream.ui.handle_mouse(action, index - span.start, col):
                _answer_fetches(span.stream.ui)
                return scroll
            break
    if action == "wheelup":
        return scroll + SCROLL_STEP
    if action == "wheeldown":
        return scroll - SCROLL_STEP
    return scroll


def _interact(
    term: terminal.Terminal, source: str, decoder: keys_mod.KeyDecoder, streams: list[Stream]
) -> int:
    """Hand the finished frame over to the mouse and the keyboard."""
    scroll = 0
    while True:
        height, cols = _size(term)
        rows, spans = frame(source, len(source), cols, streams, interactive=True)
        scroll = max(0, min(scroll, max(0, len(rows) - height)))
        paint(term, rows, height, cols, scroll)
        events = decoder.feed(term.read_available())
        if not events:
            if term.eof:
                return 0
            time.sleep(0.016)
            continue
        for event in events:
            moved = _dispatch(event, len(rows), height, spans, scroll)
            if moved is None:
                return 0
            scroll = moved


def run_live(source: str, speed: float) -> int:
    term = terminal.Terminal()
    try:
        term.enter()
    except terminal.TerminalError as exc:
        print(f"genui demo: {exc}", file=sys.stderr)
        return _no_tty(source)
    decoder = keys_mod.KeyDecoder()
    streams: list[Stream] = []
    try:
        term.set_title("genui demo")
        if not _stream(term, source, decoder, streams, speed):
            return 0
        return _interact(term, source, decoder, streams)
    except KeyboardInterrupt:
        return 0
    finally:
        term.exit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="genui_demo", description="Stream a genui reply, then drive its widgets by hand."
    )
    parser.add_argument(
        "--static", metavar="COLS", type=int, help="paint the finished frame at COLS and exit"
    )
    parser.add_argument(
        "--speed", type=float, default=1.0, help="stream speed multiplier (default 1)"
    )
    parser.add_argument("--source", help="file holding the reply (default: the built-in one)")
    args = parser.parse_args(argv)
    source = REPLY
    if args.source:
        try:
            source = pathlib.Path(args.source).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"genui demo: {exc}", file=sys.stderr)
            return 2
    if args.static is not None:
        print("\n".join(_static_rows(source, max(20, args.static))))
        return 0
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return _no_tty(source)
    return run_live(source, args.speed)


if __name__ == "__main__":
    raise SystemExit(main())
