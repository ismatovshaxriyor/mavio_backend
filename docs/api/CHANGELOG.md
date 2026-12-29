# Changelog

Changes that break the frontend are marked **BREAKING**.

## Unreleased

- Test server: new accounts are verified at once while it sends no mail (`auth.md`). No endpoint
  changed.
- Guide: `https://mavio.thesofmebel.uz` is connected; how to work on `localhost` against the test
  server, and what to look at on `csrf_failed` (`README.md`). No endpoint changed.
- Pictures drawn by Mavio (`content.md`): `content/{id}/image-proposals` with `accept`, `dismiss`
  and `image`; `409 proposal_not_ready`; run operation `draw_image`; `open_image_proposals` on the
  post; `source` on every image. Usage (`usage.md`): model class `image-standard`, `image_tokens`
  and `images` on records, `image` in `tokens`.
- Guides corrected: the test server's address, sign-in from the same site only, and sentences that
  called finished parts missing. No endpoint changed.
- Owners and admins are notified (`agent_failure`) when something the clock was to do did not
  happen (`agent.md`).
- Agent preferences: new switch `auto_weekly_plan`, `auto_content_drafts` now works, and `GET`
  has `automation` (`agent.md`). The automatic report's default is Monday 09:00.
- Home screens (`overview.md`): `P/overview`, `W/overview`. Products have `pending_approvals`
  and `telegram_status`. Task details have `run` and `posts`; cancelling a task stops its run;
  retrying a writing run puts its task back in progress. `P/weekly-reports?week_start=`.
- The automatic weekly report now comes on `report_day` at `report_time`, not as soon as the
  week ends.
- AI on weekly reports (`reports.md`): report details have `ai`;
  `POST P/weekly-reports/{id}/insights`, `GET P/recommendations`,
  `POST recommendations/{id}/take` and `dismiss`. Run operation `weekly_report`, trigger
  `scheduled` (`requested_by` null). `auto_weekly_report` and `notify_recommendations` now work.
- The report CSV is in the user's language, with times in the product's time zone.
- Reports and goals (`reports.md`): `P/reports/{overview,content,execution}`, `W/performance`,
  `P/weekly-reports` and its CSV, `P/goals/{id}/kpi-entries`. Goals have `progress`; `current`
  of a `published_posts` goal is measured now, of a `manual` one comes from the entries (status
  `manual`). Notification target `weekly_report`.
- Posts are compared with the confirmed facts (`content.md`): new warning `fact_contradiction`,
  `POST content/{id}/fact-check`; checks have `fact_check`, items have `fact_id`, `fact`,
  `quote`; `acknowledge` and reading the checks take `scheduled_at`.
- Ask Mavio (`chat.md`): `P/conversations`, their messages and `stop`, and `P/search`. Run events
  have two more types, `step` and `text`.
- Cards of Ask Mavio (`chat.md`): messages have `proposals`; `GET /proposals/{id}`, `confirm`,
  `dismiss`. Tasks and post versions have `proposal_id`. Audit action `proposal.confirmed`.
- Tracked links, clicks and integration health (`tracking.md`): `P/tracking`, `P/tracking/test`,
  `P/links`, `POST content/{id}/track-links`, `W/integration-health`, the public `/lk/{slug}`.
- A version has `tracked_links` and may have `source: "links"`. New blocking check
  `tracked_link_broken`. Mavio's drafts carry tracked links when tracking is on.
- Goals have `current` and publications (detail) have `clicks`: `{value, status, source, reason}`.
- Telegram connection (`telegram.md`) and publishing (`publishing.md`): approved posts are sent.
- **BREAKING:** `approve` with a time, `schedule` need a connected channel
  (`409 channel_not_connected`). Posts scheduled before must be approved again after connecting.
- Content has the status `published`; `content/summary` counts it.
- **BREAKING:** `content_hash` of an approval and of a version also covers the connected channel.
- Readiness item `telegram_channel` is `ready` or `missing` (was `unavailable`).
- Notes on new error codes of content writes: `post_published`, `publication_in_progress`,
  `publication_uncertain`.
- Review, approval and scheduling of posts (`content.md`): `status`, `submit`, `withdraw`,
  `approve`, `request-changes`, `schedule`, `unschedule`, `content/summary`. Nothing is published.
