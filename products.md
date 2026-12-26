# Products, onboarding and goals

All paths are under `/api/v1`. `W` = `/workspaces/{id}`, `P` = `/products/{id}`. Every endpoint
needs a signed-in user with a verified email (`401 not_authenticated`, `403 email_not_verified`);
writes need `X-CSRFToken` (`403 csrf_failed`). A product you have no access to does not exist for
you: `404 not_found`. These errors are not repeated below.

| Who | May |
|---|---|
| Any member with access to the product | read |
| `content.edit` (owner, admin, editor) | edit goals and everything in `intelligence.md` |
| `product.manage` (owner, admin) | create, edit, archive, restore, icon, onboarding |
| `product.delete` (owner) | delete |

**Archived products are read-only.** Every write under one, here and in `intelligence.md`, gives
`409 product_archived`, except restore and delete (archiving again does nothing).

## The product object

```json
{
  "id": "d0802bc3-171c-4cbd-a41b-5b00c7a427bd",
  "workspace_id": "e85462db-e827-4644-b0a6-5aee86cebe76",
  "name": "LaunchKit",
  "website_url": "",
  "domain": "",
  "description": "",
  "category": "",
  "business_model": "",
  "target_market": "",
  "timezone": "Europe/Madrid",
  "icon_url": null,
  "status": "active",
  "archived_at": null,
  "onboarding_completed": false,
  "pending_approvals": 0,
  "telegram_status": "not_connected",
  "created_at": "2026-12-26T05:15:18.999572Z",
  "updated_at": "2026-12-26T05:15:18.999671Z"
}
```

`status`: `active` or `archived`. `domain` comes from `website_url`. `icon_url` is a path on the API
host that changes when the icon changes. `pending_approvals` is what waits for a person;
`telegram_status` is `not_connected` or the connection's status (`telegram.md`).

## GET W/products

Screens: 08 to 12, 187, 188. Any member; only products you may see. Cursor paginated, newest first.
`?status=active|archived`, `?q=` (part of the name or domain).

Errors: `400 validation_error`.

## POST W/products

Screens: 14, 15. `product.manage`. Send `Idempotency-Key`.

| Field | Notes |
|---|---|
| `name` | required, up to 150 characters |
| `website_url` | optional, `http` or `https`, no user name or password |
| `description` | up to 2000 characters |
| `category` | up to 100 characters |
| `business_model` | `b2b_saas_subscription`, `b2c_subscription`, `freemium_usage_based`, `one_time_purchase` or `""` |
| `target_market` | up to 200 characters |
| `timezone` | IANA name; defaults to the workspace's |

`201` with the product object. An admin without access to all products gets access to the new one.
Its onboarding starts in `website` mode when `website_url` is given, otherwise `manual`.

Errors: `400 validation_error`, `403 permission_denied`, `409 idempotency_conflict`.

Next: continue the onboarding.

## GET P, PATCH P

Screens: 15, 182. `PATCH` needs `product.manage` and takes any of the fields above.

Errors: `400 validation_error`, `403 permission_denied`, `409 product_archived`.

## POST P/archive, POST P/restore

Screens: 08, 09, 13, 183. `product.manage`. No body. Returns the product object. Repeating either
is harmless. Archiving stops sources that are being read; they end as `failed` with
`product_archived`. It also stops the product's agent runs (`cancelled`, `product_archived`).

Errors: `403 permission_denied`.

## DELETE P

Screens: 183, 184. `product.delete`. Body `{ "confirm_name": "LaunchKit" }`, exactly the product
name (case and spaces count). `204`. Removes everything inside the product and its files. Audit
entries stay.

Errors: `400 confirm_name_mismatch | validation_error`, `403 permission_denied`.

Next: go to the product list.

## Icon

Screens: 14, 182.

- `PUT P/icon`, `product.manage`, multipart `file`: PNG, JPEG or WebP, up to 1 MB and 2048x2048.
  SVG is not accepted, although screen 14 mentions it: change that text. The image is stored as a
  PNG of at most 256x256. Returns the product object.
- `DELETE P/icon`, `product.manage`. `204`.
- `GET P/icon`: the PNG; `404` when there is none.

Errors: `400 invalid_image | validation_error`, `403 permission_denied`, `409 product_archived`,
`413 file_too_large`.

## Onboarding

Screens: 14 to 24. The wizard saves into the real resources: the product (`PATCH P`), facts,
audiences and competitors (`intelligence.md`), goals (below) and brand. The onboarding object only
keeps where the user is, and tells what is still missing, computed from the current data.

### GET P/onboarding

