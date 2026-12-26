# AI providers: administrator guide

Internal. Nothing here belongs in `docs/api/`: the API shows only the aliases `reasoning-standard`
and `fast-extract`.

Everything is managed in the Django admin under **AI**. Provider keys are not environment
variables, and the server never uses keys or profiles found on the machine.

## Add a provider

1. **Provider credentials → Add.** Pick the adapter (`anthropic`, `openai`, `gemini`), a name and
   the API key. The key is write-only: it is encrypted on save and never shown again, only its last
   four characters. Leave the field empty when editing to keep it.
2. In the list, select the credential and run **Add the known models**. It creates the models with
   their list prices, **disabled**, and adds them to the routes in the default order.
3. Check the prices against the provider's pricing page. In **AI models**, select the ones to use
   and run **Enable**. A model without input and output prices cannot be enabled.
4. Select the credential and run **Check (sends small paid requests)**. A Celery worker on the `ai`
   queue must be running. Reload the credential to see the result for each model (connection,
   structured output, tool call, streaming) and what the check cost. The cost is on your provider
   account, is charged to no workspace and is recorded as platform spending. The check sets the
   capability flags; you can
   correct them by hand. It never runs by itself.

One credential is enough. With none usable, AI features answer `ai_not_configured`.

### Anthropic: data retention

`claude-opus-5-6` requires **30-day data retention** on the Anthropic organization. An
organization with zero data retention cannot use it: check this before enabling the model.

## Add an OpenAI-compatible service

Adapter `openai_compatible` with a `base_url`, for example `https://llm.example.com/v1`. It must be
https and resolve only to public addresses. For a local server (Ollama, vLLM) set the environment
variable `AI_ALLOWED_LOCAL_BASE_URLS` to the exact URL(s), comma separated, and restart web and
workers. Changing the URL asks for the key again.

Then add the models by hand in **AI models**: provider model id, prices (0 is allowed for your own
hardware), context window, max output tokens. Run the check: tool calls and streaming are used only
where it confirmed them. Where structured output is missing, JSON is asked for in the prompt and
validated. Finally add the model to the routes.

## Change the order

**Model routes** lists, for each alias, the models by `position`; the lowest is tried first. Edit
the positions in the list. The next model is used only when one is unreachable, rate limited or its
key is refused. A safety refusal is never retried with another provider.

A model that fails three times in a minute is skipped for that minute.

## A model for a job

A route has a **job**. Empty means the general route of the alias, used for every job. A route with
a job is for that job only: its models are tried first, by position, then the general route; a
model listed in both is tried once. Without any job route everything goes by the general route.

| Job | What it is | Alias it asks for |
|---|---|---|
| `analysis` | reading a product's site | `fast-extract` and `reasoning-standard` |
| `strategy` | writing a strategy, revising a section | `fast-extract` and `reasoning-standard` |
| `plan` | a weekly plan | `reasoning-standard` |
| `writing` | a new post | `reasoning-standard` |
| `revising` | rewriting a post on request | `reasoning-standard` |
| `chat` | the chat | `reasoning-standard` (tool calls) |
| `checking` | checking a post against confirmed facts | `fast-extract` |
| `report` | the weekly report | `reasoning-standard` |
| `image` | a picture for a post: describing it, then drawing it | `reasoning-standard`, then `image-standard` |

A route is per alias **and** job: to give analysis one model for everything, add it under both
aliases. A job's model that lacks what the job needs (tool calls for chat) is passed over.
`Add the known models` only fills the general routes.

## Pictures

A picture is drawn by an **image model**: one whose **Makes images** is *yes*. Such a model is
used for `image-standard` only, and no other model ever is. Gemini and OpenAI can make pictures;
Anthropic and OpenAI-compatible services cannot.

Its prices: input and text output per million tokens as for any model, and **one** of

- **Image output price** (USD per million image tokens) with **Image tokens at most**: the most one
  1K picture is billed as. That much is reserved before drawing, so do not set it too low.
- **Price per image**, for a provider that bills the picture as a whole.

Without one of them the model cannot be enabled.

