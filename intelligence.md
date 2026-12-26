# Product Intelligence

All paths are under `/api/v1`. `P` = `/products/{id}`. Sign-in, CSRF and `404` rules are those of
`products.md`. Any member with access to the product reads; writes need `content.edit` (owner,
admin, editor) and give `403 permission_denied` otherwise, and `409 product_archived` on an archived
product. These errors are not repeated below. An object of another product is `404 not_found`.

Sources are read into text. Facts, audience segments and competitors are entered by people or
**proposed by the analysis** (`agent.md`), which needs a review. Every proposal rests on words found
in a source.

## GET P/intelligence

Screens: 22, 25.

```json
{
  "key_facts": [
    {
      "id": "1f5f2db4-d586-4a71-80a7-8cee2ff66358",
      "key": "product_summary",
      "label": "Product summary",
      "value": "Release notes from merged pull requests.",
      "origin": "user",
      "status": "confirmed",
      "source": null,
      "evidence_url": "",
  "evidence_quote": "",
      "confirmed_by": "Alex Rivera",
      "confirmed_at": "2026-12-26T05:15:19.156918Z",
      "has_open_conflict": false,
      "version": 1,
      "created_at": "2026-12-26T05:15:19.157021Z",
      "updated_at": "2026-12-26T05:15:19.157028Z"
    }
  ],
  "primary_goal": {
    "id": "8dd10100-a3a5-4274-8517-d2fe48f9c416",
    "objective": "grow_signups",
    "objective_text": "",
    "kpi": "tracked_clicks",
    "kpi_label": "",
    "target": 250,
    "cadence": "weekly",
    "timeframe": "90_days",
    "is_primary": true,
    "created_at": "2026-12-26T05:15:19.270813Z",
    "updated_at": "2026-12-26T05:15:19.270820Z"
  },
  "tone": "clear_technical",
  "counts": {
    "sources": 4,
    "sources_by_status": { "processing": 0, "ready": 3, "partial": 0, "outdated": 0, "failed": 1 },
    "facts_confirmed": 3,
    "facts_needs_review": 0,
    "open_conflicts": 0,
    "audiences": 1,
    "competitors": 1
  },
  "checklist": {
    "completed": 7,
    "total": 10,
    "items": [
      { "key": "product_profile", "state": "confirmed" },
      { "key": "product_summary", "state": "confirmed" },
      { "key": "value_proposition", "state": "confirmed" },
      { "key": "key_features", "state": "missing" },
      { "key": "category", "state": "missing" },
      { "key": "pricing", "state": "confirmed" },
      { "key": "differentiators", "state": "missing" },
      { "key": "target_audience", "state": "confirmed" },
      { "key": "competitors", "state": "confirmed" },
      { "key": "brand_voice", "state": "confirmed" }
    ]
  }
}
```

`state`: `confirmed`, `needs_review` (unconfirmed, or a conflict is open), `outdated` (its source
changed), `missing`. Show "`completed` of `total`" for knowledge health; there is no percentage.
`primary_goal` is `null` and `tone` is `""` until set.

One source that corrects its own price raises no conflict. With the content language `uz`, detected
values are written in Latin letters; `evidence_quote` stays as the source has it.

`check_amounts` is `true` on an unconfirmed `pricing` fact with an amount under a thousand and no
unit ("240"): it is kept as the source writes it. Ask whether thousands are meant. Computed, and
`false` once the fact is confirmed.

## Knowledge sources

Screens: 26 to 29, 34.

```json
{
  "id": "6dc28e1e-13d9-4ad4-83c3-2c93a2149c1e",
  "type": "website",
  "label": "example.com",
  "url": "https://example.com/",
  "file": null,
  "status": "processing",
  "error": null,
  "fact_count": 0,
  "last_synced_at": null,
  "created_at": "2026-12-26T05:15:20.139840Z",
  "updated_at": "2026-12-26T05:15:20.139851Z"
}
```

| `type` | Is | Send |
|---|---|---|
| `website` | the page at `url` and up to 4 other pages of the same host it links to (pricing, features, docs and about first) | `url` |
| `page` | only the page at `url` | `url` |
| `document` | a PDF, TXT or MD file | multipart `file` |
| `note` | text written by the user | `text` |

`file` is `{ "name", "size" }` for documents.

