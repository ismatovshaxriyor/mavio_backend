# Marketing strategy

All paths are under `/api/v1`. `P` = `/products/{id}`, `V` = `P/strategies/versions/{version_id}`.
Sign-in, CSRF and `404` rules are those of `products.md`: a product you have no access to does not
exist, and neither do its strategies. These errors are not repeated below.

| Who | May |
|---|---|
| Any member with access to the product | read readiness, versions, comparisons and suggestions |
| `content.edit` (owner, admin, editor) | generate, write, edit, revise and copy drafts |
| `strategy.approve` (owner, admin) | approve and reject |

Writes under an archived product give `409 product_archived`.

## The flow

1. `GET P/strategies/readiness`: is there enough to start?
2. `POST P/strategies/generate` returns a run. Follow it as described in `agent.md`.
3. `GET P/strategies/current` gives `generation.version_id`; load it with `GET V`.
4. The person reviews it, edits sections (`PUT V/sections/{section}`) and may ask Mavio to revise
   one (`POST V/revise-section`, then accept or discard the suggestion).
5. An owner or admin approves or rejects it. Approving makes it the **active** strategy and
   publishes nothing.
6. `GET P/strategies/versions` is the history; `GET V/compare/{other_id}` compares two versions.

A strategy can also be written entirely by hand: `POST P/strategies/versions`.

## Versions

A version is `v{major}.{minor}`, numbered per product and never reused.

- A strategy started from scratch (generated or by hand) takes the major after the last
  **approved** one: the first is `v1.0`; after `v1.x` was approved, the next is `v2.0`. Starting
  again before approving gives `v2.1`.
- A draft made from a version keeps its major: a copy of `v1.0` is `v1.1`.

| `status` | Meaning |
|---|---|
| `draft` | waiting for review; the only status that can be edited, approved or rejected |
| `active` | the strategy in use; at most one per product |
| `superseded` | was active until another was approved |
| `rejected` | refused by an owner or admin |
| `archived` | a generated draft that nobody edited, replaced by a newer complete generation |

**An approved version (`active`, `superseded`) never changes.** To change the strategy, make a
draft from it and approve that. There is no pause or end of an active strategy (screen 42 "Pause"):
pause a weekly plan instead (`weekly-plans.md`). Hide that button.

`complete` is `true` when all sections are there. A partial draft cannot be approved. Several drafts
can be open at once.

## `GET P/strategies/readiness`

Screen: 35.

```json
{
  "ready": true,
  "items": [
    { "key": "product_knowledge", "required": true, "status": "ready",
      "detail": { "confirmed_facts": 3, "unconfirmed_facts": 0, "sources": 0,
                  "missing_facts": [] } },
    { "key": "target_audience", "required": true, "status": "ready",
      "detail": { "audience_id": "0b8e34e6-cdc6-487c-9dbd-6c6b88a2565f",
                  "name": "Early-stage SaaS founders" } },
    { "key": "marketing_goal", "required": true, "status": "ready",
      "detail": { "goal_id": "efed08b2-a22a-446f-8176-1c0cd31b879c" } },
    { "key": "brand_preferences", "required": false, "status": "missing", "detail": null },
    { "key": "telegram_channel", "required": false, "status": "missing", "detail": null }
  ]
}
```

| `key` | Ready when |
|---|---|
| `product_knowledge` | the product summary and the value proposition are **confirmed** |
| `target_audience` | the primary audience segment is confirmed |
| `marketing_goal` | there is a primary goal |
| `brand_preferences` | optional: a tone is chosen |
| `telegram_channel` | optional: `ready` with a working connection, else `missing` |

`missing_basics` lists the basic facts of which none is confirmed: `product_summary`,
`value_proposition`, `key_features`, `pricing`. It blocks nothing; show it as "add your price" and
so on. A strategy version has the same field. Contact details and the address are not facts of
their own and are not listed.

## `POST P/strategies/generate`

Screen: 36. `content.edit`. Send `Idempotency-Key`. Every field is optional.

