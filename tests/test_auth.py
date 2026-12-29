from datetime import timedelta

import pytest
import time_machine
from django.utils import timezone

from apps.accounts.models import AccountToken, User
from apps.core import monitor
from tests.helpers import (
    NEW_PASSWORD,
    PASSWORD,
    assert_error,
    client_for,
    make_user,
    token_in,
)

pytestmark = pytest.mark.django_db

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
VERIFY = "/api/v1/auth/verify-email"
RESEND = "/api/v1/auth/resend-verification"
FORGOT = "/api/v1/auth/forgot-password"
RESET = "/api/v1/auth/reset-password"
EMAIL = "new@example.com"


def register(client, email=EMAIL, password=PASSWORD):
    return client.post(REGISTER, {"full_name": "New Person", "email": email, "password": password})


def test_register_verify_and_sign_in(deliver, mailoutbox):
    client = client_for()
    with deliver():
        response = register(client, " New@Example.COM ")
    assert response.status_code == 202
    assert "sessionid" not in response.cookies
    user = User.objects.get()
    assert user.email == EMAIL and user.email_verified_at is None
    assert user.check_password(PASSWORD)

    (message,) = mailoutbox
    assert message.to == [EMAIL]
    assert "http://localhost:3000/verify-email#token=" in message.body
    html, mimetype = message.alternatives[0]
    assert mimetype == "text/html" and "#token=" in html

    response = client.post(LOGIN, {"email": EMAIL, "password": PASSWORD})
    assert response.status_code == 200
    assert response.json()["user"]["email_verified"] is False
    assert response.json()["csrf_token"]
    assert client.get("/api/v1/me").status_code == 200
    assert_error(client.get("/api/v1/workspaces"), 403, "email_not_verified")
    assert_error(client.get("/api/v1/invitations"), 403, "email_not_verified")

    assert client.post(VERIFY, {"token": token_in(message)}).status_code == 204
    assert client.get("/api/v1/workspaces").status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert_error(client.get("/api/v1/me"), 401, "not_authenticated")


def test_without_mail_a_new_account_can_start_at_once(deliver, mailoutbox, settings):
    old = make_user("old@example.com", verified=False)
    settings.AUTO_VERIFY_EMAIL = True
    client = client_for()
    with deliver():
        fresh = register(client)
        taken = register(client_for(), "old@example.com")
    assert (fresh.status_code, fresh.json()) == (taken.status_code, taken.json())
    assert "sessionid" not in fresh.cookies
    assert [message.to for message in mailoutbox] == [["old@example.com"]]
    assert not AccountToken.objects.exists()

    signed_in = client.post(LOGIN, {"email": EMAIL, "password": PASSWORD})
    assert signed_in.json()["user"]["email_verified"] is True
    assert client.get("/api/v1/workspaces").status_code == 200
    # Only for accounts made from now on.
    old.refresh_from_db()
    assert old.email_verified_at is None


def test_the_monitor_reminds_that_verification_is_off(settings):
    assert settings.AUTO_VERIFY_EMAIL is False
    assert monitor.run("email_verification")[0]["detail"] == "on"
    settings.AUTO_VERIFY_EMAIL = True
    (found,) = monitor.run("email_verification")
    assert found["ok"] and found["detail"].startswith("OFF")


def test_register_does_not_reveal_existing_accounts(deliver, mailoutbox):
    make_user("taken@example.com")
    with deliver():
        fresh = register(client_for(), "fresh@example.com")
    with deliver():
        taken = register(client_for(), "TAKEN@example.com")
    assert (fresh.status_code, fresh.content) == (taken.status_code, taken.content)
    assert set(fresh.cookies) == set(taken.cookies)
    notice = mailoutbox[1]
    assert notice.to == ["taken@example.com"]
    assert "already have" in notice.subject and "#token=" not in notice.body
    assert User.objects.count() == 2


