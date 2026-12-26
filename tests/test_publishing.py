"""Sending approved posts: what goes out, what never does, and what each answer leads to."""

import json
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.agent import services as agent
from apps.audit.models import AuditEvent
from apps.content import services
from apps.content.models import Content
from apps.core import files
from apps.core.errors import APIError
from apps.integrations import limits, telegram
from apps.integrations.models import TelegramConnection
from apps.notifications.models import Notification
from apps.publishing import dispatch
from apps.publishing.models import Publication, PublicationAttempt
from apps.tasks import services as tasks
from apps.tasks.models import Task
from tests.agent_helpers import url, world
from tests.helpers import add_member, assert_error, client_for
from tests.product_helpers import CHANNEL_ID, image_bytes
from tests.publishing_helpers import BODY, age_attempt, due, make_post, schedule, tick
from tests.telegram_fake import refuse

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(bot_api):
    owner, client, product = world()
    return owner, client, product, make_post(owner, product)


def status():
    return Publication.objects.get().status


def publish(client, product, content, deliver, version=1, **headers):
    with deliver():
        response = client.post(
            url(product, f"/content/{content.pk}/publish"), {"version": version}, **headers
        )
    cache.clear()
    return response


def test_publish_now_sends_the_approved_text_once(setup, bot_api, deliver):
    owner, client, product, content = setup
    assert publish(client, product, content, deliver).status_code == 202
    [(method, raw)] = bot_api.sent()
    assert method == "sendMessage"
    assert json.loads(raw) == {"chat_id": CHANNEL_ID, "parse_mode": "HTML", "text": BODY}
    [seen] = client.get(url(product, "/publications")).json()["results"]
    assert seen["status"] == "published" and seen["message_id"] == 101
    assert seen["url"] == "https://t.me/test_channel/101"
    detail = client.get(url(product, f"/publications/{seen['id']}")).json()
    assert [a["outcome"] for a in detail["attempts"]] == ["sent"]
    assert client.get(url(product, f"/content/{content.pk}")).json()["status"] == "published"
    event = AuditEvent.objects.get(action="publication.published")
    assert "release pages" not in f"{event.summary} {event.metadata}"
    tick(deliver)
    assert len(bot_api.sent()) == 1


def test_a_published_post_is_frozen(setup, deliver):
    owner, client, product, content = setup
    publish(client, product, content, deliver)
    for call in (
        lambda: services.edit(owner, product.pk, content.pk, version=1, body="Other"),
        lambda: publication_services_publish(owner, product, content),
    ):
        with pytest.raises(APIError) as refused:
            call()
        assert refused.value.code == "post_published"
    assert_error(
        client.post(url(product, f"/content/{content.pk}/unschedule"), {"version": 1}),
        409,
        "post_published",
    )


def publication_services_publish(owner, product, content):
    from apps.publishing import services as publications

    publications.publish_now(owner, product.pk, content.pk, ip=None, version=1)


def test_a_picture_goes_with_its_approved_bytes(setup, bot_api, deliver):
    owner, client, product, content = setup
    data = image_bytes((8, 8))
    response = client.post(
        url(product, f"/content/{content.pk}/image"),
        {"version": 1, "file": _upload(data)},
        format="multipart",
    )
    assert response.status_code in (200, 201), response.content
    publish(client, product, content, deliver, version=2)
    [(method, raw)] = bot_api.sent()
    stored = Content.objects.get().versions.get(number=2).image
    with files.storage().open(stored.file, "rb") as saved:
        assert method == "sendPhoto" and saved.read() in raw
    assert b'name="caption"' in raw and BODY.encode() in raw


def _upload(data):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile("a.png", data, content_type="image/png")


