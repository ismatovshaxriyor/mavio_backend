# Audit history

## GET /api/v1/workspaces/{id}/audit

Screen: 208. Who: `audit.view` (owner and admin), verified email.

A read-only record that cannot be edited or deleted. Newest first, cursor paginated.

| Query | Values |
|---|---|
| `actor_type` | `human`, `agent`, `system` |
| `action` | see below |
| `product` | product id |
| `from`, `to` | ISO 8601 timestamps, both inclusive |

Actions today: `workspace.created`, `workspace.updated`, `member.invited`, `invitation.resent`,
`invitation.revoked`, `member.joined`, `member.role_changed`, `member.access_changed`,
`member.removed`, `member.left`, `ownership.transferred`, `product.created`, `product.updated`,
`product.archived`, `product.restored`, `product.deleted`, `source.added`, `source.removed`,
`fact.confirmed`, `conflict.resolved`, `onboarding.finished`, `goal.changed`, `brand.changed`,
`budget.changed`, `agent.paused`, `agent.resumed`, `strategy.approved`, `strategy.rejected`,
`weekly_plan.approved`, `weekly_plan.rejected`, `weekly_plan.paused`, `weekly_plan.resumed`,
`task.approved`, `task.cancelled`, `content.submitted`, `content.approved`,
`content.changes_requested`, `content.scheduled`, `content.unscheduled`,
`content.approval_ended` (a change ended an approval), `proposal.confirmed` (a card of Ask Mavio), `telegram.token_saved`,
`telegram.channel_saved`, `telegram.verified`, `telegram.health_changed`, `telegram.test_post`,
`telegram.preferences_saved`, `telegram.disconnected`, `publication.published`,
`publication.failed`, `publication.blocked`, `publication.uncertain`,
`publication.marked_published`, `publication.confirmed_not_sent`, `tracking.saved`,
`tracking.link_enabled`, `tracking.link_disabled`. `source.added` has `actor_type: "agent"` when the
analysis added the website.
More arrive with later modules, so show `summary` and tolerate unknown values.

```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "608ad634-74cc-4e0d-b62e-507b5f466eef",
      "actor_type": "human",
      "actor": { "id": "78384840-1032-4ffd-9656-aaef38355a5f", "label": "Alex Rivera" },
      "action": "member.role_changed",
      "target": {
        "type": "membership",
        "id": "4398ceb7-420c-40eb-bb26-b6c7f873e489",
        "label": "jordan@example.com"
      },
      "summary": "Changed role of Jordan Lee from editor to admin",
      "metadata": { "from": "editor", "to": "admin" },
      "product_id": null,
      "created_at": "2026-12-26T04:34:50.312461Z"
    }
  ]
}
```

`actor.id` is `null` for the system and for deleted accounts; `actor.label` stays. Entries about
products you cannot see are left out. The entries of a deleted product stay, with `product_id`
`null`; only members with access to all products see them.

Errors: `400 validation_error`, `401 not_authenticated`,
`403 permission_denied | email_not_verified`, `404 not_found`.