```json
{
  "goal_id": "efed08b2-a22a-446f-8176-1c0cd31b879c",
  "audience_id": "0b8e34e6-cdc6-487c-9dbd-6c6b88a2565f",
  "channel": "telegram",
  "duration_days": 30,
  "starts_on": "2027-01-04",
  "posts_per_week": 3,
  "language": "en-US",
  "brand_restrictions": "Avoid hype terms.",
  "instructions": "Focus on changelog workflows."
}
```

| Field | Rule and default |
|---|---|
| `goal_id` | the objective of the strategy: a goal of the product. Default: the primary one. The screen's objective choice is a choice among the goals (`P/goals`) |
| `audience_id` | a confirmed segment. Default: the primary one |
| `channel` | only `telegram` |
| `duration_days` | 7 to 180, default 30 (screen: 30, 60, 90 or custom) |
| `starts_on` | default: today in the product's time zone |
| `posts_per_week` | 1 to 14, default 3 |
| `language` | `uz` (Uzbek, Latin script), `ru` or `en-US`; default: the workspace's language |
| `brand_restrictions`, `instructions` | up to 1000 and 2000 characters |

These settings guide one draft. **They change nothing in Product Intelligence.**

`202` with the run (the shape of `agent.md`). `operation` is `generate_strategy`; stages in order:

| `name` | Shows as | Adds to the draft |
|---|---|---|
| `review_knowledge` | Review product knowledge | |
| `review_audience` | Review audience and positioning | |
| `evaluate_objectives` | Evaluate marketing objectives | the draft appears: period, objective, audience and channel |
| `identify_opportunities` | Identify marketing opportunities | |
| `develop_direction` | Develop strategic direction | direction, content pillars, formats |
| `prepare_recommendations` | Prepare actionable recommendations | themes, supporting KPIs, assumptions and risks |

Errors:

| Status and code | Meaning |
|---|---|
| `400 validation_error` | includes a `goal_id` or `audience_id` that is unknown or not confirmed |
| `409 strategy_not_ready` | `details.missing` lists readiness keys |
| `409 run_in_progress` | a generation is queued or running (`details.run_id`, can be `null`) |
| `409 agent_paused`, `409 idempotency_conflict`, `409 product_archived` | |
| `429 throttled` | the run limits of `agent.md`; retries and revisions count too |
| `503 ai_not_configured`, `503 service_unavailable` | writing by hand still works |

A finished run notifies who started it. When the draft is complete, the other owners and admins get
an `approval` notification (`target_type` `strategy_version`, `target_id` the version).

### What Mavio may and may not write

Show this to the reviewer as the meaning of the draft:

- Only confirmed knowledge is used as fact. If unconfirmed facts exist, `risks.assumptions` names
  them.
- Sentences with a figure that no confirmed knowledge, goal or plan setting supports are removed;
  `risks.risks` then says that statements were left out. This check covers figures written as
  digits and unconfirmed values repeated word for word. **A person still has to read the draft.**
- **A figure in `instructions`, `brand_restrictions` or a revision request is not a fact.** It is
  not used, and `risks.risks` names it ("Nothing confirms these figures from your request…"). How
  much to plan ("3 posts", "2 weeks") is taken as asked. To use a figure, add it as a fact and
  confirm it (`intelligence.md`).
- Every generation and revision is told the product's `limitations`, confirmed or not
  (`intelligence.md`). If unconfirmed ones were used, `risks.assumptions` says so. A sentence that
  speaks of the same thing as a limitation without denying it is **not removed**: `risks.risks`
  quotes it with the limitation, for you to check. This finds only shared words: a contradiction in
  other words is not found.
- The primary objective is the goal as it is. A target that Mavio proposes has
  `target_source: "assumption"`: label it as illustrative.
- `baseline` is always `null` until a person enters it.
- The notes that the server adds itself (assumptions, tracking limits, names of the goal and its
  KPI) are written in the content language. API errors, run summaries, `change_summary` and
  notifications stay English.
- If a needed text of a part cannot be supported, the AI is told once and asked again. If it still
  cannot, the run ends `partial` with a warning `section_left_empty`: that section is `null` for a
  person to write, and the rest is kept. A version config may still say `es`, a language that is no
  longer offered; the workspace's language is then used.

### A run that fails (screens 37 and 38)

What was finished stays in the draft. Offer:

