# Content

All paths are under `/api/v1`. `P` = `/products/{id}`, `C` = `P/content/{content_id}`. Sign-in,
CSRF and `404` rules are those of `products.md`: a post of a product you have no access to does not
exist. Writes under an archived product give `409 product_archived`.

| Who | May |
|---|---|
| Any member with access to the product | read posts, versions, images, checks and suggestions |
| `content.edit` (owner, admin, editor) | create, write, edit, upload, generate, revise, propose, accept and dismiss pictures, restore, duplicate, submit, withdraw a submission |
| `content.approve` (owner, admin) | acknowledge a warning, approve, request changes, schedule, unschedule, withdraw an approval |

A scheduled post is sent at its time; what happens then is in `publishing.md`. Approving **with a
time** needs a connected Telegram channel (`409 channel_not_connected`, see `telegram.md`);
approving without a time does not. A published post has `status: "published"` and cannot be
changed (`409 post_published`); while one is being sent or its outcome is unknown, changes are
refused with `publication_in_progress` or `publication_uncertain`.

## The flow

1. Write: `POST P/content`, or let Mavio write: `POST P/content/generate` returns a run (`agent.md`).
2. Edit: `POST C/versions`. Every change makes a new version.
3. Ask Mavio to revise: `POST C/revise`, read the suggestion, accept or discard it.
4. Show the preview of the current version and its checks.
5. `submit` it; an approver reads it and `approve`s it (with or without a time) or
   `request-changes`.

## Posts

`GET P/content` (newest change first, paginated; filters `author`, `plan_id`, `task_id`, `pillar`,
`post_type`) and `GET C`.

`POST P/content`: `title` (required, a name for the list, never sent), `body`, `task_id` (an open
content or publishing task), `plan_id` (an approved plan; a task brings its own), `pillar`,
`post_type`. Takes an `Idempotency-Key`.

`post_type`: `announcement`, `educational`, `feature_spotlight`, `founder_tip`, `customer_story`,
`promotional`, `community`, `custom`. `author`: `person` or `mavio` (who started the post).

## Review, approval and scheduling

| `status` | Meaning |
|---|---|
| `draft` | being written |
| `needs_review` | submitted; `submitted_by` says by whom |
| `changes_requested` | sent back; `change_request` has the comment |
| `approved` | approved, without a time |
| `scheduled` | approved for `scheduled_at` |

`GET P/content?status=…` for the tabs; `GET P/content/summary` for the counters (`total` and one
per status, `published` among them).

All actions are `POST C/{action}` with `version`, the current one, and return the post.

| Action | Body besides `version` | Who | Notes |
|---|---|---|---|
| `submit` | | `content.edit` | approvers are notified; `409 already_approved`, `content_empty` |
| `withdraw` | | `content.edit`; an approval needs `content.approve` | `409 nothing_to_withdraw` |
| `approve` | `scheduled_at` (optional) | `content.approve` | no submission needed first |
| `request-changes` | `comment` | `content.approve` | ends an approval; the submitter is notified |
| `schedule` | `scheduled_at` | `content.approve` | a new time is a new approval; `409 not_approved` |
| `unschedule` | | `content.approve` | ends the approval: the post is a draft again |

**An approval is of one exact version.** `approval` has `version`, `content_hash`, `channel`,
`scheduled_at`, `approved_by`, `approved_at`. **Any new version ends it** (an edit of the title or
text, an image, a restore), and so does a change of the time or channel of its publishing task or
cancelling the task. The post leaves the schedule in the same moment; approve it again.
`pillar` and `post_type` are labels and keep it.

`approve` and `schedule` run the checks again: `409 checks_blocking` or
`warnings_unacknowledged`, both with `details.keys`. Acknowledge each open warning of this version
first. Facts may have changed since the screen was loaded, so reload the checks on these errors.
Other conflicts: `task_cancelled`, `plan_paused`, `task_has_scheduled_post`.

`scheduled_at` needs an offset (`Z`, `+05:00`) and lies in the future; show it in `timezone`, the
product's.

