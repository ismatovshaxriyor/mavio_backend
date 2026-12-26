# Publishing

A post goes out only if a person approved that exact version for the connected channel.

| Call | Permission | Does |
|---|---|---|
| `GET P/publications?status=&content=` | member | list |
| `GET P/publications/{id}` | member | one, with `attempts` |
| `POST P/content/{id}/publish` `{version}` | `content.approve` | publish now (`202`) |
| `POST P/publications/{id}/retry` | `content.approve` | send again what was not sent (`202`) |
| `POST P/publications/{id}/mark-published` `{message_id?}` | `content.approve` | answer "it is there" |
| `POST P/publications/{id}/confirm-not-sent` | `content.approve` | answer "it is not there" |
| `GET P/agent/resume-preview` | member | what a resume leaves for a person |

`publish` and `retry` take an `Idempotency-Key`. Both make a new approval for this moment, so the
same checks apply: `checks_blocking`, `warnings_unacknowledged`, `channel_not_connected`,
`agent_paused`, `task_cancelled`, `version_conflict`.

`GET P/publications/{id}` has `clicks` (`tracking.md`).

A publication appears when a post is approved **with a time** (`approve`, `schedule`) or published
now.

## States

| `status` | Means | Person can |
|---|---|---|
| `scheduled` | waits for its time, or for the next try (`next_attempt_at`) | unschedule, edit |
| `validating` | about to be checked and sent | unschedule, edit |
| `dispatching` | being sent | nothing: `409 publication_in_progress` |
| `published` | in the channel; `message_id`, `url` (public channels only) | duplicate |
| `failed` | Telegram refused, or could not be reached after several tries | `retry`, edit |
| `blocked` | not sent because something changed; see `failure.code` | fix, then `retry` |
| `uncertain` | **may or may not be published** | `mark-published` or `confirm-not-sent` |
| `overdue` | more than 15 minutes late, or missed while paused | `retry`, `schedule`, unschedule |
| `cancelled` | the approval ended before anything was sent | |

Nothing is sent by itself from `failed`, `blocked`, `uncertain` or `overdue`.

**`uncertain` (screen 116).** Ask the person to look in the channel. `mark-published` closes it.
`confirm-not-sent` only records the answer (`failed`, `confirmed_not_sent`); "send again" is then
`retry`. While uncertain the post cannot be edited.

`failure.code`: `token_rejected`, `permission_missing`, `rejected_by_telegram` (with
`failure.detail`), `rate_limited`, `unreachable`, `no_confirmation`, `worker_lost`,
`confirmed_not_sent`, `product_archived`, `approval_ended`, `version_changed`, `channel_changed`,
`content_changed`, `task_cancelled`, `time_changed`, `plan_paused`, `checks_blocking`,
`channel_not_connected`, `auth_failed`, `sending_disabled`, `image_unavailable`,
`token_unreadable`. Tolerate new values.

The content's `status` becomes `published`, and a publishing task becomes `completed`. A published
post cannot be changed (`409 post_published`).

`failed`, `blocked`, `uncertain` and `overdue` notify the people who can approve.

There are no events to subscribe to: while a post is `validating` or `dispatching`, read it again
after a few seconds.

## Pause and resume

While the agent is paused nothing is sent. A send that has already started finishes; pausing is
never refused. On `POST P/agent/resume`, every post whose time passed becomes `overdue`, however
short the delay. Screen 178: show `resume-preview`, and let the person handle each post with
`retry` (now), `schedule` (later), or `unschedule` (skip), before or after resuming.
