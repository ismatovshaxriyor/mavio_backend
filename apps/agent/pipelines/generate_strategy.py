"""Strategy generation (screens 36 to 39).

The first three stages only read what is stored and start the draft with what needs no AI. The
later ones add their sections as they finish, so a failed run keeps what is ready. It only ever
writes drafts (`apps.strategy.drafts`), and never one that a person has changed meanwhile.
"""

import json
from datetime import date

from rest_framework import status

from apps.agent import pipelines
from apps.agent.errors import StageError
from apps.agent.prompts import strategy as prompts
from apps.ai import client as ai
from apps.ai.types import UserMessage
from apps.core.choices import Language
from apps.core.errors import APIError
from apps.core.text import Figures
from apps.products.models import Product
from apps.strategy import checks, drafts, sections, selectors, services
from apps.strategy.models import GenerationBrief

FAST, REASONING = "fast-extract", "reasoning-standard"
# Output limits, thinking included. Each is reserved in full before its call.
FAST_OUTPUT, DIRECTION_OUTPUT, RECOMMENDATION_OUTPUT = 4000, 10_000, 10_000
# Of the knowledge sent with each request, in characters.
MAX_FACTS, MAX_UNCONFIRMED = 12_000, 4000

_NO_BASELINE = "Current results are not measured yet, so no baseline is known."
_TARGET_NOTE = "The {target} target for {name} is a planning goal, not a guaranteed outcome."
_ILLUSTRATIVE = "The {target} target for {name} is an illustrative assumption of Mavio."
_SOCIAL_PROOF = (
    "Social proof posts may only use customer quotes or case studies that are confirmed in "
    "Product Intelligence."
)
_LEFT_OUT = "Statements that nothing confirmed supports were left out."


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
        "goal": json.dumps(services.goal_objective(goal), ensure_ascii=False),
        "plan": (
            f"Period: {period['starts_on']} to {period['ends_on']}, "
            f"{config['duration_days']} days\n"
            f"Telegram posts per week: {config['posts_per_week']}"
        ),
        "restrictions": config["brand_restrictions"],
        "instructions": config["instructions"],
    }
    return blocks, verifier(blocks)


def verifier(blocks) -> checks.Verifier:
    """Figures may come from anything sent except the unconfirmed facts."""
    trusted = [text for name, text in blocks.items() if name != "unconfirmed_facts"]
    confirmed = blocks.get("confirmed_facts", "").casefold()
    unconfirmed = [
        value
        for line in blocks.get("unconfirmed_facts", "").splitlines()
        for value in line.partition(": ")[2].split("; ")
        if value.casefold() not in confirmed
    ]
    return checks.Verifier(Figures(*trusted, skip_names=True), unconfirmed)


def _ask(context, task, schema, alias, max_output_tokens, blocks, language):
    """One paid request. The model gets no tool and its answer is only data."""
    result = ai.generate_structured(
        context.call(alias, max_output_tokens=max_output_tokens),
        schema,
        [UserMessage(prompts.user(blocks))],
        system=prompts.system(task, Language(language).label),
    )
    return result.data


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
        "objectives": sections.clean("objectives", {"items": [services.goal_objective(goal)]}),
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
        brief.config["language"],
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
        brief.config["language"],
    )
    plan = data.model_dump(mode="json")
    direction = verify.item(plan["direction"], "title", "summary", "rationale")
    pillars = [verify.item(p, "name", "description") for p in plan["pillars"]["items"]]
    if direction is None or not all(pillars):
        # Nothing sound is left of a part that cannot be left out.
        raise StageError("ai_invalid_output")
    changes = {
        "direction": sections.clean("direction", direction),
        "pillars": sections.clean("pillars", {"items": pillars}),
    }
    formats = verify.texts(plan["formats"])

    def apply(product):
        brief = _brief(context)
        version, untouched = drafts.draft_of(brief)
        if untouched and (channel := version.content.get("audience_channel")):
            changes["audience_channel"] = {**channel, "formats": formats}
        version = drafts.fill(product, brief, changes)
        summary = f"Direction and {len(pillars)} content pillars saved in {version.number}."
        if verify.dropped:
            summary += f" Unsupported statements left out: {verify.dropped}."
        return summary

    return pipelines.Outcome(result={"dropped": verify.dropped}, apply=apply)


def _risks(content, data, verify, unconfirmed, *, dropped_before) -> dict:
    """What our code knows to be true comes first; the model's sentences follow."""
    assumptions, limits = [], [_NO_BASELINE]
    for item in content["objectives"]["items"] if content.get("objectives") else []:
        if item["target"] is None:
            continue
        note = _ILLUSTRATIVE if item["target_source"] == "assumption" else _TARGET_NOTE
        assumptions.append(note.format(target=item["target"], name=item["name"])[:500])
    if unconfirmed:
        labels = ", ".join(dict.fromkeys(unconfirmed))
        assumptions.append(
            f"Not confirmed in Product Intelligence, so only assumed: {labels}."[:500]
        )
    pillars = (content.get("pillars") or {}).get("items", [])
    if any(pillar["social_proof"] for pillar in pillars):
        assumptions.append(_SOCIAL_PROOF)
    assumptions += verify.texts(data.assumptions)
    limits += verify.texts(data.tracking_limits)
    risks = verify.texts(data.risks)
    if dropped_before or verify.dropped:
        risks.insert(0, _LEFT_OUT)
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
    data = _ask(
        context,
        "recommendations",
        prompts.Recommendations,
        REASONING,
        RECOMMENDATION_OUTPUT,
        blocks,
        brief.config["language"],
    )
    period = content.get("period") or services.period_of(
        context.product,
        date.fromisoformat(brief.config["starts_on"]),
        brief.config["duration_days"],
    )
    names = {p["name"] for p in (content.get("pillars") or {}).get("items", [])}
    themes = []
    for theme in data.themes.model_dump(mode="json")["items"]:
        item = verify.item(theme, "title", "description")
        if (
            item
            and period["starts_on"] <= item["starts_on"] <= item["ends_on"] <= period["ends_on"]
        ):
            themes.append({**item, "pillar": item["pillar"] if item["pillar"] in names else ""})
    if not themes:
        raise StageError("ai_invalid_output")
    extra = _extra_objectives(data.extra_objectives, verify)
    unconfirmed = [
        line.partition(": ")[0] for line in blocks["unconfirmed_facts"].splitlines() if line
    ]
    dropped_before = context.results["develop_direction"].get("dropped", 0)

    def apply(product):
        brief = _brief(context)
        version, untouched = drafts.draft_of(brief)
        content = version.content
        changes = {"themes": sections.clean("themes", {"items": themes})}
        if untouched and content.get("objectives") and extra:
            items = content["objectives"]["items"]
            changes["objectives"] = sections.clean("objectives", {"items": [*items, *extra]})
        risks = _risks(
            {**content, **changes}, data, verify, unconfirmed, dropped_before=dropped_before
        )
        changes["risks"] = sections.clean("risks", risks)
        return _finish(context, product, drafts.fill(product, brief, changes))

    return pipelines.Outcome(apply=apply)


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
        title=lambda product, input: f"Generate a strategy for {product.name}",
        prepare=_prepare,
    )
)
