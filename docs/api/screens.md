# Screens and endpoints

Status `ready`: the endpoints exist and are described in the module files; a note in brackets names
what on the screen is not available. Status `planned`: the screen cannot be built yet, and paths that
do not exist may still change.

All paths are under `/api/v1`. `P` = `/products/{id}`, `W` = `/workspaces/{id}`.

The design lists English and Spanish (and German) on the settings screens (182, the agent
preferences, workspace creation, settings and the profile). The product offers `uz` (Uzbek, Latin
script), `ru` and `en-US` instead, for content and for the interface. Translating buttons and menus
is the frontend's work; the backend only stores the choice.

## Overview and products

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 01 | Overview, active product (light) | `P/overview`, `P/agent/pause` | ready (no explanation of why the agent does what it does, and no charts beyond clicks by day) |
| 02 | Overview, active product (dark) | `P/overview`, `P/agent/pause` | ready (as screen 01) |
| 03 | Overview, first-time workspace | `W/overview`, `POST W/products` | ready |
| 04 | Overview, waiting for approval | `P/overview`, `P/content/{id}/approve`, `P/strategies/versions/{id}/approve`, `P/weekly-plans/{id}/approve` | ready (the post's text is read from the post) |
| 05 | Overview, paused and failed | `P/overview`, `P/agent/resume`, `P/publications/{id}/retry`, `P/integrations/telegram/token` | ready |
| 06 | Overview, collapsed sidebar | `P/overview` | ready (as screen 01) |
| 07 | Workspace overview, multiple products | `W/overview` | ready (AI use is in money, not tokens) |
| 08 | All products, grid view | `GET W/products`, `W/overview`, `P/archive`, `P/restore` | ready (filtering by agent state or Telegram is the frontend's) |
| 09 | All products, list view | `GET W/products`, `W/overview`, `P/archive`, `P/restore` | ready (as screen 08) |
| 10 | Product switcher, expanded | `GET W/products?q=`, `W/agent-activity` | ready |
| 11 | Product switcher, search | `GET W/products?q=`, `W/agent-activity` | ready |
| 12 | Workspace overview, no products | `W/overview`, `POST W/products` | ready |
| 13 | Archive product dialog | `POST P/archive` (scheduled posts stay, but are `blocked` with `product_archived` when their time comes) | ready |

## Onboarding

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 14 | Onboarding 1: create product from website | `POST W/products`, `PUT P/icon`, `P/onboarding`, `POST P/sources`, `POST P/analysis` | ready |
| 15 | Onboarding 1: create product manually | `POST W/products`, `GET`/`PATCH P/onboarding`, `PUT P/icon`, `POST P/facts` (main features) | ready |
| 16 | Onboarding 2: AI analysis in progress | `POST P/analysis`, `GET /runs/{id}`, `/runs/{id}/events`, `P/onboarding` | ready |
| 17 | Onboarding 2: AI analysis partially failed | `GET /runs/{id}` (`warnings`), `POST P/analysis`, `/runs/{id}/retry`, `P/onboarding` | ready |
| 18 | Onboarding 3: review intelligence | `GET P/onboarding`, `GET`/`POST P/facts`, `PATCH P/facts/{id}`, `POST P/facts/{id}/confirm` | ready |
| 19 | Onboarding 4: audience and positioning | `P/audiences` (suggestions from the analysis), `P/competitors`, `P/facts` (differentiators), `GET P/onboarding` | ready |
| 20 | Onboarding 5: marketing goals | `P/goals`, `GET`/`PATCH P/onboarding` (Telegram views, reactions and subscribers cannot be measured) | ready |
| 21 | Onboarding 6: brand preferences | `GET`/`PUT P/brand`, `P/onboarding` (no sample post yet; Telegram is connected later) | ready |
| 22 | Onboarding 7: review and finish | `GET P`, `GET P/onboarding`, `GET P/intelligence`, `POST P/onboarding/finish` | ready |
| 23 | Onboarding setup completed | `POST P/onboarding/finish`, `P/overview`, `GET P/intelligence` | ready |
| 24 | Onboarding 3: review intelligence (dark) | `GET P/onboarding`, `GET`/`POST P/facts`, `PATCH P/facts/{id}`, `POST P/facts/{id}/confirm` | ready |

## Product Intelligence

"Limitations" is not in the design. Show it as its own card on screen 25 and in the review of
screens 18 and 24 (a list with its state, like "Key features"), and offer it when a fact is added.
Sources that disagree use screen 30. Notes to check belong to the review screens 39, 40 and 46.

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 25 | Product Intelligence overview | `GET P/intelligence`, `P/facts`, `P/conflicts`, `POST P/sources/{id}/resync`, `POST P/analysis` | ready |
| 26 | Knowledge base, populated | `GET P/sources`, `P/sources/{id}/resync`, `DELETE P/sources/{id}` | ready |
| 27 | Knowledge base, empty | `GET P/sources` | ready |
| 28 | Add knowledge source dialog | `POST P/sources` | ready |
| 29 | Source details drawer | `GET P/sources/{id}`, `POST P/sources/{id}/resync`, `POST P/analysis` (`source_id`), `DELETE P/sources/{id}` | ready |
| 30 | Conflict review dialog | `GET P/conflicts`, `POST P/conflicts/{id}/resolve` | ready |
| 31 | Audience | `GET`/`POST P/audiences`, `PATCH`/`DELETE P/audiences/{id}` | ready |
| 32 | Competitors | `P/competitors` | ready |
| 33 | Brand guidelines | `GET`/`PUT P/brand` (no sample draft yet) | ready |
| 34 | Knowledge base (dark) | `GET P/sources`, `P/sources/{id}/resync`, `DELETE P/sources/{id}` | ready |

## Strategy and weekly plans

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 35 | Strategy, empty state | `GET P/strategies/readiness`, `GET P/strategies/current`, `POST P/strategies/generate`, `POST P/strategies/versions` | ready |
| 36 | Generate strategy configuration dialog | `POST P/strategies/generate`, `P/goals`, `P/audiences` | ready |
| 37 | Strategy generation in progress | `GET /runs/{id}`, `/runs/{id}/events`, `/runs/{id}/cancel`, `GET P/strategies/current` | ready |
| 38 | Strategy generation failed or partial | `/runs/{id}/retry`, `GET P/strategies/versions/{id}`, `PUT …/sections/{section}` | ready |
| 39 | Review generated strategy draft | `GET P/strategies/versions/{id}`, `PUT …/sections/{section}`, `…/approve`, `…/reject`, `POST P/strategies/generate` | ready |
| 40 | Strategy section AI revision drawer | `PUT P/strategies/versions/{id}/sections/{section}`, `POST P/strategies/versions/{id}/revise-section`, `GET P/strategies/versions/{id}/suggestions/{id}`, `P/strategies/versions/{id}/suggestions/{id}/accept`, `P/strategies/versions/{id}/suggestions/{id}/discard` | ready |
| 41 | Strategy approval confirmation | `POST P/strategies/versions/{id}/approve` (`generate_week_01`) | ready |
| 42 | Active strategy overview | `GET P/strategies/current`, `…/versions`, `…/versions/{id}/draft`, `P/weekly-plans` (no pause of a strategy, measured visits or improvement proposals) | ready |
| 43 | Active strategy overview (dark) | `GET P/strategies/current`, `…/versions/{id}/draft` (as screen 42) | ready |
| 44 | Weekly plans list and history | `GET P/weekly-plans` | ready |
| 45 | Generate weekly plan configuration | `POST P/weekly-plans/generate` (no previous UTM results) | ready |
| 46 | Weekly plan draft review | `GET`/`PUT P/weekly-plans/{id}`, `P/weekly-plans/{id}/approve`, `P/weekly-plans/{id}/reject` | ready |
| 47 | Weekly plan task editing drawer | `PUT P/weekly-plans/{id}` (tasks of a draft) | ready |
| 48 | Weekly plan approval confirmation | `POST P/weekly-plans/{id}/approve` | ready |
| 49 | Weekly plan in execution | `GET P/weekly-plans/{id}`, `P/weekly-plans/{id}/pause`, `P/weekly-plans/{id}/resume`, `GET P/tasks?plan_id=` | ready |
| 50 | Weekly plan with blocked or failed tasks | `GET P/tasks?attention=true`, `P/tasks/{id}/retry`, `P/tasks/{id}/schedule`, `P/tasks/{id}/cancel` | ready |
| 51 | Completed weekly plan: review and optimization | `GET P/weekly-plans/{id}`, `GET P/tasks?plan_id=`, `GET P/weekly-reports?week_start=`, `GET P/weekly-reports/{id}`, `/recommendations/{id}/take` | ready (clicks, not visits; sign-ups are not measured) |
| 52 | Strategy history | `GET P/strategies/versions`, `…/versions/{id}`, `…/versions/{id}/draft` | ready |
| 53 | Strategy version comparison and change impact | `GET P/strategies/versions/{id}/compare/{other_id}`, `…/versions/{id}/draft` | ready |

## Ask Mavio

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 54 | New conversation | `P/conversations`, `P/conversations/{id}/messages` | ready (suggested questions are the frontend's own) |
| 55 | Active conversation | `P/conversations/{id}/messages`, `P/conversations/{id}/stop` | ready (to regenerate, send the question again) |
| 56 | Active conversation (dark) | `P/conversations/{id}/messages`, `P/conversations/{id}/stop` | ready (to regenerate, send the question again) |
| 57 | Conversation history, expanded | `P/conversations` | ready |
| 58 | Conversation history search | `P/conversations` | ready |
| 59 | Context reference picker | `P/search` | ready |
| 60 | Agent working: activity summary | `P/conversations/{id}/messages`, `P/conversations/{id}/stop` | ready (steps appear as they are done; no pending ones are known ahead) |
| 61 | Task proposal confirmation | `/proposals/{id}/confirm`, `/proposals/{id}/dismiss` | ready |
| 62 | Task created from proposal | `/proposals/{id}/confirm`, `P/tasks` | ready |
| 63 | Content proposal cards | `/proposals/{id}/confirm`, `/proposals/{id}/dismiss` | ready |
| 64 | Weekly plan proposal | `/proposals/{id}/confirm`, `/proposals/{id}/dismiss` | ready (confirming starts the generation; the draft plan comes from its run) |
| 65 | Strategy improvement proposal | `/proposals/{id}/confirm`, `/proposals/{id}/dismiss` | ready (confirming asks for a suggestion, accepted as usual) |
| 66 | Publishing approval required | `P/conversations/{id}/messages`, `P/content/{id}/approve` | ready (Mavio says who publishes; the approve button is the post's own) |
| 67 | Performance summary with sources | `P/conversations/{id}/messages` | ready |
| 68 | Tool execution failed or partially completed | `P/conversations/{id}/messages`, `/runs/{id}/retry` | ready (a step that failed is shown; ask again to repeat it) |
| 69 | Missing product context | `P/conversations/{id}/messages`, `P/sources` | ready |
| 70 | AI usage limit reached | `P/conversations/{id}/messages`, `W/usage` | ready |
| 71 | Product switching with isolated history | `W/products`, `P/conversations` | ready |

## Tasks and calendar

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 72 | Tasks, list view | `GET P/tasks`, `GET P/tasks/summary` (no date range filter; use the calendar) | ready |
| 73 | Tasks, board view | `GET P/tasks` | ready |
| 74 | Tasks, empty state | `GET P/tasks` | ready |
| 75 | Tasks needing attention, filtered | `GET P/tasks?attention=true` | ready |
| 76 | Create task drawer | `POST P/tasks` (no marketing objective field, no "Run now" for Mavio) | ready |
| 77 | Task details: planned | `GET P/tasks/{id}`, `P/tasks/{id}/schedule`, `P/tasks/{id}/start`, `PATCH P/tasks/{id}`, `P/tasks/{id}/cancel` | ready |
| 78 | Task details: agent working | `GET P/tasks/{id}` (`run`), `/runs/{id}/events`, `P/tasks/{id}/cancel` | ready (writing tasks only; Mavio runs no other type) |
| 79 | Task details: waiting for approval | `GET P/tasks/{id}` (`posts`), `P/content/{id}/submit`, `P/content/{id}/approve`, `P/content/{id}/request-changes` | ready (a written draft is sent for review by a person) |
| 80 | Task details: completed with result | `GET P/tasks/{id}` (its `posts`), `P/publications` | ready |
| 81 | Task details: blocked by dependency | `GET P/tasks/{id}`, `P/tasks/{id}/schedule`, `P/tasks/{id}/cancel` | ready |
| 82 | Task details: failed, with recovery | `GET P/tasks/{id}` (`run`), `/runs/{id}/retry`, `P/tasks/{id}/retry`, `P/tasks/{id}/cancel` | ready (writing tasks; no syncing of channel figures: Telegram gives none) |
| 83 | Calendar, month view | `GET P/calendar?from&to` | ready |
| 84 | Calendar, week view | `GET P/calendar?from&to` | ready |
| 85 | Calendar, day view | `GET P/calendar?from&to` | ready |
| 86 | Calendar with unscheduled activities | `GET P/calendar?from&to`, `POST P/tasks/{id}/schedule` | ready |
| 87 | Calendar event details | `GET P/tasks/{id}`, `P/tasks/{id}/schedule`, `P/tasks/{id}/cancel` | ready |
| 88 | Reschedule dialog with approval impact | `POST P/tasks/{id}/schedule` (no conflict check for posts) | ready |
| 89 | Tasks, list view (dark) | `GET P/tasks` | ready |
| 90 | Calendar, week view (dark) | `GET P/calendar?from&to` | ready |
| 91 | Task cancellation: execution impact dialog | `GET P/tasks/{id}/cancel-impact`, `POST P/tasks/{id}/cancel` | ready |

## Content Studio and publishing

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 92 | Content Studio, list view | `P/content`, `P/content/summary` | ready (publishing date is `scheduled_at`) |
| 93 | Content Studio, grid view | `P/content` | ready |
| 94 | Content Studio, empty state | `P/content` | ready |
| 95 | Needs review queue | `P/content` | ready (no warning summary in the list: load the checks) |
| 96 | Create content: AI or manual | `P/content`, `P/content/generate` | ready |
| 97 | Generate content configuration | `P/content/generate` | ready |
| 98 | Content generation in progress | `/runs/{id}`, `/runs/{id}/events` | ready |
| 99 | Content generation failed, with recovery | `/runs/{id}`, `/runs/{id}/retry` | ready |
| 100 | Editor: AI-generated draft | `P/content/{id}/versions`, `P/content/{id}/submit` | ready |
| 101 | Editor: manual draft | `P/content`, `P/content/{id}/versions`, `P/content/{id}/submit` | ready |
| 102 | Editor: inline AI revision | `P/content/{id}/revise` | ready (whole text, not a selection) |
| 103 | Editor: revision comparison | `P/content/{id}/versions`, `P/content/{id}/revise` | ready |
| 104 | Editor: Telegram preview | `P/content/{id}/versions` | ready |
| 105 | Editor: brand and quality warnings | `P/content/{id}/versions/{number}/checks`, `P/content/{id}/fact-check` | ready (rule checks and the comparison with confirmed facts; no other AI recommendations) |
| 106 | Editor: version history | `P/content/{id}/versions`, `P/content/{id}/restore` | ready |
| 107 | Editor: version comparison | `P/content/{id}/versions` | ready |
| 108 | Content review, awaiting approval | `P/content/{id}/approve`, `P/content/{id}/request-changes` | ready |
| 109 | Content review: request changes | `P/content/{id}/request-changes` | ready (no "revise it for me" in the same request: use `revise`) |
| 110 | Approve and schedule confirmation | `P/content/{id}/approve`, `P/content/{id}/schedule`, `P/content/{id}/publish` | ready |
| 111 | Content changed after approval | `P/content/{id}/versions`, `P/content/{id}/submit` | ready ("revert to approved" is `restore`, then approve again) |
| 112 | Scheduled content details | `P/content/{id}/schedule`, `P/content/{id}/unschedule`, `P/calendar` | ready |
| 113 | Publishing in progress | `P/publications` | ready (read the publication again every few seconds) |
| 114 | Published content details | `P/publications/{id}`, `P/content/{id}/duplicate` | ready (clicks only; signups are not measured) |
| 115 | Publishing failed, with recovery | `P/publications/{id}/retry` | ready |
| 116 | Publishing outcome uncertain | `P/publications/{id}/mark-published`, `P/publications/{id}/confirm-not-sent` | ready |
| 117 | Content editor (dark) | `P/content/{id}/versions`, `P/content/{id}/submit` | ready |
| 118 | Content Studio (dark) | `P/content`, `P/content/summary` | ready |
| 119 | Editor without a connected Telegram channel | `P/content/{id}/versions`, `P/integrations/telegram` | ready |

A picture drawn by Mavio (no screen of its own yet; part of the editor, 100 and 101):
`P/content/{id}/image-proposals` and its `accept`, `dismiss` and `image` (`content.md`).

## Integrations, Telegram and tracking

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 120 | Integrations overview | `P/integrations/telegram`, `P/tracking` | ready |
| 121 | Integrations, no connected channels | `P/integrations/telegram` | ready |
| 122 | Integrations overview (dark) | `P/integrations/telegram`, `P/tracking` | ready |
| 123 | Telegram setup 1: introduction | `P/integrations/telegram` | ready |
| 124 | Telegram setup 2: create bot | `P/integrations/telegram` | ready |
| 125 | Telegram setup 3: enter bot token | `P/integrations/telegram/token` | ready |
| 126 | Telegram setup: token validation failed | `P/integrations/telegram/token` | ready |
| 127 | Telegram setup 4: connect channel | `P/integrations/telegram/channel` | ready |
| 128 | Telegram setup 5: verify permissions | `P/integrations/telegram/verify` | ready |
| 129 | Telegram setup: missing permissions | `P/integrations/telegram/verify` | ready |
| 130 | Telegram setup: connection test | `P/integrations/telegram/verify` | ready |
| 131 | Telegram setup: optional test publication | `P/integrations/telegram/test-post` | ready |
| 132 | Telegram setup 6: publishing preferences | `P/integrations/telegram/preferences` | ready (time zone is the product's, notices follow each person's settings) |
| 133 | Telegram setup 7: review and finish | `P/integrations/telegram` | ready |
| 134 | Telegram connected successfully | `P/integrations/telegram` | ready |
| 135 | Telegram integration details, connected | `P/integrations/telegram`, `P/integrations/telegram/verify` | ready |
| 136 | Telegram connection degraded | `P/integrations/telegram`, `P/integrations/telegram/verify` | ready |
| 137 | Telegram authentication failed | `P/integrations/telegram`, `P/integrations/telegram/token` | ready |
| 138 | Replace bot token | `P/integrations/telegram/token` | ready |
| 139 | Reconnect Telegram | `P/integrations/telegram/token`, `P/integrations/telegram/verify` | ready |
| 140 | Change channel confirmation | `P/integrations/telegram/channel` | ready |
| 141 | Disconnect confirmation | `P/integrations/telegram/disconnect` | ready |
| 142 | Telegram activity history | `P/integrations/telegram/activity` | ready |
| 143 | Telegram integration details (dark) | `P/integrations/telegram`, `P/integrations/telegram/verify` | ready |
| 144 | Tracked links and UTM configuration | `P/tracking`, `P/content/{id}/track-links` | ready |
| 145 | Test tracked link and verification | `P/tracking/test`, `P/links/{id}` | ready (the person opens the test link; then read it) |
| 146 | Workspace integration health | `W/integration-health`, `W/integration-health/check` | ready |

## Reports and goals

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 147 | Performance overview | `P/reports/overview` | ready |
| 148 | Performance overview (dark) | `P/reports/overview` | ready |
| 149 | Date range comparison | `P/reports/overview` | ready (presets are the frontend's) |
| 150 | Reports, empty state | `P/reports/overview` | ready |
| 151 | Metric definitions and data sources | `P/reports/overview` | ready |
| 152 | Content performance overview | `P/reports/content` | ready (no objective column; titles are filtered by the frontend) |
| 153 | Content performance details | `P/reports/content` | ready (no AI interpretation yet) |
| 154 | Tracked links performance | `P/links`, `P/reports/content` | ready (no last click time) |
| 155 | Content performance, tracking unavailable | `P/reports/content`, `P/tracking` | ready |
| 156 | Marketing goal progress | `P/goals` | ready |
| 157 | Manual KPI update | `P/goals/{id}/kpi-entries` | ready |
| 158 | Goal measurement unavailable | `P/goals` | ready |
| 159 | Execution performance | `P/reports/execution` | ready |
| 160 | Execution problems and bottlenecks | `P/reports/execution` | ready |
| 161 | Weekly reports list and history | `P/weekly-reports` | ready |
| 162 | Generate report configuration | `P/weekly-reports` | ready (no sections or instructions; AI is asked for afterwards) |
| 163 | Report generation in progress | `/runs/{id}`, `/runs/{id}/events` | ready |
| 164 | Weekly report details | `P/weekly-reports/{id}` | ready |
| 165 | Weekly report with partial data | `P/weekly-reports/{id}` | ready (partial data is marked; a failed AI part can be asked for again) |
| 166 | Weekly report details (dark) | `P/weekly-reports/{id}` | ready |
| 167 | Weekly report export | `P/weekly-reports/{id}/export.csv` | ready (CSV; copying the summary is the frontend's) |
| 168 | AI insights and evidence | `P/weekly-reports/{id}`, `…/insights` | ready |
| 169 | Optimization recommendations | `P/recommendations` | ready |
| 170 | Proposed plan adjustment | `P/recommendations`, `/recommendations/{id}/take`, `/proposals/{id}` | ready (a new draft or task from a card; an approved plan is not edited) |
| 171 | Workspace performance summary | `W/performance` | ready |

## Agent activity and controls

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 172 | Agent activity overview | `GET P/agent`, `P/runs` ("Waiting for approval" counts strategy drafts, plan drafts and tasks) | ready |
| 173 | Agent activity overview (dark) | `GET P/agent`, `P/runs` (as screen 172) | ready |
| 174 | Agent run, live execution | `GET /runs/{id}`, `/runs/{id}/events`, `/runs/{id}/cancel` (analysis and strategy runs) | ready |
| 175 | Agent run, completed | `GET /runs/{id}` (what it made is read in its own module) | ready |
| 176 | Agent run, failed or partial | `GET /runs/{id}`, `/runs/{id}/retry`, `POST P/analysis` | ready |
| 177 | Pause agent confirmation | `POST P/agent/pause` (nothing is scheduled to publish yet) | ready |
| 178 | Resume agent with overdue actions | `P/agent/resume-preview`, `P/agent/resume`, `P/publications/{id}/retry` | ready (posts only; handle each with the publication and content calls) |
| 179 | Workspace agent activity | `W/agent-activity` (pending approvals count strategy drafts) | ready |
| 180 | Agent controls: assisted autonomy | `GET P/agent/controls` | ready |
| 181 | Agent preferences | `GET`/`PUT P/agent/preferences` (schedules and switches have no effect yet) | ready |

## Product settings

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 182 | Product settings, general | `GET`/`PATCH P`, `PUT`/`DELETE P/icon` (the language is a workspace setting) | ready |
| 183 | Product danger zone | `POST P/archive`, `POST P/restore`, `DELETE P` | ready |
| 184 | Delete product confirmation | `DELETE P` | ready |

## Workspace, members, AI usage, billing, notifications and audit

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 185 | Workspace settings, general | `GET W`, `PATCH W`, `POST W/transfer-ownership` | ready |
| 186 | Workspace members overview | `GET W/members`, `GET W/invitations` | ready |
| 187 | Invite member | `POST W/invitations`, `GET W/products` (product picker) | ready |
| 188 | Member product access permissions | `GET W/members/{id}`, `PATCH W/members/{id}`, `GET W/products` (product picker) | ready |
| 189 | Pending invitations | `GET W/invitations`, `POST W/invitations/{id}/resend`, `POST W/invitations/{id}/revoke` | ready |
| 190 | Role change or removal confirmation | `PATCH W/members/{id}`, `DELETE W/members/{id}` | ready |
| 191 | AI usage, workspace overview | `GET W/usage` (USD only; run counts are not given) | ready |
| 192 | AI usage by product | `GET W/usage/products` (run counts are not given) | ready |
| 193 | Detailed AI usage records | `GET W/usage/records` (`run_id` links to `/runs/{id}`; the run number is not repeated) | ready |
| 194 | Configure AI budget limits | `GET W/budget`, `PUT W/budget` (warnings at 80, 90 and 100% are fixed) | ready |
| 195 | AI usage limit reached | `GET W/usage`, `W/budget`; the error `ai_budget_exceeded` (no feature raises it yet) | ready |
| 196 | Billing and plan | `GET W/billing` (pilot plan; no invoices, payment or product allowance) | ready |
| 197 | Notification center | `GET W/notifications`, `GET W/notifications/unread-count`, `POST W/notifications/{id}/read`, `POST W/notifications/read-all` | ready |
| 198 | Notifications, empty state | `GET W/notifications` | ready |
| 199 | Notification preferences | `GET W/notifications/preferences`, `PUT W/notifications/preferences` | ready |
| 208 | Workspace audit history | `GET W/audit` | ready |

## Authentication and account

| # | Screen | Endpoints | Status |
|---|---|---|---|
| 200 | Sign in | `GET /auth/csrf`, `POST /auth/login` | ready |
| 201 | Create account | `POST /auth/register` | ready |
| 202 | Forgot password | `POST /auth/forgot-password` | ready |
| 203 | Reset password | `POST /auth/reset-password` | ready |
| 204 | Email verification | `POST /auth/verify-email`, `POST /auth/resend-verification` | ready |
| 205 | Workspace setup: create or join | `GET /workspaces`, `POST /workspaces`, `GET /invitations`, `POST /invitations/{id}/accept`, `POST /invitations/accept` | ready |
| 206 | Account profile | `GET /me`, `PATCH /me`, `POST /me/email`, `POST /auth/confirm-email-change` | ready |
| 207 | Account security and sessions | `POST /me/password`, `GET /me/sessions`, `DELETE /me/sessions/{id}`, `POST /me/sessions/revoke-others`, `POST /auth/logout` | ready |
