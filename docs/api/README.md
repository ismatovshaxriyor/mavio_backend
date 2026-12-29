# Mavio API

Guide for the frontend. It describes only what exists today.

**Status:** every module in the table below works, with real AI where the text says that Mavio
writes. Not available: charts beyond clicks by day, streaming a chat answer word by word (it comes
whole; its steps come live), sign-ups and visits as numbers, other channels than Telegram, payment,
two-factor sign-in and PDF export. `screens.md` says for each screen what on it has no data.

| File | Contents |
|---|---|
| `auth.md` | Sign-up, sign-in, email links, profile and sessions |
| `workspaces.md` | Workspaces, roles, members and invitations |
| `notifications.md` | Notification center and preferences |
| `audit.md` | Audit history |
| `products.md` | Products, icons, archive and delete, onboarding, goals |
| `intelligence.md` | Knowledge sources, facts, conflicts, audiences, competitors, brand |
| `usage.md` | AI budget, usage and billing |
| `agent.md` | Website and source analysis, runs, live events, pause, controls, preferences |
| `strategy.md` | Strategy: readiness, generation, drafts, approval, history and comparison |
| `weekly-plans.md` | Weekly plans: generation, editing, approval, pause |
| `tasks.md` | Tasks, their states, dependencies and approvals |
| `content.md` | Posts: versions, Telegram text, images, checks, generation and revision |
| `telegram.md` | Connecting a bot and a channel, activity |
| `publishing.md` | Sending posts, their states, recovery, pause and resume |
| `overview.md` | The two home screens |
| `reports.md` | Reports, weekly reports, goal progress, CSV |
| `chat.md` | Ask Mavio: conversations, answers, search |
| `tracking.md` | Tracked links, clicks, numbers, integration health |
| `calendar.md` | The calendar of a product |
| `screens.md` | Every UI screen number with its endpoints |
| `openapi.yaml` | Generated schema for types and clients |
| `CHANGELOG.md` | What changed; breaking changes are marked |

## Base URL

| Where | API | Frontend origins allowed |
|---|---|---|
| Test server | `https://mavio-api.thesofmebel.uz` | `https://mavio.thesofmebel.uz`, `https://mavio-gray.vercel.app` |
| Local development | `http://localhost:8000` | `http://localhost:3000`, `http://localhost:5173` |

The versioned API lives under `/api/v1`. Paths have no trailing slash. Keep the address in an
environment variable: the test server's domain is temporary.

**Sign-in works only from the same site as the API.** The session cookie is `SameSite=Lax`, so
in a browser on `mavio-gray.vercel.app` every write fails with `csrf_failed` and nobody stays
signed in. Use `https://mavio.thesofmebel.uz`, or your own machine as described in "Working on
localhost against the test server".

On the test server for now: no mail is sent, so new accounts count as verified at once (sign in
right after registering) and nobody can reset a password; nothing is posted to Telegram, and links
in posts are not shortened. Use invented products only.

There is no WebSocket. Progress of a run comes as server-sent events (`agent.md`).

## Session and CSRF

The API uses a session cookie, not tokens in headers.

- The session cookie is `httpOnly` and `SameSite=Lax`; JavaScript never reads it.
- Send cookies on every request: `fetch(url, { credentials: "include" })`.
- The frontend origin must be on the server's allow list. Locally `http://localhost:3000` and
  `http://localhost:5173` are allowed. Use `localhost` for both frontend and API; mixing it with
  `127.0.0.1` makes the browser drop the cookie.
- **Every** `POST`, `PUT`, `PATCH` and `DELETE` must send the header `X-CSRFToken`, also before
  sign-in (register, login, password reset and the rest). A missing or wrong value gives `403` with
  code `csrf_failed`.

The flow:

1. On start, call `GET /api/v1/auth/csrf`. It sets the `csrftoken` cookie and returns
   `{ "csrf_token": "…" }`. A frontend on another subdomain cannot read the cookie, so use the
   value from the body.
