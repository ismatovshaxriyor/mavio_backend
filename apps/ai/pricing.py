"""What tokens and images cost, in USD. Token prices are per million tokens; `per_image` is for
providers that bill an image as a whole."""

from dataclasses import dataclass
from decimal import ROUND_UP, Decimal

from apps.ai.types import Usage

MILLION = Decimal(1_000_000)
PLACES = Decimal("0.00000001")


@dataclass(frozen=True)
class Rates:
    input: Decimal
    output: Decimal
    cache_read: Decimal | None = None
    cache_write: Decimal | None = None
    image: Decimal | None = None  # per million image output tokens
    per_image: Decimal | None = None


@dataclass(frozen=True)
class Price:
    rates: Rates
    long_threshold: int | None = None
    long_rates: Rates | None = None

    @classmethod
    def of(cls, model) -> "Price":
        """Of an `AIModel` or a catalogue entry, which name their prices alike."""
        images = {
            "image": getattr(model, "image_output_price", None),
            "per_image": getattr(model, "price_per_image", None),
        }
        long_rates = None
        if model.long_prompt_threshold is not None:
            long_rates = Rates(
                model.long_input_price,
                model.long_output_price,
                model.long_cache_read_price,
                model.long_cache_write_price,
                **images,
            )
        rates = Rates(
            model.input_price,
            model.output_price,
            model.cache_read_price,
            model.cache_write_price,
            **images,
        )
        return cls(rates, model.long_prompt_threshold, long_rates)

    def rates_for(self, prompt_tokens: int) -> Rates:
        if self.long_rates is not None and prompt_tokens > self.long_threshold:
            return self.long_rates
        return self.rates

    def applied(self, prompt_tokens: int) -> Rates:
        """The rates actually charged for a prompt of this size: the four of tokens never left
        empty, the two of images only where the model makes them."""
        rates = self.rates_for(prompt_tokens)
        image = rates.image
        if image is None and rates.per_image is not None:
            image = Decimal(0)  # billed as a whole, so its tokens are not billed again
        return Rates(
            rates.input,
            rates.output,
            _or(rates.cache_read, rates.input),
            _or(rates.cache_write, rates.input),
            image,
            rates.per_image,
        )

    def cost(self, usage: Usage) -> Decimal:
        rates = self.applied(usage.prompt)
        total = (
            usage.input * rates.input
            + usage.output * rates.output
            + usage.cache_read * rates.cache_read
            + usage.cache_write * rates.cache_write
            + usage.image * _or(rates.image, rates.output)
        )
        total += usage.images * _or(rates.per_image, 0) * MILLION
        return (total / MILLION).quantize(PLACES, rounding=ROUND_UP)

    def highest_cost(
        self, prompt_tokens: int, output_tokens: int, image_tokens: int = 0, images: int = 0
    ) -> Decimal:
        """The most one attempt can cost: the whole prompt written to the cache, all output
        used, at the long prices if the prompt could be that long."""
        rates = self.applied(prompt_tokens)
        dearest_input = max(rates.input, rates.cache_write)
        total = prompt_tokens * dearest_input + output_tokens * rates.output
        total += image_tokens * _or(rates.image, rates.output)
        total += images * _or(rates.per_image, 0) * MILLION
        return (total / MILLION).quantize(PLACES, rounding=ROUND_UP)


def _or(value, default):
    return default if value is None else value
