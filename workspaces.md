# Workspaces, members and invitations

All paths are under `/api/v1`. `W` = `/workspaces/{id}`. Every endpoint needs a signed-in user with
a **verified** email, otherwise `401 not_authenticated` or `403 email_not_verified`. Writes need
`X-CSRFToken` (`403 csrf_failed`). If you are not a member, the workspace does not exist for you:
`404 not_found`.

## Roles

`membership.permissions` in the workspace object lists what you may do; drive the UI from it.

| Permission | Owner | Admin | Editor | Viewer |
|---|:-:|:-:|:-:|:-:|
| `workspace.view` | ✓ | ✓ | ✓ | ✓ |
| `content.edit` | ✓ | ✓ | ✓ | |
| `workspace.manage`, `members.manage`, `audit.view`, `product.manage` | ✓ | ✓ | | |
| `content.approve`, `strategy.approve`, `integrations.manage`, `agent.pause` | ✓ | ✓ | | |
| `budget.manage`, `product.delete`, `ownership.transfer` | ✓ | | | |

Rules for managing people:

- A workspace has exactly one owner. Ownership moves only by transfer. Nobody can change, remove or
  invite an owner, and the owner cannot leave.
- Nobody changes or removes their own membership (use "leave").
- A member either has `all_products: true`, including future ones, or a list of products.
- An admin without `all_products` can grant only products they have. They never see the other
  product names, and those stay untouched when they edit someone. They cannot change the product
  access of a member who has all products, or raise the role of a member who has products they do
  not.

- When a member is removed, leaves, or gets a role without `members.manage`, the pending
  invitations they sent are revoked. An ownership transfer keeps them.

Product names come inside these responses. For the product picker of screens 187 and 188, list the
products with `GET W/products` (`products.md`): it returns the ones you may grant.

## The workspace object

```json
{
  "id": "ce5c85a6-a4c8-4393-ba94-7536a244168b",
  "name": "Acme",
  "default_language": "en-US",
  "default_timezone": "America/Los_Angeles",
  "created_at": "2026-12-26T04:34:49.471458Z",
  "owner": {
    "id": "78384840-1032-4ffd-9656-aaef38355a5f",
    "full_name": "Alex Rivera",
    "email": "alex@example.com"
  },
  "membership": {
    "id": "61f05153-d6ad-4f59-8694-fd8982d0dec8",
    "role": "owner",
    "all_products": true,
    "permissions": [
      "agent.pause", "audit.view", "budget.manage", "content.approve", "content.edit",
      "integrations.manage", "members.manage", "ownership.transfer", "product.delete",
      "product.manage", "strategy.approve", "workspace.manage", "workspace.view"
    ]
  }
}
```

## GET /workspaces

Screen: 205. Your workspaces, paginated; `results` are workspace objects.

Errors: `401`, `403 email_not_verified`, `404 not_found` (bad cursor).

## POST /workspaces

Screen: 205. Any verified user; they become the owner. Send `Idempotency-Key`.

| Field | Notes |
|---|---|
| `name` | required, up to 100 characters |
| `default_language` | `en-US` (default), `uz` (Uzbek, Latin script) or `ru`: the language of generated content |
| `default_timezone` | IANA name, default `UTC` |

`201` with the workspace object.

Errors: `400 validation_error`, `401`, `403 email_not_verified | csrf_failed`,
`409 idempotency_conflict`.

Next: open the workspace.

## GET W

Screen: 185. Any member. Returns the workspace object.

Errors: `401`, `403 email_not_verified`, `404 not_found`.

## PATCH W

Screen: 185. `workspace.manage`. Any of the `POST /workspaces` fields. Returns the workspace object.

Errors: `400 validation_error`, `401`, `403 permission_denied | email_not_verified | csrf_failed`,
`404 not_found`.

## POST W/transfer-ownership

No screen in the design; offer it in workspace settings. `ownership.transfer`.

| Field | Notes |
|---|---|
| `member_id` | `id` of the member who becomes owner |
| `password` | your current password |

Returns the workspace object as you now see it: you become an admin.

Errors: `400 invalid_password`, `400 validation_error` (you already own it), `401`,
`403 permission_denied | email_not_verified | csrf_failed`, `404 not_found` (workspace or member),
`429 throttled` (10 password checks per 15 minutes), `503 service_unavailable`.

Next: refetch the workspace and members.

## POST W/leave

Any member except the owner. No body. `204`.

Errors: `401`, `403 email_not_verified | csrf_failed`, `404 not_found`, `409 owner_cannot_leave`.

Next: go to the workspace list.

## GET W/members

Screens: 186, 188. Any member. Paginated, newest first.

```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "4398ceb7-420c-40eb-bb26-b6c7f873e489",
      "user": {
        "id": "b57fa7a0-f9d2-4a8c-a6df-47f4514420bd",
        "full_name": "Jordan Lee",
        "email": "jordan@example.com"
      },
      "role": "editor",
      "all_products": true,
      "products": [],
      "joined_at": "2026-12-26T04:34:50.183189Z",
      "is_you": false
    }
  ]
}
```

