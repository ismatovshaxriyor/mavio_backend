"""The list of a user's sign-ins and their revocation."""

from datetime import timedelta
from importlib import import_module

from django.conf import settings
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.utils import timezone

from apps.accounts.models import UserSession
from apps.core.client_ip import client_ip_or_none

LAST_SEEN_RESOLUTION = timedelta(minutes=5)


@receiver(user_logged_in)
def start_session(sender, request, user, **kwargs):
    """Every sign-in, the admin's included, gets a new session key and a row."""
    request.session.cycle_key()
    UserSession.objects.create(
        user=user,
        session_id=request.session.session_key,
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:400],
        ip=client_ip_or_none(request),
    )


def touch(user, session_key) -> bool:
    """False when the session was revoked."""
    row = (
        UserSession.objects.filter(user=user, session_id=session_key)
        .values("id", "last_seen_at")
        .first()
    )
    if row is None:
        return False
    now = timezone.now()
    if now - row["last_seen_at"] >= LAST_SEEN_RESOLUTION:
        UserSession.objects.filter(pk=row["id"]).update(last_seen_at=now)
    return True


def active_sessions(user):
    return UserSession.objects.filter(user=user, session__expire_date__gt=timezone.now())


def delete_sessions(queryset) -> int:
    store = import_module(settings.SESSION_ENGINE).SessionStore
    keys = [key for key in queryset.values_list("session_id", flat=True) if key]
    for key in keys:
        # Removes the database row (and with it the UserSession) and the cached copy.
        store(key).delete()
    return len(keys)


def revoke_all(user, *, keep_key=None) -> int:
    queryset = UserSession.objects.filter(user=user)
    if keep_key:
        queryset = queryset.exclude(session_id=keep_key)
    return delete_sessions(queryset)
