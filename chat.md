# Ask Mavio

`P` = `/api/v1/products/{id}`. A chat about one product. It reads and answers; it creates,
approves, publishes, schedules, sends and changes nothing.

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
  "error": null }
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
