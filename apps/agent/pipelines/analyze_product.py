"""Website and source analysis (screens 16, 17 and 176).

Everything proposed rests on a quote that our code finds in the text of the named source, and
is written only with the last stage, so a run that stops before it changes nothing and a retried
one duplicates nothing.
"""

import re
import unicodedata

from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.agent import pipelines
from apps.agent.errors import StageError, message
from apps.agent.lifecycle import state_of
from apps.agent.prompts import analyze_product as prompts
from apps.ai import client as ai
from apps.ai.types import UserMessage
from apps.audit.models import Action, ActorType
from apps.audit.services import record
from apps.core import safe_http
from apps.core.choices import Language
from apps.core.errors import APIError
from apps.intelligence import services as intelligence
from apps.intelligence import sync
from apps.intelligence.models import (
    Audience,
    AudienceKind,
    Competitor,
    FactKey,
    KnowledgeSource,
    Origin,
    ReviewStatus,
    SourceStatus,
    SourceType,
)
from apps.products.models import Onboarding, OnboardingMode

NAME = "analyze_product"
# Text sent to a model, in characters: about 12,000 tokens. Shared between pages.
MAX_TEXT = 40_000
# Of a page's address as sent; it only tells the model what kind of page it reads.
MAX_ADDRESS = 100
MIN_QUOTE = 10
MAX_QUOTE = 300
FAST, REASONING = "fast-extract", "reasoning-standard"
# Output limits, thinking included. Each is reserved in full before its call.
FAST_OUTPUT, REASONING_OUTPUT = 8000, 10_000
_READ = (SourceStatus.READY, SourceStatus.PARTIAL)
_WEB = (SourceType.WEBSITE, SourceType.PAGE)


def _title(product, input) -> str:
    if input.get("source_id"):
        return f"Analyze a source of {product.name}"
    return f"Analyze {product.name}"


def _usable(product):
    return KnowledgeSource.objects.filter(product=product, status__in=_READ).exclude(text="")


def _prepare(product, input):
    if source_id := input.get("source_id"):
        source = KnowledgeSource.objects.filter(pk=source_id, product=product).first()
        if source is None:
            raise ValidationError({"source_id": ["Unknown source."]})
        if source.status not in _READ or not source.text:
            raise APIError(
                "source_not_ready",
                "This source has no text that was read successfully.",
                status.HTTP_409_CONFLICT,
            )
    elif not product.website_url and not _usable(product).exists():
        raise APIError(
            "nothing_to_analyze",
            "Add a website or a source to the product first.",
            status.HTTP_409_CONFLICT,
        )


def _onboarding(run, *, step_from, step_to):
    Onboarding.objects.filter(
        product=run.product_id, completed_at=None, current_step__in=step_from
    ).update(current_step=step_to, updated_at=timezone.now())


def _on_start(run):
    if run.trigger == "onboarding":
        Onboarding.objects.filter(product=run.product_id).update(mode=OnboardingMode.WEBSITE)
        _onboarding(run, step_from=[1], step_to=2)


def _on_finish(run):
    if run.trigger == "onboarding" and run.status in ("completed", "partial"):
        _onboarding(run, step_from=[1, 2], step_to=3)


# Stage 1


def _website_source(context, url) -> tuple[KnowledgeSource, str] | None:
    """The product's website as a source, marked as being read."""
    with context.writing() as product:
        source = KnowledgeSource.objects.filter(
            product=product, type=SourceType.WEBSITE, url=url
        ).first()
        is_new = source is None
        if is_new:
            if KnowledgeSource.objects.filter(product=product).count() >= intelligence.MAX_SOURCES:
                return None
            label = url.partition("://")[2].rstrip("/")[:200]
            source = KnowledgeSource(product=product, type=SourceType.WEBSITE, url=url, label=label)
        intelligence.begin_sync(source)
        source.save()
        if is_new:
            record(
                product.workspace,
                Action.SOURCE_ADDED,
                actor_type=ActorType.AGENT,
                target=source,
                target_label=source.label,
                summary=f"Added a website source to {product.name}",
                metadata={"type": source.type},
                product=product,
            )
    return source, str(source.sync_id)


def _warning(source, code, url="") -> dict:
    return {
        "source_id": str(source.pk) if source else None,
        "url": url or None,
        "code": code,
        "message": message(code),
    }