@pytest.mark.parametrize("path", [FORGOT, RESEND])
def test_mail_requests_do_not_reveal_accounts(path, deliver, mailoutbox):
    make_user("known@example.com", verified=False)
    with deliver():
        known = client_for().post(path, {"email": "known@example.com"})
    with deliver():
        unknown = client_for().post(path, {"email": "unknown@example.com"})
    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content
    assert [m.to for m in mailoutbox] == [["known@example.com"]]


def test_resend_skips_verified_accounts(deliver, mailoutbox):
    make_user("done@example.com")
    with deliver():
        assert client_for().post(RESEND, {"email": "done@example.com"}).status_code == 202
    assert mailoutbox == []


@pytest.mark.parametrize("password", ["short", "1234567890123", "new@example.com"])
def test_register_rejects_weak_passwords(password):
    error = assert_error(register(client_for(), password=password), 400, "validation_error")
    assert "password" in error["details"]
    assert not User.objects.exists()


def test_password_is_not_trimmed():
    client = client_for()
    register(client, password="  spaced passphrase  ")
    assert User.objects.get().check_password("  spaced passphrase  ")


def test_login_failures_look_alike(monkeypatch):
    make_user("known@example.com")
    inactive = make_user("gone@example.com")
    User.objects.filter(pk=inactive.pk).update(is_active=False)
    hashed = []
    original = User.set_password
    monkeypatch.setattr(
        User, "set_password", lambda self, raw: hashed.append(raw) or original(self, raw)
    )
    attempts = [
        ("known@example.com", "wrong-password-1"),
        ("nobody@example.com", "wrong-password-1"),
        ("gone@example.com", PASSWORD),
    ]
    responses = [client_for().post(LOGIN, {"email": e, "password": p}) for e, p in attempts]
    assert {r.status_code for r in responses} == {400}
    assert len({r.content for r in responses}) == 1
    assert_error(responses[0], 400, "invalid_credentials")
    assert "wrong-password-1" in hashed, "an unknown address must cost a password hash too"


def test_login_rotates_the_session_key():
    make_user("a@example.com")
    client = client_for()
    client.post(LOGIN, {"email": "a@example.com", "password": PASSWORD})
    first = client.cookies["sessionid"].value
    client.post(LOGIN, {"email": "a@example.com", "password": PASSWORD})
    assert client.cookies["sessionid"].value != first


def reset_token(deliver, mailoutbox, email):
    with deliver():
        client_for().post(FORGOT, {"email": email})
    return token_in(mailoutbox[-1])


def test_reset_password(deliver, mailoutbox):
    user = make_user("a@example.com", verified=False)
    signed_in = client_for(user)
    token = reset_token(deliver, mailoutbox, user.email)
    assert token not in AccountToken.objects.get().token_hash

    weak = client_for().post(RESET, {"token": token, "password": "short"})
    assert_error(weak, 400, "validation_error")
    # A rejected password does not use up the link.
    done = client_for().post(RESET, {"token": token, "password": NEW_PASSWORD})
    assert done.status_code == 204
    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)
    assert user.email_verified_at, "the link proved ownership of the address"
    assert user.password_changed_at
    assert_error(signed_in.get("/api/v1/me"), 401, "not_authenticated")
    again = client_for().post(RESET, {"token": token, "password": NEW_PASSWORD})
    assert_error(again, 400, "invalid_token")


@pytest.mark.parametrize(
    ("path", "purpose", "lifetime"),
    [(VERIFY, "verify_email", timedelta(hours=24)), (RESET, "reset_password", timedelta(hours=1))],
)
def test_tokens_expire(path, purpose, lifetime, deliver, mailoutbox):
    user = make_user("a@example.com", verified=False)
    mail_path = RESEND if purpose == "verify_email" else FORGOT
    with deliver():
        client_for().post(mail_path, {"email": user.email})
    token = token_in(mailoutbox[-1])
    body = {"token": token, "password": NEW_PASSWORD if path == RESET else PASSWORD}
    with time_machine.travel(timezone.now() + lifetime + timedelta(seconds=1)):
        assert_error(client_for().post(path, body), 400, "invalid_token")
    with time_machine.travel(timezone.now() + lifetime - timedelta(minutes=1)):
        assert client_for().post(path, body).status_code == 204