| `status` | Meaning |
|---|---|
| `processing` | being read; poll |
| `ready` | read |
| `partial` | some pages could not be read; see `pages` |
| `outdated` | the content changed since it was read (not detected in this version) |
| `failed` | nothing could be read; `error` says why. Text from an earlier read is kept |

`error` is `{ "code", "message" }`. Nothing is guessed for a page that could not be read.

| `error.code` | Meaning |
|---|---|
| `blocked_address` | the address is in a private or reserved network |
| `url_not_allowed` | the address (or a redirect) cannot be read: only http and https on ports 80 and 443 |
| `dns_failure`, `connection_failed`, `tls_error`, `timeout` | the server could not be reached |
| `access_denied` | the server answered 401 or 403 (a login wall or bot block) |
| `http_error` | another error status |
| `robots_disallowed`, `robots_unavailable` | robots.txt forbids it, or could not be read (retry later). The reader is `MavioBot` |
| `unsupported_content` | not HTML or plain text |
| `too_large` | a page over 2 MB |
| `too_many_redirects`, `insecure_redirect`, `redirected_off_site` | redirect problems |
| `no_text` | no readable text (for example a scanned PDF) |
| `encrypted_document`, `too_many_pages`, `unreadable_document` | document problems |
| `sync_timeout`, `sync_failed` | reading did not finish; re-sync |
| `product_archived` | stopped by archiving |

Pages that build their text with JavaScript may yield `no_text`.

### GET P/sources

Cursor paginated, newest first. `?type=`, `?status=`, `?q=` (label or URL). The text is not
included.

Errors: `400 validation_error`.

### POST P/sources

Screen: 28. Send `Idempotency-Key`. JSON, or multipart for a document.

| Field | Notes |
|---|---|
| `type` | required |
| `label` | optional, up to 200 characters |
| `url` | `website` and `page` |
| `text` | `note`, up to 50,000 characters |
| `file` | `document`, up to 10 MB |

`201` with the source. A note is `ready` at once; the others are `processing`: poll
`GET P/sources/{id}` every few seconds until the status changes.

Adding a website, page or document and re-syncing share two limits: 30 per hour per product and 60
per hour per user across all products. Refused requests do not count.

Errors: `400 validation_error` (`details.url` says why an address is refused), `400 unsupported_file`,
`409 source_limit_reached | idempotency_conflict`, `413 file_too_large`, `429 throttled`,
`503 service_unavailable`.

### GET P/sources/{id}

Screen: 29. The source object plus:

```json
{
  "pages": [
    { "url": "https://example.com/", "status": "ok", "http_status": 200, "error_code": null }
  ],
  "text": null,
  "excerpt": "https://example.com/\nExample Domain\nThis domain is for use in documentation examples without needing permission. This is not a service; avoid relying on it for testing and monitoring purposes.",
  "text_length": 192,
  "facts": [],
  "removal": { "facts_removed": 0, "facts_kept": 0, "conflicts_removed": 0 }
}
```

`excerpt` is the first 2000 characters. `text` is the whole text of a note, `null` otherwise.
`facts` are fact objects taken from this source. `removal` says what deleting would do (the "impact"
box of screen 29).

### PATCH P/sources/{id}

`label`; `text` for notes only. Returns the detail.

Errors: `400 validation_error`.

### DELETE P/sources/{id}

`204`. Unconfirmed facts from it and its open conflicts are removed; confirmed facts stay, with
`source: null`. Next: refetch sources and facts.

### POST P/sources/{id}/resync

No body. `202` with the source in `processing`. Poll as after creating. Not for notes.

Errors: `409 not_syncable | sync_in_progress`, `429 throttled`, `503 service_unavailable`.

### GET P/sources/{id}/file

The uploaded document as an attachment. `404` for other types.

## Facts

Screens: 18, 24, 25, 29.

```json
{
  "id": "a39cf66a-a0ed-4020-a8bf-83b9245c383b",
  "key": "pricing",
  "label": "Pricing",
  "value": "Free; Pro $39/mo; Team $99/mo",
  "origin": "user",
  "status": "confirmed",
  "source": null,
  "evidence_url": "",
  "evidence_quote": "",
  "confirmed_by": "Alex Rivera",
  "confirmed_at": "2026-12-26T05:15:23.371060Z",
  "has_open_conflict": false,
  "version": 3,
  "created_at": "2026-12-26T05:15:22.583290Z",
  "updated_at": "2026-12-26T05:15:23.371112Z"
}
```

