"""A picture for one post: a text model describes it, an image model draws it. The result is a
proposal: the post changes only when a person accepts it."""

import re

from django.core.files.base import ContentFile
from pydantic import BaseModel, ConfigDict

from apps.agent import pipelines
from apps.agent.errors import StageError
from apps.agent.pipelines.generate_strategy import MAX_FACTS, REASONING, _ask, _lines
from apps.agent.prompts import image as prompts
from apps.ai import client as ai
from apps.ai.models import Alias, Job
from apps.content import images, selectors, telegram
from apps.content.models import ContentImageProposal, ProposalStatus
from apps.content.proposals import store
from apps.core import files
from apps.core.errors import APIError
from apps.core.logs import redact
from apps.products.models import Product
from apps.strategy import selectors as strategy

IDEA_OUTPUT = 4000
# Thinking and the picture itself count towards it.
IMAGE_OUTPUT = 4096
MAX_PICTURE, MAX_WORDS = 1500, 80
_ADDRESS = re.compile(r"(?i)\bhttps?://\S+|\bwww\.\S+|\bt\.me/\S+")


class Idea(BaseModel):
    model_config = ConfigDict(extra="forbid")

    needs_real_photo: bool
    picture: str
    exact_words: str


def _proposal(context) -> ContentImageProposal:
    return ContentImageProposal.objects.select_related("content").get(
        pk=context.run.input["proposal_id"], content__product=context.product
    )


def _plain(text: str) -> str:
    return " ".join(text.split())


def asked_for(words: str, wish: str) -> str:
    """The words to write in the picture, only if the person wrote them in the wish."""
    words = _plain(words).strip("\"'«»“”„")
    if not words or len(words) > MAX_WORDS or words.casefold() not in _plain(wish).casefold():
        return ""
    return words


def prepare_idea(context):
    proposal = _proposal(context)
    if proposal.status == ProposalStatus.DISMISSED:
        return pipelines.Outcome("This picture is no longer waited for.", result={})
    product = Product.objects.get(pk=context.product.pk)
    version = proposal.content.versions.get(number=proposal.base_version)
    known = strategy.knowledge(product)
    brand = known["brand"]
    voice = [("Tone", brand.get_tone_display())] if brand and brand.tone else []
    voice += [("Avoided terms", ", ".join(brand.avoided_terms))] if brand else []
    blocks = {
        "product": _plain(product.name),
        "post": _ADDRESS.sub("", telegram.read(version.body).text),
        "confirmed_facts": _lines(known["confirmed"], MAX_FACTS),
        "brand": _lines([(name, value) for name, value in voice if value], 10),
        "wish": proposal.wish,
    }
    idea = _ask(
        context,
        "idea",
        Idea,
        REASONING,
        IDEA_OUTPUT,
        blocks,
        proposal.language,
        wording=prompts,
    )
    picture = redact(_ADDRESS.sub("", _plain(idea.picture)))[:MAX_PICTURE]
    if not picture and not idea.needs_real_photo:
        raise StageError("ai_invalid_output")
    result = {
        "picture": picture,
        "words": asked_for(idea.exact_words, proposal.wish),
        "needs_photo": idea.needs_real_photo,
    }
    return pipelines.Outcome("The picture is planned.", result=result)


def draw(context):
    proposal = _proposal(context)
    idea = context.results["prepare_idea"]
    if proposal.status != ProposalStatus.PENDING or not idea:
        # Dismissed, or drawn already by an attempt that did not get to say so.
        return pipelines.Outcome("Nothing to draw.")
    if idea["needs_photo"]:
        with context.writing():
            store(proposal, ProposalStatus.NEEDS_PHOTO, notes=["image_needs_photo"])
        return pipelines.Outcome("This needs a real photo: nothing was drawn. Upload one.")
    result = ai.generate_image(
        context.call(Alias.IMAGE, max_output_tokens=IMAGE_OUTPUT),
        prompts.draw(idea["picture"], idea["words"]),
    )
    # Checked and re-encoded like an upload: only pixels are kept.
    try:
        picture = images.read(ContentFile(result.data))
    except APIError:
        raise StageError("ai_invalid_output") from None
    notes = ["image_illustration", *(["image_words"] if idea["words"] else [])]
    with files.discard_on_rollback(), context.writing():
        store(proposal, ProposalStatus.READY, notes=notes, picture=picture, run_id=context.run.pk)
    return pipelines.Outcome("A picture is proposed. The post is unchanged until you accept it.")


def _prepare(product, input):
    ContentImageProposal.objects.get(pk=input["proposal_id"], content__product=product)


def _on_start(run):
    ContentImageProposal.objects.filter(
        pk=run.input.get("proposal_id"), status=ProposalStatus.FAILED
    ).update(status=ProposalStatus.PENDING)


def _on_finish(run):
    # Still waiting when the run ends: it got no picture.
    ContentImageProposal.objects.filter(
        pk=run.input.get("proposal_id"), status=ProposalStatus.PENDING
    ).update(status=ProposalStatus.FAILED)


def _check_retry(run):
    wanted = ContentImageProposal.objects.filter(
        pk=run.input.get("proposal_id"), status=ProposalStatus.FAILED
    )
    if not wanted.exists():
        raise APIError("run_not_retryable", "This picture is no longer waited for.", 409)


pipelines.register(
    pipelines.Pipeline(
        name=selectors.DRAW,
        usage_operation="content_generation",
        stages=(
            pipelines.Stage("prepare_idea", "Plan the picture", prepare_idea),
            pipelines.Stage("draw_picture", "Draw the picture", draw),
        ),
        prompt_version=prompts.VERSION,
        approval_note="The picture is a proposal. Nothing is published.",
        aliases=(REASONING,),
        also_needs=((Alias.IMAGE, "image"),),
        job=Job.IMAGE,
        title=lambda product, input: f"Draw a picture for {product.name}",
        prepare=_prepare,
        on_start=_on_start,
        on_finish=_on_finish,
        check_retry=_check_retry,
    )
)
