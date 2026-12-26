"""Why a run or a stage ended badly: a safe code, whether trying again may help, and our message.
Provider and site messages are never kept."""

from celery.exceptions import SoftTimeLimitExceeded

from apps.ai import errors as ai_errors
from apps.intelligence import sync
from apps.usage.errors import BudgetExceeded

# code: (retryable, message)
_ERRORS = {
    "agent_paused": (True, "The agent was paused."),
    "product_archived": (False, "The product was archived."),
    "ai_not_configured": (True, "AI features are not available at the moment."),
    "ai_budget_exceeded": (True, "The monthly AI budget is used up."),
    "ai_unavailable": (True, "The AI service could not be reached."),
    "ai_rate_limited": (True, "The AI service is busy."),
    "ai_request_rejected": (False, "The AI service did not accept the request."),
    "ai_refused": (False, "The AI declined to do this."),
    # Thinking counts towards the limit and varies, so another attempt can fit.
    "ai_output_truncated": (True, "The answer was too long to finish."),
    "ai_invalid_output": (True, "The AI did not give a usable answer."),
    "worker_lost": (True, "The work was interrupted."),
    "access_lost": (False, "You no longer have access to this product."),
    "not_started": (True, "The work could not be started."),
    "sync_in_progress": (True, "The source was still being read."),
    "source_limit_reached": (True, "The product has too many sources to add its website."),
    "timeout": (True, "The work took too long."),
    "internal_error": (True, "Something went wrong on our side."),
    "strategy_not_ready": (True, "Confirmed knowledge, an audience or a goal is missing."),
    "plan_week_passed": (False, "The week that was to be planned is over."),
    "section_left_empty": (
        False,
        "A part was left empty: what was written for it could not be supported.",
    ),
}
# Reading a source failed: these cannot change by trying again.
_PERMANENT_FETCH = {
    "blocked_address",
    "url_not_allowed",
    "unsupported_content",
    "too_large",
    "encrypted_document",
    "too_many_pages",
    "unreadable_document",
}
_AI = (
    (ai_errors.ProviderUnavailable, "ai_unavailable"),
    (ai_errors.RateLimited, "ai_rate_limited"),
    (ai_errors.InvalidCredential, "ai_not_configured"),
    (ai_errors.ModelNotFound, "ai_not_configured"),
    (ai_errors.BadRequest, "ai_request_rejected"),
    (ai_errors.Refused, "ai_refused"),
    (ai_errors.OutputTruncated, "ai_output_truncated"),
    (ai_errors.InvalidOutput, "ai_invalid_output"),
)


class StageError(Exception):
    """A stage gives up with a code of this module or of source reading."""

    def __init__(self, code: str, *, warnings=()):
        super().__init__(code)
        self.code = code
        self.warnings = list(warnings)


def message(code: str) -> str:
    if code in _ERRORS:
        return _ERRORS[code][1]
    return sync.MESSAGES.get(code, _ERRORS["internal_error"][1])


def retryable(code: str) -> bool:
    if code in _ERRORS:
        return _ERRORS[code][0]
    return code not in _PERMANENT_FETCH


def classify(error: BaseException) -> tuple[str, dict | None]:
    """(code, details) of whatever a stage raised."""
    if isinstance(error, StageError):
        return error.code, None
    if isinstance(error, BudgetExceeded):
        # Not the amounts: who reads the run may not see the workspace's totals.
        return "ai_budget_exceeded", {name: error.details[name] for name in ("scope", "resets_at")}
    if isinstance(error, ai_errors.AINotConfigured):
        return "ai_not_configured", None
    for kind, code in _AI:
        if isinstance(error, kind):
            return code, None
    if isinstance(error, SoftTimeLimitExceeded):
        return "timeout", None
    return "internal_error", None