| Field | Values |
|---|---|
| `key` | `product_summary`, `value_proposition`, `key_features`, `category`, `pricing`, `differentiators`, `limitations` (one of each), `other` (any number) |
| `value` | text up to 5000 characters; for `key_features` and `limitations` a list of 1 to 50 strings of up to 300 |
| `origin` | `source`, `ai`, `user` |
| `status` | `needs_review`, `confirmed` |
| `source` | `{ "id", "label", "status" }` or `null` |

`evidence_url` is the page and `evidence_quote` the words (up to 300 characters) a detected value
rests on; both are `""` for what a person typed. Show them next to "Confirm". The quote is text from
a website or document: render it as plain text.

### Limitations

`limitations` ("Limitations") holds what the product does not do or replace, where it is not
available, what is only planned, what has ended and what is not proven. The analysis proposes them
with a quote (`evidence_quote` shows the quote of the first item); add and edit them like any fact.
They differ from other facts in one way: **every generation is told them even while they are not
confirmed**, as things it must not contradict. Show their `status` all the same. They are not
needed for readiness and are not in the checklist; `key_facts` of `GET P/intelligence` holds them.

- When the fact is confirmed and the analysis finds further limitations, the conflict's
  `detected_value` is your list **with the new items added**, so `accept` drops nothing.
- While unconfirmed, a full analysis replaces the list; the analysis of one source only adds to it.
- Text that marks itself as not for publication does not become a fact, and the stage summary of
  the run says how many items were left out. Marks are phrases such as "not for publication", "do
  not publish", "internal use only", "nashr uchun emas", "ichki ma'lumot", "не публиковать",
  "для служебного пользования", or `CONFIDENTIAL` / `Confidential:` (also `MAXFIY`,
  `КОНФИДЕНЦИАЛЬНО`) at the start of a line. A privacy policy link or a feature called
  confidentiality is no mark.
  - A mark that stands alone as the first line covers the whole page.
  - Otherwise it covers its paragraph (between blank lines). In a text without blank lines, such as
    a web page or many PDFs, it covers **only its own line**, not what follows.
  - A heading alone in the middle of a text does not cover the paragraphs after it.
  Do not rely on this for secrets: keep them out of the knowledge base.

### Figures you want to use

A figure typed into the instructions of a generation is not treated as true (`strategy.md`). To use
it, add it as a fact and confirm it.

**A confirmed fact is never changed automatically.** A different detected value becomes a conflict.
Deleting an unconfirmed detected fact drops that value: the analysis does not propose it again.

- `GET P/facts` (`?status=`, `?key=`, paginated), `GET P/facts/{id}`.
- `POST P/facts`: `key`, `value`, optional `label`. `201`; confirmed at once.
  Errors: `400 validation_error`, `409 fact_exists | fact_limit_reached`.
- `PATCH P/facts/{id}`: `version` (required), `value`, `label`. Your edit makes the fact yours
  (`origin: user`, confirmed) and a new `value` drops the source link.
  Errors: `400 validation_error`, `409 version_conflict`: refetch and show the new value.
- `POST P/facts/{id}/confirm`: `{ "version": 1 }`, the version you showed. Confirming twice is
  harmless. Errors: `409 version_conflict`.
- `DELETE P/facts/{id}`: `204`.

## Conflicts

Screen: 30.

A conflict is a detected value that waits for a person: it differs from a confirmed fact, **or two
sources stated different values** (above all prices) and the analysis chose one. In the second case
the fact can still be `needs_review`: show the fact's value with its `evidence_quote` and `source`
beside the conflict's `detected_value`, quote and source. `accept` takes the other value and
confirms the fact; `keep` leaves the fact as it is (still to be confirmed) and the other value is
not raised again. The `detected_value` can be a whole sentence of a source, when our code and not
the model noticed a different price. One fact has at most one open conflict, so of three differing
values two are shown. `detected_value` holds only what the other source says, never a mix of sources:
`accept` replaces the whole fact with it, so prices of other items that source does not state have
to be added again. Delivery terms found among the prices are proposed as features. The price check leaves out sentences about delivery or order thresholds and
those that name a known competitor; other sums (a discount limit, a fee) can still be raised, so
read the quote before `accept`. A difference that neither the model nor our price check notices is not shown.