2. Send that value as `X-CSRFToken` on every write.
3. `POST /auth/login` returns a new `csrf_token`; replace the old one.
4. After a reload, or on `csrf_failed`, call `GET /auth/csrf` again and retry once.

Every endpoint requires a session unless its description says otherwise.

```js
const API = "/api/v1"; // on localhost; when deployed "https://mavio-api.thesofmebel.uz/api/v1"
let csrf;

async function loadCsrf() {
  const res = await fetch(`${API}/auth/csrf`, { credentials: "include" });
  csrf = (await res.json()).csrf_token;
}

async function login(email, password) {
  const res = await fetch(`${API}/auth/login`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
    body: JSON.stringify({ email, password }),
  });
  const body = await res.json();
  if (res.ok) csrf = body.csrf_token; // it changed
  return body;
}
```

### Working on localhost against the test server

The test server does not trust `http://localhost`, and the browser keeps its cookies from a page on
another site. Let the dev server pass the calls on, under the address of the deployed frontend.
With Vite, in `vite.config.js` (restart it afterwards):

```js
const SITE = "https://mavio.thesofmebel.uz";

export default defineConfig({
  // …your plugins…
  server: {
    proxy: {
      "/api": {
        target: "https://mavio-api.thesofmebel.uz",
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyReq", (req) => {
            req.setHeader("Origin", SITE);
            req.setHeader("Referer", `${SITE}/`);
          });
          proxy.on("proxyRes", (res) => {
            const cookies = res.headers["set-cookie"];
            // http://localhost: some browsers refuse a Secure cookie there.
            if (cookies) {
              res.headers["set-cookie"] = cookies.map((c) => c.replace(/;\s*Secure/i, ""));
            }
          });
        },
      },
    },
  },
});
```

Call relative addresses (`/api/v1/auth/csrf`), not the server's. `changeOrigin` alone is not
enough: it changes `Host`, not `Origin`. This is for the dev server only.

### `csrf_failed` although `GET /auth/csrf` worked

Look at the failed request in the Network tab:

| What you see | Cause |
|---|---|
| No `X-CSRFToken` header | It is not sent; every write needs it |
| No `csrftoken` in `Cookie` | `credentials: "include"` is missing (on `GET /auth/csrf` too), or the page is on another site, such as `mavio-gray.vercel.app` |
| Both are there, the page is on `localhost` | The proxy does not set `Origin` and `Referer`: see above |
| It fails only after signing in | The old token is used; take the one `POST /auth/login` returned |

## Unverified email

A user can sign in before verifying their email, but only the `/auth/…` and `/me…` endpoints work.
Everything else answers `403` with code `email_not_verified`: show the verification screen (204).

## Idempotency-Key

`POST /workspaces`, `POST /workspaces/{id}/invitations`, `POST /workspaces/{id}/products` and
`POST /products/{id}/sources`, `POST /products/{id}/analysis` and the strategy posts marked in
`strategy.md` accept an `Idempotency-Key` header (1 to 200 printable characters; a random UUID is a good choice). Make one per user action and reuse it
when retrying after a timeout or a lost connection.

- The same key and body within 24 hours returns the first response without doing the work again.
- The same key with a different body gives `409 idempotency_conflict`.
- A request that failed is not remembered: retrying runs it again.

## Errors

