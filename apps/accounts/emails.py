"""The texts of the account and invitation emails, and how they are queued."""

from django.conf import settings
from django.db import transaction
from django.utils.html import escape
from django.views.decorators.debug import sensitive_variables

from apps.accounts.tasks import send_email
from apps.core import crypto

# kind: (subject, text, button label, frontend path); no label means no link
MESSAGES = {
    "verify_email": (
        "Verify your email for Mavio",
        "Confirm your email address to continue. The link works once, for 24 hours.",
        "Verify email",
        "/verify-email",
    ),
    "account_exists": (
        "You already have a Mavio account",
        "Someone tried to create an account with this email address, but you already have one. "
        "Sign in, or reset your password if you forgot it. If it was not you, ignore this email.",
        "Sign in",
        "/sign-in",
    ),
    "email_in_use": (
        "Your email address was entered for another account",
        "Someone tried to move their Mavio account to this email address, which already belongs "
        "to yours. Nothing changed. If it was not you, you can ignore this email.",
        "Sign in",
        "/sign-in",
    ),
    "email_changed": (
        "The email of your Mavio account was changed",
        "Your account now signs in with a different email address, and this address is no longer "
        "used. If you did not do this, contact Mavio support.",
        None,
        None,
    ),
    "reset_password": (
        "Reset your Mavio password",
        "Choose a new password. The link works once, for 1 hour. "
        "If you did not ask for it, ignore this email.",
        "Reset password",
        "/reset-password",
    ),
    "change_email": (
        "A Mavio account asked to use this email address",
        "The holder of a Mavio account asked to make this address their sign-in email. If that "
        "was you, confirm it with the link, which works once, for 1 hour. If it was not you, "
        "ignore this email and do not confirm.",
        "Confirm email",
        "/confirm-email-change",
    ),
    "invitation": (
        "You are invited to a Mavio workspace",
        "{inviter} invited you to the workspace “{workspace}” as {role}. "
        "Sign in or create an account with this email address. The link expires in 7 days.",
        "View invitation",
        "/invitations/accept",
    ),
}


@sensitive_variables()
def render(kind, token=None, context=None):
    subject, text, label, path = MESSAGES[kind]
    text = text.format(**(context or {}))
    if label is None:
        return subject, f"{text}\n", f"<p>{escape(text)}</p>"
    link = settings.FRONTEND_URL.rstrip("/") + path
    if token:
        # A fragment is never sent to a server, so the token stays out of access logs.
        link += f"#token={token}"
    plain = f"{text}\n\n{label}: {link}\n"
    html = f'<p>{escape(text)}</p><p><a href="{escape(link)}">{escape(label)}</a></p>'
    return subject, plain, html


@sensitive_variables()
def queue(kind, recipient, *, token=None, context=None):
    """Send after the current transaction commits. The broker sees the token only encrypted."""
    sealed = crypto.encrypt(token) if token else None
    transaction.on_commit(
        lambda: send_email.delay(kind, recipient, sealed, context),
        # A broker outage must not turn the response into a hint about which accounts exist.
        robust=True,
    )