def test_a_new_token_replaces_the_old_one(deliver, mailoutbox):
    user = make_user("a@example.com")
    old = reset_token(deliver, mailoutbox, user.email)
    new = reset_token(deliver, mailoutbox, user.email)
    body = {"password": NEW_PASSWORD}
    assert_error(client_for().post(RESET, {"token": old, **body}), 400, "invalid_token")
    assert client_for().post(RESET, {"token": new, **body}).status_code == 204


def test_a_token_works_only_for_its_purpose(deliver, mailoutbox):
    user = make_user("a@example.com")
    token = reset_token(deliver, mailoutbox, user.email)
    assert_error(client_for().post(VERIFY, {"token": token}), 400, "invalid_token")


def registered(deliver, mailoutbox, password=PASSWORD):
    with deliver():
        register(client_for(), password=password)
    return token_in(mailoutbox[-1])


@pytest.mark.parametrize(
    ("body", "code"),
    [({}, "password_required"), ({"password": "wrong-password-1"}, "invalid_password")],
)
def test_the_verification_link_alone_is_not_enough(body, code, deliver, mailoutbox):
    token = registered(deliver, mailoutbox)
    response = client_for().post(VERIFY, {"token": token, **body})
    assert_error(response, 400, code)
    assert EMAIL not in response.content.decode()
    assert User.objects.get().email_verified_at is None
    assert AccountToken.objects.get().used_at is None
    # The link was not used up.
    assert client_for().post(VERIFY, {"token": token, "password": PASSWORD}).status_code == 204
    assert User.objects.get().email_verified_at


def test_a_session_of_the_same_account_verifies_without_a_password(deliver, mailoutbox):
    token = registered(deliver, mailoutbox)
    stranger = client_for(make_user("other@example.com"))
    assert_error(stranger.post(VERIFY, {"token": token}), 400, "password_required")
    assert (
        client_for(User.objects.get(email=EMAIL)).post(VERIFY, {"token": token}).status_code == 204
    )


def test_the_link_cannot_be_used_to_guess_the_password(deliver, mailoutbox):
    token = registered(deliver, mailoutbox)
    for _ in range(10):
        body = {"token": token, "password": "wrong-password-1"}
        assert client_for().post(VERIFY, body).status_code == 400
    right = client_for().post(VERIFY, {"token": token, "password": PASSWORD})
    assert_error(right, 429, "throttled")
    assert User.objects.get().email_verified_at is None


def test_pre_hijacked_address_is_won_back_by_its_owner(deliver, mailoutbox):
    """Someone registers another person's address and waits for them to click the link."""
    token = registered(deliver, mailoutbox, password="attackers-own-passphrase")
    attacker = client_for()
    attacker.post(LOGIN, {"email": EMAIL, "password": "attackers-own-passphrase"})

    victim = client_for()
    assert_error(victim.post(VERIFY, {"token": token}), 400, "password_required")
    assert User.objects.get().email_verified_at is None
    assert_error(attacker.get("/api/v1/invitations"), 403, "email_not_verified")

    reset = reset_token(deliver, mailoutbox, EMAIL)
    assert victim.post(RESET, {"token": reset, "password": NEW_PASSWORD}).status_code == 204
    assert_error(attacker.get("/api/v1/me"), 401, "not_authenticated")
    again = client_for().post(LOGIN, {"email": EMAIL, "password": "attackers-own-passphrase"})
    assert_error(again, 400, "invalid_credentials")
    assert victim.post(LOGIN, {"email": EMAIL, "password": NEW_PASSWORD}).status_code == 200
    assert User.objects.get().email_verified_at
    assert_error(victim.post(VERIFY, {"token": token}), 400, "invalid_token")


