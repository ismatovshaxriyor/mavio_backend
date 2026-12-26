"""Posts and versions, images, checks, roles and concurrency."""

import io
import time

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.content import checks, drafts, selectors, services
from apps.content.models import Content, ContentImage, ContentVersion
from apps.intelligence.models import BrandGuideline, Fact
from apps.products.models import Product
from tests.agent_helpers import url, world
from tests.helpers import add_member, assert_error, client_for
from tests.product_helpers import image_bytes, make_fact, png_upload
from tests.test_agent_concurrency import hold, race

pytestmark = pytest.mark.django_db

BODY = "Release notes without manual writing. Try it today."


def post(client, product, body=BODY, **fields):
    response = client.post(url(product, "/content"), {"title": "Post", "body": body, **fields})
    assert response.status_code == 201, response.content
    return response.json()


def at(product, content, path=""):
    return url(product, f"/content/{content['id']}{path}")


def edit(client, product, content, **changes):
    changes.setdefault("version", content["current_version"])
    return client.post(at(product, content, "/versions"), changes)


def upload(client, product, content, data, name="a.png"):
    body = {
        "version": content["current_version"],
        "file": SimpleUploadedFile(name, data, content_type="image/png"),
    }
    return client.post(at(product, content, "/image"), body, format="multipart")


def found(client, product, content, number=None):
    number = number or content["current_version"]
    response = client.get(at(product, content, f"/versions/{number}/checks"))
    assert response.status_code == 200, response.content
    return response.json()


def codes(client, product, content, level=None):
    items = found(client, product, content)["items"]
    return {item["code"] for item in items if level in (None, item["level"])}


def test_every_change_is_a_new_version_and_stale_edits_are_refused():
    _, client, product = world()
    content = post(client, product)
    assert content["number"] == "CNT-1" and content["current_version"] == 1

    changed = edit(client, product, content, body="<b>New</b>").json()
    assert changed["current_version"] == 2 and changed["version"]["based_on"] == 1
    assert_error(edit(client, product, content, body="mine"), 409, "version_conflict")
    # Nothing changed, no version.
    assert edit(client, product, changed, body="<b>New</b>").json()["current_version"] == 2
    old = client.get(at(product, content, "/versions/1")).json()
    assert old["body"] == BODY and old["content_hash"] != changed["version"]["content_hash"]
    history = client.get(at(product, content, "/versions")).json()
    assert [v["number"] for v in history] == [2, 1]
    assert_error(edit(client, product, changed, body="<x>"), 400, "validation_error")


def test_restore_and_duplicate_make_new_things():
    _, client, product = world()
    content = post(client, product)
    content = upload(client, product, content, image_bytes((40, 30))).json()
    content = edit(client, product, content, body="Other", remove_image=True).json()

    restored = client.post(
        at(product, content, "/restore"), {"version": 3, "from_version": 2}
    ).json()
    assert restored["current_version"] == 4
    assert restored["version"]["body"] == BODY and restored["version"]["image"]
    assert restored["version"]["source"] == "restore" and restored["version"]["based_on"] == 2

    copy = client.post(at(product, content, "/duplicate")).json()
    assert copy["number"] == "CNT-2" and copy["task_id"] is None
    assert copy["version"]["content_hash"] == restored["version"]["content_hash"]
    names = ContentImage.objects.values_list("file", flat=True)
    assert len(set(names)) == 2


def test_compare_shows_what_changed():
    _, client, product = world()
    content = post(client, product, body="one\ntwo")
    content = edit(client, product, content, body="one\nthree").json()
    data = client.get(at(product, content, "/versions/1/compare/2")).json()
    assert data["body_changed"] and not data["image_changed"]
    assert "-two" in data["diff"] and "+three" in data["diff"]


def test_the_hash_covers_text_formatting_links_image_and_channel():
    _, client, product = world()
    content = post(client, product, body="Hi")
    seen = {content["version"]["content_hash"]}
    for body in ("Hi!", "<b>Hi!</b>", '<a href="https://a.io">Hi!</a>'):
        content = edit(client, product, content, body=body).json()
        seen.add(content["version"]["content_hash"])
    for size in ((8, 8), (9, 9)):
        content = upload(client, product, content, image_bytes(size)).json()
        seen.add(content["version"]["content_hash"])
    version = ContentVersion.objects.select_related("content", "image").get(
        content_id=content["id"], number=content["current_version"]
    )
    version.content.channel = "another"
    seen.add(selectors.content_hash(version))
    assert len(seen) == 7
    assert content["version"]["preview"]["html"] == version.body


# Images


def jpeg_with_secrets() -> bytes:
    image = Image.new("RGB", (30, 20))
    exif = Image.Exif()
    exif[0x010E] = "SECRET-PLACE"
    output = io.BytesIO()
    image.save(output, "JPEG", exif=exif, comment=b"SECRET-COMMENT")
    return output.getvalue() + b"<?php SECRET-TAIL ?>"


