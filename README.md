# Mavio API

Guide for the frontend. It describes only what exists today.

**Status:** foundation. There are no business endpoints yet, so `openapi.yaml` has no paths.
Sign-up, sign-in and the other auth endpoints arrive in phase 1.

| File | Contents |
|---|---|
| `screens.md` | Every UI screen number with the endpoints planned for it |
| `openapi.yaml` | Generated schema for types and clients |
| `CHANGELOG.md` | What changed; breaking changes are marked |

## Base URL

Local development: `http://localhost:8000`. The versioned API lives under `/api/v1`. Paths have no
trailing slash.

## Session and CSRF

The API uses a session cookie, not tokens in headers.

- The session cookie is `httpOnly` and `SameSite=Lax`; JavaScript never reads it.
- Send cookies on every request: `fetch(url, { credentials: "include" })`.
- The frontend origin must be on the server's allow list. Locally `http://localhost:3000` and
  `http://localhost:5173` are allowed. Use `localhost` for both frontend and API; mixing it with
  `127.0.0.1` makes the browser drop the cookie.
- Every `POST`, `PUT`, `PATCH` and `DELETE` of a signed-in user must send the header
  `X-CSRFToken` with the value of the `csrftoken` cookie. A missing or wrong value gives `403`
  with code `csrf_failed`.
- How the CSRF cookie is first obtained will be documented with the phase 1 auth endpoints.

Every endpoint requires a session unless its description says otherwise.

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

| Status | Code | Meaning | `details` |
|---|---|---|---|
| 400 | `validation_error` | Invalid input | Messages by field; `non_field_errors` for the rest |
| 400 | `parse_error` | The body is not valid JSON | |
| 400 | `bad_request` | The request was rejected | |
| 401 | `not_authenticated` | No session: send the user to sign-in | |
| 403 | `permission_denied` | The role does not allow this action | |
| 403 | `csrf_failed` | CSRF token missing or wrong | |
| 404 | `not_found` | Does not exist, or you may not see it | |
| 405 | `method_not_allowed` | Wrong HTTP method | |
| 415 | `unsupported_media_type` | Send `Content-Type: application/json` | |
| 429 | `throttled` | Too many requests | `{"retry_after": 30}` (seconds, also in `Retry-After`) |
| 500 | `server_error` | Our fault; report the request id | |

Requests and responses are JSON.

## Pagination

Lists use cursor pagination:

```json
{ "next": "http://localhost:8000/api/v1/...?cursor=cD0yMDI2", "previous": null, "results": [] }
```

Follow `next` and `previous` as given; do not build cursors. `page_size` is 25 by default and at
most 100. There is no total count and there are no page numbers. An invalid cursor gives `404`.

## Time

All timestamps are ISO 8601 in UTC, for example `2026-12-24T18:00:00Z`. Convert for display.

## Request id

Every response carries `X-Request-ID`. Quote it when reporting a problem. You may send your own
`X-Request-ID` (8 to 64 letters, digits or hyphens); any other value is replaced.
