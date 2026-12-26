"""One full run of every flow that handles a secret, then a search for them everywhere."""

import json

import pytest
from django.contrib.sessions.models import Session

from apps.accounts import tasks
from apps.accounts.models import AccountToken
from apps.audit.models import AuditEvent
from apps.core.models import IdempotencyRecord
from apps.notifications.models import Notification
from apps.workspaces.models import Invitation
from tests.helpers import NEW_PASSWORD, PASSWORD, client_for, token_in

pytestmark = pytest.mark.django_db

THIRD_PASSWORD = "third-long-passphrase"


def test_no_token_or_password_leaks(deliver, mailoutbox, log_output, monkeypatch):
    queued = []
    original = tasks.send_email.delay
    monkeypatch.setattr(
        tasks.send_email, "delay", lambda *args: queued.append(args) or original(*args)
    )
    responses = []
    client = client_for()

    def post(path, body, **headers):
        with deliver():
            response = client.post(f"/api/v1/{path}", body, **headers)
        assert response.status_code < 300, (path, response.content)
        responses.append(response.content)
        return response

    account = {"full_name": "A", "email": "a@example.com", "password": PASSWORD}
    post("auth/register", account)
    post("auth/verify-email", {"token": token_in(mailoutbox[-1]), "password": PASSWORD})
    post("auth/forgot-password", {"email": "a@example.com"})
    post("auth/reset-password", {"token": token_in(mailoutbox[-1]), "password": NEW_PASSWORD})
    post("auth/login", {"email": "a@example.com", "password": NEW_PASSWORD})
    post("me/password", {"current_password": NEW_PASSWORD, "new_password": THIRD_PASSWORD})
    post("me/email", {"new_email": "b@example.com", "password": THIRD_PASSWORD})
    post("auth/confirm-email-change", {"token": token_in(mailoutbox[-1])})
    workspace = post("workspaces", {"name": "Acme"}, HTTP_IDEMPOTENCY_KEY="w").json()
    invitation = {"email": "j@example.com", "role": "viewer"}
    post(f"workspaces/{workspace['id']}/invitations", invitation, HTTP_IDEMPOTENCY_KEY="i")

    tokens = [token_in(message) for message in mailoutbox if "#token=" in message.body]
    assert len(tokens) == 4
    secrets = [*tokens, PASSWORD, NEW_PASSWORD, THIRD_PASSWORD]
    stored = [
        list(model.objects.values())
        for model in (AuditEvent, IdempotencyRecord, Notification, AccountToken, Invitation)
    ]
    places = {
        "logs": log_output.raw(),
        "broker arguments": json.dumps(queued),
        "database": json.dumps(stored, default=str),
        "responses": b"".join(responses).decode(),
    }
    for place, text in places.items():
        for secret in secrets:
            assert secret not in text, place
    assert len(queued) == len(mailoutbox) == 5  # four links and the notice to the old address
    for key in Session.objects.values_list("session_key", flat=True):
        assert key not in places["responses"] and key not in places["logs"]
