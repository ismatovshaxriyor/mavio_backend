import pytest

from apps.notifications.models import Category, Notification
from apps.notifications.services import notify
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)

pytestmark = pytest.mark.django_db


class Setup:
    def __init__(self):
        owner = make_user()
        self.workspace = make_workspace(owner)
        self.kit = make_product(self.workspace, "LaunchKit")
        self.flow = make_product(self.workspace, "FlowDesk")
        self.owner = self.workspace.memberships.get()
        self.editor = add_member(self.workspace, "e@example.com", "editor", products=[self.kit])
        self.url = f"/api/v1/workspaces/{self.workspace.pk}/notifications"

    def notify(self, category=Category.REPORT, **kwargs):
        notify(self.workspace, category, "Title", "Body", **kwargs)

    def recipients(self):
        return set(Notification.objects.values_list("recipient__email", flat=True))

    def inbox(self, membership, **params):
        return client_for(membership.user).get(self.url, params).json()["results"]


@pytest.fixture
def setup():
    return Setup()


def test_recipients_follow_permission_and_product_access(setup):
    setup.notify(product=setup.flow)
    assert setup.recipients() == {"owner@example.com"}
    Notification.objects.all().delete()
    setup.notify(product=setup.kit)
    assert setup.recipients() == {"owner@example.com", "e@example.com"}
    Notification.objects.all().delete()
    setup.notify(permission="content.approve")
    assert setup.recipients() == {"owner@example.com"}


def test_dedupe_key(setup):
    for _ in range(2):
        setup.notify(dedupe_key="report:1")
    assert Notification.objects.count() == 2
    for _ in range(2):
        setup.notify()
    assert Notification.objects.count() == 6


def test_preferences(setup):
    client = client_for(setup.editor.user)
    url = f"{setup.url}/preferences"
    initial = client.get(url).json()["preferences"]
    assert {p["category"]: (p["enabled"], p["locked"]) for p in initial} == {
        "approval": (True, True),
        "agent_failure": (True, True),
        "integration": (True, False),
        "report": (True, False),
        "budget": (True, False),
        "team": (True, False),
    }
    response = client.put(url, {"preferences": [{"category": "report", "enabled": False}]})
    assert response.status_code == 200
    setup.notify()
    assert setup.recipients() == {"owner@example.com"}
    client.put(url, {"preferences": [{"category": "report", "enabled": True}]})
    setup.notify()
    assert "e@example.com" in setup.recipients()


@pytest.mark.parametrize("category", ["approval", "agent_failure"])
def test_safety_categories_cannot_be_turned_off(setup, category):
    client = client_for(setup.editor.user)
    url = f"{setup.url}/preferences"
    body = {
        "preferences": [
            {"category": "report", "enabled": False},
            {"category": category, "enabled": False},
        ]
    }
    error = assert_error(client.put(url, body), 400, "category_always_on")
    assert error["details"] == {"categories": [category]}
    assert not setup.editor.notification_preferences.exists()


def test_list_filters_and_reading(setup):
    setup.notify(product=setup.kit)
    setup.notify(Category.TEAM)
    client = client_for(setup.editor.user)
    assert len(setup.inbox(setup.editor)) == 2
    assert len(setup.inbox(setup.editor, product=str(setup.kit.pk))) == 1
    assert len(setup.inbox(setup.editor, category="team")) == 1
    assert client.get(f"{setup.url}/unread-count").json() == {"unread": 2}

    first = setup.inbox(setup.editor)[0]
    assert client.post(f"{setup.url}/{first['id']}/read").status_code == 204
    assert client.post(f"{setup.url}/{first['id']}/read").status_code == 204
    assert len(setup.inbox(setup.editor, unread="true")) == 1
    assert len(setup.inbox(setup.editor, unread="false")) == 1
    assert client.post(f"{setup.url}/read-all").json() == {"marked": 1}
    assert client.get(f"{setup.url}/unread-count").json() == {"unread": 0}
    assert client_for(setup.owner.user).get(f"{setup.url}/unread-count").json() == {"unread": 2}


def test_nobody_reads_another_users_notification(setup):
    setup.notify(permission="content.approve")
    theirs = Notification.objects.get()
    response = client_for(setup.editor.user).post(f"{setup.url}/{theirs.pk}/read")
    assert_error(response, 404, "not_found")
    assert setup.inbox(setup.editor) == []


def test_lost_product_access_hides_its_notifications(setup):
    setup.notify(product=setup.kit)
    client = client_for(setup.editor.user)
    mine = Notification.objects.get(recipient=setup.editor.user)
    setup.editor.accesses.all().delete()
    assert setup.inbox(setup.editor) == []
    assert client.get(f"{setup.url}/unread-count").json() == {"unread": 0}
    assert client.post(f"{setup.url}/read-all").json() == {"marked": 0}
    assert_error(client.post(f"{setup.url}/{mine.pk}/read"), 404, "not_found")


def test_nothing_after_leaving(setup):
    setup.notify()
    client = client_for(setup.editor.user)
    setup.editor.delete()
    assert_error(client.get(setup.url), 404, "not_found")
    assert_error(client.get(f"{setup.url}/unread-count"), 404, "not_found")
