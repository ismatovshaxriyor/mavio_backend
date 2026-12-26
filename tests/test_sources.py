"""Knowledge sources: notes, documents and web pages, read by the eager Celery task."""

import io
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from pypdf import PdfWriter

from apps.audit.models import Action, AuditEvent
from apps.core import safe_http
from apps.intelligence import extract, services, sync, tasks
from apps.intelligence.models import Fact, FactConflict, KnowledgeSource
from apps.intelligence.services import propose_fact
from tests.helpers import (
    add_member,
    assert_error,
    client_for,
    make_product,
    make_user,
    make_workspace,
)
from tests.local_site import serve
from tests.product_helpers import make_fact, make_source, pdf_bytes, text_upload

pytestmark = pytest.mark.django_db


@pytest.fixture
def product():
    return make_product(make_workspace(make_user()))


@pytest.fixture
def client(product):
    return client_for(product.workspace.memberships.get().user)


@pytest.fixture
def url(product):
    return f"/api/v1/products/{product.pk}/sources"


@pytest.fixture
def site(monkeypatch):
    with serve() as running:
        monkeypatch.setattr(safe_http, "DEFAULT_POLICY", running.policy())
        yield running


@pytest.fixture
def add(client, url, deliver):
    """Create a source, run its sync, and return the detail."""

    def call(body, **kwargs):
        with deliver():
            response = client.post(url, body, **kwargs)
        assert response.status_code == 201, response.content
        return client.get(f"{url}/{response.json()['id']}").json()

    return call


def upload(add, content, name="notes.txt", **fields):
    return add(
        {"type": "document", "file": SimpleUploadedFile(name, content), **fields},
        format="multipart",
    )


def test_note(add, client, url):
    body = add({"type": "note", "text": "Founder notes\nWe sell to developers."})
    assert body["status"] == "ready" and body["label"] == "Founder notes"
    assert body["text"] == "Founder notes\nWe sell to developers." and body["last_synced_at"]
    one = f"{url}/{body['id']}"
    changed = client.patch(one, {"text": "New text", "label": "Renamed"}).json()
    assert (changed["text"], changed["label"], changed["excerpt"]) == (
        "New text", "Renamed", "New text",
    )  # fmt: skip
    assert_error(client.post(f"{one}/resync"), 409, "not_syncable")
    assert_error(client.post(url, {"type": "note", "text": "x" * 50_001}), 400, "validation_error")
    assert AuditEvent.objects.get(action=Action.SOURCE_ADDED).metadata == {"type": "note"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"type": "website"},
        {"type": "note", "url": "https://a.dev"},
        {"type": "page", "url": "https://a.dev", "text": "x"},
        {"type": "document"},
        {"type": "website", "url": "ftp://a.dev"},
        {"type": "website", "url": "http://127.0.0.1:5433"},
        {"type": "website", "url": "http://169.254.169.254/"},
        {"type": "website", "url": "https://user:pw@a.dev"},
    ],
)
def test_create_validation(client, url, body):
    assert_error(client.post(url, body), 400, "validation_error")
    assert not KnowledgeSource.objects.exists()


def test_localhost_fails_in_the_worker(add):
    body = add({"type": "website", "url": "http://localhost/"})
    assert body["status"] == "failed" and body["error"]["code"] == "blocked_address"


def test_limits(product, client, url, monkeypatch):
    monkeypatch.setattr(services, "SYNC_LIMIT_PER_HOUR", 2)
    page = {"type": "page", "url": "https://a.test"}
    for _ in range(2):
        assert client.post(url, page).status_code == 201
    assert_error(client.post(url, page), 429, "throttled")
    assert client.post(url, {"type": "note", "text": "x"}).status_code == 201
    monkeypatch.setattr(services, "MAX_SOURCES", 3)
    assert_error(client.post(url, {"type": "note", "text": "x"}), 409, "source_limit_reached")


def test_list(product, client, url, django_assert_num_queries):
    make_source(product, label="Alpha", text="secret text")
    make_source(product, type="page", url="https://a.dev/pricing", status="failed")
    make_fact(product, source=KnowledgeSource.objects.get(label="Alpha"))
    body = client.get(url).json()["results"]
    assert "secret text" not in str(body)
    assert {row["label"]: row["fact_count"] for row in body}["Alpha"] == 1

    def labels(query):
        return [row["type"] for row in client.get(url + query).json()["results"]]

    assert labels("?type=page") == ["page"]
    assert labels("?status=ready") == ["note"]
    assert labels("?q=pricing") == ["page"]
    assert labels("?status=outdated") == []
    with django_assert_num_queries(6) as captured:
        client.get(url)
    queries = len(captured)
    for _ in range(10):
        make_source(product)
    with django_assert_num_queries(queries):
        client.get(url)