**Tasks.** A post written for a task moves it: submitted → `waiting_for_approval`; sent back → as
before; approved → a writing or review task is `completed`. For a publishing task the post's time
is the task's time: scheduling the post schedules the task, and changing the task's time ends the
post's approval.

## Versions

A version never changes. `POST C/versions` needs `version`, the number you see; if the post moved
on, `409 version_conflict` (`details.current_version`). Send any of `title`, `body`,
`remove_image`, `pillar`, `post_type`. A new version is made if the title, the text or the image
changes; `pillar` and `post_type` belong to the post.

- `GET C/versions`, `GET C/versions/{n}`, `GET C/versions/{n}/compare/{m}` (`title_changed`,
  `body_changed`, `image_changed`, `diff` of the visible text).
- `POST C/restore` `{version, from_version}`: the old text and image as a **new** version.
- `POST C/duplicate`: a new post with a copy of the text and image, without task or plan.
- `source`: `manual`, `edit`, `generated`, `revision`, `restore`, `duplicate`, `image`.
- `proposal_id`: the card of Ask Mavio this version was confirmed from, or `null` (`chat.md`).
- `notes`: what the reviewer should check, written by the server or Mavio. Editing the text by
  hand clears them.

## The text

`body` is Telegram HTML: `<b> <i> <u> <s> <tg-spoiler> <a href> <code> <pre> <blockquote>`
(`<strong>`, `<em>`, `<ins>`, `<strike>`, `<del>` are stored as the short names). Links start with
`http://` or `https://`. A literal `<` is `&lt;`, `&` may be `&amp;`. Anything else is a
`400 validation_error` on `body`. Line breaks are kept; spaces at both ends are trimmed.

`preview` of a version is exactly what would be sent: `html` (with `parse_mode: "HTML"`), `text`
(what the reader sees), `length`, `limit` and `links`. Never render `html` other than through your
own allow-list of these tags.

`length` counts **UTF-16 units** of the visible text, which is JavaScript's `string.length`: an
emoji is 2 or more, tags count nothing. `limit` is 4096, or 1024 with an image (Bot API,
`sendMessage.text` and `sendPhoto.caption`). A longer draft can be saved; it has the blocking
check `too_long`.

A version has `tracked_links`; `POST P/content/{id}/track-links` adds them (`tracking.md`).

