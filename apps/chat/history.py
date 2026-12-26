"""What of a conversation the model is given: the newest messages, whole, within a size."""

from apps.ai.types import AssistantMessage, UserMessage
from apps.chat.models import MessageStatus, Role

MAX_MESSAGES = 20
MAX_CHARACTERS = 12_000


def earlier(conversation, before: int) -> list:
    """Messages before number `before`, oldest first. The newest is always whole; an older one
    that does not fit, and all before it, are left out."""
    found = (
        conversation.messages.filter(number__lt=before)
        .exclude(status=MessageStatus.PENDING)
        .exclude(text="")
        .order_by("-number")[:MAX_MESSAGES]
    )
    taken, size = [], 0
    for message in found:
        size += len(message.text)
        if taken and size > MAX_CHARACTERS:
            break
        taken.append(message)
    taken.reverse()
    while taken and taken[0].role == Role.ASSISTANT:
        taken.pop(0)
    items = []
    for message in taken:
        kind = UserMessage if message.role == Role.USER else AssistantMessage
        if items and isinstance(items[-1], kind):  # an unanswered message joins the next one
            items[-1] = kind(f"{items[-1].text}\n\n{message.text}")
        else:
            items.append(kind(message.text))
    return items
