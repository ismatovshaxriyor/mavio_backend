"""A new text of one section of a draft (screen 40), stored as a suggestion. The draft itself is
changed only if a person accepts it."""

import json

from rest_framework.exceptions import ValidationError

from apps.agent import pipelines
from apps.agent.errors import StageError
from apps.agent.pipelines.generate_strategy import (
    MAX_FACTS,
    MAX_UNCONFIRMED,
    REASONING,
    _ask,
    _lines,
    limitation_blocks,
    limitation_notes,
    request_notes,
    verifier,
)
from apps.agent.prompts import strategy as prompts
from apps.ai.models import Job
from apps.core.choices import content_language
from apps.strategy import checks, sections, selectors, services
from apps.strategy.models import SectionSuggestion, SuggestionStatus, VersionStatus

OUTPUT = 8000
# Fields of a list item that must keep sound text, by section.
_ITEMS = {"pillars": ("name", "description"), "themes": ("title", "description")}


def _suggestion(context) -> SectionSuggestion:
    return SectionSuggestion.objects.select_related("version").get(
        pk=context.run.input["suggestion_id"], product=context.product
    )


def _prepare(product, input):
    SectionSuggestion.objects.get(pk=input["suggestion_id"], product=product)


def _sound(section, value, verify) -> dict:
    """The answer without unsupported statements."""
    if section in _ITEMS:
        items = [verify.item(item, *_ITEMS[section]) for item in value["items"]]
        if section == "pillars" and not all(items):
            raise StageError("ai_invalid_output")
        return {"items": [item for item in items if item]}
    if section == "direction":
        item = verify.item(value, "title", "summary", "rationale")
        if item is None:
            raise StageError("ai_invalid_output")
        return item
    if section == "risks":
        return {name: verify.texts(values) for name, values in value.items()}
    if section == "audience_channel":
        lists = ("pain_points", "desired_outcomes", "formats")
        item = verify.item(value, "audience")
        if item is None:
            raise StageError("ai_invalid_output")
        return item | {name: verify.texts(item[name]) for name in lists}
    items = [verify.item(item, "name", "kpi") for item in value["items"]]
    return {"items": [item for item in items if item]}


def _keep_facts(section, value, base) -> dict:
    """What a revision may not change: the numbers a person or their goal set."""
    if section == "audience_channel":
        return value | {name: base[name] for name in ("channel", "posts_per_week")}
    if section != "objectives":
        return value
    known = {item["name"]: item for item in base["items"]}
    primary = next(item for item in base["items"] if item["primary"])
    items = []
    for item in value["items"]:
        old = primary if item["primary"] else known.get(item["name"])
        if old:
            kept = {name: old[name] for name in ("target", "cadence", "target_source", "baseline")}
        else:
            source = None if item["target"] is None else "assumption"
            kept = {"target_source": source, "baseline": None}
        items.append(item | kept)
    return {"items": items}


def _problem(section, verify):
    def problem(answer):
        check = checks.Verifier(verify.allowed, verify.claims)
        try:
            kept = _sound(section, answer.model_dump(mode="json"), check)
        except StageError:
            kept = None
        if kept is None or kept.get("items") == []:
            return f"{section}: a required text holds a figure or a claim nothing supports."
        return None

    return problem


def revise_section(context):
    suggestion = _suggestion(context)
    section, base = suggestion.section, suggestion.base
    version = suggestion.version
    if suggestion.status == SuggestionStatus.DISCARDED or version.status != VersionStatus.DRAFT:
        # A retry after the person moved on: nothing to pay for.
        return pipelines.Outcome("This section is no longer waiting for a suggestion.")
    known = selectors.knowledge(context.product, audience_id=version.config.get("audience_id"))
    content = version.content
    others = {name: content.get(name) for name in ("period", "direction", "pillars")}
    others.pop(section, None)
    blocks = {
        "product": " ".join(context.product.name.split()),
        "confirmed_facts": _lines(known["confirmed"], MAX_FACTS),
        "unconfirmed_facts": _lines(known["unconfirmed"], MAX_UNCONFIRMED),
        **limitation_blocks(known),
        "other_sections": json.dumps(others, ensure_ascii=False),
        "section": json.dumps(base, ensure_ascii=False),
        "restrictions": version.config.get("brand_restrictions", ""),
        "revision_request": suggestion.instructions,
    }
    verify = verifier(blocks)
    language = content_language(context.product.workspace, version.config.get("language"))
    data = _ask(
        context,
        "revise",
        sections.SECTIONS[section][1],
        REASONING,
        OUTPUT,
        blocks,
        language,
        _problem(section, verify),
    )
    value = _sound(section, data.model_dump(mode="json"), verify)
    value = _keep_facts(section, value, base)
    try:
        value = sections.clean(section, value)
    except ValidationError:
        raise StageError("ai_invalid_output") from None
    if section == "themes" and sections.outside_period({**content, "themes": value}):
        raise StageError("ai_invalid_output")

    notes = request_notes(blocks, verify, language)
    notes += limitation_notes(checks.strings(value), blocks, language, known)

    def apply(product):
        # A suggestion that was discarded meanwhile stays discarded.
        SectionSuggestion.objects.filter(pk=suggestion.pk, status=SuggestionStatus.PENDING).update(
            status=SuggestionStatus.READY, content=value, notes=notes
        )
        summary = "A suggestion is ready. The draft is unchanged until you accept it."
        if verify.dropped:
            summary += f" Unsupported statements left out: {verify.dropped}."
        if notes:
            summary += f" Notes to check: {len(notes)}."
        return summary

    return pipelines.Outcome(apply=apply)


pipelines.register(
    pipelines.Pipeline(
        name=services.REVISE,
        usage_operation="strategy_planning",
        stages=(pipelines.Stage("revise_section", "Revise the section", revise_section),),
        prompt_version=prompts.VERSION,
        approval_note="The suggestion changes nothing until you accept it.",
        aliases=(REASONING,),
        job=Job.STRATEGY,
        title=lambda product, input: f"Revise a strategy section of {product.name}",
        prepare=_prepare,
    )
)