```json
{
  "id": "f4d1e176-0fdc-4ac7-be71-e0d6f31d1aed",
  "fact": {
    "id": "a39cf66a-a0ed-4020-a8bf-83b9245c383b",
    "key": "pricing",
    "label": "Pricing",
    "value": "Free; Pro $29/mo",
    "version": 1,
    "confirmed_by": "Alex Rivera",
    "confirmed_at": "2026-12-26T05:15:22.725744Z"
  },
  "detected_value": "Free; Pro $39/mo",
  "origin": "source",
  "source": { "id": "6941bd30-1d65-4e9d-b662-856988f235a5", "label": "Founder notes" },
  "evidence_url": "https://example.com/pricing",
  "evidence_quote": "Pro costs $39 per month",
  "detected_at": "2026-12-26T05:15:23.135305Z",
  "status": "open",
  "resolution": "",
  "resolved_by": null,
  "resolved_at": null
}
```

- `GET P/conflicts`: open ones; `?status=resolved` for the others. Paginated.
- `POST P/conflicts/{id}/resolve`: `{ "resolution": "keep" }`, or
  `{ "resolution": "accept", "version": 1 }` with `fact.version`. `accept` puts the detected value in
  the fact and confirms it; `keep` leaves the fact, and that value is not raised again. Returns the
  conflict. Next: refetch conflicts and facts.

Errors: `400 validation_error`, `409 conflict_resolved | version_conflict`.

## Audience

Screens: 19, 31.

```json
{
  "id": "402fcec3-6885-4d3e-a416-0cccbea7b578",
  "kind": "primary",
  "name": "Founders of early-stage SaaS teams",
  "pain_points": ["Writing release notes takes engineering time"],
  "desired_outcomes": ["Ship updates in under five minutes"],
  "buying_triggers": ["Preparing a major launch"],
  "origin": "user",
  "status": "confirmed",
  "created_at": "2026-12-26T05:15:19.218601Z",
  "updated_at": "2026-12-26T05:15:19.218607Z"
}
```

`kind`: `primary` (one at most) or `secondary`. `name` up to 200 characters; each list up to 20
items of 300 characters. A segment you create or edit is `user` and `confirmed`.

**Suggestions** of the analysis have `origin: "ai"` and `status: "needs_review"`. Mark them as
suggestions. Accept: `PATCH P/audiences/{id}` with `{}` (or with your edits), which makes it `user`
and `confirmed`. Drop: `DELETE`; it is not suggested again. A new analysis of the whole product
replaces the suggestions nobody accepted.

A suggestion can be `primary`, but it does not hold the place until someone accepts it: creating a
primary segment, or making another one primary (accepting a suggestion included), turns an
unaccepted suggested primary into `secondary`. Refetch the list after such a write. Only a
confirmed primary segment gives `409 primary_audience_exists`.

`GET`/`POST P/audiences`, `GET`/`PATCH`/`DELETE P/audiences/{id}`.

Errors: `400 validation_error`, `409 primary_audience_exists` (make the other one `secondary`
first) `| audience_limit_reached`.

## Competitors

Screens: 19, 32. What users enter, and (`origin: "ai"`) products that the sources themselves name as
alternatives. Deleting one of those keeps it from being added again.

```json
{
  "id": "52360648-bdab-469b-a5a1-3131957f4aaa",
  "name": "Beamer",
  "url": "https://getbeamer.com",
  "notes": "In-app changelog tool.",
  "difference": "We sync with GitHub pull requests.",
  "origin": "user",
  "created_at": "2026-12-26T05:15:19.244123Z",
  "updated_at": "2026-12-26T05:15:19.244131Z"
}
```

`name` required, up to 150; `url` optional `http`/`https`; `notes` and `difference` up to 2000.

`GET`/`POST P/competitors`, `GET`/`PATCH`/`DELETE P/competitors/{id}`.

Errors: `400 validation_error`, `409 competitor_limit_reached`.

## Brand guidelines

Screens: 21, 33.

```json
{
  "tone": "clear_technical",
  "preferred_terms": ["changelog"],
  "avoided_terms": ["revolutionary"]
}
```

`GET P/brand` returns empty values until saved. `PUT P/brand` replaces all three: `tone` (required:
`clear_technical`, `warm_founder_led`, `direct_concise`, `playful`), `preferred_terms` and
`avoided_terms` (up to 50 terms of 80 characters, default empty).

Errors: `400 validation_error`.
