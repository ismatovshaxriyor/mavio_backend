"""Strategy generation (screens 36 to 39).

The first three stages only read what is stored and start the draft with what needs no AI. The
later ones add their sections as they finish, so a failed run keeps what is ready. It only ever
writes drafts (`apps.strategy.drafts`), and never one that a person has changed meanwhile.
"""

import json
import re
from datetime import date

from pydantic import ConfigDict, ValidationError
from rest_framework import status

from apps.agent import pipelines
from apps.agent.errors import StageError, message
from apps.agent.prompts import strategy as prompts
from apps.agent.prompts.strategy import user as user_message
from apps.ai import client as ai
from apps.ai.errors import AIError
from apps.ai.models import Job
from apps.ai.types import UserMessage
from apps.core.choices import content_language, language_name
from apps.core.errors import APIError
from apps.core.text import Figures
from apps.products.models import Product
from apps.strategy import checks, drafts, phrases, sections, selectors, services
from apps.strategy.models import GenerationBrief
from apps.usage.errors import BudgetExceeded

FAST, REASONING = "fast-extract", "reasoning-standard"
# Output limits, thinking included. Each is reserved in full before its call.
FAST_OUTPUT, DIRECTION_OUTPUT, RECOMMENDATION_OUTPUT = 4000, 10_000, 10_000
# Of the knowledge sent with each request, in characters.
MAX_FACTS, MAX_UNCONFIRMED = 12_000, 4000
# What a person asks for. A figure that only these state is not thereby true.
REQUEST_BLOCKS = ("instructions", "restrictions", "focus", "revision_request")
MAX_FLAGS = 5


def _require_ready(product, config):
    result = selectors.readiness(
        product, goal_id=config["goal_id"], audience_id=config["audience_id"]
    )
    return [
        item["key"] for item in result["items"] if item["required"] and item["status"] != "ready"
    ]


def _prepare(product, input):
    brief = GenerationBrief.objects.get(pk=input["brief_id"], product=product)
    if absent := _require_ready(product, brief.config):
        raise APIError(
            "strategy_not_ready",
            "Confirm the product knowledge, an audience and a goal first.",
            status.HTTP_409_CONFLICT,
            {"missing": absent},
        )


def _brief(context) -> GenerationBrief:
    return GenerationBrief.objects.get(pk=context.run.input["brief_id"], product=context.product)


def _language(context, brief) -> str:
    return content_language(context.product.workspace, brief.config.get("language"))


def _lines(pairs, limit) -> str:
    text = ""
    for label, value in pairs:
        line = f"{label}: {' '.join(value.split())}\n"
        if len(text) + len(line) <= limit:
            text += line
    return text.strip()


def _known(context, brief):
    """The product as it is now; the knowledge can change while a run waits for a retry."""
    product = Product.objects.get(pk=context.product.pk)
    config = brief.config
    if _require_ready(product, config):
        raise StageError("strategy_not_ready")
    return product, selectors.knowledge(product, audience_id=config["audience_id"])


def _blocks(context, brief) -> tuple[dict, checks.Verifier]:
    """What is sent, and the check of what comes back against it."""
    product, known = _known(context, brief)
    config = brief.config
    goal = selectors.goal_of(product, config["goal_id"])
    period = services.period_of(
        product, date.fromisoformat(config["starts_on"]), config["duration_days"]
    )
    audience, brand = known["audience"], known["brand"]
    voice = []
    if brand:
        voice = [("Tone", brand.get_tone_display())] if brand.tone else []
        voice += [("Preferred terms", ", ".join(brand.preferred_terms))]
        voice += [("Avoided terms", ", ".join(brand.avoided_terms))]
    blocks = {
        "product": " ".join(product.name.split()),
        "confirmed_facts": _lines(known["confirmed"], MAX_FACTS),
        "unconfirmed_facts": _lines(known["unconfirmed"], MAX_UNCONFIRMED),
        **limitation_blocks(known),
        "audience": _lines(
            [
                ("Segment", audience.name),
                ("Pain points", "; ".join(audience.pain_points)),
                ("Desired outcomes", "; ".join(audience.desired_outcomes)),
                ("Buying triggers", "; ".join(audience.buying_triggers)),
            ],
            MAX_UNCONFIRMED,
        ),
        "brand": _lines([(k, v) for k, v in voice if v], MAX_UNCONFIRMED),
        "goal": json.dumps(
            services.goal_objective(goal, _language(context, brief)), ensure_ascii=False
        ),
        "plan": (
            f"Period: {period['starts_on']} to {period['ends_on']}, "
            f"{config['duration_days']} days\n"
            f"Telegram posts per week: {config['posts_per_week']}"
        ),
        "restrictions": config["brand_restrictions"],
        "instructions": config["instructions"],
    }
    return blocks, verifier(blocks)


