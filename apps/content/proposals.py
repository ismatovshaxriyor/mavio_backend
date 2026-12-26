"""Pictures Mavio proposes for posts. None is on a post until a person accepts it, which makes a
new version like any other change."""

import hashlib
from datetime import timedelta

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import status

from apps.agent import services as agent
from apps.agent.models import Trigger
from apps.content import selectors, services, telegram
from apps.content.models import (
    Content,
    ContentImage,
    ContentImageProposal,
    ContentVersion,
    ProposalStatus,
    VersionSource,
)
from apps.core import files
from apps.core.errors import APIError
from apps.products.locking import lock_product, product_write

# A proposal that nobody accepted goes after this long, with its file.
KEPT = timedelta(days=7)


def _conflict(code, message):
    return APIError(code, message, status.HTTP_409_CONFLICT)


def _proposal(content, proposal_id) -> ContentImageProposal:
    proposal = content.image_proposals.select_related("image").filter(pk=proposal_id).first()
    if proposal is None:
        raise Http404
    return proposal


def propose(user, product_id, content_id, *, version, wish="") -> ContentImageProposal:
    with product_write(user, product_id, "content.edit") as product:
        content = services._get(product, content_id)
        current = services._current(content, version)
        if not telegram.read(current.body).text:
            raise _conflict("content_empty", "Write the text first: the picture is made for it.")
        proposal = ContentImageProposal.objects.create(
            content=content,
            base_version=current.number,
            wish=wish,
            language=current.language,
            requested_by_name=user.full_name,
        )
        run = agent.start(
            user,
            product_id,
            selectors.DRAW,
            input={"proposal_id": str(proposal.pk)},
            trigger=Trigger.MANUAL,
        )
        ContentImageProposal.objects.filter(pk=proposal.pk).update(run_id=run.pk)
    proposal.refresh_from_db()
    return proposal


def store(proposal, outcome, *, notes, picture=None, run_id=None) -> None:
    """What the run got for a proposal that is still waited for. Call inside the run's write,
    within `files.discard_on_rollback` if there is a picture."""
    waiting = ContentImageProposal.objects.select_for_update().filter(
        pk=proposal.pk, status=ProposalStatus.PENDING
    )
    if not waiting.exists():
        return
    image = None
    if picture is not None:
        image = ContentImage.objects.create(
            content=proposal.content,
            file=files.save("content", picture.suffix, picture.data),
            sha256=hashlib.sha256(picture.data).hexdigest(),
            size=len(picture.data),
            content_type=picture.content_type,
            width=picture.width,
            height=picture.height,
            generated=True,
            run_id=run_id,
        )
    waiting.update(status=outcome, notes=notes, image=image, updated_at=timezone.now())


def accept(user, product_id, content_id, proposal_id, *, version) -> Content:
    """The picture goes on the post: a new version, to be approved like any other."""
    with product_write(user, product_id, "content.edit") as product:
        content = services._get(product, content_id)
        proposal = _proposal(content, proposal_id)
        if proposal.status != ProposalStatus.READY or proposal.image is None:
            raise _conflict("proposal_not_ready", "There is no picture to accept.")
        previous = services._current(content, version)
        services._add(
            content, previous, user=user, source=VersionSource.IMAGE, image=proposal.image
        )
        proposal.status = ProposalStatus.ACCEPTED
        proposal.save(update_fields=["status", "updated_at"])
    return content


def _drop_image(proposal) -> None:
    """Delete the picture of a proposal, unless a version has it."""
    image = proposal.image
    if image is None or ContentVersion.objects.filter(image=image).exists():
        return
    proposal.image = None
    proposal.save(update_fields=["image", "updated_at"])
    image.delete()
    files.delete_on_commit(image.file)


def dismiss(user, product_id, content_id, proposal_id) -> ContentImageProposal:
    with product_write(user, product_id, "content.edit") as product:
        proposal = _proposal(services._get(product, content_id), proposal_id)
        if proposal.status == ProposalStatus.ACCEPTED:
            raise _conflict("proposal_not_ready", "This picture was accepted already.")
        proposal.status = ProposalStatus.DISMISSED
        proposal.save(update_fields=["status", "updated_at"])
        _drop_image(proposal)
    return proposal


def expire(now=None) -> int:
    """Remove the proposals nobody accepted in time. Safe to run at any moment."""
    cutoff = (now or timezone.now()) - KEPT
    old = ContentImageProposal.objects.exclude(status=ProposalStatus.ACCEPTED).filter(
        created_at__lt=cutoff
    )
    count = 0
    for pk, product_id in old.values_list("pk", "content__product_id"):
        with transaction.atomic():
            lock_product(product_id)
            # Again under the lock: it may have been accepted meanwhile.
            proposal = old.select_related("image").filter(pk=pk).first()
            if proposal is None:
                continue
            _drop_image(proposal)
            proposal.delete()
            count += 1
    return count
