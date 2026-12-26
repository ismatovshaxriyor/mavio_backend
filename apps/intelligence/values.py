"""The shape of a fact's value, shared by the API and by detected values."""

from rest_framework.exceptions import ValidationError

from apps.core.text import flat
from apps.intelligence.models import FactKey

MAX_TEXT = 5000
MAX_ITEMS = 50
MAX_ITEM = 300
MAX_REJECTED = 20
LIST_KEYS = (FactKey.KEY_FEATURES, FactKey.LIMITATIONS)


def _text(value, limit):
    if not isinstance(value, str) or "\x00" in value:
        raise ValidationError({"value": ["Enter text."]})
    value = value.strip()
    if not value:
        raise ValidationError({"value": ["This field may not be blank."]})
    if len(value) > limit:
        raise ValidationError({"value": [f"Use at most {limit} characters."]})
    try:
        value.encode()
    except UnicodeError:
        raise ValidationError({"value": ["Enter valid text."]}) from None
    return value


def clean_value(key, value):
    if key not in LIST_KEYS:
        return _text(value, MAX_TEXT)
    if not isinstance(value, list) or not 0 < len(value) <= MAX_ITEMS:
        raise ValidationError({"value": [f"Enter a list of 1 to {MAX_ITEMS} items."]})
    return [_text(item, MAX_ITEM) for item in value]


def _comparable(value):
    if isinstance(value, list):
        return [" ".join(item.split()) for item in value]
    return " ".join(value.split())


def same(first, second) -> bool:
    """Equal apart from spacing."""
    return _comparable(first) == _comparable(second)


def is_rejected(fact, value) -> bool:
    return any(same(value, rejected) for rejected in fact.rejected_values)


def reject(fact, value) -> None:
    if not is_rejected(fact, value):
        fact.rejected_values = [*fact.rejected_values, value][-MAX_REJECTED:]


def new_items(fact, items) -> list[str]:
    """Items of a list fact that it does not hold and nobody has refused."""
    refused = [value for value in fact.rejected_values if isinstance(value, list)]
    known = {flat(item) for item in fact.value}
    known |= {flat(item) for value in refused for item in value}
    return [item for item in items if flat(item) not in known]