def limitation_blocks(known) -> dict:
    return {
        name: _lines([("-", item) for item in known[name]], MAX_UNCONFIRMED)
        for name in ("limitations", "unconfirmed_limitations")
    }


def limitations_of(blocks) -> list[str]:
    lines = [
        line
        for name in ("limitations", "unconfirmed_limitations")
        for line in blocks.get(name, "").splitlines()
    ]
    return [line.partition(": ")[2] for line in lines]


def verifier(blocks) -> checks.Verifier:
    """Figures may come from anything sent except what nobody has confirmed and what the person
    merely asks for; of the latter, how much to plan ("3 posts") is taken."""
    untrusted = ("unconfirmed_facts", "unconfirmed_limitations", *REQUEST_BLOCKS)
    trusted = [text for name, text in blocks.items() if name not in untrusted]
    allowed = Figures(*trusted, skip_names=True)
    for name in REQUEST_BLOCKS:
        allowed.add(*checks.quantities(blocks.get(name, "")))
    stated = " ".join([blocks.get("confirmed_facts", ""), *limitations_of(blocks)]).casefold()
    unconfirmed = [
        value
        for line in blocks.get("unconfirmed_facts", "").splitlines()
        for value in line.partition(": ")[2].split("; ")
        if value.casefold() not in stated
    ]
    verify = checks.Verifier(allowed, unconfirmed)
    verify.allowed_text = blocks.get("confirmed_facts", "").casefold()
    return verify


# "1 oyda", "3 ойда", "за 2 недели": how long, not a claim.
_DURATION = re.compile(
    r"(?i)\s?(?:ta\s)?(?:daqiqa|soat|kun|hafta|oy|yil|кун|ҳафта|ой|йил|соат)"
    r"(?:lik|da|dan|ga|gacha|ni|ning|лик|да|дан|га|гача)?(?![\w'])"
    r"|\s?(?:minutes?|hours?|days?|weeks?|months?|years?|минут\w*|час\w*|день|дн\w+|недел\w+|"
    r"месяц\w*|год\w*|лет)(?![\w'])"
)
_NEXT_WORDS = re.compile(r"(?:[ ](?!(?:va|and|и)\b)[^\W\d_][\w'ʻʼ’-]*){0,2}")


def _with_words(text, figures) -> list[str]:
    """Each figure with a few of the writer's words around it; durations are left out."""
    found, at = [], 0
    for figure in figures:
        start = text.find(figure, at)
        if start < 0:
            found.append(figure)  # it was written in words
            continue
        at = end = start + len(figure)
        if _DURATION.match(text, end):
            continue
        before = text[:start].split()
        lead = f"{before[-1]} " if before and before[-1][:1].isupper() else ""
        found.append(f"{lead}{figure}{_NEXT_WORDS.match(text, end)[0]}".strip())
    return found


def request_notes(blocks, verify, language, explained=()) -> list[str]:
    """What the reviewer is told about figures of the request, but for those that the notes in
    `explained` already speak of."""
    known = Figures(*explained, skip_names=True)
    figures = [
        words
        for name in REQUEST_BLOCKS
        for text in [blocks.get(name, "")]
        for words in _with_words(
            text, [figure for figure in verify.allowed.uncovered(text) if not known.covers(figure)]
        )
    ]
    if not figures:
        return []
    shown = ", ".join(f"“{words}”" for words in dict.fromkeys(figures))[:300]
    return [phrases.text(language, "request_figures", figures=shown)]


def familiar_words(known) -> dict:
    """What `checks.contradictions` takes as usual for this product."""
    audience = known.get("audience")
    familiar = []
    if audience:
        familiar = [audience.name, *audience.pain_points, *audience.desired_outcomes]
        familiar += audience.buying_triggers
    return {"confirmed": [value for _, value in known["confirmed"]], "familiar": familiar}


def limitation_notes(texts, blocks, language, known) -> list[str]:
    found = checks.contradictions(
        texts, limitations_of(blocks), product=blocks["product"], **familiar_words(known)
    )
    return [
        phrases.text(language, "check_limitation", sentence=s[:200], limitation=c[:200])
        for s, c in found[:MAX_FLAGS]
    ]


