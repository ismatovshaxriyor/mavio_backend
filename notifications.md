# Notifications

`W` = `/api/v1/workspaces/{id}`. Every endpoint needs a member of the workspace with a verified
email: `401 not_authenticated`, `403 email_not_verified`, `404 not_found`. Writes need
`X-CSRFToken` (`403 csrf_failed`). You see only your own notifications, and none that concern a
product you can no longer see.

In-app only; there are no notification emails. Poll `unread-count` (for example every 60 seconds
and on window focus).

| Category | Can be turned off |
|---|---|
| `approval`, `agent_failure` | no |
| `integration`, `report`, `budget`, `team` | yes |

Today only `team` notifications are created: an invitation was accepted (to the owner and admins)
and your role changed (to you). The other categories appear as their modules arrive.

## GET W/notifications

Screens: 197, 198. Paginated, newest first. Filters: `product` (id), `category`, `unread`
(`true` or `false`).

```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "15c814a0-8e0a-4235-9613-5ef336b086f2",
      "category": "team",
      "title": "Your role changed",
      "body": "You are now admin in Acme.",
      "product_id": null,
      "target_type": "membership",
      "target_id": "4398ceb7-420c-40eb-bb26-b6c7f873e489",
      "read_at": null,
      "created_at": "2026-12-26T04:34:50.317782Z"
    }
  ]
}
```

`target_type` and `target_id` say what to open (`run`: `GET /runs/{id}`, `agent.md`). An empty list without filters is screen 198.

Errors: `400 validation_error`, `401`, `403`, `404`.

## GET W/notifications/unread-count

```json
{ "unread": 1 }
```

Errors: `401`, `403`, `404`.

## POST W/notifications/{id}/read

Screen: 197. No body. `204`, also when already read.

Errors: `401`, `403`, `404 not_found`.

## POST W/notifications/read-all

Screen: 197. No body.

```json
{ "marked": 1 }
```

Errors: `401`, `403`, `404`.

## GET W/notifications/preferences

Screen: 199. Your settings for this workspace. `locked` means it is always on.

```json
{
  "preferences": [
    { "category": "approval", "enabled": true, "locked": true },
    { "category": "agent_failure", "enabled": true, "locked": true },
    { "category": "integration", "enabled": true, "locked": false },
    { "category": "report", "enabled": true, "locked": false },
    { "category": "budget", "enabled": true, "locked": false },
    { "category": "team", "enabled": true, "locked": false }
  ]
}
```

Errors: `401`, `403`, `404`.

## PUT W/notifications/preferences

Screen: 199. Send the categories to change; returns all of them.

```json
{ "preferences": [{ "category": "team", "enabled": false }] }
```

Turning off a locked category changes nothing and returns:

```json
{
  "error": {
    "code": "category_always_on",
    "message": "These notifications cannot be turned off.",
    "details": { "categories": ["approval"] }
  }
}
```

Errors: `400 category_always_on | validation_error`, `401`, `403`, `404`.
