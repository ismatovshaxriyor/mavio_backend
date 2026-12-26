# Ask Mavio

`P` = `/api/v1/products/{id}`. A chat about one product. It reads, answers and prepares cards.
By itself it creates and changes nothing, and nothing of it approves, publishes, schedules, sends,
connects or changes settings or money.

**Who sees what.** A conversation is its starter's own. Nobody else in the team, owners included,
sees it, its messages or its run (`404`). Using the chat needs `content.edit` (owner, admin,
editor); a viewer gets an empty list, and someone who becomes a viewer no longer sees their old
conversations. What it costs counts towards the workspace's AI budget as usual.

| Call | Does |
|---|---|
| `GET P/conversations?q=` | your conversations, newest message first; `q` searches titles and texts of this product's |
| `POST P/conversations` | a new, empty one (`201`) |
| `GET`, `PATCH {title}`, `DELETE P/conversations/{cid}` | one; rename; delete the thread |
| `GET P/conversations/{cid}/messages` | newest first, cursor paged |
| `POST P/conversations/{cid}/messages` `{text, references?}` | ask (`202`), `Idempotency-Key` supported |
| `POST P/conversations/{cid}/stop` | stop the answer being written (`204`, also when there is none) |
| `GET P/search?q=&type=` | what can be attached to a message |

Group the history (Today, Yesterday, …) by `last_message_at`. Deleting a conversation removes the
thread; anything made elsewhere and the usage records remain. `title` is empty until the first
message, then its beginning.

## Asking

```json
{ "text": "How did last week go?",
  "references": [{ "type": "content", "id": "…" }] }
```

`text` up to 4000 characters, up to 5 references of the types of `P/search`:
`strategy_version`, `weekly_plan`, `task`, `content`, `goal`, `fact`. They are read again when the
answer is written. Response:

```json
{ "run_id": "…", "message": { … }, "reply": { "status": "pending", "text": "", … } }
```

Refused before any AI work, leaving nothing behind: `402 ai_budget_exceeded`, `409 agent_paused`,
`409 product_archived`, `409 turn_in_progress` (one answer at a time in each conversation),
`429 throttled` (60 questions an hour per person, 200 per product),
`503 ai_not_configured`.

## The answer

```json
{ "id": "…", "number": 2, "role": "assistant", "status": "complete", "run_id": "…",
  "text": "…",
  "sources": [{ "type": "publications", "id": null, "label": "Publications" }],
  "steps": [{ "label": "Link clicks", "status": "done" }],
  "missing": ["marketing_goal"],
  "error": null,
  "proposals": [] }
```

- `status`: `pending`, `complete`, `stopped`, `failed`.
- `text` is plain text, possibly with simple lists. Render it as text, not as HTML.
- `sources`: what was really read for this answer, listed by the server. `id` is set for a single
  item. Sources say where it looked, not that every sentence was checked: show them as such.
- `steps`: the activity summary. A `failed` step means that part could not be read: show the
  answer as partial (screen 68) and offer to ask again.
- `missing`: what is not set up, any of `confirmed_knowledge`, `marketing_goal`,
  `active_strategy`, `telegram_channel` (screen 69). Link each to its setup screen.
- `error`: `{code, message, retryable, stage}` of a failed answer, codes as for runs. When
  `retryable`, `POST /runs/{run_id}/retry` goes on from where it stopped, without reading again
  what was read. Only the last answer of a conversation can be retried (`409 run_not_retryable`).

The answer is in the person's `lang_id`, or in the language they clearly write in when it is
another of `uz`, `ru`, `en-US`.

## Cards (screens 61-65)

`proposals` of an answer are the cards Mavio prepared, at most 3 of one answer. Nothing exists
until the owner of the conversation confirms one. Show everything in `fields` and `about` before
offering the button.

| Call | Does |
|---|---|
| `GET /api/v1/proposals/{id}` | one card |
| `POST /api/v1/proposals/{id}/confirm` `{fields?}` | make it (`200`, the card) |
| `POST /api/v1/proposals/{id}/dismiss` | refuse it (`200`, the card) |

```json
{ "id": "…", "kind": "task", "status": "open", "stale": false, "starts_ai": false,
  "fields": { "title": "Ask five customers", "type": "research", "…": "…" },
  "about": {}, "result": null }
```

| `kind` | `fields` (all but the marked can be changed when confirming) | `about` | Confirming makes |
|---|---|---|---|
| `task` | `title`, `description`, `type` (not `publishing`), `priority`, `assignee_type`, `expected_output`, `channel`, `deadline_at`; `assignee_id` may be added | | a task, not approved and without a time |
| `content` | `title`, `body` (Telegram HTML), `post_type`, `pillar` | | a new draft post |
| `content_change` | `title`, `body` | `post`, `current_title`, `current_body`, `ends_approval` | a new version of the post |
| `weekly_plan` | `week_start` (fixed), `activity`, `focus`, `instructions` | `strategy` | a generation run; its result is a draft plan |
| `strategy_change` | `section` (fixed), `instructions` | `section_name`, `version`, `makes_new_draft`, `current` | a suggestion for that section on a draft, a new draft copy first if there is none |

`fields` are checked like the ordinary endpoints; a field that cannot be changed is
`400 validation_error`.

- Warn before confirming when `ends_approval` is `true`: the post leaves the schedule and needs
  approval again.
- `starts_ai`: confirming starts AI work, shown as a run (`result.run_id`, follow it like any
  run). The suggestion is then accepted or discarded as usual (`strategy.md`); a plan is approved
  as usual (`weekly-plans.md`).
- `result`: `{type, id, label, run_id}`; `type` is `task`, `content`, `strategy_version` or
  `weekly_plan_generation` (`id` is `null`: the plan appears when the run ends).
- Confirming again, also at the same moment, returns the same card and makes nothing new; other
  `fields` are ignored then. Confirming needs `content.edit` at that moment.
- `status`: `open`, `confirmed`, `dismissed`. `stale: true` on an open one: what it was made
  against has changed (the post got another version, the strategy changed, the week was planned
  or is over). Offer to ask again; confirming is refused.
- Refusals: `409 proposal_stale`, `proposal_dismissed`, `proposal_confirmed` (dismissing a
  confirmed one), `product_archived`; for what starts AI also `409 agent_paused`,
  `run_in_progress`, `402 ai_budget_exceeded`, `503 ai_not_configured`. A refusal leaves the card
  open.
- A stopped or failed answer keeps the cards it had already shown; they can be confirmed or
  dismissed. A retry does not make them twice.
- Deleting the conversation removes its cards and keeps what was made. Tasks and post versions
  carry `proposal_id`.

## Following an answer (SSE)

1. `POST …/messages` gives `run_id`.
2. Open `GET /api/v1/runs/{run_id}/events` (see `agent.md`).
3. Events: `run`, `stage`, and for a chat
   - `step` `{label, status}`: something was read, or could not be;
   - `text` `{message_id}`: the message changed, fetch `GET …/messages` again.
   The stream itself carries no text.
4. On `end`, fetch the messages once more.

After a reload, find the message whose `status` is `pending` and open the stream of its `run_id`
again. The answer goes on whether or not anyone is watching.

Text arrives in the pieces the work is done in, not word by word; a short answer arrives at once.
**Stop** keeps what had arrived, which can be nothing.

Chat runs are not listed in `P/runs` or in agent activity and raise no notification. Pausing the
agent or archiving the product ends them.