def animated() -> bytes:
    output = io.BytesIO()
    frames = [Image.new("RGB", (8, 8), color) for color in ("red", "blue")]
    frames[0].save(output, "PNG", save_all=True, append_images=frames[1:])
    return output.getvalue()


def test_only_pixels_of_an_upload_are_kept():
    _, client, product = world()
    content = post(client, product)
    content = upload(client, product, content, jpeg_with_secrets(), "x.jpg").json()
    response = client.get(at(product, content, "/versions/2/image"))
    assert response["Content-Type"] == "image/jpeg"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert b"SECRET" not in response.content


@pytest.mark.parametrize(
    "data",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>",
        b"GIF89a\x01\x00\x01\x00\x00\x00\x00;",
        b"%PDF-1.4",
        image_bytes((64, 64))[:40],
        image_bytes((2100, 100)),  # ratio over 20
        image_bytes((9000, 1001)),  # sides over 10000 together
        animated(),
    ],
    ids=["svg", "gif", "pdf", "cut", "ratio", "huge", "animated"],
)
def test_a_hostile_or_unsendable_image_is_refused(data, private_files):
    _, client, product = world()
    content = post(client, product)
    assert_error(upload(client, product, content, data), 400, "invalid_image")
    assert not ContentImage.objects.exists()
    assert not [p for p in private_files.rglob("*") if p.is_file()]


def test_an_image_makes_the_text_limit_a_caption_limit():
    _, client, product = world()
    content = post(client, product, body="Try " + "😀" * 600)
    assert "too_long" not in codes(client, product, content)
    content = upload(client, product, content, image_bytes((8, 8))).json()
    assert content["version"]["preview"]["limit"] == 1024
    assert "too_long" in codes(client, product, content, "blocking")


def test_a_deleted_product_leaves_no_image(private_files, deliver):
    _, client, product = world()
    content = post(client, product)
    assert upload(client, product, content, image_bytes((8, 8))).status_code == 200
    with deliver():
        response = client.delete(url(product), {"confirm_name": product.name})
    assert response.status_code == 204
    assert not Product.objects.exists() and not ContentVersion.objects.exists()
    assert not [p for p in private_files.rglob("*") if p.is_file()]


# Checks


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("", "empty"),
        ("Try it. " * 600, "too_long"),
        ("Try http://127.0.0.1/x", "link_not_allowed"),
        ("Try http://user@host.io", "link_not_allowed"),
        ("Try [link] today", "placeholder"),
        ("Try {{name}} today", "placeholder"),
        ("Try https://example.com", "placeholder"),
        ("Saves you 40% of the time. Try it.", "unsupported_figure"),
        ("Trusted by 500 teams. Try it.", "unsupported_figure"),
        ("This app cures diabetes. Try it.", "cure_claim"),
        ("Stop taking your medication. Try the diary.", "medicine_advice"),
        ("Bu ilova qandli diabetni davolaydi. Sinab koʻring.", "cure_claim"),
        ("Insulin kerak emas, ilovani sinab koʻring.", "medicine_advice"),
        ("Приложение вылечит ваш диабет. Попробуйте.", "cure_claim"),
        ("Прекратите принимать лекарства. Попробуйте.", "medicine_advice"),
    ],
)
def test_blocking_problems(body, code):
    _, client, product = world()
    content = post(client, product, body=body)
    assert code in codes(client, product, content, "blocking")


@pytest.mark.parametrize(
    "body",
    [
        "This diary does not cure diabetes. Try it.",
        "Never stop taking your medication without a doctor. Read more?",
        "Ilova qandli diabetni davolamaydi. Sinab koʻring.",
        "Не прекращайте приём лекарств. Напишите нам.",
        "3 steps to a calmer release. Try it.\n\n1. Open it\n2. Read it",
        "Read what changed in 2026. Try it.",
    ],
)
def test_ordinary_sentences_are_not_blocked(body):
    _, client, product = world()
    content = post(client, product, body=body)
    assert codes(client, product, content, "blocking") == set()


def test_warnings():
    _, client, product = world()
    make_fact(product, key="limitations", label="Limits", value=["Works only on Android"])
    BrandGuideline.objects.create(product=product, avoided_terms=["revolutionary"])
    content = post(
        client, product, body="A revolutionary diary, now on iPhone.", post_type="promotional"
    )
    assert codes(client, product, content, "warning") >= {
        "check_limitation",
        "avoided_term",
        "missing_call_to_action",
    }
    long = "Read how small teams keep every release note short and clear for their users today."
    post(client, product, body=long)
    again = post(client, product, body=long)
    assert "duplicate" in codes(client, product, again, "warning")
    link = post(client, product, body='Try <a href="https://evil.io">acme.com</a>')
    assert "link_text_differs" in codes(client, product, link, "warning")