- **BREAKING:** `cannot_run_reason` no longer has `content_unavailable`. `POST tasks/{id}/start`
  on a writing task of Mavio starts the run that writes its post.
- The calendar has `posts`. `approved_content_changes` of the agent controls is `available`.
  Pending approvals count posts in review.
- `missing_call_to_action` is raised for promotional and announcement posts only.
- Notes of a generated post say what was asked and not done.
- Audit actions `content.submitted|approved|changes_requested|scheduled|unscheduled|approval_ended`.
- Posts (`content.md`): versions, Telegram preview, images, quality checks, generation and
  revision. No approval or publishing yet.
- Stages of a run have `left_out` and `check_amounts`: keys of facts (`pricing`, …, also
  `competitors`, `segments`) from which something was left out, or whose amounts have no unit.
- A fact has `check_amounts`; a run has `nothing_found`.
- Posts that Mavio writes sound more spoken; the rules on facts are unchanged.
- Content check `sensitive_topic` (warning) with `topic`; check items have `topic`.
- A source that corrects itself raises no conflict; `uz` values are in Latin letters.
- Readiness and a strategy version have `missing_basics`: keys of basic facts that are not
  confirmed. It blocks nothing.
- Uzbek in Cyrillic and number words before a multiplier ("икки юз минг") are recognised as
  figures. Amounts are kept as the source writes them.
- A figure of a request that was not used is shown with the words around it; durations are not
  listed.
- A new plan counts week 1 from the first week that the strategy starts in before Friday.
- A second price that conflicts is shown as the other source states it, never completed with
  prices of other sources. Delivery terms are proposed as features, not as pricing.
- New fact key `limitations` (a list), proposed by the analysis and told to every generation, also
  unconfirmed. It is not part of readiness or the checklist.
- Sources that state different values raise a conflict, also on a fact that is not confirmed yet.
- **BREAKING:** a figure that only the instructions, restrictions, focus or revision request state
  is no longer used in generated text. Add it as a confirmed fact to use it.
- Strategy `risks`, the new `notes` of a section suggestion and the new `content.notes` of a weekly
  plan say what to check. Texts marked internal or not for publication do not become facts.

- **BREAKING:** content and interface languages are now `uz` (Uzbek, Latin script), `ru` and
  `en-US`. Spanish (`es`) is removed; stored settings were moved to `en-US`.
- **BREAKING:** the user field `ui_language` is renamed to `lang_id` in `GET`/`PATCH /me` and in
  every response that holds the user. The old name is ignored, like any unknown field.
- Notes that the server writes into a strategy are in the content language.
- A generation whose text cannot be supported keeps the sound parts and ends `partial` with the
  warning `section_left_empty`, instead of failing.
- Figures written with number words or suffixes ("45 ming", "2 mln", "45 тыс.", "320k") are
  recognised.
- Weekly plans (`weekly-plans.md`), tasks (`tasks.md`) and the calendar (`calendar.md`).
- `POST …/strategies/versions/{id}/approve` accepts `generate_week_01`; versions have
  `linked_weekly_plans`.
- **BREAKING:** `source` of `waiting_for_approval` and `pending_approvals` is now `approvals`; they
  count strategy drafts, weekly plan drafts and tasks that wait for approval.
  `weekly_plan_activation` of the agent controls is `available`.
- New audit actions `weekly_plan.approved|rejected|paused|resumed`, `task.approved|cancelled`;
  `approval` notifications with `target_type` `weekly_plan`.

- Marketing strategy (`strategy.md`): readiness, generation with a draft that fills as the run works,
  writing by hand, section edits, AI revision of one section as a suggestion, approve and reject,
  copy, history and comparison, under `/products/{id}/strategies`. A version lists its
  `open_suggestions`.
- Website analysis: a figure is now recognised however its thousands and decimals are written
  ("45 000", "45,000", "45.000"), so prices are no longer lost. Audience pain points, outcomes and
  buying triggers that hold a figure the source does not have are left out.
- **BREAKING:** `waiting_for_approval` in `GET /products/{id}/agent` and `pending_approvals` in
  `GET /workspaces/{id}/agent-activity` are now `measured` numbers, not `unavailable`.
