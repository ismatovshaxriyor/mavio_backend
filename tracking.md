# Tracked links and integration health

`P` = `/api/v1/products/{id}`, `W` = `/api/v1/workspaces/{id}`.

| Call | Permission | Does |
|---|---|---|
| `GET P/tracking` | member | settings, status, all clicks |
| `PUT P/tracking` | `integrations.manage` | save settings |
| `POST P/tracking/test` `{url}` | `integrations.manage` | check a destination, make a link to try |
| `GET P/links`, `GET P/links/{id}` | member | tracked links; one with its last 30 days |
| `POST P/links` `{url}` | `content.edit` | a short link made by hand |
| `PATCH P/links/{id}` `{enabled}` | `integrations.manage` | switch a link off or on |
| `POST P/content/{id}/track-links` `{version}` | `content.edit` | track the links of a post |
| `GET W/integration-health` | member | every product the member may see |
| `POST W/integration-health/check` | `integrations.manage` | check all connections now (`202`) |

## Settings (screen 144)

```json
{
  "enabled": true,
  "destination_url": "https://launchkit.io",
  "utm_source": "telegram",
  "utm_medium": "social",
  "utm_campaign": "launchkit-weekly",
  "utm_content_per_post": true
}
```

UTM values: letters, digits, `_ . -`, up to 60, or empty. The destination must be a public `http`
or `https` address. **Only links to that site (and its subdomains) are tracked**; other links stay
as written. `utm_content` is the post number (`cnt-12`). Parameters already in an address are kept.

`GET` adds `status`, `short_links`, `preview_url`, `clicks`.

| `status` | Means |
|---|---|
| `active` | links become short tracked links |
| `disabled` | switched off: links stay as written |
| `not_configured` | never set up, or no short domain on this server yet (`short_links: false`) |

Without a short domain, tracked links are the plain address with UTM parameters and **nothing is
counted**.

## Links in posts

A link is put into the text **before approval**, never at sending: the approver sees exactly what
goes out.

- A draft written by Mavio already has it.
- For any other post call `track-links`. It makes a **new version** (`source: "links"`), so an
  approval of the old one ends. Nothing to track: the post is returned unchanged.
- Every version has `tracked_links`: `url` (as in the text), `destination`, `enabled`. Show the
  destination next to the preview when approving.
- A short address that does not exist, belongs to another product or is switched off raises the
  blocking check `tracked_link_broken`.

`POST P/links`: `409 tracking_off`, `409 tracking_not_configured`; an address outside the
destination site is a `400`.

## Test (screen 145)

The server fetches the address with its parameters and answers:

```json
{
  "destination": "https://launchkit.io/features?utm_source=telegram&utm_medium=social",
  "reachable": true,
  "http_status": 200,
  "failure_code": null,
  "utm_preserved": true,
  "link": { "id": "…", "url": "https://go.example.com/lk/Xk3…", "clicks": { "value": 0 } }
}
```

The server does not click its own link. Let the person open `link.url`, then read
`GET P/links/{link.id}`: its `clicks` counts those openings. Test links are not listed in
`P/links`. `link` is `null` without a short domain. The site's `robots.txt` is obeyed
(`failure_code: "robots_disallowed"`). 10 tests an hour.

## Numbers

Every number has one shape:

```json
{ "value": 142, "status": "measured", "source": "mavio_link_tracker", "reason": null }
```

`value` is `null` unless `status` is `measured` or `manual`. **Never show `null` as 0.**

| `status` | `reason` |
|---|---|
| `measured` | `partly_before_tracking`, `partly_before_product` (reports) |
| `manual` | entered or confirmed by a person (`reports.md`) |
| `unavailable` | `no_published_link`, `not_published_yet`, `no_tracked_link`, `no_entries` (manual goals), `not_started`, and in `reports.md`: `before_tracking`, `before_product`, `not_supported`, `no_planned_tasks`, `no_resolved_publications`, `no_approvals_after_review` |
| `not_configured` | `no_tracking_domain`, `tracking_off` |

Where: `P/tracking` (`clicks`), `P/links` (`clicks`), `P/publications/{id}` (`clicks`, screen 114),
goals (`current`) and every report (`reports.md`).

`P/links/{id}` has `days`: `day` (in the product's time zone), `clicks`, `repeats`, `bots`,
`previews`, `heads`, `before_publication`, `tests`. Only `clicks` is a click.

## What is counted

A **click** is a `GET` by something that looks like a person's browser, on a link that is in a
published (or possibly published) post. Kept apart, never counted as clicks: link previews
(Telegram's among them), bots and scripts, `HEAD` requests, browser prefetch, openings before the
post was out, and the same reader again within 30 minutes. These rules judge by what the request
says about itself, so the number is an estimate of people, not proof. There is no count of unique
people or of conversions.

Stored for each request: the link, the time, its kind, and a hash that identifies a reader only
within one UTC day. No IP address, user agent or referrer is stored. These records are deleted
after 30 days; the daily counts stay as long as the product.

## The short address

`GET /lk/{slug}` is public: no sign-in, no cookie. `302` to the saved destination;
`Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow`. Unknown: `404`. Switched off:
`410`.

A link keeps its destination for good. It still works after the settings change, after the post
changes, while the product is **archived** (and is still counted), and after the product is
**deleted** (it redirects; its click data is gone). To stop a link, switch it off before deleting
the product.

## Integration health (screen 146)

```json
{
  "total": 4, "connected": 2, "needs_attention": 1, "not_connected": 1, "can_manage": true,
  "products": [{
    "product_id": "…", "name": "InvoicePilot",
    "telegram_status": "auth_failed", "channel_title": "InvoicePilot news",
    "channel_username": "invoicepilot_news", "failure_code": "token_rejected",
    "checked_at": "2026-12-24T02:12:00Z", "posts_needing_attention": 2,
    "tracking_status": "active", "tracking_destination": "https://invoicepilot.com",
    "needs_attention": true
  }]
}
```

`telegram_status` has the values of `telegram.md`. `needs_attention`: a broken connection, or
posts that are failed, blocked, uncertain or overdue. Archived products are left out. "Run all
checks" (`…/check`, `{"queued": n}`, twice a minute) sends nothing; read the list again after a few
seconds.
