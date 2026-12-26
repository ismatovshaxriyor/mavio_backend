"""A request that rolls back leaves no private file behind, and keeps the ones it had."""

import pytest

from apps.core import files
from apps.core.models import IdempotencyRecord
from apps.intelligence import services as knowledge
from apps.intelligence.models import KnowledgeSource
from apps.products import services as products
from apps.products.models import Product
from tests.helpers import client_for, make_product, make_user, make_workspace
from tests.product_helpers import png_upload, text_upload

# Real commits: what is kept and what is removed depends on how the transaction ends.
pytestmark = pytest.mark.django_db(transaction=True)

KEYS = pytest.mark.parametrize("headers", [{}, {"HTTP_IDEMPOTENCY_KEY": "k"}], ids=["no", "key"])


def explode(*args, **kwargs):
    raise RuntimeError("boom")


@pytest.fixture
def setup():
    owner = make_user()
    product = make_product(make_workspace(owner))
    client = client_for(owner)
    client.raise_request_exception = False
    return client, f"/api/v1/products/{product.pk}"


def stored(root):
    return sorted(path for path in root.rglob("*") if path.is_file())


def add_document(client, base, headers):
    body = {"type": "document", "file": text_upload()}
    return client.post(f"{base}/sources", body, format="multipart", **headers)


def put_icon(client, base, headers):
    return client.put(f"{base}/icon", {"file": png_upload()}, format="multipart", **headers)


@KEYS
def test_a_document_whose_audit_fails(setup, headers, monkeypatch, private_files):
    monkeypatch.setattr(knowledge, "record", explode)
    assert add_document(*setup, headers).status_code == 500
    assert not KnowledgeSource.objects.exists()
    assert stored(private_files) == []


@KEYS
def test_an_icon_whose_audit_fails(setup, headers, monkeypatch, private_files):
    assert put_icon(*setup, {}).status_code == 200
    before, name = stored(private_files), Product.objects.get().icon
    monkeypatch.setattr(products, "record", explode)
    assert put_icon(*setup, headers).status_code == 500
    assert Product.objects.get().icon == name
    assert stored(private_files) == before and len(before) == 1


def test_a_failure_after_the_source_was_made(setup, monkeypatch, private_files):
    """The Idempotency-Key transaction fails once the service has already returned."""
    save = IdempotencyRecord.save

    def fail_on_answer(record, *args, **kwargs):
        if kwargs.get("update_fields"):
            explode()
        save(record, *args, **kwargs)

    monkeypatch.setattr(IdempotencyRecord, "save", fail_on_answer)
    assert add_document(*setup, {"HTTP_IDEMPOTENCY_KEY": "k"}).status_code == 500
    assert not KnowledgeSource.objects.exists() and not IdempotencyRecord.objects.exists()
    assert stored(private_files) == []


@KEYS
def test_a_committed_file_stays(setup, headers, private_files):
    assert add_document(*setup, headers).status_code == 201
    assert len(stored(private_files)) == 1


def test_saving_needs_the_guard():
    with pytest.raises(RuntimeError):
        files.save("documents", ".txt", b"x")
