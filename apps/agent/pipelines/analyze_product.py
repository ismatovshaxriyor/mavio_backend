"""Website and source analysis (screens 16, 17 and 176).

Everything proposed rests on a quote that our code finds in the text of the named source, and
is written only with the last stage, so a run that stops before it changes nothing and a retried
one duplicates nothing.
"""

import re

from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.agent import pipelines
from apps.agent.errors import StageError, message
from apps.agent.lifecycle import state_of
from apps.agent.prompts import analyze_product as prompts
from apps.ai import client as ai
from apps.ai.models import Job
from apps.ai.types import UserMessage
from apps.audit.models import Action, ActorType
from apps.audit.services import record
from apps.core import safe_http
from apps.core.choices import content_language, language_name
from apps.core.errors import APIError
from apps.core.text import Figures, flat, to_latin
from apps.intelligence import services as intelligence
from apps.intelligence import sync
from apps.intelligence.models import (
    Audience,
    AudienceKind,
    Competitor,
    Fact,
    FactKey,
    KnowledgeSource,
    Origin,
    ReviewStatus,
    SourceStatus,
    SourceType,
)
from apps.intelligence.values import LIST_KEYS, MAX_ITEMS, has_bare_amount, new_items
from apps.products.models import Onboarding, OnboardingMode
from apps.strategy.checks import sentences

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
# Phrases by which a text says of itself that it is not to be published. The prompt says so too;
# this holds where a model does not listen. A word that describes a product or names a policy
# ("confidentiality", "maxfiylik") is no mark.
_MARK = re.compile(
    r"\b(?:not for publication|do not publish(?! your| their)|internal use only|"
    r"не для публикации|не публиковать|для внутреннего использования|"
    r"для служебного пользования|nashr uchun emas|e'lon qilish uchun emas|e'lon qilinmasin|"
    r"chop etilmasin|ichki foydalanish uchun|ichki ma'lumot)\b|\[internal\]"
)
# The words that mark only as a label at the start of a line.
_LABEL = re.compile(
    r"^\W{0,5}(?:(?i:confidential|конфиденциально|maxfiy)\s{0,3}:"
    r"|(?:CONFIDENTIAL|КОНФИДЕНЦИАЛЬНО|MAXFIY)\b)"
)
# A first line that is a mark and little else is a heading: it speaks for the whole page.
_HEADING_LENGTH, _HEADING_WORDS = 80, 3
# A sentence that names a sum which is not the product's price.
_NOT_A_PRICE = re.compile(r"deliver|shipping|yetkaz|доставк|orders? (?:over|above|from)\b")
_INCLUDED = re.compile(r"includ|bilan|включ|вместе")
# Bounded on purpose: a source can hold very long runs of digits.
_PRICE = re.compile(
    r"(?:[$€]\s?\d(?:[ ,.]?\d){0,14}|(?<!\d)\d(?:[ ,.]?\d){0,14}(?:\s?(?:ming|mln|тыс\.?|k))?"
    r"\s?(?:so'm|сум|сўм|uzs|usd|\$|€|руб|dollars?))",
    re.IGNORECASE,
)
# A phone number as written in Uzbekistan; no price is grouped like this.
_PHONE = re.compile(r"\+998[\d ()-]{9,14}|(?<!\d)\d{2}[ -]\d{3}[ -]\d{2}[ -]\d{2}(?!\d)")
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


def _is_marked(line: str) -> bool:
    return bool(_LABEL.search(line.strip()) or _MARK.search(flat(line)))


def _is_heading(line: str) -> bool:
    line = line.strip()
    if len(line) > _HEADING_LENGTH or not _is_marked(line) or any(c.isdigit() for c in line):
        return False
    if line.partition(":")[2].strip():
        return False  # "Confidential: ..." with something said after it
    rest = _MARK.sub(" ", flat(_LABEL.sub(" ", line)))
    return len(re.findall(r"\w+", rest)) <= _HEADING_WORDS


