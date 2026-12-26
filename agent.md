# Agent, runs and analysis

All paths are under `/api/v1`. `P` = `/products/{id}`, `W` = `/workspaces/{id}`. Sign-in, CSRF and
`404` rules are those of `products.md`: a product you have no access to does not exist, and neither
do its runs. These errors are not repeated below.

| Who | May |
|---|---|
| Any member with access to the product | read the agent, controls, preferences, runs and events |
| `content.edit` (owner, admin, editor) | start, cancel and retry runs |
| `product.manage` (owner, admin) | change preferences |
| `agent.pause` (owner, admin) | pause and resume |

Writes under an archived product give `409 product_archived`.

Long work is a **run**. Starting one returns `202` at once; follow it with the live events or by
polling. The work goes on when the user leaves the page.

Runs of a weekly plan (`generate_weekly_plan`, `weekly-plans.md`) and of the strategy
(`generate_strategy`, `revise_strategy_section`) are started as described in
`strategy.md`; everything about following, cancelling and retrying a run below applies to them.

## Start an analysis: `POST P/analysis`

Screens: 16, 17, 26, 29, 176. `content.edit`. Send `Idempotency-Key`.

The analysis reads the product's website and sources and proposes facts, audience segments and
competitors **for review**. It confirms and publishes nothing. Facts include `limitations`; where
sources state different values, the other one is raised as a conflict (`intelligence.md`), and the
summary of the last stage says how many.

| Body | Analyzes |
|---|---|
| `{}` | the product: its website (read again, and added to the knowledge base as a source if it is not there) and the text of every source that was read |
| `{ "source_id": "…" }` | that one source, from its stored text. To analyze new content, first re-sync it (`intelligence.md`), wait, then call this |

`202` with the run (see `GET /runs/{id}`). `trigger` is `knowledge_base` with `source_id`,
otherwise `onboarding` while the product's setup is not finished, else `manual`.

Errors:

| Status and code | Meaning |
|---|---|
| `400 validation_error` | `source_id` is not a source of this product |
| `409 run_in_progress` | an analysis of this product is queued or running; `details.run_id` names it (`details` can be `null` when two requests arrive at once) |
| `409 agent_paused` | resume the agent first |
| `409 nothing_to_analyze` | the product has no website and no source with text |
| `409 source_not_ready` | that source has not been read successfully |
| `409 idempotency_conflict` | |
| `429 throttled` | 10 run starts per hour per product, 20 per user; retries count |
| `503 ai_not_configured` | AI is not set up: nothing was started. Onboarding by hand still works |
| `503 service_unavailable` | retry later |

Next: open the event stream or poll.

## The run

```json
{
  "id": "5ed43c88-539d-474a-b723-b836b5f61d7c",
  "number": "run_la_0001",
  "product_id": "314a18f2-49ad-495b-a6fd-51ebf5f86b66",
  "operation": "analyze_product",
  "title": "Analyze LaunchKit",
  "trigger": "onboarding",
  "status": "partial",
  "requested_by": "Alex",
  "created_at": "2026-12-26T06:39:55.041011Z",
  "started_at": "2026-12-26T06:39:55.073560Z",
  "finished_at": "2026-12-26T06:40:12.445082Z",
  "duration_ms": 17371,
  "current_stage": null,
  "cancellable": false,
  "retryable": false,
  "error": null
}
```

- `number` is for people and counts the runs of this product. Use `id` in paths.
- `status`: `queued`, `running`, `completed`, `partial` (finished, but something could not be read),
  `failed`, `cancelled`.
- `current_stage` while active: `{ "name", "label", "position", "total" }` ("Stage 4 of 5").
- `duration_ms` is measured and `null` until the run ends. **There is no percentage and no estimate
  of the time left**; do not invent one.
- After a retry, `started_at` and the duration are those of the latest attempt.

## `GET /runs/{id}`

Screens: 16, 17, 174 to 176. The run above plus:

```json
{
  "stages": [
    {
      "name": "read_pages",
      "label": "Discover and read pages",
      "position": 1,
      "status": "completed",
      "summary": "Read 3 page(s) from 1 source(s). 1 could not be read.",
      "attempts": 1,
      "started_at": "2026-12-26T06:39:55.085264Z",
      "finished_at": "2026-12-26T06:39:55.119649Z",
      "duration_ms": 34,
      "error": null,
      "left_out": [],
      "check_amounts": [],
      "usage": { "input_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
                 "output_tokens": 0, "cost": "0.000000" }
    }
  ],
  "warnings": [
    {
      "source_id": "e6085701-d0ef-41e5-8cf3-9dcee06fa0aa",
      "url": "https://example.com/docs",
      "code": "access_denied",
      "message": "The server refused access (401 or 403)."
    }
  ],
  "usage": { "input_tokens": 27000, "cache_read_tokens": 0, "cache_write_tokens": 0,
             "output_tokens": 2100, "cost": "0.075000", "calls": 3 },
  "nothing_found": false,
  "approval_note": "Everything proposed waits for your review. Nothing is published.",
  "last_event_id": 13
}
```

