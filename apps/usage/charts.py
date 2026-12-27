"""The pictures of the spending report. They only arrange what `report.build` has added up, so
the bars of every chart come to the report's own total."""

from datetime import date
from decimal import ROUND_CEILING, Decimal

from django.utils import timezone

from apps.ai.models import Job
from apps.usage import report

ZERO = report.ZERO
MOST_DAYS, MOST_MONTHS = 62, 60
MOST_BARS = 8
JOBS = dict(Job.choices)


def dollars(value: Decimal) -> str:
    """Cents where they say enough, more digits for less than a cent."""
    if value == 0:
        return "$0"
    if value >= Decimal("0.01"):
        return f"${value:,.2f}"
    if value < Decimal("0.0001"):
        return "<$0.0001"
    return f"${value:.4f}"


def _top(highest: Decimal) -> Decimal:
    """The end of the axis: 1, 2 or 5 times a power of ten, at or above the highest value."""
    if highest <= 0:
        return Decimal(1)
    power = Decimal(10) ** highest.adjusted()
    return next(step * power for step in (1, 2, 5, 10) if step * power >= highest)


def _share(value: Decimal, top: Decimal) -> str:
    """Per cent with a dot, whatever the locale, and never nothing for something."""
    share = (value * 100 / top).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    return f"{share:.2f}"


def _unit(first: date, last: date) -> str:
    if (last - first).days < MOST_DAYS:
        return "day"
    months = (last.year - first.year) * 12 + last.month - first.month + 1
    return "month" if months <= MOST_MONTHS else "year"


def _start(day: date, unit: str) -> date:
    if unit == "day":
        return day
    return day.replace(day=1) if unit == "month" else day.replace(month=1, day=1)


def _next(day: date, unit: str) -> date:
    if unit == "day":
        return date.fromordinal(day.toordinal() + 1)
    return report.next_month(day) if unit == "month" else date(day.year + 1, 1, 1)


_NAMES = {"day": "%-d %b %Y", "month": "%b %Y", "year": "%Y"}
_TICKS = {"day": "%-d %b", "month": "%b %Y", "year": "%Y"}


def over_time(window: report.Range) -> dict:
    """A column for each day, month or year, the empty ones too."""
    spent = report.by_day(window)
    first, last = window.start.date(), min(window.last_day, timezone.now().date())
    if spent:
        last = max(last, *spent)
        if (last - first).days >= MOST_DAYS:
            first = min(spent)  # a long period starts with its first spending
    last = max(first, last)
    unit = _unit(first, last)
    sums = {}
    for day, (cost, calls) in spent.items():
        old = sums.get(_start(day, unit), (ZERO, 0))
        sums[_start(day, unit)] = (old[0] + cost, old[1] + calls)
    columns, day = [], _start(first, unit)
    while day <= last:
        cost, calls = sums.get(day, (ZERO, 0))
        columns.append({"start": day, "name": day.strftime(_NAMES[unit]), "cost": cost})
        columns[-1]["calls"] = calls
        if unit == "year" and day.year >= last.year:
            break
        day = _next(day, unit)
    top = _top(max(column["cost"] for column in columns))
    every = -(-len(columns) // 8)
    for number, column in enumerate(columns):
        column["money"] = dollars(column["cost"])
        column["share"] = _share(column["cost"], top)
        column["tick"] = column["start"].strftime(_TICKS[unit]) if number % every == 0 else ""
    ticks = [{"at": at, "money": dollars(top * at / 100)} for at in (100, 50, 0)]
    return {"unit": unit, "columns": columns, "ticks": ticks}


def ranked(rows: list[dict]) -> list[dict]:
    """The dearest first; those that do not fit are added up in one bar."""
    rows = sorted((row for row in rows if row["cost"] > 0), key=lambda row: -row["cost"])
    if len(rows) > MOST_BARS:
        rest = rows[MOST_BARS - 1 :]
        other = {
            "label": f"{len(rest)} others",
            "cost": sum((row["cost"] for row in rest), ZERO),
            "calls": sum(row["calls"] for row in rest),
        }
        rows = [*rows[: MOST_BARS - 1], other]
    total = sum((row["cost"] for row in rows), ZERO)
    highest = max((row["cost"] for row in rows), default=ZERO)
    return [
        {
            "label": row["label"],
            "calls": row["calls"],
            "cost": row["cost"],
            "money": dollars(row["cost"]),
            "share": _share(row["cost"], highest),
            "part": f"{row['cost'] * 100 / total:.1f}%",
        }
        for row in rows
    ]


def _bars(title, found) -> dict:
    rows = [*found["rows"], found["platform"]]
    return {"title": title, "bars": ranked(rows)}


def build(window: report.Range, shown: dict, group: str) -> dict:
    """`shown` is the report on the page, grouped by `group`: not asked for twice."""

    def of(name):
        return shown if name == group else report.build(window, name)

    jobs = of("job")
    named = [{**row, "label": JOBS.get(row["label"], "Not known")} for row in jobs["rows"]]
    total = shown["total"]
    return {
        "tiles": [
            ("Spent", dollars(total["cost"])),
            ("Calls", f"{total['calls']:,}"),
            ("Average per call", dollars(total["average_cost"] or ZERO)),
            ("Pictures", f"{total['images']:,}"),
        ],
        "time": over_time(window),
        "ranked": [
            _bars("By model", of("model")),
            _bars("By kind of work", {**jobs, "rows": named}),
            _bars("By workspace", of("workspace")),
        ],
    }
