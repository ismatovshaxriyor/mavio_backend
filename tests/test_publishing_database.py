"""What the database holds to whatever the code does."""

import pytest
from django.db import DatabaseError, IntegrityError, transaction
from django.utils import timezone

from apps.content.models import Content
from apps.integrations.models import TelegramConnection
from apps.publishing.models import Publication, PublicationAttempt
from tests.agent_helpers import world
from tests.product_helpers import connect_channel
from tests.publishing_helpers import make_post, schedule

pytestmark = pytest.mark.django_db


@pytest.fixture
def publication():
    owner, _, product = world()
    return schedule(owner, product, make_post(owner, product))


def refused(write, error=DatabaseError):
    with pytest.raises(error), transaction.atomic():
        write()


def move(**fields):
    return lambda: Publication.objects.update(**fields)


def test_a_published_publication_never_changes(publication):
    move(status="published", message_id=5, published_at=timezone.now())()
    refused(move(status="scheduled"))
    refused(move(message_id=6))


def test_published_needs_a_message_or_a_persons_word(publication):
    refused(move(status="published", published_at=timezone.now()), IntegrityError)
    now = timezone.now()
    move(status="published", published_at=now, settled_at=now)()


def test_uncertain_is_left_only_with_a_persons_word(publication):
    move(status="uncertain")()
    for state in ("scheduled", "validating", "dispatching", "failed", "cancelled"):
        refused(move(status=state))
    refused(move(status="published", published_at=timezone.now()))
    move(status="failed", settled_at=timezone.now())()


@pytest.mark.parametrize("state", ["cancelled", "validating", "overdue"])
def test_what_is_being_sent_cannot_be_taken_back(publication, state):
    move(status="dispatching")()
    refused(move(status=state))


@pytest.mark.parametrize("state", ["dispatching", "uncertain"])
def test_a_post_that_may_be_out_gets_no_other_version(publication, state):
    move(status=state)()
    # As an edit would write it: with the approval gone, only this rule is in the way.
    refused(lambda: Content.objects.update(current_version=2, approval=None))


def test_one_live_publication_of_a_post(publication):
    def another():
        Publication.objects.create(
            product=publication.product,
            content=publication.content,
            version=publication.version,
            approval=publication.approval,
            channel_id=publication.channel_id,
            scheduled_at=publication.scheduled_at,
        )

    refused(another, IntegrityError)
    move(status="cancelled")()
    another()


def test_one_open_attempt_and_a_finished_one_is_history(publication):
    def attempt(number):
        return lambda: PublicationAttempt.objects.create(
            publication=publication, number=number, started_at=timezone.now()
        )

    attempt(1)()
    refused(attempt(2), IntegrityError)
    PublicationAttempt.objects.update(finished_at=timezone.now(), outcome="uncertain")
    refused(lambda: PublicationAttempt.objects.update(outcome="sent"))
    refused(attempt(1), IntegrityError)
    attempt(2)()


def test_a_disconnected_connection_keeps_no_token(publication):
    connect_channel(publication.product)
    refused(lambda: TelegramConnection.objects.update(status="disconnected"), IntegrityError)


def test_a_product_with_published_posts_can_be_deleted(publication):
    move(status="published", message_id=5, published_at=timezone.now())()
    publication.product.delete()
    assert not Publication.objects.exists()