class _Checker:
    """Accepts an item only if its quote is in the text of the source it names."""

    def __init__(self, sources, language="", name=""):
        # The digits of the product's own name ("Choyxona 24") claim nothing.
        self.name = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE) if name else None
        # An Uzbek value is written in Latin letters; its quote stays as the source has it.
        self.uzbek = language == "uz"
        self.sources = sources
        self.pages = [[(url, flat(text)) for url, text in _pages(s)] for s in sources]
        self.figures = [Figures(source.text) for source in sources]
        self.private = [[self._private(text) for _, text in _pages(s)] for s in sources]
        self.withheld = 0  # left out because the text is marked
        self.dropped = 0
        self.key = ""  # the fact that is being checked
        self.left_out = set()  # the facts that lost something

    def of(self, key) -> "_Checker":
        self.key = str(key)
        return self

    def _lose(self):
        self.left_out.add(self.key)

    @staticmethod
    def _private(text) -> list[tuple[int, int]]:
        """Where the flattened text of a page is not for publication."""
        lines = [line for line in text.split("\n") if line.strip()]
        if not lines:
            return []
        whole = flat(text)
        if _is_heading(lines[0]):
            return [(0, len(whole))]
        blocks = re.split(r"\n[ \t\r]*\n", text)
        # Without blank lines a mark reaches its own line only, never the whole text.
        units = lines if len(blocks) == 1 else blocks
        spans, at = [], 0
        for unit in units:
            part = flat(unit)
            start = whole.find(part, at)
            at = start + len(part)
            if any(map(_is_marked, unit.split("\n"))):
                spans.append((start, at))
        return spans

    def public(self, wanted: str, number: int) -> bool:
        """Whether no part of the quote lies in a marked place."""
        for (_, page), spans in zip(self.pages[number - 1], self.private[number - 1], strict=True):
            start = page.find(wanted)
            if start >= 0:
                return all(start >= end or start + len(wanted) <= begin for begin, end in spans)
        return True

    def _covers(self, value: str, number: int) -> bool:
        spoken = self.name.sub(" ", value) if self.name else value
        return self.figures[number - 1].covers(spoken)

    def _supported(self, value: str, number: int) -> str:
        """The value if the source's figures bear it out. Of a list of prices the sound parts
        are kept; a part of any other text could say something else than the whole."""
        if _PHONE.search(value):
            value = ""
        elif self._covers(value, number):
            return value
        parts = [part.strip() for part in value.split(";")] if self.key == FactKey.PRICING else []
        kept = [p for p in parts if p and self._covers(p, number)]
        if len(parts) > 1 and kept:
            self._lose()
            self.dropped += 1
            return "; ".join(kept)
        return ""

    def check(self, value: str, number: int, quote: str, *, contains_value=False) -> dict | None:
        value = " ".join(value.replace("\x00", "").split())[:300]
        quote = " ".join(quote.split())
        wanted = flat(quote)
        found = None
        # The shortest quote counts what can be seen.
        long_enough = len(wanted) >= MIN_QUOTE and len(quote) <= MAX_QUOTE
        if value and long_enough and 1 <= number <= len(self.sources):
            found = next((url for url, text in self.pages[number - 1] if wanted in text), None)
        if found is not None and not self.public(wanted, number):
            self.withheld += 1
            self._lose()
            return None
        if found is not None:
            source = self.sources[number - 1]
            # A figure that is nowhere in the source was made up, however good the quote.
            value = self._supported(value, number)
            if value and (not contains_value or flat(value) in wanted):
                return {
                    "value": to_latin(value) if self.uzbek and not contains_value else value,
                    "source_id": str(source.pk),
                    "quote": quote,
                    "evidence_url": found[:2000],
                }
        self.dropped += 1
        self._lose()
        return None

    def phrases(self, values, number: int) -> list[str]:
        """Short phrases without a quote of their own; their figures must be in the source."""
        found = _phrases(values)
        kept = [v for v in found if self._covers(v, number) and not _PHONE.search(v)]
        self.dropped += len(found) - len(kept)
        if len(kept) < len(found):
            self._lose()
        return [to_latin(value) for value in kept] if self.uzbek else kept

    def items(self, items, limit, **kwargs) -> list[dict]:
        checked = (self.check(i.value, i.source, i.quote, **kwargs) for i in items[: limit * 2])
        return [item for item in checked if item][:limit]

    def one(self, item) -> list[dict]:
        return self.items([item] if item else [], 1)


def _ask(context, task, schema, alias, max_output_tokens):
    """One paid request. The model gets no tool and its answer is only data."""
    sources = _sources(context)
    state = state_of(context.product)
    language = content_language(context.product.workspace, state.content_language)
    result = ai.generate_structured(
        context.call(alias, max_output_tokens=max_output_tokens),
        schema,
        [UserMessage(prompts.user(context.product.name, _excerpts(sources)))],
        system=prompts.system(task, language_name(language)),
    )
    return result.data, _Checker(sources, language, context.product.name)


def _found(checker, items: dict, noun: str) -> pipelines.Outcome:
    count = sum(len(values) for values in items.values())
    summary = f"{noun} found: {count}."
    if checker.dropped:
        summary += f" {checker.dropped} could not be verified in the text and were left out."
    if checker.withheld:
        summary += f" {checker.withheld} left out: the text is marked as not for publication."
    amounts = [
        str(key)
        for key in (FactKey.PRICING,)
        if any(has_bare_amount(i["value"]) for i in items.get(key, []))
    ]
    flags = {"left_out": sorted(checker.left_out), "check_amounts": amounts}
    return pipelines.Outcome(summary, items, flags=flags)


