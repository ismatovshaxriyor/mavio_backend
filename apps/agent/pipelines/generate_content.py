"""A new post, or a proposal for an existing one. Only drafts and proposals are written."""

import re
from copy import deepcopy

from rest_framework import status

from apps.agent import pipelines
from apps.agent.errors import StageError
from apps.agent.pipelines.generate_strategy import (
    MAX_FACTS,
    MAX_UNCONFIRMED,
    REASONING,
    REQUEST_BLOCKS,
    _ask,
    _lines,
    limitation_blocks,
    limitation_notes,
    request_notes,
    verifier,
)
from apps.agent.prompts import content as prompts
from apps.ai.models import Job
from apps.content import checks, drafts, factcheck, selectors, telegram
from apps.content.models import (
    Content,
    ContentBrief,
    ContentSuggestion,
    ContentVersion,
    SuggestionStatus,
    VersionSource,
    Writer,
)
from apps.core.choices import content_language
from apps.core.errors import APIError
from apps.core.logs import redact
from apps.products.models import Product
from apps.strategy import phrases
from apps.strategy import selectors as strategy
from apps.strategy.checks import sentences
from apps.tasks import states
from apps.tasks.models import CLOSED, Task
from apps.tracking import links as tracked

OUTPUT = 6000
# Blocks that say nothing a post may state as fact.
_NO_EVIDENCE = ("strategy", "audience", "recent_posts", "opening")
# Left to itself a model opens every post with a question. Each post is given the next of these.
_OPENINGS = (
    "a plain statement",
    "a concrete detail of the product or of its use",
    "an everyday situation that the reader knows, told in a few plain words",
    "a question",
    "what is on offer, said straight away",
)
# A quotation of several words is somebody's words; ours must not make any up.
_QUOTATION = re.compile(r"[«“\"]([^«»“”\"]{0,400})[»”\"]")
# Words that give a quotation to somebody: then even a short one is a testimonial.
_SOMEBODY_SAYS = re.compile(
    r"(?i)\b(?:deydi|deyishdi|dedi\w*|deb yoz\w+|mijoz\w*|xaridor\w*|says?|said|writes?|wrote|"
    r"customers?|clients?|говорит|говорят|сказал\w*|пишет|пишут|клиент\w*|покупател\w*|"
    r"дейди|деди|мижоз\w*)\b"
)
_ADDRESS = re.compile(r"(?i)\bhttps?://\S+|\bwww\.\S+|\bt\.me/\S+")


def _recent(product, post_id) -> str:
    """How the last posts began and ended, so that the next one does otherwise."""
    lines = []
    latest = Content.objects.filter(product=product).exclude(pk=post_id).order_by("-created_at")
    for content in latest[:8]:
        body = ContentVersion.objects.get(content=content, number=content.current_version).body
        # A bare address at the end is the product's link, not an ending.
        text = sentences(_ADDRESS.sub("", telegram.read(body).text))
        if text:
            lines.append(f"Began: {text[0][:200]}\nEnded: {text[-1][:200]}")
    return "\n".join(lines[:5])


def _blocks(product, language, extra, post_id=None) -> tuple[dict, object, dict]:
    """(what is sent, the check of figures and unconfirmed values, the knowledge)."""
    known = strategy.knowledge(product)
    brand, audience = known["brand"], known["audience"]
    voice = []
    if brand:
        voice = [("Tone", brand.get_tone_display())] if brand.tone else []
        voice += [("Preferred terms", ", ".join(brand.preferred_terms))]
        voice += [("Avoided terms", ", ".join(brand.avoided_terms))]
    version = strategy.active_version(product)
    direction = ""
    if version:
        direction = _lines(
            [
                (name, " ".join(str(v) for v in value.values() if isinstance(v, str)))
                for name in ("direction", "audience_channel")
                if (value := version.content.get(name))
            ],
            MAX_UNCONFIRMED,
        )
    blocks = {
        "product": " ".join(product.name.split()),
        "confirmed_facts": _lines(known["confirmed"], MAX_FACTS),
        "unconfirmed_facts": _lines(known["unconfirmed"], MAX_UNCONFIRMED),
        **limitation_blocks(known),
        "audience": _lines(
            [("Segment", audience.name), ("Pain points", "; ".join(audience.pain_points))]
            if audience
            else [],
            MAX_UNCONFIRMED,
        ),
        "brand": _lines([(k, v) for k, v in voice if v], MAX_UNCONFIRMED),
        "strategy": direction,
        "recent_posts": _recent(product, post_id),
        **extra,
    }
    # The strategy holds goals and targets: a direction, not something a post may state.
    trusted = {name: text for name, text in blocks.items() if name not in _NO_EVIDENCE}
    return blocks, verifier(trusted), known