def _read_website(context) -> list[dict]:
    """Read the website again with the source sync; returns what could not be read."""
    try:
        url = safe_http.parse_url(context.product.website_url).url
    except safe_http.FetchError as error:
        return [_warning(None, error.code, context.product.website_url)]
    attempt = _website_source(context, url)
    if attempt is None:
        return [_warning(None, "source_limit_reached", url)]
    source, sync_id = attempt
    result = sync.read_safely(source.pk, source.type, source.url, "")
    intelligence.apply_sync(source.pk, sync_id, result)
    return []


def _gaps(source) -> list[dict]:
    failed = [page for page in source.pages if page["status"] == "failed"]
    if failed:
        return [_warning(source, page["error_code"], page["url"]) for page in failed]
    if source.status == SourceStatus.PROCESSING:
        return [_warning(source, "sync_in_progress", source.url)]
    if source.status == SourceStatus.FAILED:
        return [_warning(source, source.error_code, source.url)]
    return []


def read_pages(context):
    source_id = context.run.input.get("source_id")
    warnings = []
    if source_id:
        sources = list(_usable(context.product).filter(pk=source_id))
    else:
        if context.product.website_url:
            warnings += _read_website(context)
        every = KnowledgeSource.objects.filter(product=context.product).order_by("created_at")
        sources = []
        for source in every:
            warnings += _gaps(source)
            if source.status in _READ and source.text:
                sources.append(source)
    if source_id:
        for source in sources:
            warnings += _gaps(source)
    if not sources:
        code = warnings[0]["code"] if warnings else "no_text"
        raise StageError(code, warnings=warnings)
    # The website first: it says most about the product.
    sources.sort(key=lambda source: source.type != SourceType.WEBSITE)
    pages = sum(len(_pages(source)) for source in sources)
    summary = f"Read {pages} page(s) from {len(sources)} source(s)."
    unread = len(warnings)
    if unread:
        summary += f" {unread} could not be read."
    return pipelines.Outcome(
        summary, {"source_ids": [str(source.pk) for source in sources]}, warnings=warnings
    )


# Text and quotes


def _pages(source) -> list[tuple[str, str]]:
    """(address, text) of each page. A web source's text is its pages, each after its address."""
    if source.type not in _WEB:
        return [("", source.text)]
    pages = []
    for block in source.text.split("\n\n"):
        url, _, text = block.partition("\n")
        pages.append((url, text))
    return pages


def _sources(context) -> list[KnowledgeSource]:
    """The sources of stage 1 that still exist, in its order."""
    ids = context.results["read_pages"]["source_ids"]
    found = {
        str(source.pk): source
        for source in KnowledgeSource.objects.filter(product=context.product, pk__in=ids)
        if source.text
    }
    sources = [found[pk] for pk in ids if pk in found]
    if not sources:
        raise StageError("no_text")
    return sources


