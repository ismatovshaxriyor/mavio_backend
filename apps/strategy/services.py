"""What people do with strategies. Approval exists only here and needs a person's permission."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db import IntegrityError
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.agent import services as agent
from apps.agent.models import Trigger
from apps.audit.models import Action
from apps.audit.services import record
from apps.core.choices import content_language
from apps.core.errors import APIError
from apps.products.locking import product_write
from apps.strategy import drafts, phrases, sections, selectors
from apps.strategy.models import (
    Author,
    GenerationBrief,
    SectionSuggestion,
    StrategyVersion,
    SuggestionStatus,
    VersionStatus,
)

REVISE = "revise_strategy_section"
DEFAULT_DURATION = 30
GENERATE = selectors.GENERATE


def _conflict(code, message, details=None):
    return APIError(code, message, status.HTTP_409_CONFLICT, details)


def _get(product, version_id) -> StrategyVersion:
    version = StrategyVersion.objects.filter(pk=version_id, product=product).first()
    if version is None:
        raise Http404
    return version


def _check_draft(version):
    if version.status != VersionStatus.DRAFT:
        raise _conflict(
            "version_not_editable",
            "Only a draft can be changed. Create a new draft from this version.",
        )


def _check_revision(version, revision):
    if version.revision != revision:
        raise _conflict(
            "version_conflict",
            "The draft was changed meanwhile. Load it again.",
            {"revision": version.revision},
        )


def period_of(product, starts_on=None, duration_days=DEFAULT_DURATION) -> dict:
    """From `starts_on`, or today in the product's time zone."""
    start = starts_on or timezone.localdate(timezone=ZoneInfo(product.timezone))
    end = start + timedelta(days=duration_days - 1)
    return {"starts_on": start.isoformat(), "ends_on": end.isoformat()}


def goal_objective(goal, language) -> dict:
    """The person's goal as the primary objective. Nothing about it is added."""
    return {
        "name": goal.objective_text or phrases.objective(language, goal.objective),
        "kpi": goal.kpi_label or phrases.kpi(language, goal.kpi),
        "tracking": "manual" if goal.kpi == "manual" else "measured",
        "primary": True,
        "target": goal.target,
        "cadence": goal.cadence,
        "target_source": "goal",
        "baseline": None,
    }


def generate(user, product_id, config):
    """Start a generation. The draft appears while it runs."""
    with product_write(user, product_id, "content.edit") as product:
        config = dict(config)
        goal = selectors.goal_of(product, config.get("goal_id"))
        audience = selectors.audience_of(product, config.get("audience_id"))
        unknown = {
            name: ["Unknown, or not confirmed."]
            for name, found in (("goal_id", goal), ("audience_id", audience))
            if config.get(name) and found is None
        }
        if unknown:
            raise ValidationError(unknown)
        config["goal_id"] = str(goal.pk) if goal else None
        config["audience_id"] = str(audience.pk) if audience else None
        starts_on = config.get("starts_on")
        period = period_of(product, starts_on, config["duration_days"])
        config["starts_on"] = period["starts_on"]
        brief = GenerationBrief.objects.create(
            product=product, config=config, requested_by_name=user.full_name
        )
        run = agent.start(
            user,
            product_id,
            GENERATE,
            input={"brief_id": str(brief.pk)},
            trigger=Trigger.MANUAL,
        )
        GenerationBrief.objects.filter(pk=brief.pk).update(run_id=run.pk)
    return run


def create_manual(user, product_id, *, starts_on=None, duration_days=DEFAULT_DURATION):
    """A draft written by hand: the period and the primary goal are filled in, nothing else."""
    with product_write(user, product_id, "content.edit") as product:
        content = {"period": period_of(product, starts_on, duration_days)}
        if goal := selectors.goal_of(product):
            objective = goal_objective(goal, content_language(product.workspace))
            content["objectives"] = sections.clean("objectives", {"items": [objective]})
        return drafts.create(
            product,
            content=content,
            author=Author.PERSON,
            created_by_name=user.full_name,
            change_summary="Written by hand",
        )


def copy_version(user, product_id, version_id):
    with product_write(user, product_id, "content.edit") as product:
        source = _get(product, version_id)
        return drafts.create(
            product,
            content=source.content,
            based_on=source,
            author=Author.PERSON,
            created_by_name=user.full_name,
            config=source.config,
            change_summary=f"Copy of {source.number}",
        )


def _person_value(section, value, before) -> dict:
    """Checked, with what only the server may say: where each target comes from."""
    value = sections.clean(section, value)
    if section == "objectives":
        known = {item["name"]: item for item in (before or {}).get("items", [])}
        for item in value["items"]:
            old = known.get(item["name"])
            if item["target"] is None:
                item["target_source"] = None
            elif old and old["target"] == item["target"]:
                item["target_source"] = old["target_source"]
            else:
                item["target_source"] = "person"
    return value


def _put_section(product, version, section, value, *, user):
    value = _person_value(section, value, version.content.get(section))
    if section == "themes":
        content = {**version.content, "themes": value}
        if sections.outside_period(content):
            raise ValidationError({"content": ["Every theme must lie within the period."]})
    if value == version.content.get(section):
        return
    drafts.write(version, {section: value}, by_person=True)
    drafts.notify_ready(product, version, exclude_user=user)


def edit_section(user, product_id, version_id, section, *, revision, content):
    with product_write(user, product_id, "content.edit") as product:
        version = _get(product, version_id)
        _check_draft(version)
        _check_revision(version, revision)
        _put_section(product, version, section, content, user=user)
    return version