Stages of `analyze_product`, in order: `read_pages`, `extract_information`, `identify_features`,
`identify_audience`, `organise_knowledge`. Stage `status`: `pending`, `running`, `completed`,
`failed`, `skipped`. Show `label` and `summary`.

- `nothing_found`: an analysis read text and found no fact in it. Say so and ask the person to add
  details; the run is still `completed`.
- `left_out`: keys of the facts from which something could not be verified and was left out
  (`pricing`, `key_features` …, also `competitors` and `segments`). Translate them and say, for
  example, "check the price".
- `check_amounts`: keys of facts holding an amount under a thousand with no unit ("240"). It is
  kept as written; ask the person whether thousands are meant.
- `draw_image` (a picture for a post, `content.md`) has the stages `prepare_idea`,
  `draw_picture`; the post is in the proposal that names the run.
- `generate_content` has the stages `prepare_draft`, `write_draft`; `revise_content` has
  `revise_post` (`content.md`).

- A run of `generate_strategy` or `generate_weekly_plan` warns `section_left_empty` when a part
  could not be written from what is known (`strategy.md`, `weekly-plans.md`).
- `warnings` lists what could not be read (screen 17). `url` and `source_id` can be `null`. Codes are
  those of source errors in `intelligence.md`, plus `sync_in_progress` (a source was still being
  read) and `source_limit_reached` (no room to add the website). **Missing prices and details are
  never guessed**: what was not read is simply absent.
- `usage` is in US dollars, from the same records as `W/usage/records`, where `run_id` is this `id`.
  While a request is running its cost is not there yet. A request that finishes after its run was
  cancelled is in the run's `usage` but may be in no stage.

### Errors of a run

`error` of a run or stage:

```json
{ "code": "access_denied", "message": "The server refused access (401 or 403).",
  "retryable": true, "stage": "read_pages" }
```

| `code` | Retryable | Meaning and what to offer |
|---|---|---|
| source codes such as `access_denied`, `timeout`, `no_text` | most | no page could be read: retry, or add the text as a note or document |
| `ai_not_configured` | yes | AI is unavailable |
| `ai_budget_exceeded` | yes | the budget is used up. Also `scope` (`workspace`, `product`) and `resets_at` |
| `ai_unavailable`, `ai_rate_limited` | yes | try again in a while |
| `ai_invalid_output`, `ai_output_truncated` | yes | the answer could not be used: retry |
| `ai_request_rejected`, `ai_refused` | no | |
| `agent_paused` | yes | stopped by a pause (status `cancelled`) |
| `product_archived` | no | stopped by archiving (status `cancelled`) |
| `worker_lost`, `not_started`, `timeout`, `internal_error` | yes | interrupted on our side |

A run cancelled by a person has `error: null`. Use the run's `retryable` to show the retry button.

The person who started a run gets a notification when it ends: category `report` when it completed
(fully or partly), `agent_failure` when it failed; `target_type` is `run` and `target_id` the run id.
When the budget stops a run, those who manage the budget are told once per month and scope (category
`budget`), even below 100%.

## Live events: `GET /runs/{id}/events`

Screens: 16, 174. Server-sent events (`text/event-stream`).

```js
const events = new EventSource(`${API}/runs/${runId}/events`, { withCredentials: true });

events.addEventListener("run", (e) => showRun(JSON.parse(e.data)));
events.addEventListener("stage", (e) => showStage(JSON.parse(e.data)));
events.addEventListener("end", () => {
  events.close();          // the run is over
  refetchRun(runId);       // then refetch the knowledge it proposed
});
events.onerror = () => {
  if (events.readyState === EventSource.CLOSED) startPolling(runId);
};
```

The stream:

```
retry: 3000

id: 3
event: stage
data: {"name": "read_pages", "status": "running", "summary": "", "position": 1, "error_code": null}

: ping

id: 13
event: run
data: {"status": "partial", "error": null}

event: end
data: {}
```

