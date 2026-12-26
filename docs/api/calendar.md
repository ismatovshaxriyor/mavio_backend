# Calendar

Screens 83 to 88 and 90. Any member of the product.

## `GET /api/v1/products/{product_id}/calendar?from=2027-01-01&to=2027-01-31`

`from` and `to` are days **of the product's time zone**, both included, at most 62 days. Leave both
out for the current month.

```json
{
  "from": "2027-01-01", "to": "2027-01-31", "timezone": "Asia/Tashkent",
  "tasks": [ { "…": "a task, as in tasks.md" } ],
  "posts": [ { "id": "…", "number": "CNT-3", "title": "…",
               "scheduled_at": "2027-01-04T05:00:00Z", "task_id": null } ],
  "unscheduled_count": 3,
  "unscheduled": [ { "…": "a task" } ]
}
```

- `tasks`: those with `scheduled_at` or `deadline_at` on these days, without cancelled ones. Place
  them in `timezone`, not in the browser's zone; a day of a clock change has 23 or 25 hours.
- `posts`: approved posts scheduled on these days (`content.md`). Nothing is sent yet. A post of a
  publishing task has the same time as the task in `tasks`: show one entry.
- `unscheduled`: open tasks without `scheduled_at`, the first 50; `unscheduled_count` counts all.
  Never place them on a date yourself.
- Filter by type, channel or state in the client. Reschedule with `POST …/tasks/{id}/schedule`
  (`tasks.md`). There is no check for two posts at the same time yet.

Errors: `400 validation_error`, `403`, `404`.