def _objecting_once(schema, problem):
    """`schema`, refusing the first answer in which `problem` finds that a needed part would be
    lost. That goes through the one repair request every answer may have. Returns the schema and
    what is kept of the refused answer."""
    state = {"answers": 0, "refused": None}

    class Objecting(schema):
        model_config = ConfigDict(title=schema.__name__)

        @classmethod
        def model_validate_json(cls, text, **kwargs):
            state["answers"] += 1
            answer = super().model_validate_json(text, **kwargs)
            if state["answers"] == 1 and (found := problem(answer)):
                state["refused"] = answer
                error = {"type": "value_error", "loc": (), "input": None}
                raise ValidationError.from_exception_data(
                    schema.__name__, [{**error, "ctx": {"error": ValueError(found)}}]
                )
            return answer

    return Objecting, state


def _ask(
    context,
    task,
    schema,
    alias,
    max_output_tokens,
    blocks,
    language,
    problem=None,
    *,
    wording=prompts,
):
    """One paid request, and at most one repair. The model gets no tool and its answer is only
    data. With `problem`, see `_objecting_once`."""
    state = {"refused": None}
    if problem:
        schema, state = _objecting_once(schema, problem)
    try:
        result = ai.generate_structured(
            context.call(alias, max_output_tokens=max_output_tokens),
            schema,
            [UserMessage(user_message(blocks))],
            system=wording.system(task, language_name(language)),
        )
    except (AIError, BudgetExceeded):
        # The repair failed or could not be paid for: the answer that was paid for is used.
        if state["refused"] is None:
            raise
        return state["refused"]
    return result.data


def _lost(verify, values: dict, field: str) -> str | None:
    """What to say if checking would leave one of `values` empty."""
    for name, value in values.items():
        check = checks.Verifier(verify.allowed, verify.claims)
        if not check.text(value):
            return prompts.unsupported(f"{field}.{name}", check.unsupported(value) or 1)
    return None


def _direction_problem(verify):
    def problem(plan):
        found = _lost(verify, plan.direction.model_dump(), "direction")
        for index, pillar in enumerate(plan.pillars.items):
            fields = {"name": pillar.name, "description": pillar.description}
            found = found or _lost(verify, fields, f"pillars.items.{index}")
        return found

    return problem


def _themes(themes, verify, period, names) -> list[dict]:
    """Those that are sound and lie within the period."""
    kept = []
    for theme in themes.model_dump(mode="json")["items"]:
        item = verify.item(theme, "title", "description")
        if (
            item
            and period["starts_on"] <= item["starts_on"] <= item["ends_on"] <= period["ends_on"]
        ):
            kept.append({**item, "pillar": item["pillar"] if item["pillar"] in names else ""})
    return kept


def _themes_problem(verify, period):
    def problem(data):
        check = checks.Verifier(verify.allowed, verify.claims)
        if _themes(data.themes, check, period, set()):
            return None
        first = data.themes.items[0]
        lost = _lost(
            verify, {"title": first.title, "description": first.description}, "themes.items.0"
        )
        return lost or "themes: every theme must lie within the period of the plan."

    return problem


def _warning(code) -> dict:
    return {"source_id": None, "url": None, "code": code, "message": message(code)}


def _filled_by_person(context, brief, *names) -> bool:
    """Whether a person already wrote what a call would produce, so that it is not paid for."""
    version, untouched = drafts.draft_of(brief)
    return not untouched and all(version.content.get(name) for name in names)


# Stages 1 to 3: nothing is paid for.


def review_knowledge(context):
    _, known = _known(context, _brief(context))
    return pipelines.Outcome(
        f"Confirmed details: {len(known['confirmed'])}. "
        f"Not confirmed yet: {len(known['unconfirmed'])}.",
        {},
    )


def review_audience(context):
    _, known = _known(context, _brief(context))
    brand = "set" if known["brand"] and known["brand"].tone else "not set"
    return pipelines.Outcome(f"Primary audience reviewed. Brand voice: {brand}.", {})


def evaluate_objectives(context):
    brief = _brief(context)
    product, known = _known(context, brief)
    config = brief.config
    audience = known["audience"]
    goal = selectors.goal_of(product, config["goal_id"])
    content = {
        "period": services.period_of(
            product, date.fromisoformat(config["starts_on"]), config["duration_days"]
        ),
        "objectives": sections.clean(
            "objectives", {"items": [services.goal_objective(goal, _language(context, brief))]}
        ),
        "audience_channel": sections.clean(
            "audience_channel",
            {
                "audience": audience.name,
                "pain_points": [p[:300] for p in audience.pain_points[:5] if p.strip()],
                "desired_outcomes": [p[:300] for p in audience.desired_outcomes[:5] if p.strip()],
                "channel": config["channel"],
                "posts_per_week": config["posts_per_week"],
                "formats": [],
            },
        ),
    }

    def apply(product):
        version = drafts.start_generated(product, _brief(context), content)
        return f"Objective and audience saved in draft {version.number}."

    return pipelines.Outcome(result={}, apply=apply)