**Google, to be confirmed before first use.** `Add the known models` adds, disabled,
`gemini-nano-banana-3` (input 1.50, text output 7.50, image output 30.00) and
`gemini-3.1-flash-lite-image` (0.25, 1.50, 30.00), 1120 image tokens for a 1K picture (about 0.034
USD). These come from a summary of Google's pricing page of 2026-12-26, not from the page: check
the names, the prices and the tokens on the page before enabling. The context window and output
limit of these entries are our own caution.

**OpenAI:** no model or price is filled in. Add the image model by hand: its id, *Makes images:
yes*, and the prices and image tokens from OpenAI's page.

The **check** of an image model makes one 1K picture, the cheapest way (low quality where there
is such a thing), recorded as platform spending.

Then add the model to **Model routes** under `image-standard` (the known ones are added). Drawing
also needs a text model for `reasoning-standard`. To try a real picture once, by hand:

    MAVIO_LIVE_GEMINI_KEY=... uv run pytest -m live tests/test_image_live.py -s

It prints the tokens and the cost and where the picture was written: compare them with the
provider's console.

When an image model is down, the next one is tried; a request that timed out may have been billed
and is recorded as an estimate for a whole picture. A refusal is never taken to another model.
Pictures nobody accepted are deleted after 7 days by the daily cleanup.

## What it costs

**AI spending report** (admin, under *Usage*) shows, for a period, calls, tokens, cost, the share
that is estimated or partial, fallbacks and average duration, grouped by provider and credential,
model, job, workspace, product or day. Credential checks are a line of their own and part of the
total. Both the table and the records download as CSV (at most 100,000 records a file). It is for
superusers and people given the permission *Can see what AI costs*; they also need staff status.

Days and months in the report are **UTC**. A workspace's budget month follows its own time zone,
so the two differ slightly at the turn of a month. A "call" is one billed attempt.

Every record keeps the provider and credential (as text, so they survive deletion), the model, the
job, the tokens and the four rates applied, so the cost can be worked out again:

    python manage.py check_usage_costs

It lists records whose cost does not follow from their tokens and rates, and exits 1 if there are
any. A cost limited to what had been reserved says so (`cost_cap`). Records from before this was
kept show provider and job as unknown and are not checked.

### Compare with the provider's invoice

Once a month, **Provider statements → Add**: the credential, the month and what the provider says
it charged. The list shows what was recorded here for that credential and UTC month, and the
difference. A difference means prices here are out of date, the key is used by something else, or
spending that is not recorded: find out which. Spending recorded before credentials were kept
belongs to no credential and shows up in the difference.

## Prices and changes

The database is what is billed; `apps/ai/catalogue.py` only seeds new models (with the date and
source of each price). When a provider changes a price, edit the model. Records already written
keep their cost and rates. Claude Opus 4.8 is the automatic fallback of Claude Opus 5.6 after a refusal and is
billed at its own price; it needs no route.

## When something is wrong

**A refused key, or no money left.** A key that is rejected, a used-up credit balance and a reached
spend limit are treated the same: an error is logged with the credential id, its check is marked
failed with a short code, and the next model is used. Fix the key, add credit or raise the limit at
the provider, then run the check again. The credential stays enabled, so it is tried again on later
calls. Recognised:

| Provider | Codes you may see |
|---|---|
| Anthropic | `http_401`, `http_402`, `http_403`, `enforced_spend_limit_reached`, `contract_spend_limit_reached`, `spend_limit_reached` (a limit you set yourself) |
| OpenAI | `http_401`, `http_403`, `credit_balance_exhausted`, `organization_spend_limit_exceeded`, `project_spend_limit_exceeded`, `api_key_spend_limit_exceeded`, `organization_usage_limit_exceeded`, `insufficient_quota` |
| Gemini | `http_401`, `http_402` (prepaid credit used up), `http_403` |

A low Anthropic credit balance reported as an HTTP 400 is not recognised: it fails the request
without moving to another model. Gemini's `failed_precondition` (400), which can mean that billing
is disabled, is not recognised either. A daily quota (`quota_exceeded`) counts as a rate limit.

**A model that is not found.** A retired or mistyped model id, or a model the account may not use,
logs `AI model <id> was not found`, where `<id>` is the id of the row in **AI models** (it is in the
address of its admin page). The call goes on to the next model; the credential is not marked, and
its other models keep working. Correct the model id or disable the model: until then every call
tries it first. A tool loop already running on that model ends with an error.
