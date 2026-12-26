# Reports and goal progress

`P` = `/api/v1/products/{id}`, `W` = `/api/v1/workspaces/{id}`. Every number is computed by the
server from what is stored; no AI is involved.

| Call | Permission | Does |
|---|---|---|
| `GET P/reports/overview?from=&to=&compare=` | member | screens 147-151 |
| `GET P/reports/content?from=&to=` | member | screens 152-155 |
| `GET P/reports/execution?from=&to=` | member | screens 159, 160 |
| `GET W/performance?from=&to=` | member | every product you may see (171), paged by name |
| `GET P/weekly-reports`, `GET P/weekly-reports/{id}` | member | screens 161, 164-166 |
| `POST P/weekly-reports` `{week_start?}` | `content.edit` | make one (`201`), `Idempotency-Key` |
| `GET P/weekly-reports/{id}/export.csv?separator=` | member | screen 167 |
| `GET P/goals/{gid}/kpi-entries` | member | numbers entered for a manual goal |
| `POST …/kpi-entries` `{value, day, note?}` | `content.edit` | enter one |
| `PATCH`, `DELETE …/kpi-entries/{eid}` | `content.edit` | correct, remove |

## Ranges

Days of the **product's** time zone, both ends included, `YYYY-MM-DD`. Default: the last 7 days,
today included. At most 366 days, not in the future (`400`). Presets ("this week", "last 30
days") are the frontend's. `compare=true` adds the range of the same length just before. In
`W/performance` each product has its own `period`; a day that has not come in its time zone is
left out.

## Metrics

Each is `{value, status, source, reason}` (`tracking.md`). **Never show `null` as 0.** A range
before the product existed or before its clicks were counted is `unavailable`
(`before_product`, `before_tracking`); one that only partly reaches back has a value and the
reason `partly_…`: say so beside it. Views, reactions and sign-ups are always `unavailable`
(`not_supported`), whatever a screen shows.

The overview returns `definitions`: name, unit, source, definition and limitation of every metric.
Show those texts on screen 151 rather than your own.

A comparison is `{status, absolute, percent, reason}`. `comparison_unavailable`: `current_unknown`,
`base_unknown`, `partly_known` or `base_is_zero`. Show "Comparison unavailable", no percentage.

`published_posts` counts only what Telegram confirmed. A sending that was uncertain and that a
person marked as published is `published_by_person` (`manual`). Never add the two.

## Content

`posts`: what was sent in the range, most clicked first, up to 100 (`more_posts`). `clicks` are
those of the range on the tracked links the post holds; a link used in two posts counts for both,
so do not add posts up: `tracked_clicks` is the total. A post without a tracked link is
`unavailable` (`no_tracked_link`), not 0.

## Execution

`tasks`: the planned tasks of the range by their status **now** (`as_of`), late ones, cancelled
ones, and by assignee. `publications`: sendings due in the range. `bottlenecks`: what is stuck
now, each of a kind whose rule is in `rules`; `reason` is only what is stored (what a blocked task
waits for, the note of a failed one, the code of a sending). Nothing else is inferred.

## Goals

`progress`: `from`, `to`, `percent`, `expected`, `pace`, and `current`.

- A weekly goal is judged Monday to Sunday; a total one from the day it was made to the end of its
  timeframe (`ongoing` has none).
- Clicks and published posts are counted by Mavio. A `manual` goal shows the latest standing entry
  dated inside the window: each entry is what the number **was** on that day; they are not added.
- `pace`: `achieved`; `on_track` or `behind` against the target spread evenly over the days
  (`expected`); `missed` after the end; `no_deadline`; `not_available` while nothing measures it.

Entries are never edited. A correction is a new entry (`corrects`) and the old one is `replaced`;
a removal leaves it as `removed`. Errors: `409 goal_not_manual`, `entry_closed`,
`entry_limit_reached`; `400` for a day that has not come.

## Weekly reports

One finished week (Monday to Sunday), kept as it was made: `data` holds `overview` (compared with
the week before), `content`, `execution`, `goals` (as of its last day), `plan` and `definitions`.
Task states and bottlenecks are those of the moment it was made (`data.execution.as_of`).
`partial` lists the metrics that are not wholly known and why: show a "partial data" mark.

Making a week again adds a `version`; earlier ones stay. It is made at once, without a run.
`week_start` defaults to the last finished week; it must be a Monday of a finished week in which
the product existed. `409 report_limit_reached` (50 versions), `429 throttled` (30 an hour).

Mavio also makes it by itself within minutes of the week ending in the product's time zone
(`created_by_name`: `Mavio`), with a notification (`target_type`: `weekly_report`). After an
outage it makes up to 4 missed weeks. A paused agent or a spent budget does not stop this; an
archived product gets none.

## CSV

UTF-8 with a byte order mark. `separator=semicolon` for spreadsheets set to Russian or Uzbek,
`comma` (default) otherwise. A text that would run as a formula starts with `'`. Unknown numbers
read `unavailable` or `not_configured`.