- `run` data: `status` and `error` (as above, without `scope` and `resets_at`; refetch the run for
  them). `stage` data: `name`, `position`, `status`, `summary`, `error_code`. A chat answer also sends
  `step` and `text` events (`chat.md`).
- Events are numbered from 1 per run. A new connection sends the whole history; a reconnect sends
  only what came after `Last-Event-ID` (the browser sends it itself), with nothing lost or repeated.
  To resume by hand use `?last_event_id=13`.
- A retried run keeps its history, so an old `failed` event can be followed by `queued`. The last
  `run` event is the current status.
- A comment line (`: ping`) is sent when nothing happens for 15 seconds.
- A connection lasts at most 5 minutes; the browser reconnects and continues.
- `204` means the run is over and you have everything: `EventSource` stops.
- At most 6 open streams per user. Close streams you no longer show.
- The stream stops if the session ends or you lose access to the product.
- Responses carry `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`. A proxy in
  front must not buffer or compress them and must allow idle reads longer than 15 seconds.

Errors: `400 validation_error` (bad last event id), `429 throttled`, `503 service_unavailable`. An
`EventSource` does not retry after an error status; fall back to polling.

### Polling instead

`GET /runs/{id}` every 2 to 3 seconds while `status` is `queued` or `running`, then stop.

## `GET P/runs`

Screens: 172, 173. Cursor paginated, newest first, run objects without stages. Filters: `status`,
`operation`, `from` and `to` (ISO 8601, both inclusive, by creation).

Errors: `400 validation_error`.

## `POST /runs/{id}/cancel`

Screen: 174. `content.edit`. No body. Returns the run, `cancelled` at once; cancelling again is
harmless. A request to the AI that is already under way finishes and is paid for, and its result is
dropped. An analysis writes its proposals only at its last step, so a cancelled one adds no facts,
segments or competitors (a website that was read stays in the sources). A cancelled run cannot be
retried: start a new one.

Errors: `403 permission_denied`, `409 run_finished | product_archived`.

## `POST /runs/{id}/retry`

Screen: 176. `content.edit`. No body. `202` with the same run, `queued`. It continues at the failed
stage: completed stages are kept and not paid for again. Offer it only when `retryable` is `true`;
a failed or paused run stays retryable for 7 days.

Errors: `403 permission_denied`, `409 run_not_retryable | run_in_progress | agent_paused |
product_archived`, `429 throttled`, `503 ai_not_configured | service_unavailable`.

## The agent: `GET P/agent`

Screen: 172.

```json
{
  "state": { "status": "active", "paused_at": null, "paused_by": null },
  "autonomy": "assisted",
  "current_run": null,
  "last_activity_at": "2026-12-26T06:44:50.086421Z",
  "metrics": {
    "active_runs": { "value": 0, "status": "measured", "source": "agent_runs", "reason": null },
    "waiting_for_approval": { "value": 1, "status": "measured", "source": "approvals",
                              "reason": null },
    "completed_7d": { "value": 0, "status": "measured", "source": "agent_runs", "reason": null },
    "failed_or_partial_7d": { "value": 3, "status": "measured", "source": "agent_runs",
                              "reason": null },
    "ai_cost_month": { "value": "0.300000", "status": "measured", "source": "usage_records",
                       "reason": null }
  }
}
```

`waiting_for_approval` (and `pending_approvals` below) counts what waits for a person: complete
strategy and weekly plan drafts, posts in review, and tasks whose time is not approved (a task of
a post in review is counted once, as the post).

`state.status`: `active` or `paused`. `current_run` is a run object or `null`. Show an
`unavailable` metric as unavailable, not as 0.

## `POST P/agent/pause`, `POST P/agent/resume`

Screens: 177, 179. `agent.pause`. No body. Returns the agent. Repeating is harmless. Both are in the
audit history (`agent.paused`, `agent.resumed`).

While paused no run starts (`409 agent_paused`). A queued run ends at once; a running one finishes
and saves its current stage and stops before the next. Such runs are `cancelled` with error
`agent_paused` and can be retried after resuming. **Resuming starts nothing by itself.** For
screen 178, `GET P/agent/resume-preview` lists the overdue posts (`publishing.md`).

Errors: `403 permission_denied`, `409 product_archived`.

Next: refetch the agent and runs.

## `GET P/agent/controls`

Screen: 180. Fixed: there is no way to change them.

