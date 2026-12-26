"""The public redirect, and what is counted of it."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from django.core.cache import cache
from django.db import DatabaseError
from django.test import Client

from apps.core.tasks import cleanup
from apps.tracking import clicks, redirect
from apps.tracking.models import ClickDaily, ClickEvent, TrackedLink
from apps.tracking.tasks import record_click
from tests.agent_helpers import url, world
from tests.helpers import add_member, client_for, make_product, make_user, make_workspace
from tests.tracking_helpers import SITE, published_link, turn_on

pytestmark = pytest.mark.django_db

PHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
)


@pytest.fixture(autouse=True)
def short(settings):
    settings.TRACKING_BASE_URL = "http://go.test"


@pytest.fixture
def link(bot_api, deliver):
    owner, client, product = world()
    found, _ = published_link(owner, client, product, deliver)
    return found


def visit(link_or_slug, agent=PHONE, address="203.0.113.9", method="get", **headers):
    slug = getattr(link_or_slug, "slug", link_or_slug)
    reader = Client(HTTP_USER_AGENT=agent, REMOTE_ADDR=address, **headers)
    return getattr(reader, method)(f"/lk/{slug}")


def counts():
    row = ClickDaily.objects.filter().values().first() or {}
    return {k: v for k, v in row.items() if k in dict(ClickEvent._meta.get_field("kind").choices)}


def test_a_reader_is_sent_on(link):
    response = visit(link)
    assert response.status_code == 302 and response["Location"] == link.destination
    assert response["Referrer-Policy"] == "no-referrer"
    assert "noindex" in response["X-Robots-Tag"] and response["Cache-Control"] == "no-store"
    assert not response.cookies
    assert "Cookie" not in response.get("Vary", "")
    assert counts()["click"] == 1


def test_the_destination_comes_from_the_database_alone(link):
    reader = Client(HTTP_USER_AGENT=PHONE)
    response = reader.get(f"/lk/{link.slug}?url=https://evil.net&next=//evil.net")
    assert response["Location"] == link.destination
    for path in ("/lk/unknown", "/lk/https:%2F%2Fevil.net", "/lk/" + "a" * 200, "/lk/a%00b"):
        answer = reader.get(path)
        assert answer.status_code == 404 and "Location" not in answer


def test_unknown_and_switched_off_links(link):
    assert visit("nothing-here").status_code == 404
    TrackedLink.objects.update(enabled=False)
    gone = visit(link)
    assert gone.status_code == 410 and "noindex" in gone["X-Robots-Tag"]
    assert visit(link, method="post").status_code == 405
    assert not ClickEvent.objects.exists()


@pytest.mark.parametrize(
    ("agent", "method", "headers", "kind"),
    [
        (PHONE, "get", {}, "click"),
        ("Mozilla/5.0 (Linux; Android 13; CUBOT P80) Mobile Safari/537.36", "get", {}, "click"),
        ("TelegramBot (like TwitterBot)", "get", {}, "preview"),
        ("facebookexternalhit/1.1", "get", {}, "preview"),
        ("WhatsApp/2.23.20 A", "get", {}, "preview"),
        ("Slackbot-LinkExpanding 1.0", "get", {}, "preview"),
        (PHONE, "get", {"HTTP_SEC_PURPOSE": "prefetch;prerender"}, "preview"),
        (PHONE, "head", {}, "head"),
        ("Mozilla/5.0 (compatible; Googlebot/2.1)", "get", {}, "bot"),
        ("curl/8.4.0", "get", {}, "bot"),
        ("python-httpx/0.29", "get", {}, "bot"),
        ("", "get", {}, "bot"),
    ],
)
def test_who_is_counted(link, agent, method, headers, kind):
    assert visit(link, agent=agent, method=method, **headers).status_code == 302
    assert counts() == {**dict.fromkeys(counts(), 0), kind: 1}


def test_the_same_reader_again_is_one_click(link):
    for _ in range(3):
        visit(link)
    visit(link, address="203.0.113.10")
    visit(link, agent=PHONE + " other")
    assert (counts()["click"], counts()["repeat"]) == (3, 2)


def test_a_reader_back_after_half_an_hour_counts_again(link):
    start = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
    for minutes in (0, 29, 31, 62):
        clicks.record(uuid4(), link.pk, "click", "v" * 32, start + timedelta(minutes=minutes))
    assert (counts()["click"], counts()["repeat"]) == (3, 1)


def test_requests_recorded_out_of_order_are_still_one_click(link):
    start = datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
    for seconds in (2, 0, 1):
        clicks.record(uuid4(), link.pk, "click", "v" * 32, start + timedelta(seconds=seconds))
    assert (counts()["click"], counts()["repeat"]) == (1, 2)


def test_recording_the_same_event_twice_counts_once(link):
    args = (str(uuid4()), str(link.pk), "click", "v" * 32, datetime.now(UTC).isoformat())
    record_click(*args)
    record_click(*args)
    assert counts()["click"] == 1 and ClickEvent.objects.count() == 1


def test_nothing_of_the_reader_is_stored(link):
    visit(link, address="198.51.100.77", HTTP_REFERER="https://private.example/page")
    stored = f"{list(ClickEvent.objects.values())}{list(ClickDaily.objects.values())}"
    for personal in ("198.51.100.77", "iPhone", "Safari", "private.example"):
        assert personal not in stored
    at = datetime(2026, 3, 5, 23, 0, tzinfo=UTC)
    same = clicks.visitor("198.51.100.77", PHONE, at)
    assert same == clicks.visitor("198.51.100.77", PHONE, at - timedelta(hours=20))
    assert same != clicks.visitor("198.51.100.77", PHONE, at + timedelta(hours=2))


@pytest.mark.parametrize("broken", ["queue", "database", "cache"])
def test_a_reader_is_sent_on_when_counting_fails(link, monkeypatch, broken):
    def fail(*args, **kwargs):
        raise DatabaseError("down")

    if broken == "queue":
        monkeypatch.setattr(redirect.record_click, "apply_async", fail)
    elif broken == "database":
        monkeypatch.setattr(clicks.ClickEvent.objects, "create", fail)
    else:
        monkeypatch.setattr(cache, "add", fail)
    response = visit(link)
    assert response.status_code == 302 and response["Location"] == link.destination
    assert not ClickEvent.objects.exists()


def test_a_flood_from_one_reader_is_redirected_but_not_stored(link, monkeypatch):
    monkeypatch.setattr(redirect, "RECORDED_PER_MINUTE", 3)
    assert {visit(link).status_code for _ in range(6)} == {302}
    assert ClickEvent.objects.count() == 3
    assert visit(link, address="203.0.113.50").status_code == 302
    assert ClickEvent.objects.count() == 4  # others are not affected


def test_clicks_before_the_post_is_out_are_not_clicks(client):
    owner, api, product = world()
    turn_on(owner, product)
    made = api.post(url(product, "/links"), {"url": f"{SITE}/a"}).json()
    visit(made["url"].rsplit("/", 1)[1])
    assert (counts()["click"], counts()["early"]) == (0, 1)
    seen = api.get(url(product, f"/links/{made['id']}")).json()
    assert seen["clicks"] == {
        "value": None,
        "status": "unavailable",
        "source": "mavio_link_tracker",
        "reason": "not_published_yet",
    }


def test_days_are_the_products(bot_api, deliver):
    owner, client, product = world()
    product.timezone = "Asia/Tashkent"
    product.save()
    link, _ = published_link(owner, client, product, deliver)
    clicks.record(uuid4(), link.pk, "click", "a" * 32, datetime(2026, 3, 5, 18, 59, tzinfo=UTC))
    clicks.record(uuid4(), link.pk, "click", "b" * 32, datetime(2026, 3, 5, 19, 0, tzinfo=UTC))
    days = sorted(ClickDaily.objects.values_list("day", flat=True))
    assert days == [date(2026, 3, 5), date(2026, 3, 6)]


def test_events_go_after_a_month_and_the_counts_stay(link):
    old = datetime.now(UTC) - clicks.RETENTION - timedelta(days=1)
    clicks.record(uuid4(), link.pk, "click", "a" * 32, old)
    clicks.record(uuid4(), link.pk, "click", "b" * 32, datetime.now(UTC))
    cleanup()
    assert ClickEvent.objects.count() == 1
    assert sum(ClickDaily.objects.values_list("click", flat=True)) == 2


def test_the_numbers_and_goals(bot_api, deliver):
    owner, client, product = world()
    goal = {
        "objective": "grow_signups",
        "kpi": "tracked_clicks",
        "target": 100,
        "cadence": "weekly",
        "timeframe": "30_days",
    }
    made = client.post(url(product, "/goals"), goal).json()
    assert made["current"]["status"] == "not_configured" and made["current"]["value"] is None
    turn_on(owner, product)
    current = client.get(url(product, f"/goals/{made['id']}")).json()["current"]
    assert (current["status"], current["value"]) == ("unavailable", None)

    link, content = published_link(owner, client, product, deliver)
    current = client.get(url(product, f"/goals/{made['id']}")).json()["current"]
    assert (current["status"], current["value"]) == ("measured", 0)  # now 0 is known
    visit(link)
    visit(link, address="203.0.113.77")
    assert client.get(url(product, f"/goals/{made['id']}")).json()["current"]["value"] == 2
    publications = client.get(url(product, "/publications")).json()["results"]
    detail = client.get(url(product, f"/publications/{publications[0]['id']}")).json()
    assert detail["clicks"]["value"] == 2
    assert client.get(url(product, "/tracking")).json()["clicks"]["value"] == 2
    other = client.post(url(product, "/goals"), {**goal, "kpi": "published_posts"}).json()
    # Published posts are counted now: the one post that Telegram confirmed.
    assert (other["current"]["value"], other["current"]["status"]) == (1, "measured")


def test_links_outlive_a_change_archiving_and_deleting(link):
    owner = link.product.workspace.memberships.get().user
    client = client_for(owner)
    product = link.product
    client.put(
        url(product, "/tracking"),
        {"enabled": False, "destination_url": "https://elsewhere.example.net"},
    )
    assert visit(link)["Location"] == link.destination
    assert client.post(url(product, "/archive")).status_code == 200
    assert visit(link, address="203.0.113.20")["Location"] == link.destination
    assert counts()["click"] == 2  # still counted
    name = product.name
    assert client.delete(url(product), {"confirm_name": name}).status_code == 204
    assert visit(link)["Location"] == link.destination
    assert not ClickEvent.objects.exists() and not ClickDaily.objects.exists()


def test_the_health_of_every_product_the_member_may_see(bot_api):
    owner = make_user()
    workspace = make_workspace(owner)
    client = client_for(owner)
    kit = make_product(workspace, "Kit")
    flow = make_product(workspace, "Flow")
    from tests.product_helpers import connect_channel

    connect_channel(kit, status="auth_failed", failure_code="token_rejected")
    turn_on(owner, kit)
    path = f"/api/v1/workspaces/{workspace.pk}/integration-health"
    seen = client.get(path).json()
    assert (seen["total"], seen["connected"], seen["needs_attention"], seen["not_connected"]) == (
        2,
        0,
        1,
        1,
    )
    rows = {row["name"]: row for row in seen["products"]}
    assert rows["Kit"]["tracking_status"] == "active" and seen["can_manage"] is True
    assert rows["Flow"]["telegram_status"] == "not_connected"
    assert "token" not in str(seen).replace("token_rejected", "")

    viewer = client_for(add_member(workspace, "v@example.com", "viewer", products=[flow]).user)
    theirs = viewer.get(path).json()
    assert [row["name"] for row in theirs["products"]] == ["Flow"]
    assert theirs["can_manage"] is False
    assert viewer.post(f"{path}/check").status_code == 403
    assert client.post(f"{path}/check").json() == {"queued": 1}
    client.post(f"{path}/check")
    assert client.post(f"{path}/check").status_code == 429
    stranger = client_for(make_user("s@example.com"))
    assert (
        stranger.get(path).status_code == 404 and stranger.post(f"{path}/check").status_code == 404
    )
    assert bot_api.sent() == []