Every error has the same shape:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Invalid input.",
    "details": { "email": ["Enter a valid email address."] }
  }
}
```

Branch on `code`, never on `message`. `details` is `null` unless the table says otherwise.
Codes specific to an endpoint are listed in the module files.

| Status | Code | Meaning | `details` |
|---|---|---|---|
| 400 | `validation_error` | Invalid input | Messages by field; `non_field_errors` for the rest |
| 400 | `parse_error` | The body is not valid JSON | |
| 400 | `bad_request` | The request was rejected | |
| 401 | `not_authenticated` | No session: send the user to sign-in | |
| 402 | `ai_budget_exceeded` | The monthly AI budget is used up; only AI actions stop. Do not retry | `scope`, `resets_at` and more, see `usage.md` |
| 403 | `permission_denied` | The role does not allow this action | |
| 403 | `csrf_failed` | CSRF token or cookie missing or wrong, or an origin that is not allowed: see "Session and CSRF" | |
| 404 | `not_found` | Does not exist, or you may not see it | |
| 405 | `method_not_allowed` | Wrong HTTP method | |
| 415 | `unsupported_media_type` | Send `Content-Type: application/json` | |
| 409 | `idempotency_conflict` | Idempotency-Key reused with a different body | |
| 409 | `agent_paused` | The product's agent is paused: resume it to start work | |
| 409 | `run_in_progress` | This work is running already | `{"run_id": "…"}` or `null` |
| 409 | `product_archived` | The product is archived and read-only | |
| 413 | `file_too_large` | The upload is over its size limit | |
| 429 | `throttled` | Too many requests | `{"retry_after": 30}` (seconds, also in `Retry-After`) |
| 500 | `server_error` | Our fault; report the request id | |
| 503 | `ai_not_configured` | AI features are not set up on this server yet | |
| 503 | `service_unavailable` | Temporarily unable to process sign-in style requests; retry later | |

Requests and responses are JSON, except uploads and downloads.

## Uploads

Two requests take `multipart/form-data` with a `file` part: `PUT /products/{id}/icon` and
`POST /products/{id}/sources` for a document. They need the session cookie and `X-CSRFToken` like
any write. With `fetch`, pass a `FormData` body and do **not** set `Content-Type` yourself.

| Upload | Accepted, judged by content | Limit |
|---|---|---|
| Product icon | PNG, JPEG, WebP. **SVG is refused** (it can carry scripts) | 1 MB, 2048x2048 |
| Document | PDF, plain text, Markdown (UTF-8) | 10 MB, PDF up to 200 pages |

Files are private: there are no public file URLs. Read them with the session cookie through
`GET /products/{id}/icon` and `GET /products/{id}/sources/{id}/file`. Show the icon with
`<img crossorigin="use-credentials">` when the frontend is on another origin.

## Limits

Over a limit: `429 throttled`, with `details.retry_after` and the `Retry-After` header.

| Action | Limit |
|---|---|
| Sign-in | 10 per 15 min for one email from one network address; 100 per hour per email; 50 per 15 min per address |
| Register | 10 per hour per address |
| Forgot password, resend verification | 3 per hour per email, 20 per hour per address (each) |
| Verify email, reset password, confirm email change | 30 per hour per address, together |
| Entering your password again (verify email, password change, requesting or confirming an email change, ownership transfer) | 10 per 15 min per account |
| Change email | 3 per hour per account |
| Invitation emails (create and resend) | 20 per hour per sender, 100 per day per workspace |
| Resending one invitation | 3 per hour |
| Reading a source (adding a website, page or document, and re-sync) | 30 per hour per product, and 60 per hour per user across all products and workspaces |
| Starting or retrying an agent run | 10 per hour per product, 20 per hour per user |
| Open live event streams | 6 per user |

Fixed sizes: 50 sources, 200 facts, 20 audience segments, 30 competitors and 20 goals per product;
a note up to 50,000 characters.

## Pagination

Lists use cursor pagination:

```json
{ "next": "http://localhost:8000/api/v1/...?cursor=cD0yMDI2", "previous": null, "results": [] }
```

Follow `next` and `previous` as given; do not build cursors. `page_size` is 25 by default and at
most 100. There is no total count and there are no page numbers. An invalid cursor gives `404`.

## Long work and live progress

Work that takes a while returns `202` with a run. Follow `GET /api/v1/runs/{id}/events` (server-sent
events, with the session cookie) or poll `GET /api/v1/runs/{id}`; see `agent.md`.

## Time

All timestamps are ISO 8601 in UTC, for example `2026-12-24T18:00:00Z`. Convert for display.

## Request id

Every response carries `X-Request-ID`. Quote it when reporting a problem. You may send your own
`X-Request-ID` (8 to 64 letters, digits or hyphens); any other value is replaced.
