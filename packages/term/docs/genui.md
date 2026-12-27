# ctx.term.genui — generative UI for the terminal

A model answers with a small declarative program instead of (or inside)
prose, and the host paints it as styled rows **while it streams**. This is
the terminal port of the "Intelligent UI" pattern: a fixed component
catalog, `$variables` for state, `@functions` for computation, and actions
for what the page cannot compute itself.

Pure stdlib, no terminal required to render: `render(source, cols)` is a
function of text and width, like `markdown.render`.

Widget text is untrusted — a `Text`/`Title`/`Caption`/`Label`/`Quote`/
`List`/`Badge`/`Link`/`Markdown` value can come straight from a model — so
every text projection is run through `ansi.sanitize_text` before the
renderer adds its own styling, and a `Link` target through
`ansi.sanitize_line`. A payload escape is dropped; the widget's own SGR and
OSC 8 are not.

## The language (OpenUI Lang 1.0 subset)

One assignment per line; `root` is the entry point and should be written
first so the shell appears immediately during streaming. References may be
used before they are defined (hoisting) — during streaming they render as
nothing until their definition arrives.

```text
root = Card([head, slider, total])
$years = 30
head = Title("Savings over " + $years + " years", "lg")
slider = Slider($years, 1, 50, 1, "Years")
total = Text(@Format(10000 * @Pow(1.05, $years), "currency", 0))
```

- Literals: strings (`"..."`, with `\n` escapes), numbers, `true`/`false`/`null`, arrays, objects (`{key: value}`).
- Operators: `+ - * / %`, comparisons, `&& || !`, ternary `cond ? a : b`, parentheses. `+` concatenates when either side is a string. Division by zero and other bad operations evaluate to `null`, never raise.
- `$name` is mutable state (defaults are literals); a plain `name` is a definition other statements reference. `list.field` extracts a field from every row.
- Components are calls with positional or named arguments: `Title("Hi", "lg")`, `Row([a, b], 2)`, `Slider(value: $n, min: 1, max: 10)`. An expression may span several lines while a bracket is open. See `system_prompt()` for the full terminal catalog.
- `@functions` compute; `@Each(list, "x", template)` maps a list (the loop variable exists **only** inside the template). A bad argument makes a call evaluate to `null`.
- Actions: `@Set($var, value)`, `@Reset($vars...)`, `@ToAssistant(msg, context?)`, `@CopyToClipboard(text)`, `@OpenUrl(url)`, `@Reveal(path)`, `@Export(text, filename)`, `@Prefill(text)`, `@Ask(text)`, combined with `Action([...])`. A `Button` with no action sends its label via `@ToAssistant`.

## The `@function` surface

`@functions` are the language's whole library — no imports, no methods. Each
takes positional arguments (`@Join(items, ", ")`) or named ones
(`@Join(items: $tags, separator: ", ")`) and returns one value. The tables
below give each builtin's signature and return; `?` marks an optional
argument. `_FUNCTION_PARAMS` in `params.py` is the machine-readable copy of
the names, and `prompt.py` the list the model is told to stick to.

### How a call behaves

A call follows four rules, and they are what most "why is this row blank?"
questions come down to:

- **A null in, a null out.** An argument that is null, of the wrong type, or
  missing makes the *whole call* null — `@Format(null)` is null, and so is
  `@Sum([1, null])`, because `@Sum` numbers must all be numbers. Null in a
  text position paints as the empty string, so the line disappears rather
  than showing `None`.