# Stages 2 to 4


def _priced(checker, item):
    """A disputed price has to be visible in its own quote."""
    result = checker.check(item.value, item.source, item.quote)
    if result and not Figures(result["quote"]).covers(result["value"]):
        checker.dropped += 1
        checker._lose()
        return None
    return result


def _distinct(values) -> list[str]:
    """Each thing once: a value that only says again how a fuller one begins is left out."""
    kept = list(dict.fromkeys(value.rstrip(" .;") for value in values))
    plain = {value: flat(value) for value in kept}

    def repeats(value) -> bool:
        start = plain[value]
        return any(
            other != value
            and (plain[other] == start and kept.index(other) < kept.index(value))
            # More words after it, not more digits: "240" is not "240 000".
            or re.match(rf"{re.escape(start)}(?=\W)(?!\W?\d)", plain[other]) is not None
            for other in kept
        )

    return [value for value in kept if not repeats(value)]


def _joined(items) -> str:
    return "; ".join(_distinct(item["value"] for item in items))


def _disagreements(checker, reported, items) -> list[dict]:
    """What the model says the sources disagree on, each side verified. `items` is changed so
    that it holds the chosen values only; returns what the other source says instead. That is
    never completed with values of other sources: accepting it must not make a list that no
    source states."""
    others = []
    for entry in reported[:5]:
        key = FactKey(entry.key)
        checker.of(key)
        verify = (
            _priced if key == FactKey.PRICING else lambda c, i: c.check(i.value, i.source, i.quote)
        )
        chosen, other = verify(checker, entry.chosen), verify(checker, entry.other)
        if not chosen or not other or flat(chosen["value"]) == flat(other["value"]):
            continue
        sides = (flat(other["value"]), flat(chosen["value"]))
        kept = [item for item in items[key] if flat(item["value"]) not in sides]
        # One text that corrects itself disagrees with nobody: the newer value stands.
        if (other["source_id"], other["evidence_url"]) == (
            chosen["source_id"],
            chosen["evidence_url"],
        ):
            items[key] = [chosen, *(kept if key == FactKey.PRICING else [])]
            continue
        # What else the other source itself states, unless the chosen value is from it too:
        # then it may be the old part of one text.
        same = [i for i in kept if i["source_id"] == other["source_id"]]
        if key != FactKey.PRICING:
            kept = same = []
        elif other["source_id"] == chosen["source_id"]:
            same = []
        # The chosen one first: the fact shows the quote of its first item.
        items[key] = [chosen, *kept]
        others.append({**other, "key": key, "value": _joined([other, *same])})
    return others


def _split_delivery(items) -> list[dict]:
    """Delivery terms are no price of the product: taken out of pricing and returned."""
    terms = [
        item
        for item in items[FactKey.PRICING]
        if _NOT_A_PRICE.search(flat(item["value"])) and not _INCLUDED.search(flat(item["value"]))
    ]
    items[FactKey.PRICING] = [item for item in items[FactKey.PRICING] if item not in terms]
    return terms


def _unreported_price(checker, items, rivals) -> list[dict]:
    """Another source names a price that is not among those reported. It is shown as it stands;
    our code cannot tell which of the two is right."""
    reported = items[FactKey.PRICING]
    if not reported:
        return []
    known = Figures(*(item["value"] for item in reported))
    used = {item["source_id"] for item in reported}
    rivals = [flat(name) for name in [*rivals, *(i["value"] for i in items["competitors"])]]
    for number, source in enumerate(checker.sources, start=1):
        if str(source.pk) in used:
            continue
        for _, text in _pages(source):
            for sentence in sentences(text):
                words = flat(sentence)
                price = _PRICE.search(words)
                if price is None or known.covers(price[0]) or _NOT_A_PRICE.search(words):
                    continue
                if any(name in words for name in rivals):
                    continue
                found = checker.check(sentence[:300], number, sentence[:300])
                if found:
                    return [{**found, "key": FactKey.PRICING}]
    return []


def extract_information(context):
    data, checker = _ask(context, "information", prompts.Information, FAST, FAST_OUTPUT)
    items = {
        FactKey.PRODUCT_SUMMARY: checker.of(FactKey.PRODUCT_SUMMARY).one(data.summary),
        FactKey.CATEGORY: checker.of(FactKey.CATEGORY).one(data.category),
        FactKey.PRICING: checker.of(FactKey.PRICING).items(data.pricing, 10),
        "competitors": checker.of("competitors").items(data.competitors, 10, contains_value=True),
    }
    terms = _split_delivery(items)
    others = _disagreements(checker, data.disagreements, items)
    if not any(other["key"] == FactKey.PRICING for other in others):
        rivals = context.product.competitors.values_list("name", flat=True)
        others += _unreported_price(checker, items, list(rivals))
    outcome = _found(checker, items, "Details")
    outcome.result |= {"alternatives": others, "delivery_terms": terms}
    return outcome