def test_the_detail_is_bounded(product, client, url):
    source = make_source(product, type="page", text="a" * 10_000)
    body = client.get(f"{url}/{source.pk}").json()
    assert body["text"] is None and len(body["excerpt"]) == 2000 and body["text_length"] == 10_000


# Documents


def test_text_and_pdf_documents(add, client, url, private_files):
    body = upload(add, "# Héllo\r\n\r\nworld".encode("utf-8-sig"), name="My notes.md")
    assert (body["status"], body["excerpt"]) == ("ready", "# Héllo\nworld")
    assert body["file"] == {"name": "My notes.md", "size": 20} and body["label"] == "My notes.md"
    stored = list(private_files.rglob("*.txt"))
    assert len(stored) == 1 and "notes" not in stored[0].name
    body = upload(add, pdf_bytes("Ship release notes"), name="deck.pdf", label="Deck")
    assert (body["status"], body["excerpt"]) == ("ready", "Ship release notes")
    download = client.get(f"{url}/{body['id']}/file")
    assert download["Content-Type"] == "application/pdf"
    assert download["Content-Disposition"] == 'attachment; filename="deck.pdf"'
    assert download["X-Content-Type-Options"] == "nosniff"
    assert download.content == pdf_bytes("Ship release notes")


def test_a_hostile_file_name(add, client, url):
    body = upload(add, b"text", name="..\\..\\a<b>|c?*.txt")
    disposition = client.get(f"{url}/{body['id']}/file")["Content-Disposition"]
    assert disposition == 'attachment; filename="abc.txt"'
    assert services.safe_file_name('a"; x=\r\n\x00.txt') == "a x=.txt"
    assert services.safe_file_name("../../etc/passwd") == "passwd"
    assert services.safe_file_name("...") == "document"


def _written_pdf(pages=1, password=None):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=100, height=100)
    if password:
        writer.encrypt(password)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (_written_pdf(), "no_text"),
        (_written_pdf(password="x"), "encrypted_document"),
        (_written_pdf(pages=201), "too_many_pages"),
        (b"%PDF-1.7\ngarbage", "unreadable_document"),
        (b"   \n ", "no_text"),
    ],
    ids=["no_text", "encrypted", "too_long", "broken", "blank"],
)
def test_documents_that_cannot_be_read(add, content, code):
    body = upload(add, content)
    assert body["status"] == "failed" and body["error"]["code"] == code
    assert body["error"]["message"] == sync.MESSAGES[code]
    assert body["last_synced_at"] is None


@pytest.mark.parametrize("content", [b"\x89PNG\r\n\x1a\n\x00", b"a\x00b", b"\xff\xfe\xff", b""])
def test_the_content_decides_what_is_accepted(client, url, content):
    response = client.post(
        url,
        {"type": "document", "file": SimpleUploadedFile("fine.pdf", content)},
        format="multipart",
    )
    assert response.status_code == 400, response.content


def test_document_size(client, url, monkeypatch):
    monkeypatch.setattr(services, "MAX_DOCUMENT_BYTES", 10)
    response = client.post(
        url, {"type": "document", "file": text_upload(b"a" * 11)}, format="multipart"
    )
    assert_error(response, 413, "file_too_large")


def test_an_upload_with_one_key_happens_once(client, url, private_files):
    def send(content):
        return client.post(
            url,
            {"type": "document", "file": text_upload(content)},
            format="multipart",
            HTTP_IDEMPOTENCY_KEY="k",
        )

    first, second = send(b"one"), send(b"one")
    assert first.json()["id"] == second.json()["id"]
    assert_error(send(b"two"), 409, "idempotency_conflict")
    assert len(list(private_files.rglob("*.txt"))) == 1


# Web pages


def _shop(site):
    site.page(
        "/",
        """<html><head><title>LaunchKit</title>
        <meta name="description" content="Release notes from pull requests">
        <style>.a{}</style><script>var secret = 1;</script></head>
        <body><h1>Ship   faster</h1><noscript>no js</noscript><template>tpl</template>
        <p hidden>hidden one</p><div style="display: none">hidden two</div>
        <span aria-hidden="true">hidden three</span>
        <a href="/blog">Blog</a><a href="/about#team">About</a><a href="/logo.png">logo</a>
        <a href="/pricing">Pricing</a><a href="/pricing/">again</a><a href="/features">F</a>
        <a href="/docs/start">Docs</a><a href="https://elsewhere.test/pricing">off</a>
        <a href="mailto:a@b.c">mail</a></body></html>""",
    )
    for path in ("/blog", "/about", "/pricing", "/features", "/docs/start"):
        site.page(path, f"<p>Page {path}</p>")


