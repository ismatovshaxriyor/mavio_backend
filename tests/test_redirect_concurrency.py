"""Two workers counting at the same moment."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from apps.tracking import clicks
from apps.tracking.models import ClickDaily, ClickEvent
from tests.agent_helpers import world
from tests.test_agent_concurrency import hold, race
from tests.tracking_helpers import published_link

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def link(bot_api, deliver, settings):
    settings.TRACKING_BASE_URL = "http://go.test"
    owner, client, product = world()
    return published_link(owner, client, product, deliver)[0]


def recording(event_id, link, visitor):
    def run():
        clicks.record(event_id, link.pk, "click", visitor, datetime.now(UTC))
        return "done"

    return run


def total(field):
    return sum(ClickDaily.objects.values_list(field, flat=True))


def test_one_event_delivered_to_two_workers(link, monkeypatch):
    event_id = uuid4()
    hold(monkeypatch, clicks, "_is_out")
    assert race(*[recording(event_id, link, "a" * 32)] * 2) == ["done", "done"]
    assert total("click") == 1 and ClickEvent.objects.count() == 1


def test_one_reader_twice_at_once(link, monkeypatch):
    hold(monkeypatch, clicks, "_is_out")
    race(recording(uuid4(), link, "a" * 32), recording(uuid4(), link, "a" * 32))
    assert (total("click"), total("repeat")) == (1, 1)


def test_two_readers_at_once_on_a_new_day(link, monkeypatch):
    hold(monkeypatch, clicks, "_is_out")
    assert race(recording(uuid4(), link, "a" * 32), recording(uuid4(), link, "b" * 32)) == [
        "done",
        "done",
    ]
    assert total("click") == 2 and ClickDaily.objects.count() == 1
