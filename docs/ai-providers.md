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
   account and is not charged to any workspace. The check sets the capability flags; you can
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

## Prices and changes

The database is what is billed; `apps/ai/catalogue.py` only seeds new models (with the date and
source of each price). When a provider changes a price, edit the model. Records already written
keep their cost. Claude Opus 4.8 is the automatic fallback of Claude Opus 5.6 after a refusal and is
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
