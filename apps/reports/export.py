"""A weekly report as CSV for a spreadsheet.

UTF-8 with a byte order mark, so that Uzbek and Russian letters survive. A text that a
spreadsheet would run as a formula starts with an apostrophe. An unknown number is the word
`unavailable` or `not_configured`, never an empty cell or 0.
"""

import csv
import io

_FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, str) and value.lstrip(" ").startswith(_FORMULA):
        return f"'{value}"
    return value


def _value(metric):
    return metric["status"] if metric["value"] is None else metric["value"]


def csv_of(report, product, *, delimiter=",") -> bytes:
    data = report.data
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")

    def row(*cells):
        writer.writerow([_cell(cell) for cell in cells])

    row("Product", product.name)
    row("Week", data["week_start"], data["week_end"])
    row("Time zone", data["time_zone"])
    row("Made", report.created_at.isoformat(), report.created_by_name, f"v{report.version}")
    row()
    row("Metric", "Value", "Status", "Source", "Note", "Previous week", "Change, %")
    names = {item["key"]: item["name"] for item in data["definitions"]}
    for item in data["overview"]["metrics"]:
        current, previous = item["current"], item["previous"]
        change = item["comparison"]["percent"]
        row(
            names.get(item["key"], item["key"]),
            _value(current),
            current["status"],
            current["source"],
            current["reason"],
            _value(previous),
            "comparison_unavailable" if change is None else change,
        )
    row()
    row("Goal", "Value", "Status", "Target", "Pace")
    for goal in data["goals"]:
        current = goal["current"]
        label = goal["kpi_label"] or goal["kpi"]
        row(
            f"{goal['objective']}: {label}",
            _value(current),
            current["status"],
            goal["target"],
            goal["pace"],
        )
    row()
    row("Post", "Title", "Published", "Confirmed by", "Clicks", "Note")
    for post in data["content"]["posts"]:
        row(
            post["number"],
            post["title"],
            post["published_at"],
            post["confirmed_by"],
            _value(post["clicks"]),
            post["clicks"]["reason"],
        )
    row()
    row("Needs attention", "Item", "Since", "Reason")
    for issue in data["execution"]["bottlenecks"]:
        row(issue["kind"], issue["label"], issue["since"], issue["reason"])
    return ("\ufeff" + out.getvalue()).encode()
