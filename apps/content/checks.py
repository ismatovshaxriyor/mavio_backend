"""Deterministic quality checks of one version against what is known now.

The checks are computed when asked for, and again before an approval, because a fact can change
in between. Only what `factcheck` found is stored. A warning can be acknowledged by a person; a
blocking problem goes away only when the text or the facts change.

What code cannot see: a claim in other words than the patterns and figures below, figures spelled
out, a contradiction of a limitation in other words, a testimonial or a customer that nobody is,
text inside an image, and whether a link leads where it says.
"""

import hashlib
import re
from dataclasses import dataclass

from apps.content import factcheck, telegram
from apps.content.health import health_claims
from apps.content.models import Content, ContentVersion, PostType
from apps.content.topics import sensitive
from apps.core import safe_http
from apps.core.text import Figures, flat, latin
from apps.intelligence.models import BrandGuideline
from apps.strategy import checks as text_checks
from apps.strategy import selectors as strategy
from apps.tracking import links as tracked

BLOCKING, WARNING = "blocking", "warning"
RECENT = 50
SIMILAR = 0.8  # of the words two posts share

# Uzbek Cyrillic is read by the Latin patterns below through `latin`.
# Numbering of a list, and counts that only order a text ("3 steps", "5 qadam").
_LIST_NUMBER = re.compile(r"(?m)^\s{0,8}\d{1,2}[.)](?=\s)")
_ORDERING = re.compile(
    r"(?i)(?<![\d.,])\d{1,2}[ -]?(?:ta\s+)?(?:steps?|tips?|checks?|ways?|reasons?|things?|"
    r"questions?|qadam\w*|savol\w*|sabab\w*|maslahat\w*|шаг\w*|совет\w*|причин\w*|вопрос\w*)\b"
)
# What makes a figure a claim: what stands right after it.
_CLAIM_AFTER = re.compile(
    r"\s?(?:ta\s)?(?:%|x\b|×|times\b|barobar|marta|раз\w*|so'm|сум|сўм|uzs|usd|\$|€|руб|dollars?|"
    r"users?|customers?|clients?|doctors?|teams?|foydalanuvchi|mijoz|shifokor|bemor|"
    r"пользовател|клиент|врач|пациент)"
)
_COUNTED = re.compile(r"(?<![\d.,])\d{1,2}[ -]?(?:(?:ta|та)\s+)?[^\W\d_]+")
_PLACEHOLDER = re.compile(
    r"(?i)\{\{[^{}]{0,80}\}\}|\[(?:link|url|name|date|insert|your|havola|sana|ism|ссылка|дата|"
    r"имя)[^\[\]]{0,60}\]|\btodo\b|lorem ipsum|\bxxx+\b|\byour link\b|"
    r"https?://(?:www\.)?example\.(?:com|org|net)\b"
)
_CALL = re.compile(
    r"(?i)https?://|\?|@\w|\b(?:try|join|sign up|read|reply|write|tell|share|download|start|"
    r"subscribe|see|get|book|register|vote|yozing|sinab|qo'shiling|o'qing|yuboring|ulashing|"
    r"boshlang|obuna|напишите|попробуйте|присоединяйтесь|читайте|подпишитесь|ответьте|"
    r"скачайте|начните|поделитесь)\b"
)


def _either(pattern, words: str):
    """In the text as written, or in the Latin letters of an Uzbek Cyrillic one."""
    return pattern(words) or pattern(latin(words))


def _without_ordering(match) -> str:
    return " " if _either(_ORDERING.fullmatch, flat(match[0])) else match[0]


@dataclass(frozen=True)
class Issue:
    code: str
    level: str
    detail: str = ""  # the words the issue is about
    topic: str = ""  # of `sensitive_topic` only
    # Of `fact_contradiction` only: the fact, the words of the post (none: the moment).
    fact_id: str | None = None
    fact: str | None = None
    quote: str | None = None
    ident: str = ""  # what the key stands for, where the detail can be worded differently

    @property
    def key(self) -> str:
        digest = hashlib.sha256(flat(self.ident or self.detail).encode()).hexdigest()[:16]
        return ":".join(filter(None, (self.code, self.topic, digest)))


class Knowledge:
    """What a post of the product may rest on, as it is now."""

    def __init__(self, product):
        known = strategy.knowledge(product)
        self.product = product.name
        self.confirmed = [value for _, value in known["confirmed"]]
        stated = [*self.confirmed, *known["limitations"]]
        self.figures = Figures(product.name, *stated, skip_names=True)
        said = flat(" ".join(stated))
        self.claims = [
            flat(part)
            for _, value in known["unconfirmed"]
            for part in value.split("; ")
            if len(flat(part)) >= 10 and flat(part) not in said
        ]
        self.limitations = known["limitations"] + known["unconfirmed_limitations"]
        audience = known["audience"]
        self.familiar = []
        if audience:
            self.familiar = [audience.name, *audience.pain_points, *audience.desired_outcomes]
        brand = BrandGuideline.objects.filter(product=product).first()
        self.avoided = brand.avoided_terms if brand else []
        self.competitors = list(product.competitors.values_list("name", flat=True))


