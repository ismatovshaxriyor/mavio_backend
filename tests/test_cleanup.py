from datetime import timedelta

import pytest
from django.contrib.sessions.models import Session
from django.utils import timezone

from apps.accounts.models import AccountToken, UserSession
from apps.core.models import IdempotencyRecord
from apps.core.tasks import cleanup
from tests.helpers import client_for, make_user

pytestmark = pytest.mark.django_db


def test_cleanup_deletes_only_dead_rows():
    now = timezone.now()
    user = make_user()

    def record(key, age):
        row = IdempotencyRecord.objects.create(user=user, endpoint="e", key=key, request_hash="h")
        IdempotencyRecord.objects.filter(pk=row.pk).update(created_at=now - age)

    record("old", timedelta(hours=25))
    record("fresh", timedelta(hours=23))

    def token(name, purpose, *, expires, used=None):
        owner = make_user(f"{name}@example.com")
        AccountToken.objects.create(
            user=owner,
            purpose=purpose,
            token_hash=name,
            expires_at=now + expires,
            used_at=None if used is None else now - used,
        )

    day = timedelta(days=1)
    token("expired-long-ago", "verify_email", expires=-31 * day)
    token("used-long-ago", "verify_email", expires=day, used=31 * day)
    token("expired-recently", "verify_email", expires=-29 * day)
    token("used-recently", "verify_email", expires=-day, used=29 * day)
    token("live", "verify_email", expires=day)

    client_for(user)
    client_for(make_user("gone@example.com"))
    Session.objects.filter(user_session__user__email="gone@example.com").update(
        expire_date=now - timedelta(seconds=1)
    )

    for _ in range(2):
        cleanup.delay()
        assert list(IdempotencyRecord.objects.values_list("key", flat=True)) == ["fresh"]
        assert set(AccountToken.objects.values_list("token_hash", flat=True)) == {
            "expired-recently",
            "used-recently",
            "live",
        }
        assert Session.objects.count() == 1
        assert list(UserSession.objects.values_list("user__email", flat=True)) == [user.email]