- **Open partial draft:** `generation.version_id` of `GET P/strategies/current`; its
  `missing_sections` can be written by hand with `PUT V/sections/{section}`.
- **Retry generation:** `POST /runs/{id}/retry`. It continues at the failed stage and writes into
  the same draft. **If a person has changed that draft meanwhile, it stays exactly as they left it**
  and the result goes into a new draft that holds their sections plus the missing ones. After a
  retry, read `generation.version_id` again. The same happens when someone edits while a run is
  working.
- **Cancel & return:** nothing to call; `POST /runs/{id}/cancel` stops a running one. The partial
  draft stays.

Run error codes are those of `agent.md`, plus `strategy_not_ready` (something that the strategy
needs is no longer confirmed).

## `GET P/strategies/current`

Screens: 35, 37, 39, 42, 43.

```json
{
  "active": null,
  "draft": { "id": "63731b61-3caf-4606-96b5-d47335e26281", "number": "v1.0", "status": "draft" },
  "generation": { "run_id": "d70158f7-c91d-4957-8375-99058f3bfae0", "status": "completed",
                  "version_id": "63731b61-3caf-4606-96b5-d47335e26281" }
}
```

`active` is a full version (as `GET V`) or `null`. `draft` is the most recently changed open draft,
without sections (shortened here), or `null`. `generation` is the latest one, or `null`;
`version_id` is `null` until the draft exists.

Screen 42 also shows the week's plan (`weekly-plans.md`), the channel (`telegram.md`) and clicks
(`reports.md`): they are read there. Visits are not measured; do not show a number for them.

## `GET V`: one version

Screens: 39, 42, 52.

```json
{
  "id": "63731b61-3caf-4606-96b5-d47335e26281",
  "number": "v1.0",
  "status": "draft",
  "title": "Founder-led product growth",
  "starts_on": "2026-12-26",
  "ends_on": "2027-01-24",
  "author": "mavio",
  "author_name": "Mavio",
  "based_on": null,
  "change_summary": "Generated by Mavio",
  "complete": true,
  "revision": 3,
  "content_hash": "0afe7b7eba6f3bb3eb01982e8c396d50badb997cd15f5de5bf3878e9cad9923a",
  "run_id": "d70158f7-c91d-4957-8375-99058f3bfae0",
  "created_at": "2026-12-26T07:27:12.136646Z",
  "updated_at": "2026-12-26T07:27:12.338507Z",
  "approved_at": null,
  "approved_by": null,
  "rejected_at": null,
  "rejected_by": null,
  "rejection_reason": "",
  "config": { "channel": "telegram", "duration_days": 30, "posts_per_week": 3 },
  "sections": {
    "period": { "starts_on": "2026-12-26", "ends_on": "2027-01-24" },
    "direction": {
      "title": "Founder-led product growth",
      "summary": "Show founders how merged pull requests become release updates.",
      "rationale": "Founders want release notes without extra work."
    },
    "objectives": { "items": [
      { "name": "Increase qualified website visits", "kpi": "Tracked clicks",
        "tracking": "measured", "primary": true, "target": 1000, "cadence": "total",
        "target_source": "goal", "baseline": null },
      { "name": "Signup conversion from visits", "kpi": "Signups", "tracking": "manual",
        "primary": false, "target": null, "cadence": null, "target_source": null,
        "baseline": null }
    ] },
    "audience_channel": {
      "audience": "Early-stage SaaS founders",
      "pain_points": ["Changelogs fall behind sprints"],
      "desired_outcomes": [],
      "channel": "telegram",
      "posts_per_week": 3,
      "formats": ["Short founder notes", "Release teardowns"]
    },
    "pillars": { "items": [
      { "name": "Founder education", "weight": 50,
        "description": "Practical release-note habits.", "social_proof": false },
      { "name": "Product awareness", "weight": 30,
        "description": "Changelog workflows.", "social_proof": false },
      { "name": "Social proof", "weight": 20,
        "description": "Real changelog examples.", "social_proof": true }
    ] },
    "themes": { "items": [
      { "title": "Release habits", "description": "Practical habits for small teams.",
        "pillar": "Founder education", "starts_on": "2026-12-26", "ends_on": "2027-01-01" }
    ] },
    "risks": {
      "assumptions": [
        "The 1000 target for Increase qualified website visits is a planning goal, not a guaranteed outcome."
      ],
      "tracking_limits": ["Current results are not measured yet, so no baseline is known."],
      "risks": ["The team may post less often than planned."]
    }
  },
  "missing_sections": [],
  "open_suggestions": []
}
```

