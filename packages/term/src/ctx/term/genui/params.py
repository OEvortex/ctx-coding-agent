"""Argument names for components and functions.

The language accepts positional arguments (the prompt's canonical form) and
named ones (``Slider(value: $n, min: 1, max: 10)``). The parser keeps named
arguments tagged, and the evaluator reorders them into the positional slots
this table declares before the renderer or a ``@function`` ever sees them."""

from __future__ import annotations

#: Component name -> argument names in positional order, matching
#: ``prompt._SIGNATURES``.
_COMPONENT_PARAMS: dict[str, tuple[str, ...]] = {
    "Col": ("children", "gap", "align"),
    "Row": ("children", "gap", "align", "justify", "wrap"),
    "Box": (
        "children",
        "direction",
        "gap",
        "padding",
        "background",
        "radius",
        "border",
        "width",
        "height",
    ),
    "Grid": ("children", "columns", "minChildWidth", "gap"),
    "Card": ("children", "variant", "gap", "padding"),
    "Divider": (),
    "Spacer": (),
    "Title": ("text", "size", "color"),
    "Text": (
        "text",
        "size",
        "color",
        "weight",
        "italic",
        "lineThrough",
        "tabularNums",
        "maxLines",
    ),
    "Caption": ("text", "color"),
    "Label": ("text",),
    "Badge": ("text", "color", "icon"),
    "Link": ("text", "url"),
    "List": ("items", "marker", "timeline"),
    "ListItem": ("title", "description", "marker", "children"),
    "Markdown": ("text",),
    "Quote": ("text", "cite"),
    "Code": ("code", "language"),
    "Math": ("tex", "inline"),
    "Button": ("label", "action", "variant", "color", "size", "icon", "disabled", "block"),
    "IconButton": ("icon", "action", "label", "variant"),
    "Pressable": ("children", "action", "selected", "padding", "background", "radius"),
    "Input": ("value", "label", "type", "placeholder"),
    "TextArea": ("value", "label", "placeholder", "rows"),
    "Select": ("value", "options", "label", "placeholder"),
    "SegmentedControl": ("value", "options", "block"),
    "Slider": ("value", "min", "max", "step", "label", "unit"),
    "Checkbox": ("checked", "label", "lineThrough"),
    "Toggle": ("checked", "label"),
    "RadioGroup": ("value", "options", "label", "variant"),
    "NumberStepper": ("value", "min", "max", "step", "label", "unit"),
    "Rating": ("value", "max", "label"),
    "MultiSelect": ("value", "options", "label"),
    "DatePicker": ("value", "label", "min", "max"),
    "Form": ("children", "action", "submitLabel"),
    "Tabs": ("value", "tabs", "label"),
    "Accordion": ("open", "title", "children"),
    "Callout": ("kind", "title", "children"),
    "Diff": ("old", "new", "oldLabel", "newLabel"),
    "Log": ("lines", "maxLines"),
    "Tree": ("children", "expanded"),
    "TreeItem": ("label", "children"),
    "Gauge": ("value", "max", "label", "unit"),
    "ProgressBar": ("value", "max", "label", "showPercent", "color"),
    "Stat": ("label", "value", "delta", "hint"),
    "Heatmap": ("rows", "columns", "values", "color"),
    "CopyButton": ("text", "label", "variant"),
    "Timer": ("seconds", "label"),
    "Celebration": ("show",),
    "Flashcard": ("front", "back"),
    "Carousel": ("children",),
    "Popover": ("trigger", "content"),
    "Map": ("markers", "showRoute"),
    "MapMarker": ("label", "lat", "lng"),
    "Svg": ("children", "viewBox", "label"),
    "G": ("children",),
    "Circle": ("cx", "cy", "r", "fill", "stroke"),
    "Ellipse": ("cx", "cy", "rx", "ry", "fill", "stroke"),
    "Rect": ("x", "y", "width", "height", "fill", "stroke"),
    "Line": ("x1", "y1", "x2", "y2", "stroke"),
    "Path": ("d", "fill", "stroke"),
    "Polyline": ("points", "stroke"),
    "Polygon": ("points", "fill", "stroke"),
    "SvgText": ("text", "x", "y"),
    "Image": ("src", "alt"),
    "YouTube": ("videoId", "title"),
    "Table": ("columns", "rows"),
    "Chart": ("type", "data", "x", "series", "format", "stacked", "height"),
    "Icon": ("name", "size", "color"),
    "Query": ("query", "loading", "fallback"),
    "Action": ("steps",),
    "Steps": ("value", "steps"),
    "Step": ("title", "children", "description"),
}

