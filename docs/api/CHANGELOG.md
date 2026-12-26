# Changelog

Changes that break the frontend are marked **BREAKING**.

## Unreleased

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