# Stages 4 to 6


def identify_opportunities(context):
    brief = _brief(context)
    if _filled_by_person(context, brief, "direction", "pillars", "themes", "risks"):
        return pipelines.Outcome("You have written these parts; nothing to look for.", {})
    blocks, verify = _blocks(context, brief)
    data = _ask(
        context,
        "opportunities",
        prompts.Opportunities,
        FAST,
        FAST_OUTPUT,
        blocks,
        _language(context, brief),
    )
    angles = [verify.item(angle.model_dump(), "title", "why") for angle in data.angles]
    angles = [angle for angle in angles if angle]
    return pipelines.Outcome(f"Opportunities found: {len(angles)}.", {"angles": angles})


def develop_direction(context):
    brief = _brief(context)
    if _filled_by_person(context, brief, "direction", "pillars"):
        return pipelines.Outcome("Your direction and pillars were kept.", {})
    blocks, verify = _blocks(context, brief)
    angles = context.results["identify_opportunities"].get("angles", [])
    blocks["opportunities"] = _lines([(a["title"], a["why"]) for a in angles], MAX_FACTS)
    data = _ask(
        context,
        "direction",
        prompts.DirectionPlan,
        REASONING,
        DIRECTION_OUTPUT,
        blocks,
        _language(context, brief),
        _direction_problem(verify),
    )
    plan = data.model_dump(mode="json")
    direction = verify.item(plan["direction"], "title", "summary", "rationale")
    pillars = [verify.item(p, "name", "description") for p in plan["pillars"]["items"]]
    # What is sound is kept; a section that lost a needed part is left for a person to write.
    changes, warnings = {}, []
    if direction:
        changes["direction"] = sections.clean("direction", direction)
    if all(pillars):
        changes["pillars"] = sections.clean("pillars", {"items": pillars})
    if len(changes) < 2:
        warnings.append(_warning("section_left_empty"))
    formats = verify.texts(plan["formats"])

    def apply(product):
        brief = _brief(context)
        version, untouched = drafts.draft_of(brief)
        if untouched and (channel := version.content.get("audience_channel")):
            changes["audience_channel"] = {**channel, "formats": formats}
        version = drafts.fill(product, brief, changes)
        saved = " and ".join(name for name in ("direction", "pillars") if name in changes)
        summary = f"Saved in {version.number}: {saved or 'formats only'}."
        if verify.dropped:
            summary += f" Unsupported statements left out: {verify.dropped}."
        return summary

    return pipelines.Outcome(result={"dropped": verify.dropped}, apply=apply, warnings=warnings)


def _risks(content, data, verify, unconfirmed, *, blocks, known, language, dropped_before) -> dict:
    """What our code knows to be true comes first; the model's sentences follow."""
    assumptions, limits = [], [phrases.text(language, "no_baseline")]
    for item in content["objectives"]["items"] if content.get("objectives") else []:
        if item["target"] is None:
            continue
        note = "illustrative" if item["target_source"] == "assumption" else "target_note"
        sentence = phrases.text(language, note, target=item["target"], name=item["name"])
        assumptions.append(sentence[:500])
    if unconfirmed:
        labels = ", ".join(dict.fromkeys(phrases.label(language, name) for name in unconfirmed))
        assumptions.append(phrases.text(language, "unconfirmed", labels=labels)[:500])
    if blocks.get("unconfirmed_limitations"):
        assumptions.append(phrases.text(language, "limitations_unconfirmed"))
    pillars = (content.get("pillars") or {}).get("items", [])
    if any(pillar["social_proof"] for pillar in pillars):
        assumptions.append(phrases.text(language, "social_proof"))
    own = verify.texts(data.assumptions)
    assumptions += own
    limits += verify.texts(data.tracking_limits)
    risks = verify.texts(data.risks)
    written = checks.strings(
        [content.get(name) or {} for name in ("direction", "pillars", "themes")]
    )
    # What was left out goes first; what is only to be checked, after the model's own risks.
    flags = limitation_notes([*written, *own, *risks], blocks, language, known)
    left_out = request_notes(blocks, verify, language)
    if dropped_before or verify.dropped:
        left_out.insert(0, phrases.text(language, "left_out"))
    risks = [*left_out, *risks[: 10 - len(left_out) - len(flags)], *flags]
    risks = [risk[:500] for risk in risks]
    return {"assumptions": assumptions[:15], "tracking_limits": limits[:10], "risks": risks[:10]}


