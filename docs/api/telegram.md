# Telegram connection

One bot and one channel per product. `T` = `/api/v1/products/{id}/integrations/telegram`.

Every step is for **owners and admins** (`integrations.manage`). Any member may read `T`, without
the token hint, and sees the publication events of the activity history.

| Call | Body | Answer |
|---|---|---|
| `GET T` | | the connection |
| `PUT T/token` | `token` | the connection |
| `PUT T/channel` | `channel`, `end_approvals` (default `false`) | the connection |
| `POST T/verify` | | the connection |
| `POST T/test-post` | | `outcome`, `message_id` |
| `PUT T/preferences` | `days`, `window_from`, `window_to` | the connection |
| `POST T/disconnect` | `confirm`: the product name | the connection |
| `GET T/activity?kind=` | | events, as in the audit log |

## The connection

```json
{
  "status": "connected",
  "failure_code": null,
  "bot": { "name": "LaunchKit Publisher", "username": "launchkit_bot", "token_hint": "••••9fQ2" },
  "channel": { "id": "-1001234567890", "title": "LaunchKit", "username": "launchkit_hq" },
  "verified_at": "2026-12-24T16:05:00Z",
  "checked_at": "2026-12-24T16:05:00Z",
  "last_published_at": null,
  "scheduled_count": 1,
  "sending_enabled": true,
  "preferences": { "days": ["tue", "thu"], "window_from": "09:00:00", "window_to": "11:30:00" }
}
```

| `status` | Means | Show |
|---|---|---|
| `not_connected` | no bot yet | start of the setup |
| `incomplete` | a bot, no channel | step "connect channel" |
| `connected` | ready to publish | |
| `degraded` | Telegram did not answer the last check | posts wait, nothing to do |
| `auth_failed` | the token is not accepted | "replace token" |
| `permission_missing` | the bot cannot post there | "add the bot as administrator", then verify |
| `disconnected` | disconnected; `channel` is remembered | start of the setup |

`failure_code`: `token_rejected`, `token_unreadable`, `channel_unavailable`, `cannot_post`,
`unreachable`. `sending_enabled: false` means this server is not allowed to send: connecting and
checking work, nothing is published.

`bot` and `channel` can be present with any status but `not_connected`; `bot` is `null` after a
disconnect. `channel.id` is a string: it is larger than some number types hold.

The connection is checked by itself about every 10 minutes, without sending anything. Admins get
one notification when it breaks, not one per check.

## Setup steps

1. **Token.** `PUT T/token`. The token is stored encrypted and can never be read back: the field is
   write-only, only `token_hint` is shown. Errors: `token_rejected`, `telegram_unavailable`.
2. **Channel.** The user adds the bot as an administrator with "Post messages", then
   `PUT T/channel` with `@username` or the `-100…` id. A channel where the bot may not post is
   saved as `permission_missing` (screen 129). Errors: `not_a_channel`, `channel_unavailable`.
3. **Verify** (`POST T/verify`) asks Telegram again. It sends nothing.
4. **Test post** (optional). `POST T/test-post` publishes the fixed text
   `Mavio connection check for {product} succeeded. Publishing permissions are active.`, so ask
   the person first (screen 131). `outcome`: `sent`, `refused`, `not_sent`, or `uncertain` (it
   may be in the channel). Needs `connected`, an agent that is not paused; 5 an hour.
5. **Preferences.** `days` (`mon`…`sun`), `window_from`, `window_to` (both or neither). They are
   stored for suggestions; they never approve or move anything. The time zone is the product's;
   problems are told in the app, as each person's notification settings say.

## Replacing the token

The same bot: approvals and schedules stay. A different bot must already be able to post in the
channel, else `409 new_bot_cannot_post` and the old one keeps working.

## Changing the channel

An approval is for one channel. If approvals exist, `PUT T/channel` answers
`409 approvals_would_end` with `details.count`; after the person confirms (screen 140), send
`end_approvals: true`. Those posts go back to `needs_review` and leave the schedule. Published
posts and posts with an uncertain outcome are not touched. While a connected channel works, a new
one where the bot may not post is refused (`409 cannot_post`).

## Disconnect

The token is deleted. Scheduled posts stay; one whose time comes first becomes `blocked`
(`publishing.md`) and waits for a person. `409 publication_in_progress` while a post is being sent.

## Activity

`kind`: `publications`, `checks`, `configuration`. Cursor pagination. Items have the shape of
`audit.md`.