- `strategy_activation` and `active_strategy_changes` of the agent controls are `available`.
- New error codes `strategy_not_ready`, `version_not_editable`, `strategy_incomplete`,
  `section_empty`, `suggestion_not_ready`; new run error code `strategy_not_ready`; new audit actions
  `strategy.approved`, `strategy.rejected`; `approval` notifications with `target_type`
  `strategy_version`.

- Website and source analysis: `POST /products/{id}/analysis` (`agent.md`). It proposes facts,
  audience suggestions and competitors for review; nothing is confirmed or published.
- Agent runs: `GET /products/{id}/runs`, `GET /runs/{id}`, live events `GET /runs/{id}/events`
  (server-sent events), `POST /runs/{id}/cancel` and `/retry`.
- Agent: `GET /products/{id}/agent`, `/agent/pause`, `/agent/resume`, `/agent/controls`,
  `/agent/preferences`, and `GET /workspaces/{id}/agent-activity`.
- Facts and conflicts have a new field `evidence_quote`; competitors a new field `origin`; the
  onboarding object a new field `analysis`. Audience segments and competitors can now come from the
  analysis. Deleting a proposed fact, suggestion or competitor keeps it from being proposed again.
- New error codes `agent_paused`, `run_in_progress`, `run_finished`, `run_not_retryable`,
  `nothing_to_analyze`, `source_not_ready`; new audit actions `agent.paused`, `agent.resumed`.
- Usage records of agent work carry the run's id in `run_id`.
- A suggested primary segment does not block a person's own: it becomes `secondary` when they
  create or choose another primary.
- Archiving a product stops its runs. `Last-Event-ID` is an allowed CORS request header.

- AI budget and usage (`usage.md`): `GET /workspaces/{id}/usage`, `/usage/products`,
  `/usage/records`, `GET` and `PUT /budget`, `GET /billing`. Every workspace has a monthly limit,
  50.00 USD by default. Money is a string in USD; token counts are never a measure of the limit.
- New error codes `ai_budget_exceeded` (402, seen as a run error) and `ai_not_configured` (503).
- `budget` notifications at 80, 90 and 100%, new audit action `budget.changed`.

- Products: list, create, update, archive, restore, delete and icon; onboarding state and finish;
  marketing goals (`products.md`).
- Product Intelligence: knowledge sources (website, page, document, note), facts, conflicts,
  audiences, competitors, brand guidelines and the overview (`intelligence.md`).
- New permission `product.manage` (owner and admin) in `membership.permissions`.
- New audit actions for products, sources, facts, conflicts, onboarding, goals and brand. Entries of
  a deleted product are shown only to members with access to all products.
- New error codes `product_archived`, `file_too_large`; `Idempotency-Key` on creating products and
  sources. First `multipart/form-data` requests.
- Reading sources is limited to 30 per hour per product and 60 per hour per user.
- Changing or removing a product icon is recorded as `product.updated`.

- Foundation: error format, session and CSRF conventions, cursor pagination, request id.
- Screen-to-endpoint map in `screens.md`.
- Accounts: CSRF endpoint, register, sign-in, sign-out, email verification, password reset, profile,
  password and email change, session list and revocation (`auth.md`).
- Workspaces, roles, members, product access, invitations, leave and ownership transfer
  (`workspaces.md`).
- Notifications and preferences (`notifications.md`); audit history (`audit.md`).
- `Idempotency-Key` on creating workspaces and invitations.
- **BREAKING** (against the foundation notes): the CSRF header is now required on anonymous writes
  too; users with an unverified email get `403 email_not_verified` outside `/auth` and `/me`.
- **BREAKING**: `POST /auth/verify-email` needs the account's `password` unless the browser is
  signed in to that account (new codes `password_required`, `invalid_password`).
- **BREAKING**: `POST /auth/confirm-email-change` follows the same rule: the account's session or
  its `password`.
- Sign-in limit is now per email and network address, with a wider per-email limit.
- Invitation email limits (`429`, `503` on creating and resending).
- Pending invitations are revoked when their sender is removed, leaves or loses `members.manage`.
- A notice goes to the old address after an email change.
- The invitation link is accepted with `POST /invitations/accept` and the token in the body, not
  `/invitations/{token}/accept`.