def _extra_objectives(extra, verify) -> list[dict]:
    items = []
    for objective in extra:
        item = verify.item(objective.model_dump(), "name", "kpi")
        if item is None:
            continue
        target = item.pop("suggested_target")
        items.append(
            {
                **item,
                "primary": False,
                "target": target,
                "cadence": None,
                "target_source": None if target is None else "assumption",
                "baseline": None,
            }
        )
    return items


def prepare_recommendations(context):
    brief = _brief(context)
    if _filled_by_person(context, brief, "themes", "risks"):

        def keep(product):
            return _finish(context, product, drafts.draft_of(_brief(context))[0])

        return pipelines.Outcome(apply=keep)
    blocks, verify = _blocks(context, brief)
    content = drafts.draft_of(brief)[0].content
    given = {name: content.get(name) for name in ("direction", "pillars")}
    blocks["direction"] = json.dumps(given, ensure_ascii=False)
    # A person's own direction may hold their own figures.
    verify.allowed.add(blocks["direction"])
    period = content.get("period") or services.period_of(
        context.product,
        date.fromisoformat(brief.config["starts_on"]),
        brief.config["duration_days"],
    )
    data = _ask(
        context,
        "recommendations",
        prompts.Recommendations,
        REASONING,
        RECOMMENDATION_OUTPUT,
        blocks,
        _language(context, brief),
        _themes_problem(verify, period),
    )
    names = {p["name"] for p in (content.get("pillars") or {}).get("items", [])}
    themes = _themes(data.themes, verify, period, names)
    warnings = [] if themes else [_warning("section_left_empty")]
    extra = _extra_objectives(data.extra_objectives, verify)
    unconfirmed = [
        line.partition(": ")[0] for line in blocks["unconfirmed_facts"].splitlines() if line
    ]
    dropped_before = context.results["develop_direction"].get("dropped", 0)

    def apply(product):
        brief = _brief(context)
        version, untouched = drafts.draft_of(brief)
        content = version.content
        changes = {"themes": sections.clean("themes", {"items": themes})} if themes else {}
        if untouched and content.get("objectives") and extra:
            items = content["objectives"]["items"]
            changes["objectives"] = sections.clean("objectives", {"items": [*items, *extra]})
        risks = _risks(
            {**content, **changes},
            data,
            verify,
            unconfirmed,
            blocks=blocks,
            known=selectors.knowledge(product, audience_id=brief.config["audience_id"]),
            language=_language(context, brief),
            dropped_before=dropped_before,
        )
        changes["risks"] = sections.clean("risks", risks)
        return _finish(context, product, drafts.fill(product, brief, changes))

    return pipelines.Outcome(apply=apply, warnings=warnings)


def _finish(context, product, version) -> str:
    """The generation is done: replaced drafts are archived and the approvers told."""
    if not version.complete:
        return f"Draft {version.number} still has empty sections."
    # Not what was generated after this one was asked for.
    drafts.archive_replaced(product, version, before=_brief(context).created_at)
    drafts.notify_ready(product, version, exclude_user=context.run.requested_by_id)
    return f"Draft {version.number} is ready for review."


pipelines.register(
    pipelines.Pipeline(
        name=selectors.GENERATE,
        usage_operation="strategy_planning",
        stages=(
            pipelines.Stage("review_knowledge", "Review product knowledge", review_knowledge),
            pipelines.Stage("review_audience", "Review audience and positioning", review_audience),
            pipelines.Stage(
                "evaluate_objectives", "Evaluate marketing objectives", evaluate_objectives
            ),
            pipelines.Stage(
                "identify_opportunities",
                "Identify marketing opportunities",
                identify_opportunities,
            ),
            pipelines.Stage("develop_direction", "Develop strategic direction", develop_direction),
            pipelines.Stage(
                "prepare_recommendations",
                "Prepare actionable recommendations",
                prepare_recommendations,
            ),
        ),
        prompt_version=prompts.VERSION,
        approval_note="The strategy is a draft for your review. Nothing is published.",
        aliases=(FAST, REASONING),
        job=Job.STRATEGY,
        title=lambda product, input: f"Generate a strategy for {product.name}",
        prepare=_prepare,
    )
)