def _figure_issues(text, knowledge) -> list[Issue]:
    issues = []
    counted = _COUNTED.sub(_without_ordering, _LIST_NUMBER.sub(" ", text))
    for sentence in text_checks.sentences(counted):
        words = flat(sentence)
        for figure in knowledge.figures.uncovered(sentence):
            shown = flat(figure)
            at = words.find(shown)
            after = words[at + len(shown) :] if at >= 0 else ""
            before = words[:at].rstrip() if at >= 0 else ""
            digits = re.sub(r"\D", "", shown)
            claim = (
                shown.endswith("%")
                or bool(_either(_CLAIM_AFTER.match, after))
                or before.endswith(("$", "€"))
                or any(letter.isalpha() for letter in shown)  # "5 ming", "2k"
                or (len(digits) >= 3 and not re.fullmatch(r"(?:19|20)\d\d", digits))
            )
            code, level = (
                ("unsupported_figure", BLOCKING) if claim else ("unchecked_number", WARNING)
            )
            issues.append(Issue(code, level, sentence.strip()[:300]))
    return issues


def _words(text) -> set[str]:
    return set(re.findall(r"\w{3,}", flat(text)))


def _duplicate(version, text) -> list[Issue]:
    words = _words(text)
    if len(words) < 8:
        return []
    others = (
        Content.objects.filter(product=version.content.product_id)
        .exclude(pk=version.content_id)
        .order_by("-updated_at")[:RECENT]
    )
    current = {content.pk: content.current_version for content in others}
    for other in ContentVersion.objects.filter(content_id__in=current).select_related("content"):
        if other.number != current[other.content_id]:
            continue
        theirs = _words(telegram.read(other.body).text)
        if theirs and len(words & theirs) / len(words | theirs) >= SIMILAR:
            return [Issue("duplicate", WARNING, f"CNT-{other.content.number}")]
    return []


def _link_issues(post, product) -> list[Issue]:
    issues = []
    # Where our short links lead: a reader is judged by where they end up.
    leads = {}
    for link in tracked.in_body(product, post.html):
        if link.enabled:
            leads[tracked.short_url(link)] = link.destination
    for address in post.links:
        if tracked.slug_of(address) and address not in leads:
            issues.append(Issue("tracked_link_broken", BLOCKING, address[:300]))
    for link in post.links:
        try:
            safe_http.parse_url(link)  # the rules that need no network; nothing is fetched
        except safe_http.FetchError:
            issues.append(Issue("link_not_allowed", BLOCKING, link[:300]))
    for shown, address in post.anchors:
        named = re.search(r"(?i)\b(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})\b", shown)
        address = leads.get(address, address)
        host = re.sub(r"(?i)^https?://", "", address).split("/")[0].lower()
        if named and named[1].lower().removeprefix("www.") != host.removeprefix("www."):
            issues.append(Issue("link_text_differs", WARNING, f"{shown} → {address}"[:300]))
    return issues


def _fact_issues(version, moment) -> list[Issue]:
    """What a model found and code verified; nothing if this was not checked."""
    _, found = factcheck.state(version, moment)
    at = factcheck.moment_of(moment)
    return [
        Issue(
            "fact_contradiction",
            WARNING,
            item["note"],
            fact_id=item["fact_id"],
            fact=item["fact"],
            quote=item["quote"],
            # The same words against the same fact are one warning, whatever the moment.
            ident="|".join((item["quote"] or at, item["fact_id"], item["fact"])),
        )
        for item in found
    ]


def run(version, knowledge: Knowledge | None = None, *, moment=None) -> list[Issue]:
    """Of exactly this version, against what is known now; `moment`: when it is to go out."""
    knowledge = knowledge or Knowledge(version.content.product)
    post = telegram.read(version.body)
    text = post.text
    issues = []
    limit = telegram.limit_for(version.image_id is not None)
    if not text and version.image_id is None:
        issues.append(Issue("empty", BLOCKING))
    if post.length > limit:
        issues.append(Issue("too_long", BLOCKING, f"{post.length}/{limit}"))
    issues += _link_issues(post, version.content.product)
    placeholders = _either(_PLACEHOLDER.findall, version.body.casefold())
    issues += [Issue("placeholder", BLOCKING, found) for found in placeholders]
    issues += [Issue(code, BLOCKING, sentence[:300]) for code, sentence in health_claims(text)]
    # Whatever the other checks found: a person has to have read these.
    topics = sensitive(text, confirmed=knowledge.confirmed, competitors=knowledge.competitors)
    issues += [
        Issue("sensitive_topic", WARNING, sentence[:300], topic)
        for topic, sentence in topics.items()
    ]
    # A link's digits are an address, not a claim.
    spoken = re.sub(r"(?i)https?://\S+", " ", text)
    issues += _figure_issues(spoken, knowledge)
    for sentence in text_checks.sentences(spoken):
        if any(claim in flat(sentence) for claim in knowledge.claims):
            issues.append(Issue("unconfirmed_claim", BLOCKING, sentence.strip()[:300]))
    for sentence, limitation in text_checks.contradictions(
        [spoken],
        knowledge.limitations,
        product=knowledge.product,
        confirmed=knowledge.confirmed,
        familiar=knowledge.familiar,
    ):
        detail = f"{sentence[:200]} ⟷ {limitation[:200]}"
        issues.append(Issue("check_limitation", WARNING, detail))
    words = flat(text)
    for term in knowledge.avoided:
        if re.search(rf"(?<!\w){re.escape(flat(term))}(?!\w)", words):
            issues.append(Issue("avoided_term", WARNING, term))
    # Only where the post is meant to get the reader to act; else it is a matter of style.
    asks = version.content.post_type in (PostType.PROMOTIONAL, PostType.ANNOUNCEMENT)
    if asks and text and not _either(_CALL.search, words) and not post.links:
        issues.append(Issue("missing_call_to_action", WARNING))
    issues += _duplicate(version, text)
    issues += _fact_issues(version, moment)
    return list({issue.key: issue for issue in issues}.values())
