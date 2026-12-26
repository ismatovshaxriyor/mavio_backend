"""What the database itself refuses (content migration 0002), whatever the code does."""

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.content import drafts
from apps.content.models import Acknowledgement, Content, ContentImage, ContentVersion
from apps.products.models import Product
from apps.strategy.models import WeeklyPlan
from apps.tasks.models import Task
from tests.agent_helpers import url, world
from tests.helpers import make_product
from tests.product_helpers import fill_product

# Real commits: a deferred trigger speaks only then.
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def setup():
    """(client, product, ids) of a product with a post of two versions and an image."""
    _, client, product = world()
    ids = fill_product(product)
    version = ContentVersion.objects.get(content_id=ids["content_id"], number=2)
    Acknowledgement.objects.create(version=version, key="k", by_name="Owner")
    return client, product, ids


def refused(action, message):
    with pytest.raises(DatabaseError, match=message), transaction.atomic():
        action()


@pytest.mark.parametrize(
    ("model", "changes"),
    [
        (ContentVersion, {"body": "Other"}),
        (ContentImage, {"sha256": "1" * 64}),
        (Acknowledgement, {"by_name": "Somebody else"}),
    ],
    ids=["version", "image", "acknowledgement"],
)
def test_a_frozen_row_is_never_updated(setup, model, changes):
    refused(lambda: model.objects.update(**changes), "immutable")


def test_a_version_is_not_deleted_while_its_post_exists(setup):
    versions = ContentVersion.objects.filter(number=1)
    refused(versions.delete, "goes only with its post")
    assert versions.exists()


def test_a_version_shows_only_an_image_of_its_own_post(setup):
    _, product, _ = setup
    other = drafts.create(
        product,
        title="Other",
        body="x",
        language="en-US",
        author="person",
        created_by_name="x",
        source="manual",
    )
    image = ContentImage.objects.get()
    refused(
        lambda: ContentVersion.objects.create(
            content=other,
            number=2,
            title="x",
            image=image,
            language="en-US",
            author="person",
            created_by_name="x",
            source="image",
        ),
        "its own post",
    )


@pytest.mark.parametrize(("field", "model"), [("task_id", Task), ("plan_id", WeeklyPlan)])
def test_a_post_takes_task_and_plan_of_its_own_product_only(setup, field, model):
    _, product, ids = setup
    stranger = make_product(product.workspace, "FlowDesk")
    mine = model.objects.get()
    content = Content.objects.get(pk=ids["content_id"])
    Content.objects.filter(pk=content.pk).update(**{field: mine.pk})
    theirs = drafts.create(
        stranger,
        title="Theirs",
        body="x",
        language="en-US",
        author="person",
        created_by_name="x",
        source="manual",
    )
    refused(
        lambda: Content.objects.filter(pk=theirs.pk).update(**{field: mine.pk}),
        "own product",
    )


def test_the_current_version_never_moves_back(setup):
    _, _, ids = setup
    content = Content.objects.filter(pk=ids["content_id"])
    refused(lambda: content.update(current_version=1), "never moves back")
    assert content.get().current_version == 2


def test_a_deleted_product_takes_everything_with_it(setup, deliver):
    client, product, ids = setup
    content = Content.objects.filter(pk=ids["content_id"])
    content.update(task_id=ids["task_id"], plan_id=WeeklyPlan.objects.get().pk)
    with deliver():
        response = client.delete(url(product), {"confirm_name": product.name})
    assert response.status_code == 204, response.content
    assert not Product.objects.exists()
    for model in (Content, ContentVersion, ContentImage, Acknowledgement):
        assert not model.objects.exists(), model


def triggers() -> set[str]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'content\\_%%'", [])
        return {row[0] for row in cursor.fetchall()}


def test_the_migration_goes_back_and_forth():
    expected = {
        "content_version_frozen",
        "content_image_frozen",
        "content_acknowledgement_frozen",
        "content_version_kept",
        "content_version_own_image",
        "content_one_product",
        "content_version_forward",
        "content_approval_frozen",
        "content_approval_kept",
        "content_approval_own_version",
        "content_approval_current",
    }
    assert triggers() == expected
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([("content", "0001_initial")])
        assert triggers() == set()
    finally:
        MigrationExecutor(connection).migrate(latest)
    assert triggers() == expected