#: Function name -> argument names, for the functions models most often call
#: with several same-typed arguments. Functions not listed keep working
#: positionally; a named call to one of them is left as-is and evaluates to
#: null rather than silently misordering.
_FUNCTION_PARAMS: dict[str, tuple[str, ...]] = {
    "Format": ("value", "style", "decimals", "currency"),
    "Plural": ("count", "singular", "plural"),
    "FormatDate": ("value", "style"),
    "Pad": ("value", "width", "fill"),
    "Join": ("items", "separator", "field"),
    "Split": ("text", "separator"),
    "Replace": ("text", "old", "new"),
    "Round": ("value", "decimals"),
    "Clamp": ("value", "min", "max"),
    "Pow": ("base", "exponent"),
    "Lerp": ("a", "b", "t"),
    "Percent": ("part", "total"),
    "Random": ("min", "max", "integers"),
    "Default": ("value", "fallback"),
    "Allocate": ("total", "weights", "decimals"),
    "Payment": ("principal", "rate", "periods"),
    "Convert": ("value", "from", "to"),
    "AddDays": ("date", "days"),
    "AddMonths": ("date", "months"),
    "DaysBetween": ("start", "end"),
    "MonthsBetween": ("start", "end"),
    "StartOf": ("date", "unit"),
    "Duration": ("seconds", "format"),
    "Range": ("start", "end", "step"),
    "Remove": ("rows", "field", "value"),
    "RemoveAt": ("rows", "index"),
    "Update": ("rows", "field", "value", "setField", "setValue"),
    "Find": ("rows", "field", "value"),
    "Includes": ("haystack", "needle"),
    "IndexOf": ("list", "value"),
    "Take": ("list", "count"),
    "Slice": ("value", "start", "end"),
    "Chunk": ("list", "size"),
    "Each": ("list", "var", "template"),
    "Change": ("current", "previous"),
    "GroupBy": ("rows", "key", "field", "agg"),
    "Pivot": ("rows", "rowKey", "colKey", "field", "agg"),
    "Bucket": ("rows", "dateField", "unit", "field", "agg"),
    "Histogram": ("numbers", "bins", "min", "max", "format"),
    "Stats": ("numbers",),
    "Sort": ("rows", "field", "direction"),
    "SortBy": ("rows", "field", "direction"),
    "Filter": ("rows", "field", "op", "value"),
    "Top": ("rows", "field", "count", "direction"),
    "Between": ("rows", "field", "min", "max"),
    "Cumulative": ("rows", "field"),
    "MovingAvg": ("list", "window"),
    "SumBy": ("rows", "field"),
    "AvgBy": ("rows", "field"),
    "CountBy": ("rows", "field"),
    "MinBy": ("rows", "field"),
    "MaxBy": ("rows", "field"),
    "Median": ("values",),
    "Log": ("value", "base"),
    "Truncate": ("text", "length", "suffix"),
    "StartsWith": ("text", "prefix"),
    "EndsWith": ("text", "suffix"),
    "RelativeDate": ("date", "from"),
    "Weekday": ("date", "style"),
    "ToAssistant": ("message", "context"),
    "CopyToClipboard": ("text",),
    "OpenUrl": ("url",),
    "Reveal": ("path",),
    "Export": ("text", "filename"),
    "Prefill": ("text",),
    "Ask": ("text",),
    "Fetch": ("source", "into"),
}


def resolve_named_args(
    name: str,
    args: list[tuple],
    params: dict[str, tuple[str, ...]],
    kind: str,
    errors: set | None = None,
) -> list[tuple]:
    """Reorder tagged ``("named", ...)`` args into positional slots."""
    if not any(isinstance(a, tuple) and a and a[0] == "named" for a in args):
        return args
    names = params.get(name)
    if names is None:
        if errors is not None:
            errors.add(f"named arguments are not supported for {kind} {name}")
        return [a[2] if isinstance(a, tuple) and a and a[0] == "named" else a for a in args]
    slots: list[tuple | None] = [None] * len(names)
    next_pos = 0
    for arg in args:
        if isinstance(arg, tuple) and arg and arg[0] == "named":
            label, expr = arg[1], arg[2]
            if label in names:
                slots[names.index(label)] = expr
            elif errors is not None:
                errors.add(f"unknown argument {label!r} for {kind} {name}")
        else:
            if next_pos < len(slots):
                slots[next_pos] = arg
            else:
                slots.append(arg)
            next_pos += 1
    while slots and slots[-1] is None:
        slots.pop()
    return [slot if slot is not None else ("lit", None) for slot in slots]