`open_suggestions` holds the suggestions of `POST V/revise-section` that are still `pending` or
`ready`, newest first, each as `GET V/suggestions/{id}` returns it (`section`, `status`, `run_id`,
and `content` when ready). Use it to restore the drawer after a reload. It is empty when the version
is not a draft. A suggestion whose run failed stays `pending`: check the run.

`config` is what a generation was asked for (all fields of the request, shortened here); `{}` for a
strategy written by hand.

### Sections

Each section is `null` until written. A write sends the **whole** section. Text is trimmed.

| Section | Fields and limits |
|---|---|
| `period` | `starts_on`, `ends_on`; at most a year. Set by a person |
| `direction` | `title` (150), `summary`, `rationale` (2000) |
| `objectives` | `items`: 1 to 6, exactly one `primary`. `name` (200), `kpi` (100), `tracking`, `target`, `cadence` (`weekly`, `total` or `null`), `baseline` |
| `audience_channel` | `audience` (200), `pain_points`, `desired_outcomes` (up to 5 of 300), `channel` (`telegram`), `posts_per_week` (1 to 21), `formats` (up to 8 of 100) |
| `pillars` | `items`: 3 to 5 with different names; `weight` whole numbers adding up to **100**; `description` (500); `social_proof` |
| `themes` | `items`: 1 to 12; `title` (150), `description` (500), `pillar` (a pillar's name or `""`), `starts_on`, `ends_on` within the period |
| `risks` | `assumptions` (up to 15), `tracking_limits` (10), `risks` (10), each 500 |

`tracking` says how a KPI is followed: `measured` (Mavio will count it: tracked clicks, published
posts), `manual` (a person logs it) or `unavailable`. **No current value of any KPI is returned
yet**: tracking does not exist. Never show 0 for it.

`target_source` is set by the server and ignored in a write: `goal`, `person` (entered or changed by
hand) or `assumption` (illustrative).

## `PUT V/sections/{section}`

Screens: 39, 40 ("Save section"). `content.edit`.

```json
{ "revision": 3, "content": { "title": "New title", "summary": "…", "rationale": "…" } }
```

`revision` is the version's revision that the person edited. `200` with the version; its `revision`
and `content_hash` change. "Save as draft" needs no call: every write is saved.

Errors: `400 validation_error` (`details.content` lists problems by field), `403
permission_denied`, `404` (unknown section), `409 version_conflict` (`details.revision`; reload and
let the person merge), `409 version_not_editable`, `409 product_archived`.

## `POST V/revise-section`

Screen: 40. `content.edit`. Send `Idempotency-Key`.

```json
{ "section": "pillars", "instructions": "Give product awareness more weight",
  "content": null }
```

`section` is any but `period`; `instructions` up to 1000 characters. If the drawer has **unsaved
changes**, send the whole section as shown in `content` (same rules as a write); omit the field
otherwise.

`202` with a suggestion. **The draft is not changed.** After a reload, find it again in
`open_suggestions` of `GET V`. Follow the run `run_id` (`agent.md`,
operation `revise_strategy_section`), then `GET V/suggestions/{id}`:

```json
{
  "id": "0bda5c32-500b-4e1b-8bf2-c084a654cf69",
  "version_id": "63731b61-3caf-4606-96b5-d47335e26281",
  "section": "pillars",
  "instructions": "Give product awareness more weight",
  "status": "ready",
  "base": { "items": [] },
  "content": { "items": [] },
  "notes": [],
  "run_id": "299bfd56-96a1-47d1-b438-92918ab2c203",
  "created_at": "2026-12-26T07:27:12.766416Z"
}
```

`base` is what was revised, `content` the proposal (both in the section's shape, shortened here;
`content` is `null` while `pending`). `status`: `pending`, `ready`, `accepted`, `discarded`. A
failed run leaves it `pending`; retry the run or ask again. `notes` (strings in the content
language) says what to check before accepting: figures of the request that were not used, and
sentences to compare with a limitation. Show them above "Accept". A revision never changes targets,
baselines, the channel or the posting frequency.

Errors: `400 validation_error`, `409 version_not_editable`, `409 section_empty` (nothing to revise),
`409 run_in_progress` (one revision at a time per product), `409 agent_paused |
idempotency_conflict | product_archived`, `429 throttled`, `503 ai_not_configured |
service_unavailable`.

### `POST V/suggestions/{id}/accept`

`content.edit`. `{ "revision": 4 }`: the revision of the draft the person sees. Puts `content` into
the section; every other section stays as it is. `200` with the version. Repeating is harmless.

If the draft changed since it was loaded: `409 version_conflict`; reload, show the difference and
let the person accept again. Other errors: `400 validation_error` (for example themes outside a
period that was changed), `409 suggestion_not_ready | version_not_editable | product_archived`.

### `POST V/suggestions/{id}/discard`

`content.edit`. No body. Returns the suggestion. Errors: `409 suggestion_not_ready` (accepted
already), `409 product_archived`.

## `POST V/approve`

Screens: 39, 41. `strategy.approve`. Send what the person saw:

```json
{ "number": "v1.0",
  "content_hash": "0024f67ecd9fa0cf3f545f522af538e285077920c3bb230322abf6cdd114d8cb" }
```

`200` with the version, now `active`, with `approved_at` and `approved_by`. The version that was
active becomes `superseded`. Nothing is published and nothing else changes. Approving the active
version again with the same hash returns it. It is recorded in the audit history
(`strategy.approved`). `"generate_week_01": true` also starts the plan of the first week; see
`weekly-plans.md`. It needs the same hash and number.

| Status and code | Meaning |
|---|---|
| `409 version_conflict` | the draft changed, or number or hash do not match: reload and let the person review again |
| `409 strategy_incomplete` | `details.missing_sections`; with `details.themes_outside_period` when the period no longer covers the themes |
| `409 version_not_editable` | not a draft (for example rejected or archived meanwhile) |
| `403 permission_denied`, `409 product_archived` | |

## `POST V/reject`

Screen: 39. `strategy.approve`. Body `{ "reason": "…" }`, optional, up to 500 characters. `200` with
the version, `rejected`. Recorded as `strategy.rejected`. A rejected version can be copied.

Errors: `403 permission_denied`, `409 version_not_editable | product_archived`.

## `POST P/strategies/versions`: write by hand

Screens: 35, 38. `content.edit`. Send `Idempotency-Key`. Body, both optional:
`{ "starts_on": "2027-01-04", "duration_days": 30 }`.

`201` with a draft that holds the period and, if there is a primary goal, the objective. The other
sections are `null`.

## `POST V/draft`: a draft from a version

Screens: 42 ("Edit strategy"), 52 ("Draft copy"), 53 ("Create draft from v1.1"). `content.edit`.
No body. Send `Idempotency-Key`. `201` with a new draft with the same sections; `based_on` names the
source. Its `change_summary` then lists the sections that differ from the source.

To generate again (screen 39 "Regenerate all"), call `generate`: it makes a new draft. Older
generated drafts that nobody edited become `archived` when the new one is complete; edited and
hand-written drafts stay.

## `GET P/strategies/versions`: history

Screen: 52. Cursor paginated, newest first, versions without `config` and `sections`. Filter
`status`. `linked_weekly_plans` counts the approved weekly plans made from a version.

Errors: `400 validation_error`.

## `GET V/compare/{other_id}`

Screen: 53. `V` is the "from" version, `other_id` the "to" version, both of this product.

```json
{
  "from": { "number": "v1.0", "status": "active" },
  "to": { "number": "v1.1", "status": "draft" },
  "changes": [
    { "section": "pillars", "label": "Content pillars",
      "before": { "items": [] }, "after": { "items": [] } }
  ],
  "impact": "Activating v1.1 only applies to weekly plans made after it. Nothing that was already approved or scheduled is changed."
}
```

Only sections that differ are listed. `before` and `after` are whole sections or `null`
(shortened here, like `from` and `to`, which are versions without sections).

Errors: `404` when either version is not one of this product.
