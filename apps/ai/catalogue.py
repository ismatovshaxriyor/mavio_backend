"""The models an administrator can add with one action, with their list prices.

Prices in USD per million tokens, confirmed on the providers' pages on 2026-12-26. After adding,
the database is what counts: change prices there, and update this file for new installations.
"""

from dataclasses import dataclass
from decimal import Decimal

from apps.ai.models import Alias

ANTHROPIC_PRICING = "https://platform.claude.com/docs/en/about-claude/pricing"
OPENAI_PRICING = "https://developers.openai.com/api/docs/pricing"
GEMINI_PRICING = "https://aistudio.google.com/docs/pricing"


def _d(value):
    return None if value is None else Decimal(value)


@dataclass(frozen=True)
class Known:
    adapter: str
    model_id: str
    display_name: str
    source: str
    input_price: Decimal
    output_price: Decimal
    cache_read_price: Decimal | None
    cache_write_price: Decimal | None
    context_window: int
    max_output_tokens: int
    default_effort: str
    long_prompt_threshold: int | None = None
    long_input_price: Decimal | None = None
    long_output_price: Decimal | None = None
    long_cache_read_price: Decimal | None = None
    long_cache_write_price: Decimal | None = None
    # The model the provider's API retries on after a safety refusal.
    refusal_fallback: str = ""
    # An image model: the price of image output, and the most one 1K image is billed as.
    image_output: str = "unknown"
    image_output_price: Decimal | None = None
    image_max_tokens: int | None = None


def _known(adapter, model_id, name, source, prices, window, output, effort, *, long=None, **kw):
    if long is not None:
        threshold, *rates = long
        names = ("input", "output", "cache_read", "cache_write")
        kw |= {f"long_{n}_price": _d(rate) for n, rate in zip(names, rates, strict=True)}
        kw["long_prompt_threshold"] = threshold
    return Known(adapter, model_id, name, source, *map(_d, prices), window, output, effort, **kw)


MODELS = (
    _known(
        "anthropic",
        "claude-opus-5-6",
        "Claude Opus 5.6",
        ANTHROPIC_PRICING,
        ("4", "20", "0.20", "5"),
        1_000_000,
        128_000,
        "medium",
        refusal_fallback="claude-opus-4-8",
    ),
    _known(
        "anthropic",
        "claude-haiku-5-5",
        "Claude Haiku 5.5",
        ANTHROPIC_PRICING,
        ("0.10", "0.50", "0.01", "0.125"),
        1_000_000,
        128_000,
        "low",
        long=(100_000, "0.50", "2.50", "0.05", "0.625"),
    ),
    # Only the refusal fallback of Opus 5.6; it is not in any route.
    _known(
        "anthropic",
        "claude-opus-4-8",
        "Claude Opus 4.8",
        ANTHROPIC_PRICING,
        ("5", "25", "0.50", "6.25"),
        1_000_000,
        128_000,
        "medium",
    ),
    _known(
        "openai",
        "gpt-6.2-sol",
        "GPT-6.2 Sol",
        OPENAI_PRICING,
        ("2", "10", "0.10", "2.50"),
        1_050_000,
        128_000,
        "medium",
        long=(272_000, "4", "15", "0.20", "5"),
    ),
    _known(
        "openai",
        "gpt-6-luna",
        "GPT-6 Luna",
        OPENAI_PRICING,
        ("0.10", "0.50", "0.01", "0.125"),
        1_050_000,
        128_000,
        "low",
        long=(272_000, "0.20", "0.75", "0.02", "0.25"),
    ),
    _known(
        "gemini",
        "gemini-4-carbon",
        "Gemini 4 Carbon",
        GEMINI_PRICING,
        ("4", "20", "0.20", None),
        1_048_576,
        65_536,
        "medium",
    ),
    _known(
        "gemini",
        "gemini-3.5-flash-lite",
        "Gemini 3.5 Flash-Lite",
        GEMINI_PRICING,
        ("0.30", "2.50", "0.03", None),
        1_048_576,
        65_536,
        "low",
    ),
)


# Image models. TO BE CONFIRMED before first use: these figures come from a summary of
# Google's pricing page (GEMINI_PRICING, 2026-12-26), not from the page itself. A 1K image is
# said to cost about 0.0336 USD, which is 1120 tokens at 30 USD per million. The context
# window and the output limit are our own caution, not the provider's figures.
def _image(model_id, name, input_price, text_price):
    return _known(
        "gemini",
        model_id,
        name,
        GEMINI_PRICING,
        (input_price, text_price, None, None),
        32_768,
        8192,
        "",
        image_output="yes",
        image_output_price=Decimal("30"),
        image_max_tokens=1120,
    )


MODELS += (
    _image("gemini-nano-banana-3", "Gemini Nano Banana 3", "1.50", "7.50"),
    _image("gemini-3.1-flash-lite-image", "Gemini 3.1 Flash-Lite Image", "0.25", "1.50"),
)

DEFAULT_ROUTES = {
    Alias.REASONING: ("claude-opus-5-6", "gpt-6.2-sol", "gemini-4-carbon"),
    Alias.FAST: ("claude-haiku-5-5", "gemini-3.5-flash-lite", "gpt-6-luna"),
    Alias.IMAGE: ("gemini-nano-banana-3", "gemini-3.1-flash-lite-image"),
}


def known(adapter: str, model_id: str) -> Known | None:
    return next((m for m in MODELS if m.adapter == adapter and m.model_id == model_id), None)