def test_a_website(add, site):
    _shop(site)
    body = add({"type": "website", "url": site.url("/")})
    assert body["status"] == "ready" and body["error"] is None and body["last_synced_at"]
    read = [page["url"].removeprefix(site.url("")) for page in body["pages"]]
    assert read == ["/", "/pricing", "/features", "/docs/start", "/about"]
    assert {page["status"] for page in body["pages"]} == {"ok"}
    text = body["excerpt"]
    assert "LaunchKit\nRelease notes from pull requests" in text and "Ship faster" in text
    for hidden in ("secret", "no js", "tpl", "hidden", ".a{}"):
        assert hidden not in text
    assert "Page /pricing" in text and "/blog" not in site.paths()


def test_a_multipart_note(add):
    assert add({"type": "note", "text": "x"}, format="multipart")["status"] == "ready"


def test_an_unclosed_head_keeps_the_page(add, site):
    site.page("/", "<html><head><title>T</title><body><p>Still here</p>")
    assert "Still here" in add({"type": "page", "url": site.url("/")})["excerpt"]


def test_a_single_page(add, site):
    _shop(site)
    body = add({"type": "page", "url": site.url("/")})
    assert len(body["pages"]) == 1 and body["status"] == "ready"


def test_some_pages_failing(add, site):
    _shop(site)
    site.page("/pricing", status=403)
    site.redirect("/features", site.url("/x", host="other.test"))
    body = add({"type": "website", "url": site.url("/")})
    assert body["status"] == "partial" and body["error"]["code"] == "access_denied"
    pages = {page["url"].removeprefix(site.url("")): page for page in body["pages"]}
    assert pages["/pricing"]["http_status"] == 403
    assert pages["/features"]["error_code"] == "redirected_off_site"
    assert "Page /pricing" not in body["excerpt"]


@pytest.mark.parametrize(
    ("prepare", "code"),
    [
        (lambda site: site.page("/", status=401), "access_denied"),
        (lambda site: site.page("/", "x", content_type="application/pdf"), "unsupported_content"),
        (lambda site: site.page("/", "<script>x</script>"), "no_text"),
        (
            lambda site: site.page(
                "/robots.txt", "User-agent: *\nDisallow: /", content_type="text/plain"
            ),
            "robots_disallowed",
        ),
    ],
    ids=["401", "pdf", "empty", "robots"],
)
def test_all_pages_failing(add, site, prepare, code):
    prepare(site)
    body = add({"type": "website", "url": site.url("/")})
    assert (body["status"], body["error"]["code"]) == ("failed", code)
    assert body["excerpt"] == "" and body["last_synced_at"] is None


def test_resync(add, client, url, site, deliver):
    site.page("/", "<p>Old text</p>")
    body = add({"type": "page", "url": site.url("/")})
    one = f"{url}/{body['id']}"

    def resync():
        with deliver():
            response = client.post(f"{one}/resync")
        assert response.status_code == 202 and response.json()["status"] == "processing"
        return client.get(one).json()

    site.page("/", "<p>New text</p>")
    assert resync()["excerpt"].endswith("New text")
    site.page("/", status=500)
    failed = resync()
    assert (failed["status"], failed["error"]["code"]) == ("failed", "http_error")
    assert failed["excerpt"].endswith("New text")  # the old text stays


def test_resync_while_processing(product, client, url):
    body = client.post(url, {"type": "page", "url": "https://a.test"}).json()
    assert body["status"] == "processing"
    assert_error(client.post(f"{url}/{body['id']}/resync"), 409, "sync_in_progress")


def test_a_late_task_cannot_overwrite_a_newer_sync(product, client, url):
    pk = client.post(url, {"type": "page", "url": "https://a.test"}).json()["id"]
    old = KnowledgeSource.objects.get(pk=pk).sync_id
    KnowledgeSource.objects.filter(pk=pk).update(status="failed")
    client.post(f"{url}/{pk}/resync")
    new = KnowledgeSource.objects.get(pk=pk).sync_id
    result = sync.Result("ready", text="late")
    services.apply_sync(pk, old, result)
    assert KnowledgeSource.objects.get(pk=pk).status == "processing"
    services.apply_sync(pk, new, sync.Result("ready", text="current"))
    services.apply_sync(pk, new, result)  # a duplicate delivery
    assert KnowledgeSource.objects.get(pk=pk).text == "current"


