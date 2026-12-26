"""Tracking settings, and links put into a post before anyone approves it."""

import pytest
from django.db import DatabaseError, transaction

from apps.content import approval
from apps.content.models import Content
from apps.content.telegram import replace_links
from apps.core import safe_http
from apps.tracking import links
from apps.tracking.models import TrackedLink
from tests.agent_helpers import answer, url, world
from tests.helpers import add_member, assert_error, client_for
from tests.publishing_helpers import make_post
from tests.test_content_pipeline import draft, generate, only, ready
from tests.tracking_helpers import BASE, SITE, turn_on

pytestmark = pytest.mark.django_db


@pytest.fixture
def short(settings):
    settings.TRACKING_BASE_URL = BASE


def track(client, product, content, version=1):
    return client.post(url(product, f"/content/{content.pk}/track-links"), {"version": version})


BODY = (
    f'Read <a href="{SITE}/guide?lang=uz">the guide</a>, see {SITE}/prices. '
    "Elsewhere: https://other.example.org/x and <code>https://shop.example.com/raw</code>"
)


def test_links_to_the_products_site_become_short_ones(short):
    owner, client, product = world()
    turn_on(owner, product, utm_campaign="spring")
    content = make_post(owner, product, body=BODY)
    seen = track(client, product, content).json()
    version = seen["version"]
    assert seen["current_version"] == 2 and version["source"] == "links"
    assert version["body"].count(f"{BASE}/lk/") == 2
    assert "https://other.example.org/x" in version["body"]
    assert "<code>https://shop.example.com/raw</code>" in version["body"]
    assert version["body"].endswith("</code>") and "/prices" not in version["preview"]["text"]
    # The approver is shown where each one leads; what was written is kept.
    leads = sorted(link["destination"] for link in version["tracked_links"])
    suffix = "utm_source=telegram&utm_medium=social&utm_campaign=spring&utm_content=cnt-1"
    assert leads == [f"{SITE}/guide?lang=uz&{suffix}", f"{SITE}/prices?{suffix}"]
    # Again: nothing left to do, so no new version.
    assert track(client, product, content, 2).json()["current_version"] == 2
    assert TrackedLink.objects.count() == 2


def test_the_approval_is_of_the_short_links_and_that_text_is_sent(short, bot_api, deliver):
    owner, client, product = world()
    turn_on(owner, product)
    content = make_post(owner, product, body=f"Open {SITE}/a")
    approval.approve(owner, product.pk, content.pk, ip=None, version=1)
    version = track(client, product, content).json()
    assert version["approval"] is None and version["status"] == "draft"
    with deliver():
        client.post(url(product, f"/content/{content.pk}/publish"), {"version": 2})
    [(_, raw)] = bot_api.sent()
    assert version["version"]["tracked_links"][0]["url"].encode() in raw
    assert f"{SITE}/a".encode() not in raw


def test_without_a_domain_the_address_carries_the_parameters():
    owner, client, product = world()
    turn_on(owner, product)
    content = make_post(owner, product, body=f"Open {SITE}/a?x=1&utm_source=mine.")
    body = track(client, product, content).json()["version"]["body"]
    assert body == (
        f"Open {SITE}/a?x=1&amp;utm_source=mine&amp;utm_medium=social&amp;utm_content=cnt-1."
    )
    assert not TrackedLink.objects.exists()
    state = client.get(url(product, "/tracking")).json()
    assert state["status"] == "not_configured" and state["short_links"] is False
    assert state["clicks"] == {
        "value": None,
        "status": "not_configured",
        "source": None,
        "reason": "no_tracking_domain",
    }
    assert_error(
        client.post(url(product, "/links"), {"url": f"{SITE}/a"}), 409, "tracking_not_configured"
    )


def test_off_changes_nothing(short):
    owner, client, product = world()
    turn_on(owner, product, enabled=False)
    content = make_post(owner, product, body=f"Open {SITE}/a")
    assert track(client, product, content).json()["current_version"] == 1


@pytest.mark.parametrize(
    "destination",
    [
        "",
        "ftp://shop.example.com",
        "http://127.0.0.1",
        "https://10.0.0.8/x",
        "shop.example.com",
        "https://user:pw@shop.example.com",
        "https://shop.example.com:8443",
    ],
)
def test_the_destination_passes_the_rules_for_addresses(destination):
    _, client, product = world()
    body = {"enabled": True, "destination_url": destination}
    assert_error(client.put(url(product, "/tracking"), body), 400, "validation_error")


@pytest.mark.parametrize(
    ("address", "ours"),
    [
        ("https://shop.example.com/a", True),
        ("https://www.shop.example.com", True),
        ("http://blog.shop.example.com/b", True),
        ("https://example.com", False),
        ("https://shop.example.com.evil.net", False),
        ("https://evilshop.example.com", False),
        ("https://evil.net/?u=https://shop.example.com", False),
    ],
)
def test_only_the_destination_site_is_tracked(address, ours):
    owner, _, product = world()
    tracking = turn_on(owner, product, destination="https://www.shop.example.com")
    assert links.on_site(tracking, address) is ours