def test_changed_image_bytes_are_not_sent(setup, bot_api, deliver):
    owner, client, product, content = setup
    client.post(
        url(product, f"/content/{content.pk}/image"),
        {"version": 1, "file": _upload(image_bytes((8, 8)))},
        format="multipart",
    )
    content.refresh_from_db()
    publication = schedule(owner, product, content)
    name = publication.version.image.file
    with files.storage().open(name, "wb") as stored:
        stored.write(b"something else")
    due(publication)
    tick(deliver)
    assert status() == "blocked" and bot_api.sent() == []
    assert Publication.objects.get().failure_code == "image_unavailable"


def test_a_scheduled_post_waits_for_its_time(setup, bot_api, deliver):
    owner, _, product, content = setup
    publication = schedule(owner, product, content)
    tick(deliver)
    assert status() == "scheduled" and bot_api.sent() == []
    due(publication)
    tick(deliver)
    assert status() == "published" and len(bot_api.sent()) == 1


def test_the_publishing_task_is_done_with_its_post(setup, deliver):
    owner, _, product, _ = setup
    task = tasks.create(
        owner,
        product.pk,
        ip=None,
        title="Publish",
        type="publishing",
        assignee_type="user",
        channel="telegram",
    )
    content = services.create(owner, product.pk, title="P", body="Text.", task_id=task.pk)
    due(schedule(owner, product, content))
    tick(deliver)
    assert Task.objects.get(pk=task.pk).status == "completed"


@pytest.mark.parametrize(
    ("answer", "code", "connection"),
    [
        (refuse(400, "Bad Request: can't parse entities"), "rejected_by_telegram", "connected"),
        (refuse(401, "Unauthorized"), "token_rejected", "auth_failed"),
        (
            refuse(403, "Forbidden: CHAT_WRITE_FORBIDDEN"),
            "permission_missing",
            "permission_missing",
        ),
    ],
)
def test_a_clear_refusal_is_failed(setup, bot_api, deliver, answer, code, connection):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    bot_api.script["sendMessage"] = answer
    tick(deliver)
    publication = Publication.objects.get()
    assert (publication.status, publication.failure_code) == ("failed", code)
    assert TelegramConnection.objects.get().status == connection
    assert Notification.objects.filter(category="agent_failure").count() == 1
    tick(deliver)
    assert len(bot_api.sent()) == 1


@pytest.mark.parametrize(
    "answer",
    [
        "drop",  # the answer is lost after the request arrived
        "silent",
        "garbage",
        (500, {"ok": False, "description": "Internal"}),
        (502, {}),
        (200, {"ok": True, "result": {}}),
        (200, {"ok": True, "result": {"message_id": 0}}),
        (404, {"ok": False}),
    ],
)
def test_an_unclear_answer_is_uncertain_and_never_sent_again(
    setup, bot_api, deliver, monkeypatch, answer
):
    owner, client, product, content = setup
    monkeypatch.setattr(telegram, "TIMEOUT", {"connect": 1, "read": 0.3, "write": 1})
    publication = due(schedule(owner, product, content))
    bot_api.script["sendMessage"] = answer
    tick(deliver)
    assert status() == "uncertain"
    for _ in range(3):
        cache.clear()
        age_attempt()
        tick(deliver)
        with deliver():
            dispatch.send(str(publication.pk))
    assert status() == "uncertain" and len(bot_api.sent()) == 1
    path = url(product, f"/publications/{publication.pk}")
    assert_error(client.post(f"{path}/retry"), 409, "publication_uncertain")
    assert_error(
        client.post(url(product, f"/content/{content.pk}/unschedule"), {"version": 1}),
        409,
        "publication_uncertain",
    )


def _uncertain(setup, bot_api, deliver):
    owner, client, product, content = setup
    publication = due(schedule(owner, product, content))
    bot_api.script["sendMessage"] = "drop"
    tick(deliver)
    cache.clear()
    bot_api.script = {}
    return client, product, url(product, f"/publications/{publication.pk}")


def test_a_person_says_it_was_published(setup, bot_api, deliver):
    client, product, path = _uncertain(setup, bot_api, deliver)
    seen = client.post(f"{path}/mark-published", {"message_id": 55}).json()
    assert seen["status"] == "published" and seen["message_id"] == 55
    assert seen["settled_by_name"]
    assert_error(client.post(f"{path}/confirm-not-sent"), 409, "not_uncertain")