def identify_features(context):
    data, checker = _ask(context, "features", prompts.Features, FAST, FAST_OUTPUT)
    return _found(
        checker,
        {
            FactKey.KEY_FEATURES: checker.of(FactKey.KEY_FEATURES).items(data.features, 12),
            FactKey.LIMITATIONS: checker.of(FactKey.LIMITATIONS).items(data.limitations, 12),
            FactKey.DIFFERENTIATORS: checker.of(FactKey.DIFFERENTIATORS).items(
                data.differentiators, 4
            ),
            FactKey.VALUE_PROPOSITION: checker.of(FactKey.VALUE_PROPOSITION).one(
                data.value_proposition
            ),
        },
        "Features and benefits",
    )


def _phrases(values) -> list[str]:
    cleaned = (" ".join(value.replace("\x00", "").split())[:300] for value in values)
    return [value for value in cleaned if value][:5]


def identify_audience(context):
    data, checker = _ask(context, "audience", prompts.Audiences, REASONING, REASONING_OUTPUT)
    segments = []
    checker.of("segments")
    for segment in data.segments[:3]:
        # The name is the suggestion itself; only its figures have to be in the source.
        item = checker.check(segment.name, segment.source, segment.quote)
        if item:
            segments.append(
                {
                    "name": item["value"][:200],
                    "pain_points": checker.phrases(segment.pain_points, segment.source),
                    "desired_outcomes": checker.phrases(segment.desired_outcomes, segment.source),
                    "buying_triggers": checker.phrases(segment.buying_triggers, segment.source),
                }
            )
    return _found(checker, {"segments": segments}, "Possible customer segments")


# Stage 5

# Values put together by judgement; the others are taken from the text.
_JUDGED = (FactKey.VALUE_PROPOSITION, FactKey.DIFFERENTIATORS)


def _write_facts(product, found, *, single) -> tuple[int, int]:
    """(facts proposed, values that sources disagree on)."""
    existing = {
        str(source.pk): source for source in KnowledgeSource.objects.filter(product=product)
    }
    written, facts = 0, {}
    for key in FactKey:
        items = [item for item in found.get(key, []) if item["source_id"] in existing]
        if not items:
            continue
        if key in LIST_KEYS:
            value = _distinct(item["value"] for item in items)
            if key == FactKey.LIMITATIONS and single:
                value = _with_earlier(product, value)
        elif key in (FactKey.PRICING, FactKey.DIFFERENTIATORS):
            value = _joined(items)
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
        facts[key] = fact
    disputed = 0
    for other in found.get("alternatives", []):
        fact = facts.get(other["key"])
        if fact is None or other["source_id"] not in existing:
            continue
        try:
            disputed += intelligence.propose_alternative(
                product,
                fact,
                other["value"],
                existing[other["source_id"]],
                other["evidence_url"],
                other["quote"],
            )
        except (ValidationError, APIError, Http404):
            continue
    return written, disputed


def _with_earlier(product, items) -> list[str]:
    """One source on its own does not take away what others cautioned about."""
    fact = Fact.objects.filter(
        product=product, key=FactKey.LIMITATIONS, status=ReviewStatus.NEEDS_REVIEW
    ).first()
    if fact is None:
        return items
    return [*fact.value, *new_items(fact, items)][:MAX_ITEMS]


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

    if terms := found.get("delivery_terms"):
        found[FactKey.KEY_FEATURES] = [*found.get(FactKey.KEY_FEATURES, []), *terms]

    def apply(product):
        facts, disputed = _write_facts(product, found, single=single)
        competitors = _write_competitors(product, found.get("competitors", []))
        audiences = _write_audiences(product, segments, replace=not single)
        summary = (
            f"Ready for review. Facts: {facts}, audience suggestions: {audiences}, "
            f"competitors: {competitors}."
        )
        if disputed:
            summary += f" Sources disagree on {disputed} value(s): see the conflicts."
        return summary

    nothing = not any(found.get(key) for key in FactKey)
    return pipelines.Outcome(apply=apply, flags={"nothing_found": nothing})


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
        job=Job.ANALYSIS,
        title=_title,
        prepare=_prepare,
        on_start=_on_start,
        on_finish=_on_finish,
    )
)