def test_change_email(deliver, mailoutbox):
    user = make_user("a@example.com")
    old_reset = reset_token(deliver, mailoutbox, user.email)
    client = client_for(user)
    body = {"new_email": "B@Example.com", "password": PASSWORD}
    wrong = client.post("/api/v1/me/email", {**body, "password": "wrong-password-1"})
    assert_error(wrong, 400, "invalid_password")
    with deliver():
        assert client.post("/api/v1/me/email", body).status_code == 202
    assert mailoutbox[-1].to == ["b@example.com"]
    user.refresh_from_db()
    assert user.email == "a@example.com", "nothing changes before the confirmation"

    token = token_in(mailoutbox[-1])
    confirm = "/api/v1/auth/confirm-email-change"
    with deliver():
        done = client_for().post(confirm, {"token": token, "password": PASSWORD})
        assert done.status_code == 204
    notice = mailoutbox[-1]
    assert notice.to == ["a@example.com"]
    html = notice.alternatives[0][0]
    for text in (notice.body, html, notice.subject):
        assert "http" not in text and "b@example.com" not in text and "token" not in text
    user.refresh_from_db()
    assert user.email == "b@example.com"
    assert_error(client_for().post(confirm, {"token": token}), 400, "invalid_token")
    stale = client_for().post(RESET, {"token": old_reset, "password": NEW_PASSWORD})
    assert_error(stale, 400, "invalid_token")


def test_change_email_to_a_taken_address_looks_the_same(deliver, mailoutbox):
    make_user("taken@example.com")
    client = client_for(make_user("a@example.com"))
    responses = []
    for target in ("taken@example.com", "free@example.com"):
        with deliver():
            body = {"new_email": target, "password": PASSWORD}
            responses.append(client.post("/api/v1/me/email", body))
    assert responses[0].status_code == responses[1].status_code == 202
    assert responses[0].content == responses[1].content
    assert "#token=" not in mailoutbox[0].body


def test_email_taken_before_confirmation(deliver, mailoutbox):
    client = client_for(make_user("a@example.com"))
    with deliver():
        client.post("/api/v1/me/email", {"new_email": "b@example.com", "password": PASSWORD})
    make_user("b@example.com")
    response = client_for().post(
        "/api/v1/auth/confirm-email-change",
        {"token": token_in(mailoutbox[-1]), "password": PASSWORD},
    )
    assert_error(response, 400, "invalid_token")


CONFIRM = "/api/v1/auth/confirm-email-change"
VICTIM = "victim@example.com"


def requested_change(deliver, mailoutbox, target=VICTIM):
    """An account asks to move to `target`; returns it, its client and the mailed token."""
    user = make_user("attacker@example.com")
    client = client_for(user)
    with deliver():
        client.post("/api/v1/me/email", {"new_email": target, "password": PASSWORD})
    return user, client, token_in(mailoutbox[-1])


def test_the_mail_tells_a_stranger_not_to_confirm(deliver, mailoutbox):
    requested_change(deliver, mailoutbox)
    assert mailoutbox[-1].to == [VICTIM]
    assert "was not you" in mailoutbox[-1].body and "do not confirm" in mailoutbox[-1].body


@pytest.mark.parametrize("signed_in_elsewhere", [False, True])
def test_the_email_change_link_alone_is_not_enough(signed_in_elsewhere, deliver, mailoutbox):
    attacker, _, token = requested_change(deliver, mailoutbox)
    victim = client_for(make_user("own@example.com") if signed_in_elsewhere else None)
    attempts = [
        ({}, "password_required"),
        ({"password": "wrong-password-1"}, "invalid_password"),
    ]
    for body, code in attempts:
        response = victim.post(CONFIRM, {"token": token, **body})
        assert_error(response, 400, code)
        assert b"attacker" not in response.content and VICTIM.encode() not in response.content
    attacker.refresh_from_db()
    assert attacker.email == "attacker@example.com"
    assert AccountToken.objects.get(purpose="change_email").used_at is None


def test_the_signed_in_owner_confirms_without_a_password(deliver, mailoutbox):
    user, client, token = requested_change(deliver, mailoutbox, "mine@example.com")
    assert client.post(CONFIRM, {"token": token}).status_code == 204
    user.refresh_from_db()
    assert user.email == "mine@example.com"


