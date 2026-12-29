# Sign-up, sign-in and account

All paths are under `/api/v1`. Read `README.md` first: every `POST`, `PATCH` and `DELETE` here
needs the `X-CSRFToken` header, **including the calls made before sign-in**.

Errors any call can return (`parse_error`, `unsupported_media_type`, `server_error` and so on) are
listed in `README.md`; below are the ones specific to each endpoint.

"Anyone" means no session is needed. "Signed in" includes users whose email is not verified yet.

Passwords are 10 to 128 characters, not a common password, not only digits and not similar to the
name or email. Spaces are kept.

## GET /auth/csrf

Screens: 200-204. Who: anyone.

Sets the `csrftoken` cookie and returns the same value, for a frontend that cannot read the cookie.

```json
{ "csrf_token": "6lXuUrzo6aa7Fg472kCjTSeBee5At88qzAIGVrnnJ4IZQRiR96EYEoy3EZJn0P6F" }
```

Next: keep the value and send it as `X-CSRFToken`.

## POST /auth/register

Screen: 201. Who: anyone.

| Field | Type | Notes |
|---|---|---|
| `full_name` | string | up to 150 characters |
| `email` | string | case does not matter |
| `password` | string | see the rules above |

`202`, the same whether or not the address already has an account:

```json
{ "detail": "Check your email to continue." }
```

It does **not** sign the user in. A new address gets a verification link; an existing account gets a
"you already have an account" email.

Errors: `400 validation_error`, `403 csrf_failed`, `429 throttled` (10 per hour per address),
`503 service_unavailable`.

Next: show screen 204 with a "Resend verification email" button.

On the test server no mail is sent for now, and a new account is verified at once: the answer is the
same, sign in straight away. Build screen 204 all the same, by `email_verified` of the user.

## POST /auth/login

Screen: 200. Who: anyone.

| Field | Type |
|---|---|
| `email` | string |
| `password` | string |

```json
{
  "user": {
    "id": "78384840-1032-4ffd-9656-aaef38355a5f",
    "email": "alex@example.com",
    "email_verified": false,
    "full_name": "Alex Rivera",
    "lang_id": "en-US",
    "timezone": "UTC",
    "theme": "system",
    "password_changed_at": null
  },
  "csrf_token": "0wJyhUZh3ohdas5bsDajMzC4Z0Z9AZ0iqHui30dI4WZXeXKmTWR5MuF0J6afTdt2"
}
```

**The CSRF token changes at sign-in.** Use the `csrf_token` from this response from now on.

Errors: `400 invalid_credentials` (the same for an unknown email and a wrong password),
`400 validation_error`, `403 csrf_failed`, `429 throttled` (10 per 15 minutes for one email from
one network address, 100 per hour per email, 50 per 15 minutes per address),
`503 service_unavailable`.

Next: if `email_verified` is `false`, show screen 204. Otherwise load `GET /workspaces` and
`GET /invitations` (screen 205).

## POST /auth/logout

Screen: 207. Who: anyone. No body. `204`, also when already signed out.

Errors: `403 csrf_failed`.

## Links in emails

The emails link to the frontend, with a single-use token in the URL **fragment**:

| Frontend route | Then call | Valid for |
|---|---|---|
| `/verify-email#token=…` | `POST /auth/verify-email` | 24 hours |
| `/reset-password#token=…` | `POST /auth/reset-password` | 1 hour |
| `/confirm-email-change#token=…` | `POST /auth/confirm-email-change` | 1 hour |
| `/invitations/accept#token=…` | `POST /invitations/accept` (see `workspaces.md`) | 7 days |
| `/sign-in` | nothing | |

Read the token from `location.hash`, send it in the request **body**, then remove it from the
address bar (`history.replaceState`). Never put it in a query string or analytics. A new email of
the same kind makes the earlier link stop working.

## POST /auth/verify-email

Screen: 204. Who: anyone with the link.

| Field | Notes |
|---|---|
| `token` | from the link |
| `password` | only needed when this browser is not signed in to the account being verified |

`204`.

The link alone is not enough, so that nobody can register another person's address and have them
activate it. The frontend flow:

1. Call with `token` only. If this browser is signed in to that account, it succeeds: done.
2. On `400 password_required` (not signed in, or signed in as someone else) show a password field,
   with **"Forgot password?"** next to it, and call again with `token` and `password`.
3. On `400 invalid_password` let them try again. The link stays valid.
4. Someone who did not create the account does not know the password: "Forgot password?" sends a
   reset link to the address. Resetting takes the account over, verifies the email and signs out
   every other browser.

Do not show which account the link belongs to; the API does not say.

Errors: `400 password_required | invalid_password | invalid_token` (unknown, used or expired) `|
validation_error`, `403 csrf_failed`, `429 throttled` (30 per hour per address, shared with reset
and email confirmation; 10 password checks per 15 minutes per account),
`503 service_unavailable`.

Next: if signed in, refetch `GET /me`; otherwise show sign-in.

## POST /auth/resend-verification