def _shares(lengths, budget) -> list[int]:
    """Equal shares of `budget`; what a short page does not use goes to the longer ones. No page
    with text gets nothing while there are at least as many characters as pages."""
    shares = [0] * len(lengths)
    shortest_first = sorted(range(len(lengths)), key=lengths.__getitem__)
    for left, index in zip(range(len(lengths), 0, -1), shortest_first, strict=True):
        shares[index] = min(lengths[index], budget // left)
        budget -= shares[index]
    return shares


def _excerpts(sources) -> list[str]:
    """What is sent, at most MAX_TEXT characters. Every page gets a share, so a long one cannot
    push out pricing, and the website at least half of the room if it has that much text."""
    pages = [
        (number, source.type == SourceType.WEBSITE, url[:MAX_ADDRESS], text)
        for number, source in enumerate(sources)
        for url, text in _pages(source)
    ]
    # The address line and the separators count too.
    room = MAX_TEXT - sum(len(url) + 3 for _, _, url, _ in pages)
    lengths = [len(text) for *_, text in pages]
    shares = _shares(lengths, room)
    website = [index for index, page in enumerate(pages) if page[1]]
    floor = min(sum(lengths[i] for i in website), room // 2)
    if sum(shares[i] for i in website) < floor:
        others = [index for index, page in enumerate(pages) if not page[1]]
        for group, budget in ((website, floor), (others, room - floor)):
            for index, share in zip(
                group, _shares([lengths[i] for i in group], budget), strict=True
            ):
                shares[index] = share
    blocks = [[] for _ in sources]
    for (number, _, url, text), share in zip(pages, shares, strict=True):
        blocks[number].append(f"{url}\n{text[:share]}".strip())
    return ["\n\n".join(block) for block in blocks]


# What models change when they copy a passage. NFKC leaves all of these as they are.
_TYPOGRAPHY = str.maketrans(
    {
        **dict.fromkeys("\u2018\u2019\u201a\u201b\u02bc\u2032", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033", '"'),
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"),
        # Invisible: soft hyphen, zero-width space and joiners, word joiner, byte order mark.
        **dict.fromkeys("\u00ad\u200b\u200c\u200d\u2060\ufeff", None),
    }
)


def _flat(text: str) -> str:
    """For comparing only: what is stored stays as it was."""
    text = unicodedata.normalize("NFKC", text).translate(_TYPOGRAPHY)
    return " ".join(text.split()).casefold()


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3})", "", _flat(text))))


class _Checker:
    """Accepts an item only if its quote is in the text of the source it names."""

    def __init__(self, sources):
        self.sources = sources
        self.pages = [[(url, _flat(text)) for url, text in _pages(s)] for s in sources]
        self.dropped = 0

    def check(self, value: str, number: int, quote: str, *, contains_value=False) -> dict | None:
        value = " ".join(value.replace("\x00", "").split())[:300]
        quote = " ".join(quote.split())
        wanted = _flat(quote)
        found = None
        # The shortest quote counts what can be seen.
        long_enough = len(wanted) >= MIN_QUOTE and len(quote) <= MAX_QUOTE
        if value and long_enough and 1 <= number <= len(self.sources):
            found = next((url for url, text in self.pages[number - 1] if wanted in text), None)
        if found is not None:
            source = self.sources[number - 1]
            # A figure that is nowhere in the source was made up, however good the quote.
            if _numbers(value) <= _numbers(source.text) and (
                not contains_value or _flat(value) in wanted
            ):
                return {
                    "value": value,
                    "source_id": str(source.pk),
                    "quote": quote,
                    "evidence_url": found[:2000],
                }
        self.dropped += 1
        return None

    def items(self, items, limit, **kwargs) -> list[dict]:
        checked = (self.check(i.value, i.source, i.quote, **kwargs) for i in items[: limit * 2])
        return [item for item in checked if item][:limit]

    def one(self, item) -> list[dict]:
        return self.items([item] if item else [], 1)


def _ask(context, task, schema, alias, max_output_tokens):
    """One paid request. The model gets no tool and its answer is only data."""
    sources = _sources(context)
    state = state_of(context.product)
    language = state.content_language or context.product.workspace.default_language
    result = ai.generate_structured(
        context.call(alias, max_output_tokens=max_output_tokens),
        schema,
        [UserMessage(prompts.user(context.product.name, _excerpts(sources)))],
        system=prompts.system(task, Language(language).label),
    )
    return result.data, _Checker(sources)


def _found(checker, items: dict, noun: str) -> pipelines.Outcome:
    count = sum(len(values) for values in items.values())
    summary = f"{noun} found: {count}."
    if checker.dropped:
        summary += f" {checker.dropped} could not be verified in the text and were left out."
    return pipelines.Outcome(summary, items)


# Stages 2 to 4


def extract_information(context):
    data, checker = _ask(context, "information", prompts.Information, FAST, FAST_OUTPUT)
    return _found(
        checker,
        {
            FactKey.PRODUCT_SUMMARY: checker.one(data.summary),
            FactKey.CATEGORY: checker.one(data.category),
            FactKey.PRICING: checker.items(data.pricing, 10),
            "competitors": checker.items(data.competitors, 10, contains_value=True),
        },
        "Details",
    )


def identify_features(context):
    data, checker = _ask(context, "features", prompts.Features, FAST, FAST_OUTPUT)
    return _found(
        checker,
        {
            FactKey.KEY_FEATURES: checker.items(data.features, 12),
            FactKey.DIFFERENTIATORS: checker.items(data.differentiators, 4),
            FactKey.VALUE_PROPOSITION: checker.one(data.value_proposition),
        },
        "Features and benefits",
    )


def _phrases(values) -> list[str]:
    cleaned = (" ".join(value.replace("\x00", "").split())[:300] for value in values)
    return [value for value in cleaned if value][:5]


def identify_audience(context):
    data, checker = _ask(context, "audience", prompts.Audiences, REASONING, REASONING_OUTPUT)
    segments = []
    for segment in data.segments[:3]:
        # The name is the suggestion itself; only its figures have to be in the source.
        item = checker.check(segment.name, segment.source, segment.quote)
        if item:
            segments.append(
                {
                    "name": item["value"][:200],
                    "pain_points": _phrases(segment.pain_points),
                    "desired_outcomes": _phrases(segment.desired_outcomes),
                    "buying_triggers": _phrases(segment.buying_triggers),
                }
            )
    return _found(checker, {"segments": segments}, "Possible customer segments")


# Stage 5

# Values put together by judgement; the others are taken from the text.
_JUDGED = (FactKey.VALUE_PROPOSITION, FactKey.DIFFERENTIATORS)


def _write_facts(product, found) -> int:
    existing = {
        str(source.pk): source for source in KnowledgeSource.objects.filter(product=product)
    }
    written = 0
    for key in FactKey:
        items = [item for item in found.get(key, []) if item["source_id"] in existing]
        if not items:
            continue
        if key == FactKey.KEY_FEATURES:
            value = [item["value"] for item in items]
        elif key in (FactKey.PRICING, FactKey.DIFFERENTIATORS):
            value = "; ".join(item["value"] for item in items)
        else:
            value = items[0]["value"]
        first = items[0]
        try:
            fact = intelligence.propose_fact(
                product,
                key,
                value,
                Origin.AI if key in _JUDGED else Origin.SOURCE,
                existing[first["source_id"]],
                first["evidence_url"],
                evidence_quote=first["quote"],
            )
        except (ValidationError, APIError, Http404):
            continue  # too long for a fact, or the product has no room for one
        written += fact is not None
    return written


def _write_competitors(product, items) -> int:
    known = {name.casefold() for name in product.competitors.values_list("name", flat=True)}
    added = 0
    for item in items:
        name = item["value"][:150]
        if (
            name.casefold() in known
            or name.casefold() == product.name.casefold()
            or len(known) >= intelligence.MAX_COMPETITORS
            or intelligence.is_dismissed(product, "competitor", name)
        ):
            continue
        Competitor.objects.create(product=product, name=name, origin=Origin.AI)
        known.add(name.casefold())
        added += 1
    return added


def _write_audiences(product, segments, *, replace) -> int:
    """Suggestions are unconfirmed AI segments. A full analysis replaces the earlier ones that
    nobody has accepted; what a person entered or accepted stays."""
    segments = [
        s for s in segments if not intelligence.is_dismissed(product, "audience", s["name"])
    ]
    if not segments:
        return 0
    audiences = Audience.objects.filter(product=product)
    if replace:
        audiences.filter(origin=Origin.AI, status=ReviewStatus.NEEDS_REVIEW).delete()
    names = {name.casefold() for name in audiences.values_list("name", flat=True)}
    primary = audiences.filter(kind=AudienceKind.PRIMARY).exists()
    count, added = audiences.count(), 0
    for segment in segments:
        if segment["name"].casefold() in names or count >= intelligence.MAX_AUDIENCES:
            continue
        Audience.objects.create(
            product=product,
            kind=AudienceKind.SECONDARY if primary else AudienceKind.PRIMARY,
            origin=Origin.AI,
            status=ReviewStatus.NEEDS_REVIEW,
            **segment,
        )
        names.add(segment["name"].casefold())
        primary, count, added = True, count + 1, added + 1
    return added


def organise_knowledge(context):
    found = {
        **context.results["extract_information"],
        **context.results["identify_features"],
    }
    segments = context.results["identify_audience"]["segments"]
    single = bool(context.run.input.get("source_id"))

    def apply(product):
        facts = _write_facts(product, found)
        competitors = _write_competitors(product, found.get("competitors", []))
        audiences = _write_audiences(product, segments, replace=not single)
        return (
            f"Ready for review. Facts: {facts}, audience suggestions: {audiences}, "
            f"competitors: {competitors}."
        )

    return pipelines.Outcome(apply=apply)


pipelines.register(
    pipelines.Pipeline(
        name=NAME,
        usage_operation="product_analysis",
        stages=(
            pipelines.Stage("read_pages", "Discover and read pages", read_pages),
            pipelines.Stage(
                "extract_information", "Extract product information", extract_information
            ),
            pipelines.Stage(
                "identify_features", "Identify features and benefits", identify_features
            ),
            pipelines.Stage(
                "identify_audience", "Identify potential customer segments", identify_audience
            ),
            pipelines.Stage("organise_knowledge", "Organize product knowledge", organise_knowledge),
        ),
        prompt_version=prompts.VERSION,
        approval_note="Everything proposed waits for your review. Nothing is published.",
        aliases=(FAST, REASONING),
        title=_title,
        prepare=_prepare,
        on_start=_on_start,
        on_finish=_on_finish,
    )
)
