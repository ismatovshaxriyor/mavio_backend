import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.audit.models import Action, AuditEvent
from apps.core import files
from apps.products.models import Onboarding, Product
from apps.workspaces.models import Invitation, ProductAccess
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)
from tests.product_helpers import fill_product, image_bytes, png_upload

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    owner = make_user()
    workspace = make_workspace(owner)
    workspace.default_timezone = "Europe/Madrid"
    workspace.save()
    return client_for(owner), workspace, f"/api/v1/workspaces/{workspace.pk}/products"


def test_create(setup):
    client, workspace, url = setup
    response = client.post(url, {"name": "LaunchKit", "website_url": "https://launchkit.dev/x"})
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["domain"] == "launchkit.dev"
    assert body["timezone"] == "Europe/Madrid"
    assert body["status"] == "active" and body["icon_url"] is None
    onboarding = Onboarding.objects.get(product_id=body["id"])
    assert (onboarding.mode, onboarding.current_step) == ("website", 1)
    event = AuditEvent.objects.get(action=Action.PRODUCT_CREATED)
    assert str(event.product_id) == body["id"] and event.product_scoped
    assert not ProductAccess.objects.exists()  # the owner has all products


def test_create_with_one_key_happens_once(setup):
    client, _, url = setup
    first = client.post(url, {"name": "A"}, HTTP_IDEMPOTENCY_KEY="k")
    second = client.post(url, {"name": "A"}, HTTP_IDEMPOTENCY_KEY="k")
    assert first.json()["id"] == second.json()["id"]
    assert Product.objects.count() == 1
    assert_error(
        client.post(url, {"name": "B"}, HTTP_IDEMPOTENCY_KEY="k"), 409, "idempotency_conflict"
    )


def test_a_restricted_admin_gets_access_to_what_they_create(setup):
    _, workspace, url = setup
    other = make_product(workspace, "Other")
    admin = add_member(workspace, "a@example.com", "admin", products=[other])
    client = client_for(admin.user)
    response = client.post(url, {"name": "Mine"})
    assert response.status_code == 201
    assert ProductAccess.objects.filter(membership=admin, product_id=response.json()["id"]).exists()
    assert {p["name"] for p in client.get(url).json()["results"]} == {"Mine", "Other"}


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_only_managers_create(setup, role):
    _, workspace, url = setup
    client = client_for(add_member(workspace, "x@example.com", role).user)
    assert_error(client.post(url, {"name": "A"}), 403, "permission_denied")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"name": "A", "website_url": "javascript:alert(1)"},
        {"name": "A", "website_url": "ftp://example.com"},
        {"name": "A", "website_url": "https://user:pw@example.com"},
        {"name": "A", "website_url": "https://example.com:99999"},
        {"name": "A", "timezone": "Mars/Olympus"},
        {"name": "A", "business_model": "pyramid"},
        {"name": "A", "description": "x" * 2001},
    ],
)
def test_validation(setup, body):
    client, _, url = setup
    assert_error(client.post(url, body), 400, "validation_error")


def test_list_filters_and_query_count(setup, django_assert_num_queries):
    client, workspace, url = setup
    for name in ("LaunchKit", "FlowDesk", "Invoice"):
        client.post(url, {"name": name, "website_url": f"https://{name.lower()}.app"})
    product = Product.objects.get(name="Invoice")
    client.post(f"/api/v1/products/{product.pk}/archive")

    def names(query):
        return sorted(p["name"] for p in client.get(url + query).json()["results"])

    assert names("?q=flow") == ["FlowDesk"]
    assert names("?q=kit.app") == ["LaunchKit"]
    assert names("?status=archived") == ["Invoice"]
    assert names("?status=active") == ["FlowDesk", "LaunchKit"]
    assert_error(client.get(url + "?status=gone"), 400, "validation_error")
    assert client.get(url + "?page_size=2").json()["next"]
    client.get(url)  # the session is written on the first request
    # Four for the page, and five for what every row says beside its fields.
    with django_assert_num_queries(9) as captured:
        client.get(url)
    queries = len(captured)
    for number in range(10):
        client.post(url, {"name": f"More {number}"})
    with django_assert_num_queries(queries):
        client.get(url)


def test_update(setup):
    client, _, url = setup
    pk = client.post(url, {"name": "A"}).json()["id"]
    response = client.patch(
        f"/api/v1/products/{pk}",
        {"website_url": "https://Sub.Example.com", "business_model": "one_time_purchase"},
    )
    assert response.status_code == 200
    assert response.json()["domain"] == "sub.example.com"
    client.patch(f"/api/v1/products/{pk}", {"business_model": "one_time_purchase"})
    event = AuditEvent.objects.get(action=Action.PRODUCT_UPDATED)
    assert event.metadata == {"fields": ["business_model", "website_url"]}


def test_archive_and_restore_twice(setup):
    client, _, url = setup
    base = f"/api/v1/products/{client.post(url, {'name': 'A'}).json()['id']}"
    first = client.post(f"{base}/archive").json()
    second = client.post(f"{base}/archive").json()
    assert first["status"] == "archived" and second["archived_at"] == first["archived_at"]
    assert client.post(f"{base}/restore").json()["archived_at"] is None
    assert client.post(f"{base}/restore").status_code == 200
    assert AuditEvent.objects.filter(action=Action.PRODUCT_ARCHIVED).count() == 1
    assert AuditEvent.objects.filter(action=Action.PRODUCT_RESTORED).count() == 1


