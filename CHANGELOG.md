# Changelog

Changes that break the frontend are marked **BREAKING**.

## Unreleased

- AI budget and usage (`usage.md`): `GET /workspaces/{id}/usage`, `/usage/products`,
  `/usage/records`, `GET` and `PUT /budget`, `GET /billing`. Every workspace has a monthly limit,
  50.00 USD by default. Money is a string in USD; token counts are never a measure of the limit.
- New error codes `ai_budget_exceeded` (402) and `ai_not_configured` (503); no endpoint returns
  them yet.
- `budget` notifications at 80, 90 and 100%, new audit action `budget.changed`.

- Products: list, create, update, archive, restore, delete and icon; onboarding state and finish;
  marketing goals (`products.md`).
- Product Intelligence: knowledge sources (website, page, document, note), facts, conflicts,
  audiences, competitors, brand guidelines and the overview (`intelligence.md`).
- New permission `product.manage` (owner and admin) in `membership.permissions`.
- New audit actions for products, sources, facts, conflicts, onboarding, goals and brand. Entries of
  a deleted product are shown only to members with access to all products.
- New error codes `product_archived`, `file_too_large`; `Idempotency-Key` on creating products and
  sources. First `multipart/form-data` requests.
- Reading sources is limited to 30 per hour per product and 60 per hour per user.
- Changing or removing a product icon is recorded as `product.updated`.

- Foundation: error format, session and CSRF conventions, cursor pagination, request id.
- Screen-to-endpoint map in `screens.md`.
- Accounts: CSRF endpoint, register, sign-in, sign-out, email verification, password reset, profile,
  password and email change, session list and revocation (`auth.md`).
- Workspaces, roles, members, product access, invitations, leave and ownership transfer
  (`workspaces.md`).
- Notifications and preferences (`notifications.md`); audit history (`audit.md`).
- `Idempotency-Key` on creating workspaces and invitations.
- **BREAKING** (against the foundation notes): the CSRF header is now required on anonymous writes
  too; users with an unverified email get `403 email_not_verified` outside `/auth` and `/me`.
- **BREAKING**: `POST /auth/verify-email` needs the account's `password` unless the browser is
  signed in to that account (new codes `password_required`, `invalid_password`).
- **BREAKING**: `POST /auth/confirm-email-change` follows the same rule: the account's session or
  its `password`.
- Sign-in limit is now per email and network address, with a wider per-email limit.
- Invitation email limits (`429`, `503` on creating and resending).
- Pending invitations are revoked when their sender is removed, leaves or loses `members.manage`.
- A notice goes to the old address after an email change.
- The invitation link is accepted with `POST /invitations/accept` and the token in the body, not
  `/invitations/{token}/accept`.