def test_a_person_says_it_was_not_sent_and_sends_again(setup, bot_api, deliver):
    client, product, path = _uncertain(setup, bot_api, deliver)
    seen = client.post(f"{path}/confirm-not-sent").json()
    assert seen["status"] == "failed" and seen["failure"]["code"] == "confirmed_not_sent"
    assert len(bot_api.sent()) == 1  # saying so sends nothing
    for _ in range(2):
        with deliver():
            response = client.post(f"{path}/retry", HTTP_IDEMPOTENCY_KEY="one")
        assert response.status_code == 202, response.content
        cache.clear()
    assert status() == "published" and len(bot_api.sent()) == 2


def test_too_many_requests_waits_as_told(setup, bot_api, deliver):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    bot_api.script["sendMessage"] = refuse(429, "Too Many Requests", retry_after=40)
    before = timezone.now()
    tick(deliver)
    publication = Publication.objects.get()
    assert publication.status == "scheduled"
    assert publication.next_attempt_at >= before + timedelta(seconds=40)
    tick(deliver)
    assert len(bot_api.sent()) == 1
    bot_api.script = {}
    cache.clear()
    Publication.objects.update(next_attempt_at=timezone.now())
    tick(deliver)
    assert status() == "published"
    assert [a.outcome for a in PublicationAttempt.objects.order_by("number")] == [
        "not_sent",
        "sent",
    ]


def test_retries_are_bounded(setup, bot_api, deliver, settings):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    settings.TELEGRAM_API_URL = "http://127.0.0.1:9"  # no connection is established
    for _ in range(dispatch.MAX_ATTEMPTS + 2):
        cache.clear()
        Publication.objects.filter(status="scheduled").update(next_attempt_at=None)
        tick(deliver)
    publication = Publication.objects.get()
    assert (publication.status, publication.failure_code) == ("failed", "unreachable")
    assert PublicationAttempt.objects.count() == dispatch.MAX_ATTEMPTS


class Killed(BaseException):
    pass


def test_a_worker_killed_before_the_answer(setup, bot_api, deliver, monkeypatch):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    real = telegram.call

    def send_and_die(*args, **kwargs):
        real(*args, **kwargs)
        raise Killed

    monkeypatch.setattr(telegram, "call", send_and_die)
    with pytest.raises(Killed):
        tick(deliver)
    # The attempt was committed before the request.
    assert status() == "dispatching"
    assert PublicationAttempt.objects.get().finished_at is None
    monkeypatch.setattr(telegram, "call", real)
    cache.clear()
    tick(deliver)
    assert status() == "dispatching"  # not yet old enough to call it lost
    age_attempt()
    tick(deliver)
    tick(deliver)
    assert status() == "uncertain" and len(bot_api.sent()) == 1


def test_a_worker_lost_before_dispatching_is_taken_again(setup, bot_api, deliver):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    Publication.objects.update(
        status="validating", claimed_at=timezone.now() - dispatch.CLAIM_EXPIRES * 2
    )
    tick(deliver)
    assert status() == "published" and len(bot_api.sent()) == 1


def test_a_late_post_is_left_to_a_person(setup, bot_api, deliver):
    owner, client, product, content = setup
    publication = due(schedule(owner, product, content), minutes=16)
    tick(deliver)
    assert status() == "overdue" and bot_api.sent() == []
    with deliver():
        assert client.post(url(product, f"/publications/{publication.pk}/retry")).status_code == 202
    assert status() == "published"


def test_a_post_fourteen_minutes_late_still_goes(setup, bot_api, deliver):
    owner, _, product, content = setup
    due(schedule(owner, product, content), minutes=14)
    tick(deliver)
    assert status() == "published"


