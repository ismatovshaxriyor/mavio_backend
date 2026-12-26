"""One week under the active strategy. The result is a draft that a person approves."""

import json
from datetime import date, timedelta

from django.utils import timezone
from rest_framework import status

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
)
from apps.agent.pipelines.generate_strategy import verifier as verifier_of
from apps.agent.prompts import strategy as prompts
from apps.ai.models import Job
from apps.core.errors import APIError
from apps.products.models import Product
from apps.strategy import checks, phrases, plan_content, plan_drafts, sections, selectors
from apps.strategy.models import PlanBrief
from apps.tasks import times

OUTPUT = 8000
# What one week holds (screen 45).
ACTIVITY = {
    "light": "2 Telegram posts and 1 research task",
    "standard": "3 Telegram posts and 1 review task",
    "focused": "5 activities",
}


def _brief(context) -> PlanBrief:
    return PlanBrief.objects.select_related("strategy_version").get(
        pk=context.run.input["brief_id"], product=context.product
    )


def _prepare(product, input):
    if not PlanBrief.objects.filter(pk=input["brief_id"], product=product).exists():
        raise APIError("not_found", "Not found.", status.HTTP_404_NOT_FOUND)


def prepare_week(context):
    brief = _brief(context)

    def apply(product):
        content = plan_drafts.skeleton(
            brief.strategy_version, brief.week_start, brief.config["language"]
        )
        plan_drafts.start_generated(product, brief, content)

    return pipelines.Outcome(f"Week of {brief.week_start}.", {}, apply=apply)


def _blocks(brief, product):
    known = selectors.knowledge(product)
    version = brief.strategy_version
    strategy = {name: version.content.get(name) for name in sections.SECTIONS}
    last = brief.week_start + timedelta(days=6)
    return {
        "product": " ".join(product.name.split()),
        "confirmed_facts": _lines(known["confirmed"], MAX_FACTS),
        "unconfirmed_facts": _lines(known["unconfirmed"], MAX_UNCONFIRMED),
        **limitation_blocks(known),
        "strategy": json.dumps(strategy, ensure_ascii=False),
        "week": (
            f"Week {plan_drafts.week_number(version, brief.week_start)}: "
            f"{brief.week_start} to {last}\nActivity: {ACTIVITY[brief.config['activity']]}"
        ),
        "focus": brief.config["focus"],
        "instructions": brief.config["instructions"],
    }


def _tasks(answer, verify, brief, product) -> list[dict]:
    """Those whose title is supported, shaped by our own rules: what a type needs and who can do
    it is not the model's choice."""
    now_day = times.today(product)
    proposed = answer.model_dump(mode="json")["tasks"]
    kept = []
    for item in proposed:
        title = verify.text(item["title"])
        if not title:
            continue
        kind = item["type"]
        day = max(brief.week_start + timedelta(days=item["day"]), now_day)
        at = item["time"] if kind == "publishing" else None
        if at and times.to_utc(product, day, times.clock(at)) <= timezone.now():
            at = None
        kept.append(
            {
                "key": item["key"],
                "title": title,
                "description": verify.text(item["description"]),
                "type": kind,
                "priority": item["priority"],
                "date": day.isoformat(),
                "time": at,
                "assignee_type": "user" if kind == "manual_action" else "mavio",
                "channel": "telegram" if kind in ("publishing", "content_creation") else "none",
                "expected_output": verify.text(item["expected_output"]),
                "pillar": item["pillar"],
                "depends_on": item["depends_on"],
            }
        )
    keys = {item["key"] for item in kept}
    pillars = {
        pillar["name"]
        for pillar in (brief.strategy_version.content.get("pillars") or {}).get("items", [])
    }
    for item in kept:
        item["depends_on"] = [key for key in item["depends_on"] if key in keys]
        item["pillar"] = item["pillar"] if item["pillar"] in pillars else ""
    return kept


def _problem(verify):
    def problem(answer):
        for index, task in enumerate(answer.tasks):
            check = checks.Verifier(verify.allowed, verify.claims)
            if not check.text(task.title):
                return prompts.unsupported(
                    f"tasks.{index}.title", check.unsupported(task.title) or 1
                )
        return None

    return problem


def propose_tasks(context):
    brief = _brief(context)
    product = Product.objects.get(pk=context.product.pk)
    blocks = _blocks(brief, product)
    verify = verifier_of(blocks)
    answer = _ask(
        context,
        "week",
        prompts.WeekPlan,
        REASONING,
        OUTPUT,
        blocks,
        brief.config["language"],
        _problem(verify),
    )
    if brief.week_start + timedelta(days=6) < times.today(product):
        raise StageError("plan_week_passed")
    proposed = _tasks(answer, verify, brief, product)
    if not proposed:
        raise StageError("ai_invalid_output")
    summary, rationale = verify.text(answer.summary), verify.text(answer.rationale)
    language = brief.config["language"]
    written = [summary, rationale]
    for task in proposed:
        written += [task["title"], task["description"], task["expected_output"]]
    notes = request_notes(blocks, verify, language)
    notes += limitation_notes(written, blocks, language, selectors.knowledge(product))
    if blocks["unconfirmed_limitations"]:
        notes.append(phrases.text(language, "limitations_unconfirmed"))

    def apply(product):
        content = plan_drafts.skeleton(
            brief.strategy_version, brief.week_start, brief.config["language"]
        )
        content = plan_content.clean(
            {
                **content,
                "summary": summary,
                "rationale": rationale,
                "tasks": proposed,
                "notes": [note[:500] for note in notes][:10],
            }
        )
        current = _brief(context)
        plan = plan_drafts.fill(product, current, content)
        plan_drafts.archive_replaced(product, plan, before=brief.created_at)
        plan_drafts.notify_ready(product, plan, exclude_user=None)
        return f"{len(proposed)} proposed tasks. The plan waits for your approval."

    return pipelines.Outcome(result={"dropped": verify.dropped}, apply=apply)


def _title(product, input):
    brief = PlanBrief.objects.filter(pk=input["brief_id"]).first()
    day: date | None = brief.week_start if brief else None
    return f"Plan the week of {day} for {product.name}"


pipelines.register(
    pipelines.Pipeline(
        name=selectors.GENERATE_PLAN,
        usage_operation="strategy_planning",
        stages=(
            pipelines.Stage("prepare_week", "Prepare the week", prepare_week),
            pipelines.Stage("propose_tasks", "Propose tasks", propose_tasks),
        ),
        prompt_version=prompts.VERSION,
        approval_note="The weekly plan is a draft for your review. Nothing is published.",
        aliases=(REASONING,),
        job=Job.PLAN,
        title=_title,
        prepare=_prepare,
    )
)