Screen: 204. Who: anyone. Body: `email`. `202`, always the same answer:

```json
{ "detail": "Check your email to continue." }
```

Errors: `400 validation_error`, `403 csrf_failed`, `429 throttled` (3 per hour per email, 20 per
address), `503 service_unavailable`.

## POST /auth/forgot-password

Screen: 202. Who: anyone. Body: `email`. `202`, always the same answer:

```json
{ "detail": "Check your email to continue." }
```

Errors: `400 validation_error`, `403 csrf_failed`, `429 throttled` (3 per hour per email, 20 per
address), `503 service_unavailable`.

## POST /auth/reset-password

Screen: 203. Who: anyone with the link. Body: `token`, `password`. `204`.

Signs the account out everywhere and marks the email as verified. A rejected password does not use
up the link.

Errors: `400 invalid_token`, `400 validation_error` (`details.password`), `403 csrf_failed`,
`429 throttled`, `503 service_unavailable`.

Next: show sign-in. "Confirm new password" on screen 203 is checked by the frontend only.

## GET /me

Screen: 206. Who: signed in.

```json
{
  "id": "78384840-1032-4ffd-9656-aaef38355a5f",
  "email": "alex@example.com",
  "email_verified": false,
  "full_name": "Alex Rivera",
  "lang_id": "en-US",
  "timezone": "UTC",
  "theme": "system",
  "password_changed_at": null
}
```

Errors: `401 not_authenticated`.

## PATCH /me

Screen: 206. Who: signed in. Send only what changes; returns the same object as `GET /me`.

| Field | Values |
|---|---|
| `full_name` | string |
| `lang_id` | the user's own interface language: `uz` (Uzbek, Latin script), `ru` or `en-US` (default). It changes nothing for other members or for the language of generated content |
| `timezone` | IANA name, for example `America/Los_Angeles` |
| `theme` | `light`, `dark`, `system` |

`email` cannot be changed here.

Errors: `400 validation_error`, `401 not_authenticated`, `403 csrf_failed`.

## POST /me/password

Screen: 207. Who: signed in. Body: `current_password`, `new_password`. `204`.

This session stays signed in; all others are signed out.

Errors: `400 invalid_password` (the current one is wrong), `400 validation_error`
(`details.new_password`), `401 not_authenticated`, `403 csrf_failed`, `429 throttled` (10 password
checks per 15 minutes), `503 service_unavailable`.

Next: refetch the session list.

## POST /me/email

Screen: 206. Who: signed in. Body: `new_email`, `password`. `202`:

```json
{ "detail": "Check your email to continue." }
```

The email changes only after the link sent to the new address is used. The answer is the same when
the address belongs to someone else.

Errors: `400 invalid_password`, `400 validation_error` (including your current address),
`401 not_authenticated`, `403 csrf_failed`, `429 throttled` (3 per hour),
`503 service_unavailable`.

Next: tell the user to open the link; `GET /me` still shows the old address.

## POST /auth/confirm-email-change

Screen: 206. Who: anyone with the link.

| Field | Notes |
|---|---|
| `token` | from the link |
| `password` | only needed when this browser is not signed in to the account being changed |

`204`. A notice without any link is sent to the old address.

The same flow as email verification: call with `token` only; on `400 password_required` show a
password field and call again with both; on `400 invalid_password` let them try again (the link stays
valid). "Forgot password?" here asks for the account's **current** email, not the new one. Say on
this screen that someone who did not request the change should just close the page.

Errors: `400 password_required | invalid_password | invalid_token` (unknown, used, expired, or the
address was taken meanwhile) `| validation_error`, `403 csrf_failed`, `429 throttled` (30 per hour
per address; 10 password checks per 15 minutes per account), `503 service_unavailable`.

Next: refetch `GET /me` if signed in.

## GET /me/sessions

Screen: 207. Who: signed in. Paginated.

```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "ba445670-9a04-4a14-b5af-39049a87f260",
      "current": false,
      "user_agent": "Firefox on Linux",
      "ip": "127.0.0.1",
      "signed_in_at": "2026-12-26T04:34:50.605426Z",
      "last_seen_at": "2026-12-26T04:34:50.605365Z"
    }
  ]
}
```

- `user_agent` is the browser's raw string (shortened to 400 characters). Parse it in the frontend
  for labels such as "Chrome on macOS".
- **City and country are not available**: show the IP address, or nothing, instead of the location
  on screen 207. `ip` may be `null`.
- `last_seen_at` is updated at most every 5 minutes.

Errors: `401 not_authenticated`, `404 not_found` (bad cursor).

## DELETE /me/sessions/{id}

Screen: 207 ("Revoke"). Who: signed in, own sessions only. `204`. That browser gets `401` on its
next request. Revoking the current session signs you out.

Errors: `401 not_authenticated`, `403 csrf_failed`, `404 not_found`.

## POST /me/sessions/revoke-others

Screen: 207 ("Sign out other sessions"). Who: signed in. No body.

```json
{ "revoked": 1 }
```

Errors: `401 not_authenticated`, `403 csrf_failed`.