```json
{
  "autonomy": "assisted",
  "allowed": [
    { "key": "product_knowledge_analysis", "label": "Product knowledge analysis", "available": true },
    { "key": "marketing_research", "label": "Marketing research", "available": false }
  ],
  "approval_required": [
    { "key": "confirmed_fact_changes", "label": "Changes to confirmed facts", "available": true },
    { "key": "telegram_publishing", "label": "Telegram publishing", "available": true }
  ],
  "restricted": [
    { "key": "spending_money", "label": "Spending money", "available": true }
  ]
}
```

`available: false` means the feature does not exist yet: show it as coming, not as enabled.

| List | Keys |
|---|---|
| `allowed` | `product_knowledge_analysis`, `marketing_research`, `content_draft_generation`, `performance_analysis`, `report_preparation`, `optimization_recommendations` |
| `approval_required` | `confirmed_fact_changes`, `strategy_activation`, `weekly_plan_activation`, `telegram_publishing`, `approved_content_changes`, `active_strategy_changes` |
| `restricted` | `spending_money`, `changing_integration_credentials`, `changing_team_permissions`, `deleting_products`, `increasing_ai_budget` |

## Preferences: `GET P/agent/preferences`, `PUT P/agent/preferences`

Screen: 181. `PUT` needs `product.manage` and takes every field:

```json
{
  "content_language": "",
  "planning_day": "monday",
  "planning_time": "08:00",
  "report_day": "monday",
  "report_time": "09:00",
  "auto_weekly_report": false,
  "auto_content_drafts": false,
  "auto_weekly_plan": false,
  "notify_recommendations": false
}
```

The response adds `effective_content_language`.

- `content_language`: `uz` (Uzbek, Latin script), `ru`, `en-US`, or `""` for the workspace's default. **It applies to the next
  analysis**: proposed texts are written in it; evidence quotes stay as in the source.
- Days are `monday` to `sunday`; times `HH:MM` in the product's time zone.
- `auto_weekly_report`: AI writes about each new weekly report (`reports.md`), in a run with
  `operation` `weekly_report`, `trigger` `scheduled` and `requested_by` null.
  `notify_recommendations`: notify of its recommendations.
- `report_day`, `report_time`: when the automatic weekly report of the finished week is made.
- `auto_weekly_plan` (may be left out of `PUT`: it stays): at the latest `planning_day`,
  `planning_time`, a draft plan is asked for the current week, or for the coming one when the
  current week is nearly over (Friday or later) or has a plan already. A person approves it as
  any draft. It needs an active strategy. Switching it on acts for the latest planning moment
  at once.
- `auto_content_drafts`: a writing task of Mavio in an active plan is drafted 48 hours before
  its time (else its deadline), if nobody has done anything with it: never a task that is
  overdue, blocked, closed or has a post. One at a time and at most 5 a day for a product.

Both start runs with `trigger` `scheduled` and `requested_by` null, spend the AI budget, and are
stopped by pause (drafts wait and are made after resume, if still due) and by the budget.
`automation` of `GET` lists the last 10: `{kind: weekly_plan|content_draft, week_start, task_id,
run_id, reason, at}`. With no `run_id`, `reason` says why nothing started: `week_planned`,
`strategy_not_active`, `outside_strategy_period`, `agent_paused`, `ai_budget_exceeded`,
`ai_not_configured`, `run_in_progress`, `content_limit_reached`. A planning moment and a task are
each tried once; a person can still do it by hand. How a started run ended is in the run.

When a scheduled run fails or a start is refused (also the report's AI part), owners and admins
get one notification (category `agent_failure`) per cause and product a day. Not for
`week_planned`, `run_in_progress` or `agent_paused`.
- The other fields of screen 181 live elsewhere: tone in `P/brand`, time zone on the product, budget
  cap in `W/budget`.

Errors: `400 validation_error`, `403 permission_denied`, `409 product_archived`.

## Workspace activity: `GET W/agent-activity`

Screen: 179. One row for every product you may see, archived ones included.

```json
{ "results": [ {
  "product_id": "314a18f2-49ad-495b-a6fd-51ebf5f86b66",
  "name": "LaunchKit",
  "product_status": "active",
  "state": { "status": "active", "paused_at": null, "paused_by": null },
  "current_run": null,
  "pending_approvals": { "value": 1, "status": "measured", "source": "approvals",
                         "reason": null },
  "failed_or_partial_7d": { "value": 3, "status": "measured", "source": "agent_runs", "reason": null },
  "ai_cost_month": { "value": "0.300000", "status": "measured", "source": "usage_records",
                     "reason": null },
  "last_activity_at": "2026-12-26T06:44:50.086421Z"
} ] }
```

A product with no `current_run` and `active` state is idle.
