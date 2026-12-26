from datetime import timedelta

import pytest
import time_machine
from django.contrib.sessions.models import Session
from django.utils import timezone

from apps.accounts.models import UserSession
from tests.helpers import NEW_PASSWORD, PASSWORD, assert_error, client_for, make_user

pytestmark = pytest.mark.django_db

SESSIONS = "/api/v1/me/sessions"


def sign_in(user, agent="Safari", address="198.51.100.7"):
    client = client_for(HTTP_USER_AGENT=agent, REMOTE_ADDR=address)
    response = client.post("/api/v1/auth/login", {"email": user.email, "password": PASSWORD})
    assert response.status_code == 200
    return client


def test_list_shows_sessions_without_keys():
    user = make_user()
    sign_in(user, "Safari on macOS")
    chrome = sign_in(user, "Chrome on macOS", "203.0.113.9")
    sign_in(make_user("other@example.com"))
    response = chrome.get(SESSIONS)
    rows = response.json()["results"]
    assert [(r["user_agent"], r["current"]) for r in rows] == [
        ("Chrome on macOS", True),
        ("Safari on macOS", False),
    ]
    assert rows[0]["ip"] == "203.0.113.9"
    for key in Session.objects.values_list("session_key", flat=True):
        assert key.encode() not in response.content


def test_revocation_takes_effect_on_the_next_request():
    user = make_user()
    safari = sign_in(user, "Safari")
    chrome = sign_in(user, "Chrome")
    assert safari.get("/api/v1/me").status_code == 200
    target = next(r for r in chrome.get(SESSIONS).json()["results"] if not r["current"])
    assert chrome.delete(f"{SESSIONS}/{target['id']}").status_code == 204
    assert_error(safari.get("/api/v1/me"), 401, "not_authenticated")
    assert chrome.get("/api/v1/me").status_code == 200
    assert_error(chrome.delete(f"{SESSIONS}/{target['id']}"), 404, "not_found")


def test_a_row_alone_decides_even_if_the_cached_session_survives():
    user = make_user()
    client = sign_in(user)
    UserSession.objects.all().delete()
    assert_error(client.get("/api/v1/me"), 401, "not_authenticated")


def test_cannot_revoke_somebody_elses_session():
    sign_in(make_user("victim@example.com"))
    attacker = sign_in(make_user("attacker@example.com"))
    victim_row = UserSession.objects.get(user__email="victim@example.com")
    assert_error(attacker.delete(f"{SESSIONS}/{victim_row.pk}"), 404, "not_found")


def test_revoking_the_current_session_signs_out():
    client = sign_in(make_user())
    current = client.get(SESSIONS).json()["results"][0]
    assert client.delete(f"{SESSIONS}/{current['id']}").status_code == 204
    assert_error(client.get("/api/v1/me"), 401, "not_authenticated")
    assert not UserSession.objects.exists()


def test_revoke_others_and_logout():
    user = make_user()
    others = [sign_in(user), sign_in(user)]
    mine = sign_in(user)
    assert mine.post(f"{SESSIONS}/revoke-others").json() == {"revoked": 2}
    for client in others:
        assert client.get("/api/v1/me").status_code == 401
    assert mine.get("/api/v1/me").status_code == 200
    mine.post("/api/v1/auth/logout")
    assert not UserSession.objects.exists()


def test_change_password_keeps_only_the_current_session():
    user = make_user()
    other = sign_in(user)
    mine = sign_in(user)
    before = UserSession.objects.get(session_id=mine.cookies["sessionid"].value)
    url = "/api/v1/me/password"
    wrong = mine.post(url, {"current_password": "nope-nope-nope", "new_password": NEW_PASSWORD})
    assert_error(wrong, 400, "invalid_password")
    weak = mine.post(url, {"current_password": PASSWORD, "new_password": "short"})
    assert "new_password" in assert_error(weak, 400, "validation_error")["details"]

    done = mine.post(url, {"current_password": PASSWORD, "new_password": NEW_PASSWORD})
    assert done.status_code == 204
    assert mine.get("/api/v1/me").status_code == 200
    assert other.get("/api/v1/me").status_code == 401
    (row,) = UserSession.objects.all()
    assert (row.pk, row.created_at) == (before.pk, before.created_at)
    assert row.session_id == mine.cookies["sessionid"].value != before.session_id


def test_last_seen_is_written_at_most_every_five_minutes():
    client = sign_in(make_user())
    first = UserSession.objects.get().last_seen_at
    with time_machine.travel(timezone.now() + timedelta(minutes=4)):
        client.get("/api/v1/me")
    assert UserSession.objects.get().last_seen_at == first
    with time_machine.travel(timezone.now() + timedelta(minutes=6)):
        client.get("/api/v1/me")
    assert UserSession.objects.get().last_seen_at > first


def test_expired_sessions_are_not_listed():
    user = make_user()
    sign_in(user)
    Session.objects.update(expire_date=timezone.now() - timedelta(days=1))
    fresh = sign_in(user)
    assert len(fresh.get(SESSIONS).json()["results"]) == 1
