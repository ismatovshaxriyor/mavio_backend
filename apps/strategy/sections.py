"""The typed sections of a strategy: the one definition that people's edits and AI output are
both checked against."""

import hashlib
import json
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from rest_framework import serializers

MAX_PERIOD_DAYS = 366


def _no_nul(value):
    # PostgreSQL cannot store it.
    return value.replace("\x00", "") if isinstance(value, str) else value


def _text(limit, minimum=1):
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=minimum, max_length=limit),
        BeforeValidator(_no_nul),
    ]


Name = _text(100)
Title = _text(150)
Short = _text(200)
Line = _text(300)
Text = _text(500)
Long = _text(2000)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Period(_Model):
    starts_on: date
    ends_on: date

    @model_validator(mode="after")
    def _ordered(self):
        if not 0 <= (self.ends_on - self.starts_on).days < MAX_PERIOD_DAYS:
            raise ValueError("The period must end after it starts and last at most a year.")
        return self


class Direction(_Model):
    title: Title
    summary: Long
    rationale: Long


TargetSource = Literal["goal", "person", "assumption"]


class Objective(_Model):
    name: Short
    kpi: Name
    tracking: Literal["measured", "manual", "unavailable"]
    primary: bool = False
    target: Annotated[int, Field(ge=0, le=1_000_000_000)] | None = None
    cadence: Literal["weekly", "total"] | None = None
    # Set by the server: where the target comes from. "assumption" is illustrative only.
    target_source: TargetSource | None = None
    # Never invented: null until a person who knows it enters it.
    baseline: Annotated[int, Field(ge=0, le=1_000_000_000)] | None = None


class Objectives(_Model):
    items: Annotated[list[Objective], Field(min_length=1, max_length=6)]

    @model_validator(mode="after")
    def _one_primary(self):
        if sum(item.primary for item in self.items) != 1:
            raise ValueError("Exactly one objective must be the primary one.")
        return self


class AudienceChannel(_Model):
    audience: Short
    pain_points: Annotated[list[Line], Field(max_length=5)]
    desired_outcomes: Annotated[list[Line], Field(max_length=5)]
    channel: Literal["telegram"]
    posts_per_week: Annotated[int, Field(ge=1, le=21)]
    formats: Annotated[list[Name], Field(max_length=8)]


class Pillar(_Model):
    name: Name
    weight: Annotated[int, Field(ge=1, le=100)]
    description: Text
    social_proof: bool = False


class Pillars(_Model):
    items: Annotated[list[Pillar], Field(min_length=3, max_length=5)]

    @model_validator(mode="after")
    def _weights(self):
        if sum(item.weight for item in self.items) != 100:
            raise ValueError("The pillar weights must add up to 100.")
        if len({item.name.casefold() for item in self.items}) != len(self.items):
            raise ValueError("Every pillar needs its own name.")
        return self


class Theme(_Model):
    title: Title
    description: Text
    pillar: _text(100, 0) = ""  # the name of one of the pillars, or empty
    starts_on: date
    ends_on: date

    @model_validator(mode="after")
    def _ordered(self):
        if self.ends_on < self.starts_on:
            raise ValueError("A theme cannot end before it starts.")
        return self


class Themes(_Model):
    items: Annotated[list[Theme], Field(min_length=1, max_length=12)]


class Risks(_Model):
    assumptions: Annotated[list[Text], Field(max_length=15)]
    tracking_limits: Annotated[list[Text], Field(max_length=10)]
    risks: Annotated[list[Text], Field(max_length=10)]


# In the order they are shown. Every one is required for approval.
SECTIONS: dict[str, tuple[str, type[BaseModel]]] = {
    "period": ("Strategy period", Period),
    "direction": ("Executive direction and rationale", Direction),
    "objectives": ("Objectives and KPIs", Objectives),
    "audience_channel": ("Audience and channel", AudienceChannel),
    "pillars": ("Content pillars", Pillars),
    "themes": ("Campaign themes", Themes),
    "risks": ("Assumptions, tracking limits and risks", Risks),
}


class Sections(BaseModel):
    """All sections of a version; a partial draft has nulls."""

    period: Period | None
    direction: Direction | None
    objectives: Objectives | None
    audience_channel: AudienceChannel | None
    pillars: Pillars | None
    themes: Themes | None
    risks: Risks | None


def empty() -> dict:
    return dict.fromkeys(SECTIONS)


def missing(content) -> list[str]:
    return [name for name in SECTIONS if not content.get(name)]


def clean(section: str, value) -> dict:
    """The section as it is stored; a DRF ValidationError under `content` if it does not fit."""
    try:
        model = SECTIONS[section][1].model_validate(value)
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, item['loc'])) or section}: {item['msg']}"
            for item in error.errors()
        ]
        raise serializers.ValidationError({"content": problems[:20]}) from None
    return model.model_dump(mode="json")


def outside_period(content) -> list[str]:
    """Titles of themes that do not lie within the period."""
    period, themes = content.get("period"), content.get("themes")
    if not period or not themes:
        return []
    return [
        theme["title"]
        for theme in themes["items"]
        if theme["starts_on"] < period["starts_on"] or theme["ends_on"] > period["ends_on"]
    ]


def content_hash(number: str, content) -> str:
    """Of exactly what a person sees and approves."""
    canonical = json.dumps(
        {"number": number, "sections": {name: content.get(name) for name in SECTIONS}},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def openapi_schema(model=None) -> dict:
    """A model (`Sections` by default) for the API schema, which has no null type: nullable fields
    are marked."""
    schema = (model or Sections).model_json_schema()
    definitions = schema.pop("$defs", {})

    def convert(node):
        if isinstance(node, list):
            return [convert(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return convert(definitions[node["$ref"].rpartition("/")[2]])
        options = node.get("anyOf", [])
        if {"type": "null"} in options:
            [value] = [option for option in options if option != {"type": "null"}]
            rest = {k: v for k, v in node.items() if k != "anyOf"}
            return {**convert(value), **convert(rest), "nullable": True}
        if "const" in node:
            node = {**node, "enum": [node["const"]]}
        result = {}
        for key, value in node.items():
            if key == "properties":
                result[key] = {name: convert(item) for name, item in value.items()}
            elif key not in ("const", "default", "title"):
                result[key] = convert(value)
        return result

    return convert(schema)