def test_a_short_link_of_another_post_gets_its_own(short):
    owner, client, product = world()
    turn_on(owner, product)
    first = make_post(owner, product, body=f"Open {SITE}/a")
    track(client, product, first)
    copy = client.post(url(product, f"/content/{first.pk}/duplicate")).json()
    second = Content.objects.get(pk=copy["id"])
    body = track(client, product, second, second.current_version).json()["version"]["body"]
    assert TrackedLink.objects.count() == 2
    assert TrackedLink.objects.get(content=second).destination.endswith("utm_content=cnt-2")
    assert body == f"Open {BASE}/lk/{TrackedLink.objects.get(content=second).slug}"


def test_a_broken_short_link_blocks_approval(short):
    owner, client, product = world()
    turn_on(owner, product)
    content = make_post(owner, product, body=f"Open {BASE}/lk/nothing-here")
    checked = client.get(url(product, f"/content/{content.pk}/versions/1/checks")).json()
    assert "tracked_link_broken" in [item["code"] for item in checked["items"]]
    other = make_post(owner, product, body=f"Open {SITE}/b")
    track(client, product, other)
    link = TrackedLink.objects.get()
    client.patch(url(product, f"/links/{link.pk}"), {"enabled": False})
    response = client.post(url(product, f"/content/{other.pk}/approve"), {"version": 2})
    assert_error(response, 409, "checks_blocking")


def test_a_shown_site_name_over_a_short_link_is_not_called_different(short):
    owner, client, product = world()
    turn_on(owner, product)
    content = make_post(owner, product, body=f'<a href="{SITE}/a">shop.example.com</a>')
    track(client, product, content)
    checked = client.get(url(product, f"/content/{content.pk}/versions/2/checks")).json()
    assert "link_text_differs" not in [item["code"] for item in checked["items"]]


def test_what_mavio_drafts_carries_the_tracked_link(short, provider, deliver):
    owner, client, product = ready(website="https://launchkit.io")
    turn_on(owner, product, destination="https://launchkit.io")
    provider.queue(answer(draft()))
    assert generate(client, product, deliver, topic="The launch")["status"] == "completed"
    version = only(client, product)["version"]
    link = TrackedLink.objects.get()
    assert version["body"].endswith(f"{BASE}/lk/{link.slug}")
    assert link.destination.startswith("https://launchkit.io?utm_source=telegram")


def test_a_links_address_never_changes(short):
    owner, _, product = world()
    turn_on(owner, product)
    link = links.make(product, product.tracking, f"{SITE}/a", name="Owner")
    for field in ("slug", "destination", "source_url"):
        with pytest.raises(DatabaseError), transaction.atomic():
            TrackedLink.objects.filter(pk=link.pk).update(**{field: "other"})
    TrackedLink.objects.filter(pk=link.pk).update(enabled=False)


def test_who_may_do_what(short):
    owner, client, product = world()
    turn_on(owner, product)
    editor = client_for(add_member(product.workspace, "e@example.com", "editor").user)
    made = editor.post(url(product, "/links"), {"url": f"{SITE}/a"})
    assert made.status_code == 201 and made.json()["url"].startswith(f"{BASE}/lk/")
    body = {"enabled": False, "destination_url": SITE}
    assert_error(editor.put(url(product, "/tracking"), body), 403, "permission_denied")
    patch = editor.patch(url(product, f"/links/{made.json()['id']}"), {"enabled": False})
    assert_error(patch, 403, "permission_denied")
    assert_error(
        editor.post(url(product, "/tracking/test"), {"url": SITE}), 403, "permission_denied"
    )
    assert_error(
        client.post(url(product, "/links"), {"url": "https://evil.net"}), 400, "validation_error"
    )


def test_testing_a_link(short, website, monkeypatch):
    monkeypatch.setattr(safe_http, "DEFAULT_POLICY", website.policy())
    owner, client, product = world()
    turn_on(owner, product, destination=website.url("/"))
    query = "?utm_source=telegram&utm_medium=social"
    website.page(f"/{query}", "<html>here</html>")
    website.redirect(f"/moved{query}", website.url("/"))  # the parameters are dropped
    website.page("/", "<html>home</html>")

    def run(path):
        return client.post(url(product, "/tracking/test"), {"url": website.url(path)}).json()

    good = run("/")
    assert good["reachable"] and good["http_status"] == 200 and good["utm_preserved"] is True
    assert good["link"]["clicks"]["value"] == 0 and good["link"]["url"].startswith(BASE)
    moved = run("/moved")
    assert moved["reachable"] and moved["utm_preserved"] is False
    missing = run("/no")
    assert missing["reachable"] is False and missing["failure_code"] == "http_error"
    assert missing["http_status"] == 404
    # Test links are not among the links of the product.
    assert client.get(url(product, "/links")).json()["results"] == []


def test_replacing_leaves_the_rest_of_the_text_alone():
    body = '<b>a &amp; b</b> (https://x.example/a), <a href="https://x.example/b">b</a>!'
    changed = replace_links(body, lambda address: address.replace("x.example", "y.example"))
    assert changed == body.replace("x.example", "y.example")
    assert replace_links(body, lambda address: None) == body


def test_a_published_post_is_not_rewritten(short, bot_api, deliver):
    owner, client, product = world()
    content = make_post(owner, product, body=f"Open {SITE}/a")
    with deliver():
        client.post(url(product, f"/content/{content.pk}/publish"), {"version": 1})
    turn_on(owner, product)  # only afterwards
    assert_error(track(client, product, content), 409, "post_published")
    assert Content.objects.get().current_version == 1
    assert not TrackedLink.objects.exists()
