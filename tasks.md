# Tasks

Screens 72 to 82, 89 and 91. `P` = `/api/v1/products/{product_id}`, `T` = `P/tasks/{task_id}`.
Reading: any member of the product. Everything that writes: `content.edit`; approving a time:
`content.approve` (owner, admin).

A publishing task is completed when its post is published (`publishing.md`). Such a task is not
"run": it says why in `cannot_run_reason`.

## The object

```json
{
  "id": "…", "number": "TSK-4", "title": "…", "description": "",
  "type": "manual_action", "priority": "medium", "status": "scheduled",
  "assignee": { "type": "user", "id": "…", "name": "Alex" },
  "channel": "none", "expected_output": "", "pillar": "",
  "plan": { "id": "…", "week_number": 1, "status": "active" },
  "depends_on": [ { "id": "…", "number": "TSK-3", "title": "…", "status": "completed" } ],
  "scheduled_at": "2027-01-06T05:00:00Z", "deadline_at": null,
  "requires_approval": true, "approved": true, "approved_by": "Alex",
  "cannot_run_reason": null, "overdue": false,
  "result_note": "", "completed_at": null, "proposal_id": null, "version": 3,
  "created_at": "…", "updated_at": "…"
}
```

The single task adds `history` (action, states, who, when) and `required_by` (open tasks that wait
for it, directly or through others). It also adds:

- `posts`: the task's posts `{id, number, title, status, current_version}`.
- `run`: Mavio's latest run for it, or `null`:
  `{id, status, error_code, retryable, stages: [{name, label, status}], started_at, finished_at}`.
  Follow it at `/runs/{id}/events` (screen 78).

- `type`: `research`, `content_creation`, `content_review`, `publishing`, `performance_analysis`,
  `strategy_review`, `manual_action`. `priority`: `high`, `medium`, `low`. `channel`: `telegram`,
  `none`. `assignee.type`: `mavio`, `user`.
- `cannot_run_reason`: `publishing_unavailable`, `mavio_cannot_run`, or `null`.

## What Mavio runs

Only `content_creation`: it writes the post as a draft. A person reads it and sends it for review
(`POST content/{id}/submit`), which makes the task `waiting_for_approval`; approving the post
completes it.

`research`, `content_review`, `performance_analysis`, `strategy_review` and `manual_action` of
Mavio are `mavio_cannot_run`: offer them to a person (`PATCH` with `assignee_type: "user"`).
`publishing` is `publishing_unavailable`: it is not run, it completes when its post is published.

**When the writing fails** the task is `failed`. If `run.retryable`, `POST /runs/{run.id}/retry`
goes on in the same draft and the task is `in_progress` again. `POST T/retry` instead resets the
task, and the next `start` writes a new draft; the old run then answers `409 run_not_retryable`.
Stopping or cancelling the task (`POST T/cancel`) also stops its run.
- Send the current `version` with every change; `409 version_conflict` if it is old.
- Times are UTC. Send them with an offset (`Z` or `+05:00`); show them in the product's time zone.

## States

`planned` (no time), `scheduled`, `in_progress`, `waiting_for_approval`, `blocked`, `completed`,
`failed`, `cancelled`. A waiting task is where its data puts it: `blocked` while a dependency is not
completed; else `waiting_for_approval` while its post waits for review (`content.md`; not for
publishing tasks); else `planned` without a time; else `waiting_for_approval` if the time needs an approval
it does not have; else `scheduled`.

| From | To | By |
|---|---|---|
| `planned`, `scheduled`, `waiting_for_approval`, `blocked` | each other | schedule, approve, edit, a dependency finishing |
| `planned`, `scheduled` | `in_progress` | `start` |
| `in_progress` | `completed`, `failed` | `complete`, `fail` |
| `in_progress` | a waiting state | `cancel` with `scope: "attempt"` |
| `failed` | a waiting state | `retry`, schedule |
| any but `completed`, `cancelled` | `cancelled` | `cancel` with `scope: "task"` |
| `completed`, `cancelled` | nothing | they never change |

Anything else is `409 transition_not_allowed`, or `409 task_closed` for a finished task.

## Endpoints

| Endpoint | Body | Notes |
|---|---|---|
| `GET P/tasks` | | cursor paginated; filters `status`, `type`, `priority`, `plan_id`, `assignee=me\|mavio`, `attention=true` (waiting, blocked, failed) |
| `GET P/tasks/summary` | | `total`, `completed`, `in_progress`, `needs_attention`, `assigned_to_mavio`, `assigned_to_me` |
| `POST P/tasks` | `title`, `type`, `assignee_type`; optional `description`, `priority`, `assignee_id`, `channel`, `expected_output`, `deadline_at`, `scheduled_at`, `approve`, `depends_on`, `plan_id` | send `Idempotency-Key`; `201` |
| `GET T` | | |
| `PATCH T` | `version` and any of the fields of creation but `scheduled_at`, `approve`, `plan_id` | changing type or channel takes the approval away |
| `POST T/schedule` | `version`, `scheduled_at` (or `null`), `approve` | |
| `POST T/approve` | `version` | `content.approve` |
| `POST T/start` | `version` | a person starts their own work. For a `content_creation` task of Mavio it starts the run that writes the post (`409 agent_paused`, `run_in_progress`); the task is `failed` if the run fails, and retrying the run (`agent.md`) takes it up again |
| `POST T/complete`, `/fail` | `version`, `note` | |
| `POST T/retry` | `version` | |
| `GET T/cancel-impact` | | `scopes` and `blocked_by_cancelling`, before anything happens |
| `POST T/cancel` | `version`, `scope` | |

## Scheduling and approval

A task needs an approval if it belongs to a weekly plan, uses the Telegram channel or publishes.
**Every change of its time takes the approval away**, also a change back. Someone with
`content.approve` can send `"approve": true` in the same request (screen 88).

A post of a task moves it too (`content.md`): an approved post completes a writing or review task,
the post of a publishing task sets the task's time, and cancelling a task ends the approval of its
posts.

## Dependencies

Only between tasks of one product, without circles (`409 dependency_cycle`). A blocked task cannot
start (`409 task_blocked`, `details.depends_on`). A cancelled task never completes, so what depends
on it stays blocked until its `depends_on` is changed.

## Errors

`400 validation_error`, `403 permission_denied`, `404`, `409` with `version_conflict`,
`transition_not_allowed`, `task_closed`, `task_blocked`, `approval_required`, `nothing_to_approve`,
`time_passed`, `task_cannot_run_yet` (`details.reason`), `plan_paused`, `task_in_progress`,
`nothing_to_stop`, `dependency_cycle`, `task_limit_reached` (500 open tasks), `product_archived`,
`idempotency_conflict`.

## Not available yet

"Run now" for Mavio's other kinds of task (above) and the board's
drag-and-drop between states (use the endpoints above).