def test_stale_syncs_fail(product):
    now = timezone.now()
    stale = make_source(product, status="processing", sync_started_at=now - timedelta(minutes=16))
    fresh = make_source(product, status="processing", sync_started_at=now - timedelta(minutes=5))
    tasks.fail_stale_syncs()
    stale.refresh_from_db()
    fresh.refresh_from_db()
    assert (stale.status, stale.error_code, stale.text) == ("failed", "sync_timeout", "Some notes")
    assert fresh.status == "processing"


def test_archiving_ends_running_syncs(product, client, url):
    pk = client.post(url, {"type": "page", "url": "https://a.test"}).json()["id"]
    sync_id = KnowledgeSource.objects.get(pk=pk).sync_id
    client.post(f"/api/v1/products/{product.pk}/archive")
    source = KnowledgeSource.objects.get(pk=pk)
    assert (source.status, source.error_code) == ("failed", "product_archived")
    services.apply_sync(pk, sync_id, sync.Result("ready", text="late"))
    assert KnowledgeSource.objects.get(pk=pk).text == ""


def test_an_unexpected_error_is_not_exposed(add, monkeypatch, log_output):
    def explode(*args):
        raise RuntimeError("page text that must not be logged")

    monkeypatch.setattr(sync, "read", explode)
    body = add({"type": "page", "url": "https://a.test"})
    assert body["error"] == {"code": "sync_failed", "message": "Reading failed. Try again."}
    assert "page text" not in log_output.raw()


def test_document_text_is_capped(monkeypatch):
    monkeypatch.setattr(extract, "MAX_DOCUMENT_TEXT", 10)
    assert extract.document_text(io.BytesIO(b"a\x01" * 100)) == "a" * 10


def test_removing_a_source(product, client, url, deliver, private_files):
    body = client.post(url, {"type": "document", "file": text_upload()}, format="multipart").json()
    source = KnowledgeSource.objects.get(pk=body["id"])
    Fact.objects.all().delete()
    confirmed = propose_fact(product, "pricing", "$1", "source", source)
    Fact.objects.filter(pk=confirmed.pk).update(status="confirmed")
    propose_fact(product, "category", "Tools", "source", source)
    propose_fact(product, "pricing", "$2", "source", source)
    one = f"{url}/{source.pk}"
    detail = client.get(one).json()
    assert {fact["key"] for fact in detail["facts"]} == {"pricing", "category"}
    assert detail["removal"] == {"facts_removed": 1, "facts_kept": 1, "conflicts_removed": 1}
    with deliver():
        assert client.delete(one).status_code == 204
    kept = Fact.objects.get()
    assert kept.pk == confirmed.pk and kept.source is None
    assert not FactConflict.objects.exists()
    assert not list(private_files.rglob("*.txt"))
    assert AuditEvent.objects.filter(action=Action.SOURCE_REMOVED).count() == 1


def test_one_person_is_limited_across_workspaces(client, url, product, monkeypatch):
    monkeypatch.setattr(services, "USER_SYNC_LIMIT_PER_HOUR", 3)
    user = product.workspace.memberships.get().user
    second = make_product(make_workspace(user, "Second"), "Other")
    other_url = f"/api/v1/products/{second.pk}/sources"
    page = {"type": "page", "url": "https://a.test"}

    first = client.post(url, page, HTTP_IDEMPOTENCY_KEY="k")
    assert first.status_code == 201
    # None of these starts a read, so none counts.
    for _ in range(3):
        assert client.post(url, page, HTTP_IDEMPOTENCY_KEY="k").status_code == 201
        resync = client.post(f"{url}/{first.json()['id']}/resync")
        assert_error(resync, 409, "sync_in_progress")
        assert_error(client.post(url, {"type": "page"}), 400, "validation_error")
        bad = {"type": "page", "url": "ftp://a.test"}
        assert_error(client.post(url, bad), 400, "validation_error")
    assert client.post(other_url, page).status_code == 201
    assert client.post(other_url, page).status_code == 201
    assert_error(client.post(url, page), 429, "throttled")
    assert_error(client.post(other_url, page), 429, "throttled")
    assert KnowledgeSource.objects.count() == 3
    # Someone else still can.
    colleague = add_member(second.workspace, "c@example.com", "editor")
    assert client_for(colleague.user).post(other_url, page).status_code == 201
