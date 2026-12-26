from django.db import models


class Language(models.TextChoices):
    """Of the interface (a user's `lang_id`) and of generated content."""

    UZ = "uz", "Uzbek (Latin)"
    RU = "ru", "Russian"
    EN_US = "en-US", "English (US)"


# How a model is told which language to write in.
_PROMPT_NAMES = {
    Language.UZ: "Uzbek in the Latin script, with oʻ and gʻ written correctly, never in Cyrillic",
    Language.RU: "Russian",
    Language.EN_US: "English (US)",
}


def content_language(workspace, preferred="") -> str:
    """`preferred` if it is offered, else the workspace's language. A stored setting of an old
    record can name a language that no longer exists."""
    for code in (preferred, workspace.default_language):
        if code in Language.values:
            return code
    return Language.EN_US


def language_name(code: str) -> str:
    return _PROMPT_NAMES[Language(code)]