`products` holds `{ "id", "name" }` and is empty when `all_products` is `true`.

Errors: `401`, `403 email_not_verified`, `404 not_found`.

## GET W/members/{id}

Screen: 188. Any member. One object as above.

Errors: `401`, `403 email_not_verified`, `404 not_found`.

## PATCH W/members/{id}

Screens: 188, 190. `members.manage`.

| Field | Notes |
|---|---|
| `role` | `admin`, `editor` or `viewer` |
| `all_products` | boolean |
| `product_ids` | replaces the list; only with `all_products` false |

```json
{ "role": "viewer", "all_products": false, "product_ids": ["0b9d…"] }
```

Returns the member object. The person is notified of a role change.

Errors: `400 validation_error` (`details.product_ids`: "Unknown product."), `401`,
`403 permission_denied | cannot_modify_self | owner_protected | email_not_verified | csrf_failed`,
`404 not_found`.

## DELETE W/members/{id}

Screen: 190. `members.manage`. `204`. Past work and audit entries keep the person's name.

Errors: `401`, `403 permission_denied | cannot_modify_self | owner_protected | email_not_verified |
csrf_failed`, `404 not_found`.

Next: refetch members.

## The invitation object

```json
{
  "id": "3292cb3d-85b5-4c7d-89b8-d16c398bc7aa",
  "email": "jordan@example.com",
  "role": "editor",
  "all_products": true,
  "products": [],
  "status": "pending",
  "invited_by": "Alex Rivera",
  "sent_at": "2026-12-26T04:34:49.600227Z",
  "expires_at": "2027-01-02T04:34:49.600140Z"
}
```

`status`: `pending`, `accepted`, `revoked`, `expired`. Invitations last 7 days.

### Limits on invitation email

Creating and resending together: 20 per hour per sender and 100 per day per workspace. One
invitation can be resent 3 times per hour. Over a limit the answer is `429 throttled` with
`Retry-After`, and nothing is sent. Refused requests and `Idempotency-Key` replays do not count.

## GET W/invitations

Screens: 186, 189. `members.manage`. Paginated. Optional `?status=`; the pending-invitations screen
shows `pending` and `expired`.

Errors: `400 validation_error`, `401`, `403 permission_denied | email_not_verified`,
`404 not_found`.

## POST W/invitations

Screen: 187. `members.manage`. Send `Idempotency-Key`.

| Field | Notes |
|---|---|
| `email` | required |
| `role` | `admin`, `editor` or `viewer` |
| `all_products` | default `false` |
| `product_ids` | default empty; only with `all_products` false |

`201` with the invitation object. An email with the link is sent. No data is visible to the invited
person until they accept.

Errors: `400 validation_error`, `401`, `403 permission_denied | email_not_verified | csrf_failed`,
`404 not_found`, `409 already_member | invitation_pending | idempotency_conflict`,
`429 throttled`, `503 service_unavailable`.

## POST W/invitations/{id}/resend

Screen: 189. `members.manage`, and you must be able to grant the access it carries. For `pending`
and `expired` invitations. Sends a new link (the old one stops working) and restarts the 7 days.
Returns the invitation object.

Errors: `401`, `403 permission_denied | email_not_verified | csrf_failed`, `404 not_found`,
`409 invitation_not_pending | invitation_pending | already_member`, `429 throttled`,
`503 service_unavailable`.

## POST W/invitations/{id}/revoke

Screen: 189. `members.manage`. Returns the invitation object with `status: "revoked"`.

Errors: `401`, `403 permission_denied | email_not_verified | csrf_failed`, `404 not_found`,
`409 invitation_not_pending`.

## GET /invitations

Screen: 205. Pending invitations addressed to **your verified email**. Paginated.

```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "3292cb3d-85b5-4c7d-89b8-d16c398bc7aa",
      "workspace": { "id": "ce5c85a6-a4c8-4393-ba94-7536a244168b", "name": "Acme" },
      "role": "editor",
      "all_products": true,
      "products": [],
      "invited_by": "Alex Rivera",
      "expires_at": "2027-01-02T04:34:49.655499Z"
    }
  ]
}
```

Errors: `401`, `403 email_not_verified`.

## POST /invitations/{id}/accept

Screen: 205 ("Join workspace"). No body. Returns the workspace object.

Errors: `401`, `403 email_not_verified | csrf_failed`, `404 not_found` (not addressed to you),
`409 invitation_expired | invitation_not_pending | already_member`.

## POST /invitations/accept

The link in the email: `/invitations/accept#token=…`. Body: `{ "token": "…" }`. Returns the
workspace object.

The user must be signed in **with the invited address, verified**. If they have no account, send
them to register with that address, verify it, then repeat this call (keep the token in memory) or
use `GET /invitations`.

Errors: `400 invalid_token | validation_error`, `401`,
`403 invitation_email_mismatch | email_not_verified | csrf_failed`,
`409 invitation_expired | invitation_not_pending | already_member`.

Next: open the returned workspace.