def _paragraph(text, verify) -> str:
    """Without the sentences that our code can tell are not to be written."""
    text = _ADDRESS.sub("", text)
    refused = {sentence for _, sentence in checks.health_claims(text)}
    said = verify.allowed_text
    kept = []
    for sentence in sentences(text):
        attributed = bool(_SOMEBODY_SAYS.search(_QUOTATION.sub(" ", sentence)))
        quoted = [q for q in _QUOTATION.findall(sentence) if attributed or len(q.split()) >= 4]
        if sentence.strip() in refused or any(q.casefold() not in said for q in quoted):
            verify.dropped += 1
            continue
        kept.append(sentence)
    return verify.text(" ".join(" ".join(kept).split()))


def _problem(verify):
    def problem(answer):
        for name in ("headline", "paragraphs", "call_to_action"):
            values = getattr(answer, name)
            for number, value in enumerate(values if name == "paragraphs" else [values]):
                probe = verify.copy()
                if value and (_paragraph(value, probe) != " ".join(value.split())):
                    return (
                        f"{name} {number + 1}: it states a figure, a quote, a health claim or an "
                        "address that nothing confirmed supports. Write it again without it."
                    )
        return None

    return problem


def _not_done(answer, verify, blocks, language) -> list[str]:
    """What the writer says it did not do. Only the reviewer reads it. `asked` is the person's own
    wish, so it may name what a post must not say: a cure, a quotation, a figure. The reason goes
    through the filters of the post; if nothing is left of it, a plain one takes its place, so
    that no wish is dropped without a word."""
    figures = deepcopy(verify.allowed)
    figures.add(*(blocks.get(name, "") for name in REQUEST_BLOCKS))
    notes = []
    for item in answer.not_done[:3]:
        asked = redact(" ".join(_ADDRESS.sub("", item.asked).split()))
        if not asked:
            continue
        probe = verify.copy()
        probe.allowed = figures
        why = _paragraph(item.why, probe) or phrases.text(language, "not_supported")
        notes.append(phrases.text(language, "not_done", asked=asked, why=why))
    return notes


def _write(context, task, blocks, verify, known, language, product) -> tuple[str, str, list, int]:
    """(title, body, notes, sentences left out)."""
    answer = _ask(
        context,
        task,
        prompts.Draft,
        REASONING,
        OUTPUT,
        blocks,
        language,
        _problem(verify),
        wording=prompts,
    )
    headline = _paragraph(answer.headline, verify)
    paragraphs = [text for p in answer.paragraphs if (text := _paragraph(p, verify))]
    action = _paragraph(answer.call_to_action, verify) if answer.call_to_action else ""
    if not paragraphs and not headline:
        raise StageError("ai_invalid_output")
    body = telegram.write(
        headline,
        [*paragraphs, *([action] if action else [])],
        link=product.website_url,
    )
    post = telegram.read(body)
    title = " ".join(answer.title.split())[:200]
    not_done = _not_done(answer, verify, blocks, language)
    left_out = request_notes(blocks, verify, language, not_done)
    if verify.dropped:
        left_out.insert(0, phrases.text(language, "left_out"))
    flags = limitation_notes([post.text], blocks, language, known)
    notes = [*not_done, *left_out, *flags]
    return title, body, [note[:500] for note in notes], verify.dropped


# generate_content


def _brief(context) -> ContentBrief:
    return ContentBrief.objects.get(pk=context.run.input["brief_id"], product=context.product)


def _prepare(product, input):
    ContentBrief.objects.get(pk=input["brief_id"], product=product)


def _on_start(run):
    """Again after a failure: the task it writes for is in progress again."""
    brief = ContentBrief.objects.filter(pk=run.input.get("brief_id")).first()
    if brief and brief.config.get("task_id"):
        states.mavio_resumed(run.product, brief.config["task_id"])


def _check_retry(run):
    brief = ContentBrief.objects.filter(pk=run.input.get("brief_id")).first()
    task_id = brief and brief.config.get("task_id")
    if not task_id:
        return
    task = Task.objects.filter(pk=task_id, product=run.product).first()
    if task and task.status in CLOSED:
        raise APIError("task_closed", "Its task is closed.", status.HTTP_409_CONFLICT)
    newer = ContentBrief.objects.filter(
        product=run.product, config__task_id=task_id, created_at__gt=brief.created_at
    )
    if newer.exists():
        raise APIError(
            "run_not_retryable",
            "The task was started again since.",
            status.HTTP_409_CONFLICT,
        )


def _on_finish(run):
    brief = ContentBrief.objects.filter(pk=run.input.get("brief_id")).first()
    if brief and brief.config.get("task_id"):
        states.mavio_ended(run.product, brief.config["task_id"], run.status)


def prepare_draft(context):
    """An empty post first: if the writing fails, a person can write into it."""
    brief = _brief(context)
    config = brief.config

    def apply(product):
        task = Task.objects.filter(pk=config["task_id"], product=product).first()
        content = drafts.create(
            product,
            title=(config["topic"] or (task.title if task else "") or "Post")[:200],
            body="",
            language=config["language"],
            author=Writer.MAVIO,
            created_by_name=drafts.MAVIO,
            source=VersionSource.GENERATED,
            run_id=context.run.pk,
            task=task,
            plan_id=config["plan_id"],
            post_type=config["post_type"],
            pillar=config["pillar"],
        )
        ContentBrief.objects.filter(pk=brief.pk).update(content=content)
        return f"Draft CNT-{content.number} is ready to be written."

    return pipelines.Outcome(result={}, apply=apply)


