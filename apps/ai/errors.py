"""Our own errors. They carry a safe code and known token usage, never provider message text:
such messages can quote the prompt or the key."""

from rest_framework import status

from apps.ai.types import Usage
from apps.core.errors import APIError


class AIError(Exception):
    def __init__(
        self,
        code: str,
        *,
        attempts: list[tuple[str, Usage]] | None = None,
        billed: bool | None = None,
        interrupted: bool = False,
        seen_characters: int = 0,
    ):
        super().__init__(code)
        self.code = code
        # (provider model id, usage) for every attempt the provider will charge.
        self.attempts = attempts or []
        # False: certainly free. None: unknown, unless `attempts` says what was used.
        self.billed = billed
        # The answer broke off: `attempts` holds what was known by then, not the final count.
        self.interrupted = interrupted
        self.seen_characters = seen_characters

    @property
    def usage(self) -> Usage | None:
        if not self.attempts:
            return None
        return sum((usage for _, usage in self.attempts), Usage())


class ProviderUnavailable(AIError):
    """Connection failure, timeout, server error or overload."""


class RateLimited(AIError):
    def __init__(self, code: str, *, retry_after: int | None = None, **kwargs):
        super().__init__(code, **kwargs)
        self.retry_after = retry_after


class InvalidCredential(AIError):
    """The key or the account is refused, or its credit or spend limit is used up: an
    administrator has to act."""


class ModelNotFound(AIError):
    """This model is unknown or closed to the account. The credential itself may be fine."""


class BadRequest(AIError):
    pass


class Refused(AIError):
    """The model or the provider's safety system declined. Never sent to another vendor."""


class OutputTruncated(AIError):
    pass


class InvalidOutput(AIError):
    """The answer does not fit the requested structure."""

    def __init__(self, code: str, *, feedback: str = "", text: str = "", **kwargs):
        super().__init__(code, **kwargs)
        # Both go back to the same model in a repair request and nowhere else.
        self.feedback = feedback
        self.text = text


class AINotConfigured(APIError):
    def __init__(self):
        super().__init__(
            "ai_not_configured",
            "AI features are not available at the moment.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