- **Null is not an error.** None of this is recorded: a wrong-typed argument
  is a silent null (`@Pow("x", 2)`), it does not appear in `errors` or
  `last_errors`, and the rest of the page paints. Only an unknown function, an
  undefined reference, an unknown component, or an argument name a component
  does not take is recorded (see [Errors](#errors-and-the-blank-page)).
- **Elementwise where it makes sense.** `@Abs`, `@Floor`, `@Ceil`, `@Sqrt`,
  `@Round`, `@Log`, `@Exp`, `@Upper`, `@Lower`, `@Trim`, `@Capitalize`,
  `@Split`, `@Replace`, `@Truncate`, `@StartsWith` and `@EndsWith` apply to
  each item when the first argument is a list (`@Median` and the
  `@Sum`/`@Avg`/`@Min`/`@Max` family are reductions and return one number):
  `@Round([1.234, 5.678], 1)` is `[1.2, 5.7]`, `@Upper(["a", "b"])` is
  `["A", "B"]`.
- **Whole numbers lose their point.** A float with no fraction paints as an
  integer: `@Pow(2, 10)` is `1024`, not `1024.0`.

### Values in a text position

Every text position — a `Title`, `Text`, `Caption`, `Label`, `Quote`, `Badge`,
`Link`, `List` item, a `+` operand, a `@Join` item — stringifies through one
function, so a value paints the same way wherever it lands:

| value | painted as | example |
|---|---|---|
| `null` | empty string | `Text(null)` paints nothing |
| `true` / `false` | `true` / `false` | `Text(2 > 1)` → `true` |
| number | no thousands separator, no trailing `.0` | `Text(4.0)` → `4` |
| string | itself | |
| list | its items' text, separated by one space, empties dropped | `Text([1, 2, 3])` → `1 2 3`; `Text([[1,2],[3]])` → `1 2 3` |
| record | each `key: value`, separated by `, ` | `Text({n: 1, m: "b"})` → `n: 1, m: b` |

**A record in a text position paints.** This is the contract, not an
accident: a partially-structured value (a row a program forgot to pick a
field from, a `@Find` result dropped straight into a `Text`) is *visible*
rather than fatal, and the user sees `n: 1, m: b` where they can spot the
mistake. It is not listed in `last_errors` either, because nothing failed. A
host that would rather fail hard has to look at the value itself before
painting it — a `Text` argument that evaluates to an object is a program
bug — and should treat `last_errors` as the signal for everything else
(undefined references, unknown `@calls`, bad named arguments). A record
painted at the *root* of a page is a different case: the renderer has nothing
to paint for it, so the page is blank and shows the `⚠ genui:` row below.

Nesting composes the same way: `{a: {b: 1}}` paints `a: b: 1`, and a list of
records paints `a: 1 b: 2`.

### Text

| call | returns |
|---|---|
| `@Concat(value...)` | every argument's text joined with no separator; a null argument contributes nothing rather than nulling the call, and a list contributes its items at any depth, so `@Concat([a, b])`, `@Concat(a, b)` and `@Concat([@Split($csv, ",")])` agree |
| `@Join(items, separator=", "?, field?)` | items joined; `field` reads that key from each record; a null item is dropped. Null if `items` is not a list |
| `@Split(text, separator=","?)` | list of trimmed, non-empty pieces |
| `@Replace(text, old, new)` | text with every `old` replaced; all three arguments are needed |
| `@Upper / @Lower / @Trim / @Capitalize(text)` | text; `Capitalize` is title case (`hello world` → `Hello World`) |
| `@Truncate(text, length, suffix="…"?)` | text of at most `length` characters *including* the suffix: `@Truncate("abcdef", 4)` → `abc…` |
| `@Pad(text, width, fill)` | text right-justified to `width`, padded with `fill`'s first character. The fill is required in practice: two arguments make the call null |
| `@Plural(count, singular, plural?)` | `"1 year"`, `"3 years"`; `plural` defaults to `singular + "s"`. Null if `count` is a list or record |
| `@StartsWith(text, prefix)` / `@EndsWith(text, suffix)` | `true` / `false` |
| `@Includes(haystack, needle)` | true when `needle` is a substring of a string haystack or an item of a list one |
| `@Find(rows, field, value)` | the first record whose `field` equals `value`, or null; an empty `field` matches the row itself |
| `@IndexOf(list, value)` | the index of the first match, `-1` when absent |
| `@Format(value, style="number"?, decimals?, currency="USD"?)` | formatted text; see below |
| `@Default(value, fallback)` | `fallback` when `value` is null, `""` or NaN, else `value` |
| `@Duration(seconds, format?)` | `42s`, `1m 35s`, `1h 02m`; `format: "clock"` gives `1:35` / `1:00:05` |
| `@MixColor(from, to, t)` | `#rrggbb` at fraction `t` (0–1) between two hex colours |

`@Format` styles: `number` (default, thousands separators), `currency`
(symbol before the number, `$-1,234` for a negative), `percent` (appends `%`
— **it does not multiply by 100**, so pass 18.5 to see `18.5%`), `compact`
(`1.2M`, `18.0K`), `bytes` (`2 KB`, `1.5 MB`), `ordinal` (`2nd`). `decimals`
defaults to 0 for number/percent/ordinal, 1 for compact/bytes, 2 for
currency. A three-letter currency code outside the built-in table paints as
the code plus a space (`XYZ 12.00`).

Worked example — four `@Format`/`@Plural`/`@Upper`/`@Truncate` calls in one
card:

```text
root = Card([a, b, c, d], "outline", 1, 2)
$n = 3
a = Text(@Format(1250000, "currency", 0) + " raised")
b = Text(@Plural($n, "backer") + " · " + @Upper(@Join(@Split("growth, trust, speed", ", "), " / ")))
c = Text(@Truncate("A headline that will not fit", 20))
d = Caption(@Format(0.1234, "percent", 1) + " conversion")
```

```text
╭──────────────────────────────────────────────────────────────────────────────╮
│  $1,250,000 raised                                                           │
│                                                                              │
│  3 backers · GROWTH / TRUST / SPEED                                          │
│                                                                              │
│  A headline that wil…                                                        │
│                                                                              │
│  0.1% conversion                                                             │
╰──────────────────────────────────────────────────────────────────────────────╯
```

`0.1%` is right for the rule above: the `percent` style appends the sign to a
number that is already a percentage. `@Percent(part, total)` does the ×100
when you start from a fraction, and the two compose:
`@Format(@Percent(123, 100000), "percent", 1)` is also `0.1%`.

### Math and money

| call | returns |
|---|---|
| `@Abs / @Floor / @Ceil / @Sqrt(value)` | number (or list). `@Sqrt` of a negative is null |
| `@Round(value, decimals=0)` | number (or list) |
| `@Pow(base, exponent)` | number |
| `@Clamp(value, min, max)` | `value` limited to the range |
| `@Percent(part, total)` | `part / total * 100` |
| `@Lerp(a, b, t)` | `a + (b - a) * t` |
| `@Change(current, previous)` | percent change from `previous`; null when `previous` is 0 |
| `@Log(value, base=e?)` | natural log, or log in `base`; null at `value <= 0` |
| `@Exp(value)` | `e ** value` |
| `@Median(values)` | middle value (mean of the two middles); a bare number comes back unchanged |
| `@Random(min, max, integers=false?)` | float in the range, or an integer when `integers` is true |
| `@Convert(value, from, to)` | unit conversion; null for incompatible dimensions or an unknown unit |
| `@Allocate(total, weights, decimals=2?)` | list of amounts proportioned by `weights` that sum *exactly* to `total` (largest remainders get the last cent) |
| `@Payment(principal, rate, periods)` | payment per period for `rate` percent per period; `rate` 0 gives `principal / periods` |

`@Convert` knows length (`mm cm m km in ft yd mi`), mass (`mg g kg oz lb st`),
volume (`ml l tsp tbsp floz cup pt qt gal`), speed (`m/s km/h mph kn`), area
(`m2 km2 ft2 ha acre`) and temperature (`c f k`).

Worked example:

```text
root = Col([head, table], 1)
head = Title("A $200,000 loan at 6% over 30 years", "md")
table = Table(["Metric", "Value"], [
  ["Monthly payment", @Format(@Payment(200000, 6, 360), "currency", 2)],
  ["Growth vs last year", @Format(@Change(1180, 1000), "percent", 1)],
  ["Fair split of 100", @Join(@Allocate(100, [2, 1, 1]), " / ")],
  ["26.2 miles", @Format(@Convert(26.2, "mi", "km"), "number", 1) + " km"]
])
```

```text
A $200,000 loan at 6% over 30 years

Metric               Value
───────────────────  ────────────
Monthly payment      $12,000.00
Growth vs last year  18.0%
Fair split of 100    50 / 25 / 25
26.2 miles           42.2 km
```

### Lists

| call | returns |
|---|---|
| `@Count(list)` / `@First` / `@Last` | length / first / last item. `@Count` of a non-list is null; `@First`/`@Last` of an empty list are null |
| `@Sum / @Avg / @Min / @Max(list)` | reduction over a list of numbers. `@Sum([])` is `0`; the other three of an empty (or non-numeric) list are null |
| `@Stats(numbers)` | `{count, min, max, mean, median, stdev}` (population stdev); anything that is not a list of numbers gives all-zero counters, never null |
| `@Append(list, value)` / `@Prepend(list, value)` | a new list with the value at the end / start |
| `@Remove(rows, field, value)` | rows whose `field` is not `value`; an empty `field` compares the row itself |
| `@RemoveAt(rows, index)` | a copy without that index (negative counts from the end) |
| `@Update(rows, field, value, setField, setValue)` | records: the row whose `field` equals `value` gets `setField: setValue` |
| `@Toggle(list, value)` | the list with `value` removed if present, appended if not |
| `@Take(list, count)` | up to `count` items; a negative count keeps the last `-count` |
| `@Slice(value, start, end?)` | list or string slice; end-exclusive |
| `@Unique(list)` | deduplicated, first-seen order |
| `@Reverse(list)` / `@Shuffle(list)` / `@Pick(list)` | reversed / shuffled copy / one random item |
| `@Flatten(list)` | one level of nesting removed |
| `@Chunk(list, size)` | lists of `size` items; null for `size <= 0` |
| `@Range(start, end, step=1?)` | numbers from `start` up to but **not including** `end` |

Worked example:

```text
root = Col([head, list, tail], 0)
$tags = ["beta", "alpha", "beta"]
head = Text("Unique, sorted:")
list = List(@Each(@Sort(@Unique($tags), ""), "t", t), "number")
tail = Text(@Count(@Unique($tags)) + " of " + @Count($tags) + " tags survive")
```

```text
Unique, sorted:
1. alpha
2. beta
2 of 3 tags survive
```

### Dates

Dates arrive as ISO strings (`"2026-03-04"`, `"2026-03-04T14:05:00"`) or as
epoch seconds; anything else is null in and null out.

| call | returns |
|---|---|
| `@Today()` / `@Now()` | today's ISO date / the current time as ISO seconds |
| `@FormatDate(value, style="date"?)` | text in that style — see below |
| `@AddDays(date, days)` / `@AddMonths(date, months)` | ISO date, or the ISO datetime with its clock kept when the input had one; `@AddMonths` clamps to the month's last day (`Jan 31 + 1` → `Feb 28`) |
| `@DaysBetween(start, end)` | whole days from start to end (negative when earlier) |
| `@MonthsBetween(start, end)` | whole calendar months between the two |
| `@StartOf(date, unit)` | ISO date of the start of that `week` (Monday), `month` or `year` |
| `@Weekday(date, style?)` | `Wednesday` / `Wed` (`"short"`) / ISO number 1–7 (`"number"`) |
| `@RelativeDate(date, from=@Today()?)` | `today`, `tomorrow`, `in 16 days`, `3 months ago`, `in 1 year` |

`@FormatDate` styles: `date` (`Mar 4, 2026`), `iso` (`2026-03-04`, or the
whole `2026-03-04T14:05:00` when the value carries a clock), `short` (`Mar 4`),
`long` (`Wednesday, March 4, 2026`), `weekday` (`Wed`), `month` (`Mar 2026`),
`time` and `datetime`.

Parsing keeps the clock: a timestamp stays a datetime through the whole
family, so `@FormatDate(@Now(), "time")` paints the current time. The clock
is the one written in the string — a space separator, an offset or a trailing
`Z` all parse, and an offset or `Z` is dropped rather than used to shift the
hours. A value dated only (`2026-03-04`) is midnight for `time`/`datetime`,
and `@Weekday`, `@DaysBetween`, `@MonthsBetween`, `@RelativeDate` and
`@StartOf` read its date half on purpose.

`@Today`, `@Now` and `@RelativeDate` (with no `from`) are the
nondeterministic set together with `@Random`, `@Shuffle` and `@Pick`: they
are never memoised, so they answer fresh on every render.

Worked example:

```text
root = Col([a, b, c, d], 0)
a = Text(@FormatDate("2026-03-04", "long"))
b = Text("ships " + @RelativeDate("2026-03-20", "2026-03-04"))
c = Text(@Weekday("2026-03-04") + ", " + @DaysBetween("2026-03-04", "2026-04-01") + " days left")
d = Text("opens " + @FormatDate("2026-03-04T14:05:00", "time") + ", " + @FormatDate(@AddDays("2026-03-04T14:05", 2), "datetime"))
```

```text
Wednesday, March 4, 2026
ships in 16 days
Wednesday, 28 days left
opens 2:05 PM, Mar 6, 2026 2:05 PM
```

### Aggregates and row shaping

These take a list of records and return another list — the shapes `Table`,
`Chart`, `List` and `@Each` consume — except the `…By` helpers, which collapse
one field to a single number. `agg` is one of `sum` (default), `avg`, `min`,
`max`, `count`.

| call | returns |
|---|---|
| `@GroupBy(rows, key, field?, agg="sum"?)` | `[{key, value}]` in first-seen key order |
| `@Pivot(rows, rowKey, colKey, field, agg="sum"?)` | one record per `rowKey`, holding one `colKey`-named column per distinct column value |
| `@Bucket(rows, dateField, unit, field?, agg="sum"?)` | `[{key: "YYYY-MM-DD", value}]` per `day`, `week` or `month`, with empty periods filled with `0` |
| `@Histogram(numbers, bins, min?, max?, format?)` | `[{key, value, label}]` per bin, `label` naming the range (`1–3.66667`); `format: "percent"` makes each value its share of the total |
| `@Sort(rows, field, direction?)` / `@SortBy(...)` | sorted copy; `direction: "desc"` for largest first; nulls sort last ascending, first descending |
| `@Filter(rows, field, op, value)` | rows where the field satisfies the comparison |
| `@Top(rows, field, count, direction?)` | the `count` largest by `field` (`"asc"` for smallest) |
| `@Between(rows, field, min?, max?)` | rows with the field inside the range (dates compare by day) |
| `@Cumulative(rows, field)` | running total per row; an empty field totals a list of numbers |
| `@MovingAvg(rows, field, window)` or `@MovingAvg(numbers, window)` | trailing mean over the window |
| `@SumBy / @AvgBy / @MinBy / @MaxBy(rows, field)` | one number, ignoring non-numeric cells |
| `@CountBy(rows, field)` | count of non-null cells |

`@Filter` operators: `>`, `<`, `>=`, `<=`, `==`, `!=` and `contains` (a
substring test between two strings). An operator it does not know makes the
call null.

Worked example:

```text
root = Col([head, table], 0)
rows = [{team: "core", amount: 120}, {team: "web", amount: 80}, {team: "core", amount: 40}]
head = Title("Spend by team", "lg")
table = Table(["Team", "Amount"], @Each(@GroupBy(rows, "team", "amount"), "g", [g.key, @Format(g.value, "currency", 0)]))
```

```text
Spend by team
Team  Amount
────  ──────
core  $160
web   $80
```

### Chart data

`Chart` is a component, not a function, but its `data` argument has a shape
the aggregate functions above produce: rows keyed by the `x` field with one
numeric series column per series name. `@GroupBy` feeds a bar/column chart,
`@Bucket` a line or area chart over time, `@Histogram` a distribution, and
`@Cumulative`/`@MovingAvg` a running or smoothed series. `Chart(type, data,
x, series?, format?, stacked?, height?)` takes `bar`/`column`, `line`/`area`,
`scatter`, `pie`/`donut`.

```text
root = Col([title, chart], 1)
rows = [{team: "core", amount: 120}, {team: "web", amount: 80}, {team: "core", amount: 40}]
title = Title("Spend by team", "md")
chart = Chart("bar", @GroupBy(rows, "team", "amount"), "key", ["value"], "currency")
```

```text
Spend by team

core ██████████████████████████████████████████████████████████████████████ 160
web  ███████████████████████████████████ 80
```

Every example on this page is the actual output of `genui.render(source, 80)`
with the SGR sequences stripped, run against this checkout.

## Errors and the blank page

Two lists and one row are the whole diagnostics surface:

- `GenUI.errors` — the *parse* problems of the source right now, as
  `line N: message`. A statement that does not parse is skipped, and the
  statements around it still paint.
- `GenUI.last_errors` — what the most recent `render` could not make sense
  of: the parse problems first, then evaluation ones (`undefined reference:
  b`, `unknown function: @Nope`, `unknown component: Foo`, `unknown argument
  ... for component X`), sorted. This is a host's completion signal.
- The `⚠ genui: <reason>` row — painted only when a **finished**
  (`streaming=False`) page produces no rows at all, so a host that ignores
  both lists does not show a blank block instead of an answer. A page can be
  blank with an empty `last_errors` too; then the row says `root rendered
  nothing`.

During streaming an incomplete or broken page stays blank on purpose — a
definition has not arrived yet, so there is nothing wrong to report yet:

```python
ui = genui.GenUI()
ui.feed('root = Col([a], 0\na = Text("x")')
ui.render(60, streaming=True)  # [] — mid-stream, nothing to admit yet
ui.render(60, interactive=True)  # ['⚠ genui: line 1: unexpected end of statement']
ui.errors  # ['line 1: unexpected end of statement']
```

None of this raises. An unfinished answer must always paint something.

## Fetching data

The renderer never touches the network. `@Fetch(source, $target)` asks the
*host* for data by name, and the host answers through `GenUI`:

```text
root = Col([q, load])
$rows = []
$loaded = false
q = Query("commits", Text("loading..."),
  $loaded ? Table(["sha"], @Each($rows, "c", [c.sha])) : Text("idle"))
load = Button("Load", Action([@Set($loaded, true), @Fetch("commits", $rows)]))
```

```text
idle

 Load 
```

Before anything is answered the page shows the fallback; pressing **Load**
queues the fetch, and `Query` paints `loading...` until the host replies.

```python
for action in ui.drain_actions():
    if action["kind"] == "fetch":
        source = action["text"]
        try:
            ui.resolve_fetch(source, lookup(source))  # writes into the $target
        except Exception as exc:
            ui.fail_fetch(source, str(exc))  # Query paints the reason
```

- `@Fetch(source, $target)` — source is a name the host understands; the
  answer is written into `$target` (omit it to just ask). A second fetch of a
  source still in flight is dropped.
- `Query(source, loading?, fallback?)` — while pending it paints `loading`
  (or `↻ source…`), otherwise `fallback`, with the failure as a `⚠` caption.
- `fetch_pending` — what the host still owes; `fetch_status(source)` —
  `"pending"`, an error message, or empty once a value landed.

## Multi-step wizards

`Steps($current, [Step(title, children?, description?), ...])` turns a
long form into a checklist: `●` for done, `▸` for the current step, `○` for
upcoming, and only the current step paints its `children`. `$current` is
1-based (`0` and `null` mean the first step).

```text
root = Col([wizard, nav])
$step = 1
wizard = Steps($step, [
  Step("Name", [Input($name, "Your name")], "Shown on the workspace"),
  Step("Plan", [SegmentedControl($plan, ["Solo", "Team"])], "Who joins")
])
nav = Row([
  Button("Back", @Set($step, @Clamp($step - 1, 1, 2)), "ghost"),
  Button("Next", @Set($step, @Clamp($step + 1, 1, 2)), "solid", "primary")
], 2, "center", "between")
$name = ""
$plan = "Solo"
```

```text
Step 1 of 2
▸ 1. Name
   Shown on the workspace
   Your name
   …
○ 2. Plan
   Who joins

 Back                                                                  Next 
```

Back, Next and a step dot are ordinary widgets and `@Set` actions, so a
wizard needs no runtime support beyond `Steps` itself.

## API

| Symbol | Purpose |
|---|---|
| `GenUI(source="")` | One program under construction (see below). |
| `render(source, cols, *, streaming=False)` | Stateless one-shot paint. |
| `parse_mouse_event(event)` | `mouse:wheelup:10:5` → `("wheelup", row, col)` 0-based, or `None`. Handles modifier prefixes, double/triple-click chains (as their base press) and `hover`. |
| `extract_segments(text)` | Split a markdown reply into `Segment("text" \| "genui", text, closed)` around ```` ```genui ```` fences; an unclosed final fence is still streaming. |
| `system_prompt(*, extra_rules=None)` | Full-program prompt (the model's whole reply is one program). Also shipped as a copy-paste file: [genui-prompt.md](genui-prompt.md). |
| `fence_prompt()` | Snippet for hosts that let the model mix prose with ```` ```genui ```` blocks. |
| `Segment` | Frozen dataclass: `kind`, `text`, `closed`. |
| `validate(source)` | Static checks: `[{"line", "message", "hint"}]` for parse errors, unreachable definitions, non-literal `$variable` defaults, unknown components/functions and editable widgets missing a `$binding`. Never evaluates. |

### `GenUI`

Plain state, host owns the loop — the same contract as `Menu`/`Composer`:

```python
ui = genui.GenUI()
ui.feed(chunk)  # per streamed token chunk
rows = ui.render(width, streaming=True)  # display-only while streaming

# stream ended:
rows = ui.render(width, interactive=True)
while ui.handle_key(key):  # Tab/shift+tab cycle focus
    rows = ui.render(width, interactive=True)
    for action in ui.drain_actions():  # "@ToAssistant" / "copy" / "open_url"
        ...
```

- `is_complete` — parses with no skipped lines and every reference resolves.
- `errors` — skipped (half-written) lines, `line N: ...`. Empty when complete.
- `state` — the `$variables`, readable/writable by the host if it must.
- `focusables` — widgets registered by the most recent `render`, in order.
- `handle_key(key)` — one `ctx.term.keys` event; returns `True` if consumed. Arrows operate the focused widget (slider/stepper/rating step, choice selection, multiselect cursor), Tab cycles focusables, typing edits a focused `Input`/`TextArea` with a real cursor (`left`/`right`/`home`/`end`/`delete`/`ctrl+u`, `paste:<text>`), `enter` inserts a newline in a `TextArea` and cycles on an `Input`, `ctrl+z` undoes the last state change, Enter/Space activates. Unfocused keys return `False` so the host's composer keeps them.
- `activate()` — run the focused widget's action.
- `handle_mouse(action, row, col)` — one mouse report in the rendered
  frame's coordinates (see `parse_mouse_event`): clicking focuses and
  applies the widget under the cell (sliders take their value from the
  column and drag while held, segmented/radio/select pick the clicked
  option, buttons/pressable/checkbox activate, inputs focus), `move`
  hovers (and drags a held slider), wheel steps the widget under the
  pointer. Returns whether the widget consumed it.
- `drain_actions()` — `[{"kind", "text", "context"}]` in order. Kinds: `assistant`, `copy`, `open_url`, `reveal`, `export` (context is the filename), `prefill`, `ask`, `fetch` (context is `{"into": binding}` — see [Fetching data](#fetching-data)). `copy` is also written to the terminal clipboard immediately; the rest are the host's to act on.
- `fetch_pending` — `{source: binding}` for every `@Fetch` the host has not answered yet.
- `resolve_fetch(source, value)` / `fail_fetch(source, message)` — hand a source's answer back, or make its failure visible on the page.
- `notice` / `clear_notice()` — a short status message set by the last action (`✓ Copied to clipboard`, `↓ Exported out.csv`, …), painted as the last row while set.
- `undo()` — restore state from before the last change (kept for the last 50 changes).
- `save_state()` / `load_state(state)` — deep-copy the `$state` snapshot for persistence and restore it later.
- `reset_state()` — restore every `$variable` to its declared default (what `@Reset` does per-variable).

## Terminal adaptations (vs. the web reference)

| Web | Terminal here |
|---|---|
| Mouse click / hover | Keyboard focus ring (`▸`), `Tab`/`Shift-Tab`, arrows, Space/Enter, typing |
| Pixels, CSS flex | Terminal cells via `ansi` widths; `Row` scales/truncates, `wrap` packs lines |
| `Map` (MapLibre) | Numbered place list with coordinates + `A → B` route line |
| `SearchImage` / `Image` | `[image: subject]` placeholder (no network fetches from a renderer) |
| `Chart` (canvas) | ASCII bars grouped by series (stacked bars with `stacked: true`), sparklines for line/area and a multi-row `height` plot, `*` scatter grid, stacked proportion bar + legend for pie/donut |
| `ProgressBar` / `Gauge` / `Stat` / `Heatmap` | Block progress bar, marker dial, label+value+delta, shaded intensity grid |
| `Diff` / `Log` / `Tree` / `Callout` | Unified diff colors, level-colored log lines, box-drawing tree, colored side-bar callout |
| `Tabs` / `Accordion` / `Toggle` / `NumberStepper` / `Rating` / `MultiSelect` / `CopyButton` / `Form` | Interactive widgets driven by `$bindings` and actions, with keyboard and mouse |
| `Steps` / `Step` | Multi-step wizard: one tracked number, a checklist row per step, the current step's children inline |
| `Query` (web: `fetch` + suspense) | A host-answered block: loading row, the fetched value, or the error |
| `Svg` / `HtmlView` / `YouTube` | Caption / text stub — contents the terminal cannot honestly run are labelled, not executed |
| `Carousel` / `Popover` / `Flashcard` | Flattened to their content (no scroll-snap, hover or flip) |
| Empty coloured `Box` (progress bar) | One row of `█` at the requested width |
| `height: 64` (px) | At most 12 rows (~16px per row), never a screenful of blanks |

Unsupported components/functions degrade to their first content argument
and are recorded, never raised — a finished answer must always paint.

## Package layout

`ctx.term.genui` is a package with one module per stage of the pipeline, so a
change lands in one file and a stack trace names the stage:

| Module | Owns |
|---|---|
| `parser.py` | Source text → `_Program` of expression nodes: tokenizer, recursive-descent parser, the per-line cache and `_TailLine` (incremental tokenizing of the line a stream is still growing). |
| `analysis.py` | AST walks: which `$variables` / definitions a node reads, and whether it calls a nondeterministic `@function`. Cached per parse node. |
| `values.py` | `_Binding` (a live `$variable` argument), coercions (`_str`, `_is_number`, `_num`, dates) and node accessors (`_arg`, `_kids_of`, `_is_comp`). |
| `functions.py` | The `@function` catalog `_FUNCTIONS`, `_NONDET_FUNCS`, and the scalar/text/date/list functions. |
| `aggregate.py` | The row-shaping `@functions`: `@GroupBy`, `@Pivot`, `@Bucket`, `@Histogram`, `@Stats`, `@Sort`, `@Filter`, `@Top`, `@Between`, `@Cumulative`, `@MovingAvg`. |
| `evaluator.py` | `_Evaluator` (expression evaluation against `$state`) and `_EvalMemo` (per-definition values kept across renders until an input moves). Actions evaluate to `_ActionStep`, never run here. |
| `widgets.py` | `_Ctx` (one paint pass: width, focus, origins, collected focusables) and `_Focusable` (a widget's hit region, binding, track/segment geometry). |
| `style.py` | Icon glyphs and `Color` → SGR resolution. |
| `layout.py` | Memoized text projections (`_plain`, `_wrap_styled`, `_natural_width`) and `Col`/`Row` placement (`_col_rows`, `_row_rows`, `_zip_row`). |
| `charts.py` | `Table` and `Chart` (bar/column, line/area spark, scatter, pie/donut). |
| `renderer.py` | `_Renderer.component`: the component catalog dispatch; turns an evaluated tree into styled rows and registers widgets with `_Ctx`. |
| `runtime.py` | `GenUI` (streaming, render cache, keys, mouse, actions), `parse_mouse_event`, `render`. |
| `segments.py` | `Segment`, `extract_segments` (fenced ```` ```genui ```` blocks in a reply). |
| `prompt.py` | `_SIGNATURES` and the prompts generated from it (`system_prompt`, `fence_prompt`). |
| `params.py` | Argument names for named-argument calls, resolved into positional slots before evaluation. |
| `validate.py` | `validate(source)` static checks and author hints. |
| `__main__.py` | `python -m ctx.term.genui file.genui [--cols N] [--check]` preview/check CLI. |

Where to look when something is wrong:

- **A component renders wrong** → `renderer.py`; its data (table/chart) → `charts.py`.
- **A `@function` returns null or the wrong number** → `functions.py` or `aggregate.py`.
- **A value is stale after state changes** → `evaluator.py` (`_EvalMemo._dirty`).
- **A frame is slow** → `parser.py` (`_TailLine`, `_parse_program`), the
  evaluator memo, or the projection caches in `layout.py`.
- **Text wrapping/measurement is slow** → `layout.py` and `ansi.width`.

## CLI

```bash
uv run python -m ctx.term.genui reply.genui --cols 80   # render finished rows
uv run python -m ctx.term.genui reply.genui --check      # validate, exit 1 on problems
cat reply.genui | uv run python -m ctx.term.genui        # read stdin
```

## Host integration

`ctx-term` stays product-neutral, and the `ctx` agent wires genui in as an
opt-in: set `ui.genui: true` in the config to add `fence_prompt()` to the
system prompt. Finished replies with fenced ```` ```genui ```` blocks render
those programs instead of code panels; `ctrl+t` focuses and cycles the
interactive programs in the transcript, routing keys and mouse reports to
`GenUI` until `esc` (or a new run) leaves focus. `@ToAssistant` submits the
next turn, `@Export` writes inside the working directory, `@OpenUrl` opens the
link, `@Prefill`/`@Ask` fill the composer. A different host wires the same
three pieces:

1. **Prompt**: add `system_prompt()` (whole-reply mode) or
   `fence_prompt()` (mixed prose + ```` ```genui ```` blocks) to the
   agent's instructions, gated by a setting so plain chat stays plain.
2. **Block**: split the streamed reply with `extract_segments`; render
   prose as markdown as before and each program through a persistent
   `GenUI` fed only the newly streamed suffix, so `$state` survives
   across frames and key/mouse presses.
3. **Keys/mouse**: pick a focus gesture that does not steal the composer
   (e.g. a toggle key onto the latest finished interactive answer);
   while focused, route keys to `handle_key` and mouse reports (via
   `parse_mouse_event`) to `handle_mouse` first, let unconsumed input
   fall through to the composer, and turn drained actions into effects:
   `@ToAssistant` submits the next turn, `@CopyToClipboard` notices,
   `@OpenUrl` opens the browser. Starting a new run should exit focus.

## Demo

`examples/genui_demo.py` streams a built-in reply (prose + a savings
calculator exercising every interactive widget: sliders, segmented
control, radio group, select, checkbox, text input, pressable card, icon
and regular buttons, chart and table) character by character in a real
terminal, then hands you the mouse and keys — click/drag/wheel widgets,
hover highlights, wheel or PgUp/PgDn scrolls — no model or API key involved:

```bash
uv run python packages/term/examples/genui_demo.py            # live, interactive
uv run python packages/term/examples/genui_demo.py --static 80  # finished frame only
uv run python packages/term/examples/genui_demo.py --speed 3 --source reply.txt
```
