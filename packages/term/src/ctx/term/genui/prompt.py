"""The prompts that teach a model genui-lang.

``system_prompt`` is for hosts whose whole reply is one program;
``fence_prompt`` is the snippet for mixing prose with ```` ```genui ````
blocks. Both are generated from ``_SIGNATURES`` -- the component catalog kept
next to the renderer -- so the prompt and the implementation cannot drift
silently."""

from __future__ import annotations

# Component signatures the terminal prompt advertises. Kept next to the
# renderer so the prompt and the implementation cannot drift silently: a
# name listed here must be handled in ``_Renderer.component``.
_SIGNATURES = [
    ('Col(children: Node[], gap?: number, align?: "start" | "center" | "end" | "stretch")'),
    (
        'Row(children: Node[], gap?: number, align?: "start" | "center" | "end" | '
        '"stretch", justify?: "start" | "center" | "end" | "between", wrap?: boolean)'
    ),
    (
        'Box(children?: Node[], direction?: "row" | "col", gap?: number, padding?: '
        "number, background?: Color, radius?: Radius, border?: boolean, width?: Length, "
        "height?: Length)"
    ),
    "Grid(children: Node[], columns?: number, minChildWidth?: number, gap?: number)",
    ('Card(children: Node[], variant?: "outline" | "soft", gap?: number, padding?: number)'),
    "Divider()",
    "Spacer()",
    ('Title(text: string, size?: "sm" | "md" | "lg" | "xl" | "2xl" | "3xl", color?: Color)'),
    (
        'Text(text: string | Node[], size?: "xs" | "sm" | "md" | "lg", color?: Color, '
        'weight?: "normal" | "medium" | "semibold", italic?: boolean, lineThrough?: '
        "boolean, tabularNums?: boolean, maxLines?: number)"
    ),
    "Caption(text: string, color?: Color)",
    "Label(text: string)",
    (
        'Badge(text: string, color?: "neutral" | "info" | "success" | "warning" | '
        '"danger" | "purple" | "pink", icon?: string)'
    ),
    "Link(text: string, url: string)",
    (
        'List(items: (string | ListItem)[], marker?: "bullet" | "number" | "none", '
        "timeline?: boolean)"
    ),
    ("ListItem(title: string, description?: string, marker?: string, children?: Node[])"),
    "Markdown(text: string)",
    "Quote(text: string, cite?: string)",
    "Code(code: string, language?: string)",
    "Math(tex: string, inline?: boolean)",
    (
        'Button(label: string, action?: ActionExpression, variant?: "solid" | "outline" | '
        '"soft" | "ghost", color?: "primary" | "danger" | "success", size?: "sm" | "md" | '
        '"lg", icon?: string, disabled?: boolean, block?: boolean)'
    ),
    (
        "IconButton(icon: string, action?: ActionExpression, label?: string, variant?: "
        '"outline" | "ghost" | "solid")'
    ),
    (
        "Pressable(children: Node[], action?: ActionExpression, selected?: boolean, "
        "padding?: number, background?: Color, radius?: Radius)"
    ),
    (
        'Input(value: $binding<string | number>, label?: string, type?: "text" | '
        '"number", placeholder?: string)'
    ),
    "TextArea(value: $binding<string>, label?: string, placeholder?: string, rows?: number)",
    (
        "Select(value: $binding<string>, options: (string | {value: string, label: "
        "string})[], label?: string, placeholder?: string)"
    ),
    (
        "SegmentedControl(value: $binding<string>, options: (string | {value: string, "
        "label: string})[], block?: boolean)"
    ),
    (
        "Slider(value: $binding<number>, min: number, max: number, step?: number, label?: "
        "string, unit?: string)"
    ),
    "Checkbox(checked: $binding<boolean>, label: string, lineThrough?: boolean)",
    "Toggle(checked: $binding<boolean>, label: string)",
    (
        "NumberStepper(value: $binding<number>, min?: number, max?: number, step?: number, "
        "label?: string, unit?: string)"
    ),
    "Rating(value: $binding<number>, max?: number, label?: string)",
    (
        "MultiSelect(value: $binding<string[]>, options: (string | {value: string, label: "
        "string, description?: string})[], label?: string)"
    ),
    (
        "RadioGroup(value: $binding<string>, options: (string | {value: string, label: "
        'string, description?: string})[], label?: string, variant?: "list" | "pills" | '
        '"cards")'
    ),
    "DatePicker(value: $binding<string>, label?: string, min?: string, max?: string)",
    "Form(children: Node[], action?: ActionExpression, submitLabel?: string)",
    (
        "Tabs(value: $binding<string>, tabs: {label: string, value?: string, content?: "
        "Node}[], label?: string)"
    ),
    "Accordion(open: $binding<boolean>, title: string, children?: Node[])",
    (
        'Callout(kind?: "info" | "success" | "warning" | "danger", title?: string, '
        "children?: Node[])"
    ),
    "Table(columns: string[], rows: any[][])",
    (
        'Chart(type: "bar" | "column" | "line" | "area" | "pie" | "donut" | "scatter", '
        "data: Record<string, string | number>[], x?: string, series?: string[], format?: "
        '"number" | "percent", stacked?: boolean, height?: number)'
    ),
    (
        "ProgressBar(value: number, max?: number, label?: string, showPercent?: boolean, "
        "color?: Color)"
    ),
    "Stat(label: string, value: string | number, delta?: number, hint?: string)",
    "Gauge(value: number, max?: number, label?: string, unit?: string)",
    "Heatmap(rows: string[], columns: string[], values: number[][], color?: Color)",
    "Diff(old: string, new: string, oldLabel?: string, newLabel?: string)",
    "Log(lines: (string | {text: string, level?: string})[], maxLines?: number)",
    "Tree(children: (string | TreeItem)[], expanded?: boolean)",
    "TreeItem(label: string, children?: (string | TreeItem)[])",
    ('CopyButton(text: string, label?: string, variant?: "solid" | "outline" | "soft" | "ghost")'),
    "Timer(seconds: number, label?: string)",
    "Celebration(show?: boolean)",
    "Flashcard(front: Node, back: Node)",
    "Carousel(children: Node[])",
    "Popover(trigger: Node, content: Node)",
    "Map(markers: MapMarker[], showRoute?: boolean)",
    "MapMarker(label: string, lat: number, lng: number)",
    "Svg(children?: Node[], viewBox?: string, label?: string)",
    "Image(src: string, alt?: string)",
    "YouTube(videoId: string, title?: string)",
    "Query(query: string, loading?: Node, fallback?: Node)",
    "Steps(value: $binding<number>, steps: Step[])",
    "Step(title: string, children?: Node[], description?: string)",
    'Icon(name: string, size?: "sm" | "md" | "lg", color?: Color)',
]


