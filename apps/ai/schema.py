"""One JSON schema per Pydantic model, within what every provider accepts.

Constraints the providers reject or ignore are moved into the descriptions, so that the model still
hears of them; Pydantic checks them on the answer.
"""

from pydantic import BaseModel

_CONSTRAINTS = {
    "exclusiveMaximum": "Less than {}.",
    "exclusiveMinimum": "More than {}.",
    "format": "Format: {}.",
    "maxItems": "At most {} items.",
    "maxLength": "At most {} characters.",
    "maximum": "At most {}.",
    "minItems": "At least {} items.",
    "minLength": "At least {} characters.",
    "minimum": "At least {}.",
    "multipleOf": "A multiple of {}.",
    "pattern": "Must match the pattern {}.",
    "uniqueItems": "No repeated items.",
}
_DROPPED = frozenset(_CONSTRAINTS) | {"default", "discriminator"}
# Keys whose values map names to schemas: the names are not keywords.
_NAMED = frozenset({"properties", "$defs"})


def _strict(node):
    if isinstance(node, list):
        return [_strict(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        if key in _DROPPED:
            continue
        if key in _NAMED:
            result[key] = {name: _strict(item) for name, item in value.items()}
        else:
            result["anyOf" if key == "oneOf" else key] = _strict(value)
    hints = [
        text.format(node[key])
        for key, text in _CONSTRAINTS.items()
        if key in node and node[key] is not False
    ]
    if hints:
        result["description"] = " ".join(filter(None, [result.get("description"), *hints]))
    if result.get("type") == "object":
        if result.get("additionalProperties") or "properties" not in result:
            # Providers would silently return {} for a free-form mapping.
            raise ValueError("Structured output cannot hold a free-form mapping.")
        result["additionalProperties"] = False
        result["required"] = list(result["properties"])
    return result


def json_schema(model: type[BaseModel]) -> dict:
    return _strict(model.model_json_schema())
