# Home screens

`P` = `/api/v1/products/{id}`, `W` = `/api/v1/workspaces/{id}`. One read for each; any member.
Every number is the one its own module gives (`/agent`, `/reports/overview`, `W/performance`,
`W/integration-health`, `W/usage`), so a home screen never disagrees with the page behind it.

## GET P/overview

Screens 01-06, 23.

- `product`: `id`, `name`, `status`, `onboarding_completed`, `missing` (what onboarding still
  lacks, as `GET P/onboarding` names it).
- `setup`: `{step, done}` for `product`, `intelligence`, `telegram`, `first_plan` (screen 03).
- `agent`: as `GET P/agent` (`agent.md`).
- `telegram`: `{status, connected, channel_title, channel_username, failure_code}`.
- `attention`: what waits for a person, below.
- `plan`: this week's approved plan with `tasks_total`, `tasks_completed` and its first 10
  `tasks`, or `null`.
- `goal`: the primary goal with `progress` (`reports.md`), or `null`.
- `results`: as `GET P/reports/overview?compare=true` for the last 7 days; an unmeasured number
  is unavailable, not 0.
- `upcoming`, `recent_posts`: up to 5 scheduled and published posts
  (`{id, content_id, number, title, status, scheduled_at, published_at}`; `id` is the
  publication's).
- `recent_runs`: the last 5 runs, Ask Mavio's left out.

## GET W/overview

Screens 03, 07, 12. Only products you may see.

- `setup`: as above, done if it is done for any product.
- `totals`: `products`, `active`, `archived`, `agents_paused`, `agents_working`,
  `pending_approvals` (of active products).
- `usage`: `{month, currency, scope, cost, limit, remaining}` of `W/usage`.
- `products`: up to 50 rows, active first, by name (`more_products` says there are others):
  `product_id`, `name`, `domain`, `status`, `onboarding_completed`, `state`, `current_run`,
  `last_activity_at`, `pending_approvals`, `telegram_status`, `goal` (no progress) or `null`,
  `results` and `execution_problems` as in `W/performance`.
- `attention` (over active products) and `recent_runs`, as above.

## `attention`

`{total, counts: {kind: n}, items}`, at most 10 `items`, the most pressing first:
`{kind, product_id, id, label, at, reason}`. `id` is of what `kind` names:

| `kind` | `id` of |
|---|---|
| `publication_uncertain`, `publication_failed`, `publication_blocked`, `publication_overdue` | the publication |
| `telegram_broken` | the product |
| `content_approval` | the post |
| `strategy_approval` | the strategy version |
| `plan_approval` | the weekly plan |
| `task_approval`, `task_failed`, `task_blocked` | the task |

The `*_approval` counts add up to `agent.metrics.waiting_for_approval`. An archived product asks
for nothing. `label` is for display (`CNT-3 …`, `TSK-4 …`, `v2`, `Week 1`, the channel).