_EXAMPLE = (
    "root = Card([title, stepper, list, copy])\n$guests = 4\n$got = []\ntitle = "
    'Title("Pasta night for " + @Plural($guests, "guest"), "lg")\nstepper = '
    'Row([IconButton("minus", @Set($guests, @Clamp($guests - 1, 1, 20)), "Fewer"), '
    'Text($guests + "", "lg", null, "semibold"), IconButton("plus", @Set($guests, '
    '@Clamp($guests + 1, 1, 20)), "More")], 3)\nlines = @Each(base, "i", {name: '
    'i.name, qty: @Round(i.qty * $guests / 4) + i.unit})\nlist = Col(@Each(lines, "l", '
    'Pressable([Row([Text(@Includes($got, l.name) ? "[x] " : "[ ] ", "sm"), '
    'Text(l.qty + " " + l.name, "sm", null, null, false, @Includes($got, l.name))], '
    "2)], @Set($got, @Toggle($got, l.name)), @Includes($got, l.name), 2)), 1)\ncopy = "
    'Button("Copy list", @CopyToClipboard(@Join(@Each(lines, "l", "- " + l.amount), '
    '"\\n")), "outline", null, "sm", "copy")\nbase = [{name: "spaghetti", qty: 400, '
    'unit: " g"}, {name: "tomatoes", qty: 6, unit: ""}, {name: "parmesan", qty: 80, '
    'unit: " g"}]'
)


_RULES = [
    (
        "Answer with a working tool whenever the request involves numbers, choices, lists "
        "or steps: keep inputs and lists in $variables, compute everything shown from "
        "them with expressions and @functions, and change them with @Set. The page must "
        "work on its own, without another message."
    ),
    (
        "The display is a terminal about 80 cells wide: keep Rows to a few short items, "
        "Tables to a few columns, and never rely on pixel sizes, images, maps, video, "
        "hover or scrolling. There are no photos in a terminal; describe, list or chart "
        "instead."
    ),
    (
        "Write root first, then $variable declarations, then component definitions; data "
        "literals may come last (references resolve either way, and this order streams "
        "best)."
    ),
    (
        "Every variable except root must be reachable from root, and every $binding must "
        "appear in an input. $variable defaults are literals, never expressions or "
        "@calls."
    ),
    (
        "Use @ToAssistant only for what the page cannot compute, with a short "
        "first-person message. Never use @Each's loop variable outside its template "
        "expression."
    ),
    (
        "Format money, percentages and big numbers with @Format, counts with @Plural; "
        "read numeric inputs through @Default and @Clamp so empty or zero cannot divide "
        "by zero."
    ),
    (
        "A plain knowledge question gets a plain Markdown/Text answer; add a Chart, Table "
        "or tool only where it beats prose."
    ),
    (
        "For a multi-step flow, keep `$step` as a number and render `Steps($step, "
        "[Step(...), ...])`, with Previous/Next Buttons using @Set($step, $step - 1) and "
        "@Set($step, $step + 1); the current step shows its own children."
    ),
    (
        "Never invent fetched data. Ask for it with a Button and @Fetch(source, "
        "$rows), show progress with Query(source, loading, fallback), and let the page "
        "read $rows once the host answers."
    ),
]