`content_hash` covers the channel (also the connected channel's id), the HTML and the bytes of the
image.

## Images

`POST C/image` (multipart `file`, `version`): PNG, JPEG or WebP, at most 10 MB, width + height at
most 10000, the longer side at most 20 times the shorter, not animated. The server stores a clean
copy made from the pixels (JPEG, or PNG if transparent); metadata is gone. Read it with
`GET C/versions/{n}/image` (with the session cookie). `400 invalid_image`, `413 file_too_large`.

A version's `image.source` is `uploaded` or `generated` (drawn by Mavio). Mark generated pictures
in the interface.

## Pictures drawn by Mavio

`POST C/image-proposals` `{version, wish?}` asks for a picture for the post's current text
(`202`, takes an `Idempotency-Key`). `wish` is what the person would like, in their own words and
any language, at most 500 characters. **It changes nothing**: the result is a proposal that a
person looks at.

`GET C/image-proposals` (the last 20, newest first) and `GET C/image-proposals/{id}`:

```json
{ "id": "…", "status": "ready", "base_version": 3, "outdated": false, "wish": "…",
  "notes": ["This picture is an illustration made by AI, not a photo of the real thing."],
  "image": { "width": 1024, "height": 1024, "size": 90000, "content_type": "image/jpeg",
             "sha256": "…", "source": "generated" },
  "caption_length": 640, "caption_limit": 1024, "fits_caption": true,
  "run_id": "…", "created_at": "…", "expires_at": "…" }
```

| `status` | Meaning | `image` |
|---|---|---|
| `pending` | being made: follow `run_id` (`agent.md`) | `null` |
| `ready` | look at it: accept or dismiss | set |
| `needs_photo` | it needs a real photo, so nothing was drawn: offer the upload | `null` |
| `failed` | the run failed or was stopped; the run says why, and may be retried | `null` |
| `accepted` | it is on the post | set |
| `dismissed` | thrown away | `null` |

- The bytes: `GET C/image-proposals/{id}/image` (with the session cookie).
- `POST C/image-proposals/{id}/accept` `{version}` (the current one) puts it on the post as a new
  version and returns the post. As with any change, **an approval ends** and a scheduled post
  leaves the schedule. `409 proposal_not_ready`, `version_conflict`.
- `POST C/image-proposals/{id}/dismiss` removes it. A pending one is then not drawn.
- **Show `notes` with the picture**, in the post's language. They say that it is an illustration,
  that written words in it were not checked, or that a real photo is needed.
- `fits_caption` is false when the current text is longer than a caption may be (1024): say so
  before accepting, because the post then cannot be approved until it is shortened.
- `outdated`: the text changed after the picture was asked for. It can still be accepted.
- A proposal nobody accepted is deleted, with its file, after `expires_at` (7 days).
- The post's detail lists the open ones in `open_image_proposals`.

Words are written into a picture only if the wish asks for them and contains them. Mavio never
accepts a picture itself, and automatic drafts get none.

## Checks

`GET C/versions/{n}/checks?scheduled_at=`: computed now, from the facts as they are now.

```json
{"version": 2, "blocking": 1, "warnings_open": 1,
 "items": [{"key": "unsupported_figure:3f0c…", "code": "unsupported_figure", "level": "blocking",
            "detail": "It saves 40% of your time.", "fact_id": null, "fact": null, "quote": null,
            "acknowledged_by": null}],
 "fact_check": {"status": "checked", "reason": null, "checked_at": "…", "planned_for": "…"}}
```

| Code | Level | Meaning |
|---|---|---|
| `empty` | blocking | no text and no image |
| `too_long` | blocking | `detail` is `length/limit` |
| `link_not_allowed` | blocking | not a public `http(s)` address on port 80 or 443 |
| `placeholder` | blocking | `[link]`, `{{name}}`, `example.com` … |
| `cure_claim`, `medicine_advice` | blocking | promises a cure, or advises giving up a treatment |
| `unsupported_figure` | blocking | a price, percentage or count that no confirmed fact gives |
| `unconfirmed_claim` | blocking | repeats a detail nobody has confirmed |
| `unchecked_number` | warning | another number without support |
| `sensitive_topic` | warning | read this closely; `topic` says why (below) |
| `check_limitation` | warning | compare with the limitation named in `detail` |
| `avoided_term` | warning | a term the brand avoids |
| `missing_call_to_action` | warning | only for `promotional` and `announcement` posts |
| `link_text_differs` | warning | the text shows one address, the link goes to another |
| `duplicate` | warning | very like a recent post (`detail`: its number) |
| `fact_contradiction` | warning | the text, or the time of going out, disagrees with a confirmed fact |

`topic` is `null` except for `sensitive_topic`, at most one per topic: `health`, `money` (income,
loans, investment), `promise` (guarantees, "100%", "the best"), `comparison` (other sellers, or a
recorded competitor is named), `legal` (licences, certificates, approval). A `promise` or `legal`
sentence that a confirmed fact states is not flagged. The words looked for are few, so a missing
warning says nothing.

`POST C/versions/{n}/checks/acknowledge` `{key, scheduled_at?}` records that a person saw a warning; it holds for
that version only. `409 check_blocking` for a blocking item, `409 check_not_found` if it is gone.

`cure_claim` and `medicine_advice` are looked for in Uzbek (Latin and Cyrillic), Russian and
English. They go by word stems, so a harmless sentence can be blocked: rewording it helps.

### Against the confirmed facts (`fact_contradiction`)

An AI compares the post, and the moment it is to go out (in the product's time zone, with its
weekday), with the confirmed facts. `detail` is one sentence on what disagrees, in the language of
whoever asked; `fact` is what the fact says, `fact_id` links to it, `quote` is the part of the
post, or `null` when it is the time of going out. Show all three. It is a warning like the others:
acknowledge it, or change the post. It never blocks, changes the text or delays an approved post.

It runs in the background, never on saving: when a post is sent for review, approved or given a
time, when Mavio has written one or a revision of it is accepted, and on request:

`POST C/fact-check` `{version, scheduled_at?}` (`content.edit`, `202` with the checks). Refused
with `402 ai_budget_exceeded`, `409 agent_paused`, `429 throttled`, `503 ai_not_configured`.

`fact_check` says whether it can be relied on, **for this version, this moment and the facts as
they are now**. The moment is `scheduled_at` if you give one, else the approval's time, else the
task's time, else none (only the text is judged).

| `status` | Show |
|---|---|
| `checked` | the findings, or that none was found |
| `running` | checking; read again in a few seconds |
| `not_checked` | not checked (`reason`: `no_confirmed_facts` or `null`); offer to check |
| `failed` | not checked, with `reason` (`ai_budget_exceeded`, `agent_paused`, `ai_not_configured`, `ai_unavailable`, `facts_changed`, …) |

**Never show anything but `checked` as fine.** A new version, another time or a changed fact makes
it `not_checked` again; nothing starts by itself then. With another time only, what was found in
the text (`quote` not `null`) stays listed until that time is checked, and an acknowledgement of
it stays valid; findings about the time itself do not. Approving never waits for it and works
without AI. To have a warning dealt with before approving for a time, ask for the check with that
`scheduled_at`, read the checks with it, and send it with `acknowledge` too. When a finding
appears for an already scheduled post, those who approve are notified.

**What the checks cannot see:** a claim in other words than the patterns above, figures written in
words without a multiplier, a contradiction of a limitation in other words, an invented customer or
testimonial written by hand, text inside an image, and where a link really leads. **A post with no
issue is not thereby true. A person has to read it, above all on health, money and law.**

## Generation and revision

`POST P/content/generate`: `topic`, `objective`, `instructions`, `post_type`, `pillar`, `task_id`,
`plan_id`, `language` (default: the content language). `202` with a run. Stages: `prepare_draft`
(an empty post exists from here on) and `write_draft`. If writing fails, the empty post stays; a
retry writes into it. If a person wrote into it meanwhile, their text stays and the draft is a
suggestion.

`POST C/revise` `{version, instructions}` returns a suggestion (`202`): `pending`, then `ready`.
`GET C/suggestions/{id}`; `…/accept` `{version}` makes a new version
(`409 suggestion_outdated` if the text changed since it was asked for); `…/discard`.

Mavio fits its voice to the product (brand tone, audience, kind of business, post type) and opens
and ends differently from the last posts. What was asked for and not done is in the version's
`notes` ("Not done: …", in the content language), at most three.

Mavio writes from confirmed facts. Figures of the instructions that no fact gives, quotations,
cure claims, advice about medicine and web addresses are removed, after one attempt to have them
rewritten; `notes` say so. The product's website is added as the link.

## Errors

| Status, code | When |
|---|---|
| `409 version_conflict` | the post changed; load it again |
| `409 version_limit_reached`, `content_limit_reached` | 500 versions, 2000 posts |
| `409 content_empty` | nothing to revise or to draw for |
| `409 suggestion_not_ready`, `suggestion_outdated`, `proposal_not_ready` | see above |
| `409 agent_paused`, `run_in_progress`, `429 throttled`, `503 ai_not_configured` | Mavio's work only; writing by hand is never blocked by these |

## What to show the reviewer

The preview with `length`/`limit`; the image; blocking items first, then open warnings; the
version's `notes`; every entry of `links` in full; the exact version number that is being approved.
It is sent then (`publishing.md`).

A tracked link will replace the product's link when tracking is built; until then the link in the
text is the plain address and no clicks are counted.