def test_the_signed_out_owner_confirms_with_the_password(deliver, mailoutbox):
    user, _, token = requested_change(deliver, mailoutbox, "mine@example.com")
    body = {"token": token, "password": PASSWORD}
    assert client_for().post(CONFIRM, body).status_code == 204
    user.refresh_from_db()
    assert user.email == "mine@example.com"


@pytest.mark.parametrize("body", [{}, {"password": "wrong-password-1"}])
def test_a_taken_address_answers_the_same_without_the_password(body, deliver, mailoutbox):
    _, _, token = requested_change(deliver, mailoutbox)
    free = client_for().post(CONFIRM, {"token": token, **body})
    make_user(VICTIM)
    taken = client_for().post(CONFIRM, {"token": token, **body})
    assert (free.status_code, free.content) == (taken.status_code, taken.content)


def test_the_email_change_link_cannot_be_used_to_guess_the_password(deliver, mailoutbox):
    _, _, token = requested_change(deliver, mailoutbox)
    # The request itself was one of the ten password checks.
    for _ in range(9):
        body = {"token": token, "password": "wrong-password-1"}
        assert_error(client_for().post(CONFIRM, body), 400, "invalid_password")
    right = client_for().post(CONFIRM, {"token": token, "password": PASSWORD})
    assert_error(right, 429, "throttled")


def test_profile():
    client = client_for(make_user("a@example.com", verified=False))
    body = client.get("/api/v1/me").json()
    assert (body["lang_id"], body["timezone"], body["theme"]) == ("en-US", "UTC", "system")
    response = client.patch(
        "/api/v1/me",
        {
            "full_name": "Alex Rivera",
            "lang_id": "ru",
            "timezone": "America/Los_Angeles",
            "theme": "dark",
            "email": "hijack@example.com",
        },
    )
    assert response.status_code == 200
    assert response.json()["timezone"] == "America/Los_Angeles"
    assert response.json()["email"] == "a@example.com"


@pytest.mark.parametrize(
    ("field", "value"),
    [("timezone", "PST8"), ("timezone", "localtime"), ("lang_id", "fr"), ("theme", "blue")],
)
def test_profile_rejects_unknown_values(field, value):
    client = client_for(make_user())
    error = assert_error(client.patch("/api/v1/me", {field: value}), 400, "validation_error")
    assert field in error["details"]


ANONYMOUS_POSTS = [
    REGISTER,
    LOGIN,
    "/api/v1/auth/logout",
    VERIFY,
    RESEND,
    FORGOT,
    RESET,
    "/api/v1/auth/confirm-email-change",
]


@pytest.mark.parametrize("path", ANONYMOUS_POSTS)
def test_csrf_is_enforced_for_anonymous_posts(path):
    client = client_for(enforce_csrf_checks=True)
    body = {"email": "a@example.com", "password": PASSWORD, "full_name": "A", "token": "x"}
    assert_error(client.post(path, body), 403, "csrf_failed")
    client.get("/api/v1/auth/csrf")
    assert_error(client.post(path, body, HTTP_X_CSRFTOKEN="wrong" * 8), 403, "csrf_failed")


def test_csrf_token_from_the_body_works_without_reading_cookies():
    make_user("a@example.com")
    client = client_for(enforce_csrf_checks=True)
    token = client.get("/api/v1/auth/csrf").json()["csrf_token"]
    assert "csrftoken" in client.cookies
    response = client.post(
        LOGIN, {"email": "a@example.com", "password": PASSWORD}, HTTP_X_CSRFTOKEN=token
    )
    assert response.status_code == 200
    # The token rotated at sign-in; the response carries the new one.
    fresh = response.json()["csrf_token"]
    assert_error(client.post("/api/v1/me/sessions/revoke-others"), 403, "csrf_failed")
    ok = client.post("/api/v1/me/sessions/revoke-others", HTTP_X_CSRFTOKEN=fresh)
    assert ok.status_code == 200