def test_delete(setup, deliver, private_files):
    client, workspace, url = setup
    product = make_product(workspace)
    ids = fill_product(product)
    base = f"/api/v1/products/{product.pk}"
    with deliver():
        client.put(f"{base}/icon", {"file": png_upload()}, format="multipart")
    # The source document, the image of the post and the icon.
    assert len([p for p in private_files.rglob("*") if p.is_file()]) == 3
    invitation = Invitation.objects.create(
        workspace=workspace, email="j@example.com", role="viewer", token_hash="x" * 64,
        expires_at="2030-01-01T00:00:00Z",
    )  # fmt: skip
    invitation.products.add(product)

    for wrong in ("launchkit", "LaunchKit ", ""):
        response = client.delete(base, {"confirm_name": wrong})
        assert response.status_code == 400, wrong
    assert_error(client.delete(base, {"confirm_name": "x"}), 400, "confirm_name_mismatch")
    with deliver():
        assert client.delete(base, {"confirm_name": "LaunchKit"}).status_code == 204
    assert not Product.objects.exists() and ids
    assert not [p for p in private_files.rglob("*") if p.is_file()]
    events = AuditEvent.objects.filter(product_scoped=True)
    assert sorted(e.action for e in events) == [Action.PRODUCT_DELETED, Action.PRODUCT_UPDATED]
    assert all(event.product is None for event in events)
    assert client.get(base).status_code == 404


def test_only_the_owner_deletes_and_the_events_stay_hidden(setup):
    client, workspace, url = setup
    kept = make_product(workspace, "Kept")
    secret = client.post(url, {"name": "Secret"}).json()["id"]
    admin = add_member(workspace, "a@example.com", "admin", products=[kept])
    everything = add_member(workspace, "b@example.com", "admin")
    base = f"/api/v1/products/{secret}"
    assert_error(
        client_for(everything.user).delete(base, {"confirm_name": "Secret"}),
        403,
        "permission_denied",
    )
    audit = f"/api/v1/workspaces/{workspace.pk}/audit"

    def seen(user):
        return {e["target"]["label"] for e in client_for(user).get(audit).json()["results"]}

    assert "Secret" not in seen(admin.user)
    client.delete(base, {"confirm_name": "Secret"})
    # Deleting nulls the product of its events; they must not surface for this admin.
    assert "Secret" not in seen(admin.user)
    assert "Secret" in seen(everything.user)


def test_icon(setup, deliver, private_files):
    client, workspace, url = setup
    product = make_product(workspace)
    base = f"/api/v1/products/{product.pk}"
    assert client.get(f"{base}/icon").status_code == 404
    for format in ("PNG", "JPEG", "WEBP"):
        upload = SimpleUploadedFile("icon", image_bytes((600, 300), format))
        with deliver():
            response = client.put(f"{base}/icon", {"file": upload}, format="multipart")
        assert response.status_code == 200, response.content
    assert response.json()["icon_url"].startswith(f"{base}/icon?v=")
    served = client.get(f"{base}/icon")
    assert served["Content-Type"] == "image/png"
    assert served["X-Content-Type-Options"] == "nosniff"
    assert "private" in served["Cache-Control"]
    with Image.open(files.storage().open(Product.objects.get().icon)) as image:
        assert image.format == "PNG" and image.size == (256, 128)
    assert len(list(private_files.rglob("*.png"))) == 1  # replaced files are removed
    with deliver():
        assert client.delete(f"{base}/icon").status_code == 204
    assert not list(private_files.rglob("*.png"))


@pytest.mark.parametrize(
    ("content", "status", "code"),
    [
        (b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>", 400, "invalid_image"),
        (b"not an image", 400, "invalid_image"),
        (image_bytes(format="GIF"), 400, "invalid_image"),
        (image_bytes((2049, 10)), 400, "invalid_image"),
        (image_bytes()[:40], 400, "invalid_image"),
        (b"\x89PNG\r\n\x1a\n" + b"0" * (1024 * 1024), 413, "file_too_large"),
    ],
    ids=["svg", "text", "gif", "too_wide", "truncated", "too_big"],
)
def test_icon_refusals(setup, content, status, code):
    client, workspace, _ = setup
    product = make_product(workspace)
    upload = SimpleUploadedFile("fine.png", content, content_type="image/png")
    response = client.put(
        f"/api/v1/products/{product.pk}/icon", {"file": upload}, format="multipart"
    )
    assert_error(response, status, code)


def test_a_decompression_bomb_is_refused(setup, monkeypatch):
    client, workspace, _ = setup
    product = make_product(workspace)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    response = client.put(
        f"/api/v1/products/{product.pk}/icon", {"file": png_upload()}, format="multipart"
    )
    assert_error(response, 400, "invalid_image")


def test_icon_needs_a_file(setup):
    client, workspace, _ = setup
    product = make_product(workspace)
    response = client.put(f"/api/v1/products/{product.pk}/icon", {}, format="multipart")
    assert_error(response, 400, "validation_error")