```json
{
  "mode": "manual",
  "current_step": 1,
  "completed_at": null,
  "analysis": null,
  "steps": [
    { "step": 1, "met": false, "missing": ["category", "description", "business_model"] },
    { "step": 2, "met": true, "missing": [] },
    { "step": 3, "met": false, "missing": ["product_summary", "value_proposition"] },
    { "step": 4, "met": false, "missing": ["primary_audience"] },
    { "step": 5, "met": false, "missing": ["goal"] },
    { "step": 6, "met": false, "missing": ["tone"] },
    {
      "step": 7,
      "met": false,
      "missing": [
        "category", "description", "business_model", "product_summary", "value_proposition",
        "primary_audience", "goal", "tone"
      ]
    }
  ]
}
```

| Step | Needs | Values in `missing` |
|---|---|---|
| 1 Product | a name, and a website or all of category, description and business model | `name`, `website_url` (website mode) or `category`, `description`, `business_model` |
| 2 Analysis | nothing: the analysis is optional | |
| 3 Review | a confirmed `product_summary` and `value_proposition` fact | `product_summary`, `value_proposition` |
| 4 Audience | a confirmed primary segment | `primary_audience` |
| 5 Goals | one goal | `goal` |
| 6 Brand | a tone of voice | `tone` |
| 7 Finish | all of the above | all of them |

### Step 2: the analysis

Screens: 16, 17. For a product with a website:

1. `POST P/analysis` with `{}` (`agent.md`). The wizard's `mode` becomes `website` and
   `current_step` 2.
2. Follow the run. The user may leave: `analysis` in the onboarding object is the latest run,
   `{ "run_id": "…", "status": "running" }`, or `null`.
3. When it ends `completed` or `partial`, `current_step` becomes 3. Review the proposed facts
   (`POST P/facts/{id}/confirm`), audience suggestions and competitors. For `partial` show the run's
   `warnings`; the user fills the gaps by hand.
4. When it fails or is cancelled, the step stays 2: offer retry, or "Switch to manual setup"
   (`PATCH P/onboarding`).

With `503 ai_not_configured` the setup is completed by hand.

### PATCH P/onboarding

"Save & exit". `product.manage`. `mode` (`website`, `manual`), `current_step` (1 to 7). Returns the
onboarding object. Editors can fill in facts, goals and brand but cannot move the wizard.

Errors: `400 validation_error`, `403 permission_denied`, `409 product_archived`.

### POST P/onboarding/finish

Screens: 22, 23. `product.manage`. No body. Returns the onboarding object with `completed_at`.
Calling it again returns the same result.

`409 onboarding_incomplete` says what to fix:

```json
{
  "error": {
    "code": "onboarding_incomplete",
    "message": "Some required information is missing.",
    "details": {
      "missing": [
        { "step": 1, "fields": ["category", "description", "business_model"] },
        { "step": 3, "fields": ["product_summary", "value_proposition"] },
        { "step": 4, "fields": ["primary_audience"] },
        { "step": 5, "fields": ["goal"] },
        { "step": 6, "fields": ["tone"] }
      ]
    }
  }
}
```

Errors: `403 permission_denied`, `409 onboarding_incomplete | product_archived`.

Next: refetch the product (`onboarding_completed`).

## Goals

Screens: 20, 22.

```json
{
  "id": "8dd10100-a3a5-4274-8517-d2fe48f9c416",
  "objective": "grow_signups",
  "objective_text": "",
  "kpi": "tracked_clicks",
  "kpi_label": "",
  "target": 250,
  "cadence": "weekly",
  "timeframe": "90_days",
  "is_primary": true,
  "current": { "value": null, "status": "unavailable", "source": "mavio_link_tracker", "reason": "no_published_link" },
  "created_at": "2026-12-26T05:15:19.270813Z",
  "updated_at": "2026-12-26T05:15:19.270820Z"
}
```

| Field | Values |
|---|---|
| `objective` | `grow_signups`, `community_awareness`, `launch_feature`, `educate_users`, `other` |
| `objective_text` | required with `other`, up to 200 characters; cleared otherwise |
| `kpi` | `tracked_clicks`, `published_posts`, `manual` |
| `kpi_label` | required with `manual`, up to 100 characters; cleared otherwise |
| `target` | whole number, 1 to 1,000,000,000 |
| `cadence` | `weekly` (target per week) or `total` |
| `timeframe` | `30_days`, `90_days`, `ongoing` |
| `is_primary` | one goal at most; setting it moves the mark. The first goal gets it by default |

**Telegram post views, reactions and subscriber growth are not offered**, although screen 20 lists
them: they cannot be measured in this version. Each goal has `current` (a metric, `tracking.md`)
and `progress` (window, percent, pace; `reports.md`); never show a `null` value as 0.

- `GET P/goals` (paginated), `GET P/goals/{id}`: any member with access.
- `POST P/goals` (`201`), `PATCH P/goals/{id}`, `DELETE P/goals/{id}` (`204`): `content.edit`.

Errors: `400 validation_error`, `403 permission_denied`,
`409 product_archived | goal_limit_reached` (20 goals).