def request_revision(user, product_id, version_id, *, section, instructions, content=None):
    """Ask Mavio for a new text of one section. The draft is not touched."""
    with product_write(user, product_id, "content.edit") as product:
        version = _get(product, version_id)
        _check_draft(version)
        if section == "period":
            raise ValidationError({"section": ["The period is set by a person."]})
        base = version.content.get(section) if content is None else content
        if base is None:
            raise _conflict("section_empty", "This section has nothing to revise yet.")
        suggestion = SectionSuggestion.objects.create(
            product=product,
            version=version,
            section=section,
            instructions=instructions,
            base=sections.clean(section, base),
        )
        run = agent.start(
            user,
            product_id,
            REVISE,
            input={"suggestion_id": str(suggestion.pk)},
            trigger=Trigger.MANUAL,
        )
        suggestion.run_id = run.pk
        suggestion.save(update_fields=["run_id", "updated_at"])
    return suggestion


def _suggestion(product, version_id, suggestion_id) -> SectionSuggestion:
    suggestion = SectionSuggestion.objects.filter(
        pk=suggestion_id, version_id=version_id, product=product
    ).first()
    if suggestion is None:
        raise Http404
    return suggestion


def accept_suggestion(user, product_id, version_id, suggestion_id, *, revision):
    """A person puts the suggestion into the draft they see."""
    with product_write(user, product_id, "content.edit") as product:
        suggestion = _suggestion(product, version_id, suggestion_id)
        version = _get(product, version_id)
        if suggestion.status == SuggestionStatus.ACCEPTED:
            return version
        if suggestion.status != SuggestionStatus.READY:
            raise _conflict("suggestion_not_ready", "There is no suggestion to accept.")
        _check_draft(version)
        _check_revision(version, revision)
        _put_section(product, version, suggestion.section, suggestion.content, user=user)
        suggestion.status = SuggestionStatus.ACCEPTED
        suggestion.save(update_fields=["status", "updated_at"])
    return version


def discard_suggestion(user, product_id, version_id, suggestion_id):
    with product_write(user, product_id, "content.edit") as product:
        suggestion = _suggestion(product, version_id, suggestion_id)
        if suggestion.status == SuggestionStatus.ACCEPTED:
            raise _conflict("suggestion_not_ready", "This suggestion was accepted already.")
        suggestion.status = SuggestionStatus.DISCARDED
        suggestion.save(update_fields=["status", "updated_at"])
    return suggestion


def _audit(product, version, action, summary, *, user, ip, metadata):
    # Numbers only: the title and the text of a strategy stay out of the history.
    record(
        product.workspace,
        action,
        actor=user,
        ip=ip,
        target=version,
        target_label=version.number,
        summary=summary,
        metadata=metadata,
        product=product,
    )


def _check_approvable(version, number, content_hash):
    if number != version.number or content_hash != sections.content_hash(
        version.number, version.content
    ):
        raise _conflict(
            "version_conflict",
            "This is not the content you saw. Load the draft again.",
            {"revision": version.revision},
        )
    absent = sections.missing(version.content)
    if absent:
        raise _conflict(
            "strategy_incomplete", "Some sections are missing.", {"missing_sections": absent}
        )
    if sections.outside_period(version.content):
        raise _conflict(
            "strategy_incomplete",
            "Some themes lie outside the period.",
            {"missing_sections": [], "themes_outside_period": True},
        )


def approve(user, product_id, version_id, *, ip, number, content_hash):
    """Activate exactly what the person saw; the version that was active is superseded."""
    try:
        with product_write(user, product_id, "strategy.approve") as product:
            version = _get(product, version_id)
            if version.status == VersionStatus.ACTIVE and version.approved_hash == content_hash:
                return version
            _check_draft(version)
            _check_approvable(version, number, content_hash)
            now = timezone.now()
            previous = StrategyVersion.objects.filter(
                product=product, status=VersionStatus.ACTIVE
            ).first()
            if previous:
                previous.status = VersionStatus.SUPERSEDED
                previous.save(update_fields=["status", "updated_at"])
            version.status = VersionStatus.ACTIVE
            version.approved_at, version.approved_by = now, user
            version.approved_by_name, version.approved_hash = user.full_name, content_hash
            version.save(
                update_fields=[
                    "status",
                    "approved_at",
                    "approved_by",
                    "approved_by_name",
                    "approved_hash",
                    "updated_at",
                ]
            )
            _audit(
                product,
                version,
                Action.STRATEGY_APPROVED,
                f"Approved strategy {version.number} of {product.name}",
                user=user,
                ip=ip,
                metadata={
                    "number": version.number,
                    "content_hash": content_hash,
                    "superseded": previous.number if previous else None,
                },
            )
    except IntegrityError as error:
        # The database allows one active version; reached only if the lock did not serialise.
        if "strategy_one_active" not in str(error):
            raise
        raise _conflict("version_conflict", "Another version was just approved.") from None
    return version


def reject(user, product_id, version_id, *, ip, reason=""):
    with product_write(user, product_id, "strategy.approve") as product:
        version = _get(product, version_id)
        if version.status == VersionStatus.REJECTED:
            return version
        _check_draft(version)
        version.status = VersionStatus.REJECTED
        version.rejected_at, version.rejected_by_name = timezone.now(), user.full_name
        version.rejection_reason = reason
        version.save(
            update_fields=[
                "status",
                "rejected_at",
                "rejected_by_name",
                "rejection_reason",
                "updated_at",
            ]
        )
        _audit(
            product,
            version,
            Action.STRATEGY_REJECTED,
            f"Rejected strategy {version.number} of {product.name}",
            user=user,
            ip=ip,
            metadata={"number": version.number},
        )
    return version