def write_draft(context):
    brief = _brief(context)
    config = brief.config
    product = Product.objects.get(pk=context.product.pk)
    language = config["language"]
    task = Task.objects.filter(pk=config["task_id"], product=product).first()
    focus = [config["topic"], config["objective"]]
    if task:
        focus += [task.title, task.description, task.expected_output]
    blocks, verify, known = _blocks(
        product,
        language,
        {
            "kind": f"Post type: {config['post_type']}\nContent pillar: {config['pillar']}",
            "focus": "\n".join(filter(None, focus)),
            "instructions": config["instructions"],
            "opening": _OPENINGS[brief.content.number % len(_OPENINGS)],
        },
        brief.content_id,
    )
    title, body, notes, dropped = _write(context, "draft", blocks, verify, known, language, product)

    def apply(product):
        content = _brief(context).content
        content.refresh_from_db()
        previous = content.versions.select_related("image").get(number=content.current_version)
        # Here, under the lock: making a link writes. The approver sees what it became.
        linked = tracked.apply(product, body, content=content, name=drafts.MAVIO)
        if previous.number == 1 and not previous.body:
            written = drafts.add(
                content,
                previous,
                author=Writer.MAVIO,
                created_by_name=drafts.MAVIO,
                source=VersionSource.GENERATED,
                run_id=context.run.pk,
                title=title,
                body=linked,
                notes=notes,
            )
            # Judged in the background: the run neither waits for it nor fails with it.
            factcheck.request(written, factcheck.planned(content), context.run.requested_by)
            summary = f"CNT-{content.number} is written. It is a draft for your review."
        else:
            # A person wrote into it meanwhile: theirs stays, ours is offered beside it.
            ContentSuggestion.objects.create(
                content=content,
                base_version=previous.number,
                instructions="Generated draft",
                status=SuggestionStatus.READY,
                title=title,
                body=linked,
                notes=notes,
                run_id=context.run.pk,
            )
            summary = f"CNT-{content.number} was edited meanwhile: the draft is a suggestion."
        if dropped:
            summary += f" Unsupported statements left out: {dropped}."
        return summary

    return pipelines.Outcome(apply=apply)


# revise_content


def _suggestion(context) -> ContentSuggestion:
    return ContentSuggestion.objects.select_related("content").get(
        pk=context.run.input["suggestion_id"], content__product=context.product
    )


def _prepare_revision(product, input):
    ContentSuggestion.objects.get(pk=input["suggestion_id"], content__product=product)


def revise(context):
    suggestion = _suggestion(context)
    content = suggestion.content
    if suggestion.status == SuggestionStatus.DISCARDED:
        return pipelines.Outcome("This proposal is no longer waited for.")
    version = ContentVersion.objects.get(content=content, number=suggestion.base_version)
    product = Product.objects.get(pk=context.product.pk)
    language = content_language(product.workspace, version.language)
    blocks, verify, known = _blocks(
        product,
        language,
        {
            "current_post": telegram.read(version.body).text,
            "revision_request": suggestion.instructions,
        },
        content.pk,
    )
    # The text being revised is no evidence for itself.
    verify = verifier(
        {name: text for name, text in blocks.items() if name not in (*_NO_EVIDENCE, "current_post")}
    )
    title, body, notes, dropped = _write(
        context, "revise", blocks, verify, known, language, product
    )

    def apply(product):
        ContentSuggestion.objects.filter(pk=suggestion.pk, status=SuggestionStatus.PENDING).update(
            status=SuggestionStatus.READY, title=title, body=body, notes=notes
        )
        summary = "A proposal is ready. The post is unchanged until you accept it."
        if dropped:
            summary += f" Unsupported statements left out: {dropped}."
        return summary

    return pipelines.Outcome(apply=apply)


pipelines.register(
    pipelines.Pipeline(
        name=selectors.GENERATE,
        usage_operation="content_generation",
        stages=(
            pipelines.Stage("prepare_draft", "Prepare the draft", prepare_draft),
            pipelines.Stage("write_draft", "Write the post", write_draft),
        ),
        prompt_version=prompts.VERSION,
        approval_note="The post is a draft for your review. Nothing is published.",
        aliases=(REASONING,),
        job=Job.WRITING,
        title=lambda product, input: f"Write a post for {product.name}",
        prepare=_prepare,
        on_start=_on_start,
        on_finish=_on_finish,
        check_retry=_check_retry,
    )
)
pipelines.register(
    pipelines.Pipeline(
        name=selectors.REVISE,
        usage_operation="content_generation",
        stages=(pipelines.Stage("revise_post", "Revise the post", revise),),
        prompt_version=prompts.VERSION,
        approval_note="The proposal changes nothing until you accept it.",
        aliases=(REASONING,),
        job=Job.REVISING,
        title=lambda product, input: f"Revise a post of {product.name}",
        prepare=_prepare_revision,
    )
)