def system_prompt(*, extra_rules: list[str] | None = None) -> str:
    """The full-program prompt: the model's entire reply is one program.

    Hosts that prefer prose with an occasional UI block should send
    :func:`fence_prompt` instead and extract programs with
    :func:`extract_segments`.
    """
    rules = "\n".join(f"- {rule}" for rule in [*(extra_rules or []), *_RULES])
    return (
        "You are an AI assistant that responds using genui-lang, a declarative "
        "terminal UI language. Your ENTIRE response must be valid genui-lang "
        "code: one assignment per line, `root` first, no markdown, no explanations.\n\n"
        + _SYNTAX
        + _catalog_text()
        + f"## Rules\n{rules}\n\n"
        + f"## Example\n{_EXAMPLE}\n"
    )


_SYNTAX = (
    "Syntax: `name = Expression` per statement; an expression may span several "
    "lines while a bracket is open. Expressions are strings, numbers, booleans, "
    "null, arrays, objects or component calls; arguments may be positional or "
    "named (`Slider(value: $n, min: 1, max: 10)`). `$name = literal` declares "
    "mutable state; operators + - * / % == != > < >= <= && || ! and "
    "`cond ? a : b`; dot access extracts a field from every row of a list. "
    "`//` starts a comment.\n\n"
)


_FUNCTIONS_TEXT = (
    "## Functions\n"
    "Use only @-functions: @Count @First @Last @Sum @Avg @Min @Max @Abs @Floor "
    "@Ceil @Round @Pow @Sqrt @Median @Log @Exp @Clamp @Percent @Lerp @Format "
    "@Plural @Pad @Upper @Lower @Trim @Capitalize @Truncate @StartsWith "
    "@EndsWith @Join @Split @Replace @Duration @Default @Each @Range @Append "
    "@Prepend @Concat @Remove @RemoveAt @Update @Toggle @Includes @Find "
    "@IndexOf @Take @Slice @Unique @Reverse @Shuffle @Pick @Flatten @Chunk "
    "@Random @Allocate @Payment @Convert @MixColor @Now @Today @FormatDate "
    "@AddDays @AddMonths @DaysBetween @MonthsBetween @StartOf @RelativeDate "
    "@Weekday @GroupBy @Pivot @Top @Between @Bucket @Cumulative @MovingAvg "
    "@Change @Histogram @Stats @Sort @SortBy @Filter @SumBy @AvgBy @CountBy "
    "@MinBy @MaxBy. @Format styles: number, percent, currency, compact, bytes, "
    "ordinal. A bad argument makes a call evaluate to null.\n\n"
)


_ACTIONS_TEXT = (
    "## Actions\n"
    "Button actions: @Set($var, value), @Reset($vars...), "
    "@ToAssistant(message, context?), @CopyToClipboard(text), @OpenUrl(url), "
    "@Reveal(path), @Export(text, filename), @Prefill(text), @Ask(text), "
    "@Fetch(source, $target); several steps go in Action([@Set(...), @Set(...)]). "
    "A Button with no action sends its label to the assistant. @Fetch asks the "
    "host for data by name and writes the answer into `$target`; the host "
    "answers with ``GenUI.resolve_fetch(source, value)`` or "
    "``GenUI.fail_fetch(source, message)``, and a ``Query(source, loading, "
    "fallback)`` shows the wait and the error.\n\n"
)


def _catalog_text() -> str:
    signatures = "\n".join(f"- {line}" for line in _SIGNATURES)
    return (
        f"## Components (positional arguments only)\n{signatures}\n\n"
        + _FUNCTIONS_TEXT
        + _ACTIONS_TEXT
    )


def fence_prompt() -> str:
    """The snippet for hosts that let the model mix prose and UI blocks.

    The model writes normal markdown and, when a visual or interactive
    answer beats prose, a fenced block tagged ``genui`` whose body is one
    program in the language :func:`system_prompt` describes.
    """
    rules = "\n".join(
        f"- {rule}"
        for rule in [
            "Use a genui block only when a visual or interactive answer clearly "
            "beats prose or code; otherwise answer normally (prose, code, tables).",
            *_RULES[1:],
        ]
    )
    return (
        "When an answer would work better as a table, chart, calculator, "
        "checklist or other interactive tool than as prose, you may also "
        "emit ONE fenced block tagged ```genui containing a single "
        "genui-lang program. Keep prose outside the fence and the program "
        "the only thing inside it. The full genui-lang reference follows.\n\n"
        + _SYNTAX
        + _catalog_text()
        + f"## Rules\n{rules}\n\n"
        + f"## Example (the program inside the fence)\n{_EXAMPLE}\n"
    )
