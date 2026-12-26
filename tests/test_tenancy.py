"""Every API route that names a workspace or a product, tried by someone who may not see it.

Routes are read from the URL configuration, so new ones are covered without touching this file.
A route with a new id parameter fails until it gets a value in `objects`; a route that validates
its body before checking access fails until it gets a body in BODIES.
"""

import re
import uuid
from datetime import timedelta

import pytest
from django.urls import get_resolver
from django.utils import timezone

from apps.notifications.models import Notification
from apps.workspaces.models import Invitation
from tests.helpers import add_member, client_for, make_product, make_user, make_workspace
from tests.product_helpers import P, fill_product, png_upload, text_upload

pytestmark = pytest.mark.django_db

SCOPES = ("workspace_id", "product_id", "run_id")
# {(method, route): a multipart body}, sent in addition to the plain request.
BODIES: dict = {
    ("put", f"{P}/icon"): lambda: {"file": png_upload()},
    ("post", f"{P}/content/<uuid:content_id>/image"): lambda: {
        "version": 2,
        "file": png_upload(),
    },
    ("post", f"{P}/sources"): lambda: {"type": "document", "file": text_upload()},
}
PARAMETER = re.compile(r"<(?:\w+:)?(\w+)>")


def walk(patterns, prefix=""):
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if hasattr(pattern, "url_patterns"):
            yield from walk(pattern.url_patterns, route)
        else:
            yield route, pattern.callback


def scoped_routes():
    for route, callback in walk(get_resolver().url_patterns):
        if route.startswith("api/v1/") and set(PARAMETER.findall(route)) & set(SCOPES):
            view = callback.cls
            methods = [m for m in view.http_method_names if m != "options" and hasattr(view, m)]
            yield route, methods


@pytest.fixture
def objects():
    """Real objects of a workspace the outsider has nothing to do with."""
    owner = make_user()
    workspace = make_workspace(owner)
    member = add_member(workspace, "member@example.com", "editor")
    invitation = Invitation.objects.create(
        workspace=workspace,
        email="j@example.com",
        role="viewer",
        token_hash="x" * 64,
        expires_at=timezone.now() + timedelta(days=1),
    )
    notification = Notification.objects.create(
        recipient=owner, workspace=workspace, category="team", title="t", body="b"
    )
    product = make_product(workspace)
    return {
        **fill_product(product),
        "workspace_id": workspace.pk,
        "product_id": product.pk,
        "member_id": member.pk,
        "invitation_id": invitation.pk,
        "notification_id": notification.pk,
    }


def url_for(route, objects):
    def value(match):
        name = match.group(1)
        assert name in objects, f"Add a value for <{name}> to the `objects` fixture: {route}"
        return str(objects[name])

    return "/" + PARAMETER.sub(value, route)


def test_the_walker_finds_the_routes():
    routes = dict(scoped_routes())
    assert len(routes) >= 37
    assert routes["api/v1/workspaces/<uuid:workspace_id>"] == ["get", "patch"]


def test_an_unknown_parameter_fails_the_test(objects):
    with pytest.raises(AssertionError, match="Add a value"):
        url_for("api/v1/products/<uuid:product_id>/things/<uuid:thing_id>", objects)


@pytest.mark.parametrize("caller", ["outsider", "anonymous"])
def test_no_route_answers_a_stranger(objects, caller):
    if caller == "outsider":
        user = make_user("outsider@example.com")
        make_workspace(user, "Own")
        client, expected = client_for(user), 404
    else:
        client, expected = client_for(), 401
    for route, methods in scoped_routes():
        url = url_for(route, objects)
        for method in methods:
            response = getattr(client, method)(url, {} if method != "get" else None)
            assert response.status_code == expected, (caller, method.upper(), route)
            if (method, route) in BODIES:
                body = BODIES[method, route]()
                response = getattr(client, method)(url, body, format="multipart")
                assert response.status_code == expected, (caller, "multipart", method, route)


def test_the_fixture_ids_are_real(objects):
    """Guards the test above against passing because an id points nowhere."""
    from apps.accounts.models import User

    client = client_for(User.objects.get(email="owner@example.com"))
    base = f"/api/v1/workspaces/{objects['workspace_id']}"
    assert client.get(f"{base}/members/{objects['member_id']}").status_code == 200
    assert client.post(f"{base}/invitations/{objects['invitation_id']}/revoke").status_code == 200
    url = f"{base}/notifications/{objects['notification_id']}/read"
    assert client.post(url).status_code == 204
    assert client.get(f"/api/v1/workspaces/{uuid.uuid4()}").status_code == 404
    for route, methods in scoped_routes():
        if "<uuid:product_id>" in route and "get" in methods and not route.endswith("/icon"):
            assert client.get(url_for(route, objects)).status_code == 200, route


def test_the_multipart_bodies_are_accepted(objects):
    """Guards the multipart requests above: with access they really work."""
    from apps.accounts.models import User

    client = client_for(User.objects.get(email="owner@example.com"))
    for (method, route), body in BODIES.items():
        response = getattr(client, method)(url_for(route, objects), body(), format="multipart")
        assert response.status_code in (200, 201), (route, response.content)