def test_a_paused_agent_sends_nothing_and_resuming_sends_nothing_missed(setup, bot_api, deliver):
    owner, client, product, content = setup
    due(schedule(owner, product, content))
    agent.pause(owner, product.pk, ip=None)
    tick(deliver)
    assert status() == "scheduled" and bot_api.sent() == []
    assert_error(publish(client, product, content, deliver), 409, "agent_paused")
    preview = client.get(url(product, "/agent/resume-preview")).json()
    assert [item["content_id"] for item in preview["items"]] == [str(content.pk)]
    with deliver():
        client.post(url(product, "/agent/resume"))
    tick(deliver)
    assert status() == "overdue" and bot_api.sent() == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (dict(status="disconnected", token_encrypted=""), "channel_not_connected"),
        (dict(status="auth_failed"), "auth_failed"),
        (dict(status="permission_missing"), "permission_missing"),
        (dict(channel_id=CHANNEL_ID - 5), "channel_changed"),
        (dict(token_encrypted="rubbish"), "token_unreadable"),
    ],
)
def test_the_connection_is_checked_again_before_sending(setup, bot_api, deliver, change, code):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    TelegramConnection.objects.update(**change)
    tick(deliver)
    publication = Publication.objects.get()
    assert (publication.status, publication.failure_code) == ("blocked", code)
    assert bot_api.requests == []


def test_an_unanswering_telegram_is_waited_for(setup, bot_api, deliver):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    TelegramConnection.objects.update(status="degraded")
    tick(deliver)
    assert status() == "scheduled" and bot_api.requests == []


def test_nothing_is_sent_to_the_real_telegram_when_sending_is_off(
    setup, deliver, settings, monkeypatch
):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    settings.TELEGRAM_API_URL = "https://api.telegram.org"
    monkeypatch.setattr(telegram, "_request", lambda *args: pytest.fail("a request"))
    tick(deliver)
    assert Publication.objects.get().failure_code == "sending_disabled"


def test_a_chat_gets_one_message_a_second(setup, bot_api, deliver):
    owner, _, product, content = setup
    second = services.create(owner, product.pk, title="Two", body="Another note.")
    due(schedule(owner, product, content))
    due(schedule(owner, product, second))
    tick(deliver)
    assert len(bot_api.sent()) == 1
    assert Publication.objects.filter(status="scheduled").count() == 1


def test_all_chats_together_are_limited():
    cache.clear()
    taken = [limits.take(number) for number in range(limits.PER_SECOND * 3)]
    assert limits.PER_SECOND <= sum(taken) <= limits.PER_SECOND * 2  # at most two seconds


def test_editing_or_unscheduling_stops_the_send(setup, bot_api, deliver):
    owner, _, product, content = setup
    due(schedule(owner, product, content))
    Publication.objects.update(status="validating", claimed_at=timezone.now())
    services.edit(owner, product.pk, content.pk, version=1, body="Changed.")
    with deliver():
        dispatch.send(str(Publication.objects.get().pk))
    assert status() == "cancelled" and bot_api.sent() == []


def test_who_may_publish(setup, bot_api, deliver):
    owner, _, product, content = setup
    editor = client_for(add_member(product.workspace, "e@example.com", "editor").user)
    assert_error(publish(editor, product, content, deliver), 403, "permission_denied")
    assert bot_api.sent() == []


def test_the_approval_is_asked_again_before_sending(setup, bot_api, deliver):
    owner, _, product, _ = setup
    task = tasks.create(
        owner,
        product.pk,
        ip=None,
        title="Publish",
        type="publishing",
        assignee_type="user",
        channel="telegram",
    )
    content = services.create(owner, product.pk, title="P", body="Text.", task_id=task.pk)
    due(schedule(owner, product, content))
    # The task's time moved by a way that left the approval in place.
    Task.objects.filter(pk=task.pk).update(status="planned", scheduled_at=None)
    tick(deliver)
    publication = Publication.objects.get()
    assert (publication.status, publication.failure_code) == ("blocked", "time_changed")
    assert bot_api.sent() == []
