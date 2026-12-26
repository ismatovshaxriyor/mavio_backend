# Weekly plans

Screens 44 to 51. A plan covers one week, Monday to Sunday **in the product's time zone**, under one
strategy version. It is a draft until an owner or admin approves it; approving creates its tasks
(`tasks.md`). Nothing is ever published.

`P` = `/api/v1/products/{product_id}`, `W` = `P/weekly-plans/{plan_id}`. Reading: any member of the
product. Writing drafts and generating: `content.edit`. Approve, reject, pause, resume:
`strategy.approve` (owner, admin).

## The object

```json
{
  "id": "…", "number": 1, "week_number": 1,
  "week_start": "2027-01-04", "week_end": "2027-01-10",
  "title": "Week 1", "objective": "Increase qualified website visits",
  "status": "draft", "state": "waiting_for_approval",
  "author": "mavio", "author_name": "Mavio",
  "strategy_version": { "id": "…", "number": "v1.0" },
  "complete": true, "revision": 2, "content_hash": "…",
  "tasks_total": 0, "tasks_completed": 0,
  "run_id": "…", "approved_at": null, "approved_by": null, "paused_at": null,
  "rejection_reason": "", "created_at": "…", "updated_at": "…"
}
```

The single plan adds `config` and `content`:

```json
{
  "title": "Week 1", "objective": "…", "summary": "…", "rationale": "…",
  "tasks": [
    { "key": "t1", "title": "Publish the announcement", "description": "…",
      "type": "publishing", "priority": "high", "date": "2027-01-06", "time": "10:00",
      "assignee_type": "mavio", "assignee_id": null, "channel": "telegram",
      "expected_output": "…", "pillar": "…", "depends_on": ["t2"] }
  ]
}
```

- `date` lies within the week. `time` is a time of day in the product's time zone, or `null`. A time
  that the clocks skip moves an hour later; a time that happens twice means the first.
- `key` names a task inside the plan; the server fills an empty one. `depends_on` holds keys of the
  same plan, without circles.
- At most 30 tasks. `status`: `draft`, `active`, `paused`, `rejected`, `archived`. `state` is what
  to show: a complete draft is `waiting_for_approval`, an approved plan whose week is over is
  `completed`.

`content.notes` (strings in the content language, set with a proposal) says what to check before
approving: figures from `focus` or `instructions` that nothing confirms and were not used,
sentences to compare with a limitation, and that unconfirmed limitations were respected. Show them
in the review (screen 46). They are part of the content and of `content_hash`; a `PUT` without
`notes` removes them.

## `GET P/weekly-plans`, `GET W`

Cursor paginated, newest week first. Filter `status`.

## `POST P/weekly-plans/generate`

Screen 45. Send `Idempotency-Key`. All fields are optional:

| Field | Meaning |
|---|---|
| `week_start` | a Monday, not past, inside the strategy's period. Week 1 is the week the strategy starts in, or the next one if it starts on a Friday or later (those few days are not planned). Default: from this Monday, or the next one, the first week of the strategy without an approved plan |
| `activity` | `light` (2 posts and research), `standard` (default: 3 posts and review), `focused` (5 activities) |
| `focus` | up to 300 characters |
| `instructions` | up to 1000 characters |
| `language` | `uz`, `ru`, `en-US`; default: the workspace's |

`202` with the run (`agent.md`), `operation` `generate_weekly_plan`, stages `prepare_week` and
`propose_tasks`. The draft exists after the first stage, with title and objective; if the second
fails it stays, without tasks, and the run can be retried. A retry never overwrites a draft that a
person changed: the proposal then gets a draft of its own. When a new proposal is ready, older
generated drafts of the same week that nobody edited become `archived`. The screen's "previous UTM
results" are not part of this; clicks are in `reports.md`.

The plan always uses the **active** strategy at the time of the request and keeps that version. A
newer strategy affects only later plans.

Errors: `400 validation_error`, `403 permission_denied`, `409 strategy_not_active |
strategy_period_over | run_in_progress | agent_paused | product_archived | idempotency_conflict`,
`429 throttled`, `503 ai_not_configured | service_unavailable`. A used-up budget fails the run with
`ai_budget_exceeded`; no request is made.

## `POST P/weekly-plans`: write by hand

Send `Idempotency-Key`. Body, both optional: `week_start`, `content`. `201` with a draft.

## `PUT W`: edit a draft

Screens 46, 47 (add, change and remove tasks). `{ "revision": 2, "content": { … } }`, the whole
content. `409 version_conflict` (with `details.revision`) when it changed meanwhile,
`409 plan_not_editable` once it is not a draft.

## `POST W/approve`

Screen 48. Send what the person saw: `{ "number": 1, "content_hash": "…" }`. The plan becomes
`active` and its tasks are created. A task with a `time` is scheduled and approved for exactly that
time; a task without one has no time, only a deadline at the end of its day. Repeating the call
creates nothing.

| Status and code | Meaning |
|---|---|
| `409 version_conflict` | the draft changed: reload and let the person review again |
| `409 plan_incomplete` | it has no tasks |
| `409 week_already_planned` | the week has an approved plan; there is at most one |
| `409 plan_week_passed` | the week is over |
| `409 plan_times_passed` | `details.tasks` holds the keys dated in the past: change them first |
| `409 plan_not_editable` | not a draft |
| `403 permission_denied`, `409 product_archived` | |

**An approved plan never changes**, neither by a person nor by the AI. Its tasks can be worked on,
rescheduled and cancelled, and new tasks can be added to it (`POST P/tasks` with `plan_id`).

## `POST W/reject`, `/pause`, `/resume`

`reject`: a draft, body `{ "reason": "…" }`, optional. `pause` and `resume`: an approved plan, no
body. No task of a paused plan can be started (`409 plan_paused`); times and states stay. A task
already in progress is not stopped. `409 plan_not_approved` for any other state.

## The strategy screens

- `POST …/strategies/versions/{id}/approve` accepts `"generate_week_01": true` (screen 41). The
  strategy is approved in any case. The answer then has `week_generation`:
  `{ "run_id": "…", "error": null }`, or `run_id: null` and `error` with `code` and `message`
  (`agent_paused`, `ai_not_configured`, `ai_budget_exceeded`, `run_in_progress`, `throttled`,
  `strategy_period_over`, `product_archived`, `not_found`, …). With `throttled`, `error` also has
  `retry_after` in seconds. Do not repeat the approval: start the week with
  `POST P/weekly-plans/generate`. "Week 01" is the first week of the period that can still be planned.
- Strategy versions have `linked_weekly_plans`, the number of approved plans made from them, and the
  comparison's `impact` says how many stay as they are.

## Results of a finished week

Screen 51: measured clicks, AI observations and recommendations are in the week's report,
`GET P/weekly-reports?week_start=` (`reports.md`).
