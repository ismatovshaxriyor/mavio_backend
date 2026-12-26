"""A weekly report as CSV for a spreadsheet.

UTF-8 with a byte order mark, so that Uzbek and Russian letters survive. A text that a
spreadsheet would run as a formula starts with an apostrophe. An unknown number is said in words
(unavailable, not configured), never an empty cell or 0. Moments are in the product's time zone.
"""

import csv
import io
from datetime import datetime
from zoneinfo import ZoneInfo

from apps.reports.wording import WORDS, word

_FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def safe_cell(value):
    if value is None:
        return ""
    if isinstance(value, str) and value.lstrip(" ").startswith(_FORMULA):
        return f"'{value}"
    return value


def csv_of(report, product, *, delimiter=",", language="en-US") -> bytes:
    data = report.data
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    zone = ZoneInfo(data["time_zone"])

    def row(*cells):
        writer.writerow([safe_cell(cell) for cell in cells])

    def say(code):
        return word(code, language)

    def heading(*codes):
        row(*(say(code) for code in codes))

    def local(moment):
        """A moment as the product's clock showed it, in a form a spreadsheet reads."""
        if not moment:
            return ""
        if isinstance(moment, str):
            moment = datetime.fromisoformat(moment)
        return moment.astimezone(zone).strftime("%Y-%m-%d %H:%M")

    def value(metric):
        return say(metric["status"]) if metric["value"] is None else metric["value"]

    def reason(text):
        if text and text.startswith("waits for "):
            return f"{say('waits_for')} {text.removeprefix('waits for ')}"
        return say(text)

    row(say("product"), product.name)
    row(say("week"), data["week_start"], data["week_end"])
    row(say("time_zone"), data["time_zone"])
    row(say("made"), local(report.created_at), report.created_by_name, f"v{report.version}")
    row()
    heading("metric", "value", "status", "source", "note", "previous_week", "change")
    names = {item["key"]: item["name"] for item in data["definitions"]}
    for item in data["overview"]["metrics"]:
        current, previous = item["current"], item["previous"]
        change = item["comparison"]["percent"]
        key = item["key"]
        row(
            say(key) if key in WORDS else names.get(key, key),
            value(current),
            say(current["status"]),
            say(current["source"]),
            reason(current["reason"]),
            value(previous),
            say("comparison_unavailable") if change is None else change,
        )
    row()
    heading("goal", "value", "status", "target", "pace")
    for goal in data["goals"]:
        current = goal["current"]
        label = goal["kpi_label"] or say(goal["kpi"])
        row(
            f"{say(goal['objective'])}: {label}",
            value(current),
            say(current["status"]),
            goal["target"],
            say(goal["pace"]),
        )
    row()
    heading("post", "title", "published", "confirmed_by", "clicks", "note")
    for post in data["content"]["posts"]:
        row(
            post["number"],
            post["title"],
            local(post["published_at"]),
            say(post["confirmed_by"]),
            value(post["clicks"]),
            reason(post["clicks"]["reason"]),
        )
    row()
    heading("attention", "item", "since", "reason")
    for issue in data["execution"]["bottlenecks"]:
        row(say(issue["kind"]), issue["label"], local(issue["since"]), reason(issue["reason"]))
    return ("\ufeff" + out.getvalue()).encode()