def test_a_fact_that_changes_changes_the_checks():
    _, client, product = world()
    fact = make_fact(product, value="Used by 500 teams")
    content = post(client, product, body="Used by 500 teams. Try it.")
    assert codes(client, product, content, "blocking") == set()
    Fact.objects.filter(pk=fact.pk).update(status="needs_review")
    assert {"unsupported_figure", "unconfirmed_claim"} <= codes(
        client, product, content, "blocking"
    )


def test_a_warning_can_be_acknowledged_for_one_version_and_a_blocking_one_never():
    owner, client, product = world()
    content = post(
        client, product, body="A diary. It saves 40% of your time.", post_type="promotional"
    )
    items = {i["code"]: i for i in found(client, product, content)["items"]}
    path = at(product, content, "/versions/1/checks/acknowledge")
    refused = client.post(path, {"key": items["unsupported_figure"]["key"]})
    assert_error(refused, 409, "check_blocking")
    assert_error(client.post(path, {"key": "nope"}), 409, "check_not_found")

    key = items["missing_call_to_action"]["key"]
    for _ in range(2):
        data = client.post(path, {"key": key}).json()
    assert data["warnings_open"] == 0 and data["blocking"] == 1
    seen = {i["code"]: i["acknowledged_by"] for i in data["items"]}
    assert seen["missing_call_to_action"] == owner.full_name
    changed = edit(client, product, content, body="A diary, again.").json()
    assert found(client, product, changed)["warnings_open"] == 1


def test_an_editor_writes_but_does_not_acknowledge():
    _, client, product = world()
    content = post(client, product, body="A diary.", post_type="promotional")
    editor = client_for(add_member(product.workspace, "e@example.com", "editor").user)
    assert edit(editor, product, content, body="A diary!").status_code == 200
    path = at(product, content, "/versions/1/checks/acknowledge")
    assert_error(editor.post(path, {"key": "x"}), 403, "permission_denied")
    admin = client_for(add_member(product.workspace, "a@example.com", "admin").user)
    key = found(admin, product, content, 1)["items"][0]["key"]
    assert admin.post(path, {"key": key}).status_code == 200


def test_checks_of_a_hostile_long_text_are_quick():
    _, _, product = world()
    knowledge = checks.Knowledge(product)
    content = drafts.create(
        product,
        title="x",
        body="stop the " * 500 + "diabetes " * 500 + "1 2 3 " * 900 + "a." * 2000,
        language="en-US",
        author="person",
        created_by_name="x",
        source="manual",
    )
    started = time.monotonic()
    checks.run(content.versions.get(), knowledge)
    assert time.monotonic() - started < 5


# Concurrency, on PostgreSQL


@pytest.mark.django_db(transaction=True)
def test_two_edits_of_one_version_never_both_succeed(monkeypatch):
    owner, _, product = world()
    content = services.create(owner, product.pk, title="Post", body=BODY)
    hold(monkeypatch, drafts, "add")
    results = race(
        *[
            lambda body=body: (
                services.edit(owner, product.pk, content.pk, version=1, body=body) and "saved"
            )
            for body in ("one", "two")
        ]
    )
    assert sorted(results) == ["saved", "version_conflict"]
    assert ContentVersion.objects.filter(content=content).count() == 2


@pytest.mark.django_db(transaction=True)
def test_two_new_posts_get_their_own_numbers(monkeypatch):
    owner, _, product = world()
    hold(monkeypatch, drafts, "create")
    race(*[lambda: services.create(owner, product.pk, title="Post")] * 2)
    assert sorted(Content.objects.values_list("number", flat=True)) == [1, 2]


@pytest.mark.django_db(transaction=True)
def test_a_failed_image_save_keeps_no_file(private_files, monkeypatch):
    owner, _, product = world()
    content = services.create(owner, product.pk, title="Post", body=BODY)

    def explode(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(drafts, "add", explode)
    with pytest.raises(RuntimeError):
        services.set_image(owner, product.pk, content.pk, version=1, upload=png_upload())
    assert not ContentImage.objects.exists()
    assert not [p for p in private_files.rglob("*") if p.is_file()]


@pytest.mark.parametrize(
    ("body", "image", "long"),
    [
        ("?" + "😀" * 2047, False, False),  # 4095
        ("??" + "😀" * 2047, False, False),  # 4096
        ("???" + "😀" * 2047, False, True),
        ("<b>" + "я" * 1023 + "?</b>", True, False),
        ("<b>" + "я" * 1024 + "?</b>", True, True),
    ],
)
def test_the_exact_limits(body, image, long):
    _, client, product = world()
    content = post(client, product, body=body)
    if image:
        content = upload(client, product, content, image_bytes((8, 8))).json()
    assert ("too_long" in codes(client, product, content)) is long
