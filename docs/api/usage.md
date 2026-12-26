# AI budget, usage and billing

All paths are under `/api/v1`. `W` = `/workspaces/{id}`. The general rules of `README.md` apply.

Every workspace has a monthly AI budget in US dollars, 50.00 by default, and may give single
products their own cap. **USD is the only measure.** Older designs show limits in tokens; show
money instead. Token counts are information only.

Money is a **string**: costs with 6 decimal places (`"0.004210"`), limits with 2 (`"50.00"`).

## The month

A budget month is the calendar month in the workspace's `default_timezone`. `period_start` and
`period_end` are UTC instants; `period_end` is when the budget starts again. Changing the time zone
takes effect with the next month: the running month keeps its end, so the month after it can be a
few hours shorter or longer.

## Who sees what

| | Member with all products | Member with some products |
|---|---|---|
| Read usage, budget and billing | yes | yes, for their products only |
| Workspace limit, remaining, total spent | yes | `null` |
| Spending outside products and on other products | yes | never included |
| Product caps | all | of their products |
| Change the budget | owner only (`budget.manage`) | no |

`scope` in the overview says which view you got: `workspace` or `products`.

## Overview: `GET W/usage`

`?month=YYYY-MM` shows another month; the default is the running one.

```json
{
  "month": "2026-12",
  "period_start": "2026-11-30T19:00:00Z",
  "period_end": "2026-12-31T19:00:00Z",
  "scope": "workspace",
  "currency": "USD",
  "cost": "24.000000",
  "reserved": "0.350000",
  "limit": "50.00",
  "remaining": "25.650000",
  "tokens": { "input": 12000, "cache_read": 3000, "cache_write": 500, "output": 2400 },
  "by_product": [
    { "product_id": "…", "name": "LaunchKit", "deleted": false, "cost": "21.000000",
      "tokens": { "input": 10000, "cache_read": 3000, "cache_write": 500, "output": 2000 } },
    { "product_id": null, "name": null, "deleted": false, "cost": "3.000000",
      "tokens": { "input": 2000, "cache_read": 0, "cache_write": 0, "output": 400 } }
  ],
  "by_operation": [ { "operation": "content_generation", "cost": "24.000000", "calls": 12 } ]
}
```

- `reserved` is money held for AI work that is running now. `remaining` = limit - cost - reserved,
  never below zero.
- For another month `reserved` is zero and `limit` and `remaining` are `null`: past limits are not
  kept.
- A `by_product` row with `product_id: null` and `deleted: false` is work outside any product. With
  `deleted: true` it is a deleted product, and `name` is the name it had.
- `operation`: `product_analysis`, `strategy_planning`, `content_generation`, `reporting`, `chat`.
- `calls` counts AI requests, not agent runs.

## By product: `GET W/usage/products`

`?month=YYYY-MM` as above. Every product you may see, also unused ones, followed by deleted
products that have spending:

```json
{ "month": "2026-12", "currency": "USD", "results": [
  { "product_id": "…", "name": "LaunchKit", "deleted": false, "cost": "21.000000",
    "tokens": { "input": 10000, "cache_read": 3000, "cache_write": 500, "output": 2000 },
    "monthly_limit": "30.00" } ] }
```

`monthly_limit` is the product's cap, `null` when it has none or for another month.

## Records: `GET W/usage/records`

Newest first, cursor pagination. Filters: `product` (id), `operation`, `model` (`reasoning-standard`,
`fast-extract` or `image-standard`), `from` and `to` (ISO 8601, both inclusive).

```json
{ "id": "…", "created_at": "2026-12-24T10:00:00Z", "operation": "content_generation",
  "product_id": "…", "product_name": "LaunchKit", "model": "reasoning-standard",
  "input_tokens": 1200, "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 340,
  "image_tokens": 0, "images": 0,
  "cost": "0.009200", "status": "recorded", "run_id": null }
```

| `status` | Meaning |
|---|---|
| `recorded` | A finished request |
| `partial` | The request failed or was declined, and the work done was billed |
| `estimated` | The outcome is unknown (a lost connection, for example), so the cost is an estimate |

`images` counts pictures made and `image_tokens` their output tokens; both are 0 for text.
`tokens` objects elsewhere in this file also have `image`.

`model` is a class of model, not a product name. `run_id` is the agent run that made the request
(`GET /runs/{run_id}`, `agent.md`), or `null`. The run may be gone when its product was deleted.

## Budget: `GET W/budget`, `PUT W/budget`

```json
{ "currency": "USD", "monthly_limit": "50.00",
  "product_limits": [ { "product_id": "…", "name": "LaunchKit", "monthly_limit": null } ],
  "warning_thresholds": [80, 90, 100], "period_end": "2026-12-31T19:00:00Z" }
```

`PUT` (owner only, otherwise `403 permission_denied`) takes the whole budget:

```json
{ "monthly_limit": "75.00", "product_limits": [ { "product_id": "…", "monthly_limit": "20.00" } ] }
```

- Both fields are required. `product_limits` **replaces all caps**: a product that is absent, or has
  `monthly_limit: null`, has no cap.
- Limits are from `0` to `1000000`. `0` stops AI work.
- `400 validation_error` for a product that is not in this workspace or appears twice.
- A cap may be higher than the workspace limit; both limits always apply.
- A new limit applies at once, to the running month. Every change is in the audit history as
  `budget.changed`.

## When the budget is used up

An AI action whose highest possible cost does not fit into what is left is refused, so it can be
refused a little before 100%:

```json
{ "error": { "code": "ai_budget_exceeded", "message": "The monthly AI budget is used up.",
  "details": { "scope": "workspace", "resets_at": "2026-12-31T19:00:00Z",
               "limit": "50.00", "spent": "49.90" } } }
```

`402`. `scope` is `workspace` or `product` (then with `product_id`). `limit` and `spent` are absent
when you may not see the workspace totals. Only AI work stops: everything else keeps working.

Agent runs do not answer `402`: a run that the budget stops fails with `ai_budget_exceeded`,
`scope` and `resets_at` (`agent.md`), and can be retried. Those who manage the budget are notified
once per month and scope.

## Warnings

At 80, 90 and 100% of the workspace limit or of a product cap, those who may manage the budget get
a notification of category `budget`, once per month, limit and threshold. After the limit changes,
crossing a threshold of the new limit is announced again.

## Billing: `GET W/billing`

```json
{ "plan": { "code": "early_access_pilot", "name": "Early Access Pilot", "status": "active" },
  "period_start": "2026-11-30T19:00:00Z", "period_end": "2026-12-31T19:00:00Z",
  "product_count": 2,
  "ai_budget": { "currency": "USD", "limit": "50.00", "spent": "24.000000" },
  "invoices": [] }
```

There is no payment, invoice or product allowance in the pilot: hide those parts of screen 196.
`limit` and `spent` are `null` for a member with only some products.

## Errors

| Status | Code | When |
|---|---|---|
| 400 | `validation_error` | Bad filter, month or budget |
| 403 | `permission_denied` | `PUT W/budget` without `budget.manage` |
| 404 | `not_found` | Not your workspace |
