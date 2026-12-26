"""What tokens cost, in USD. All prices are per million tokens."""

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


@dataclass(frozen=True)
class Price:
    rates: Rates
    long_threshold: int | None = None
    long_rates: Rates | None = None

    @classmethod
    def of(cls, model) -> "Price":
        """Of an `AIModel` or a catalogue entry, which name their prices alike."""
        long_rates = None
        if model.long_prompt_threshold is not None:
            long_rates = Rates(
                model.long_input_price,
                model.long_output_price,
                model.long_cache_read_price,
                model.long_cache_write_price,
            )
        rates = Rates(
            model.input_price,
            model.output_price,
            model.cache_read_price,
            model.cache_write_price,
        )
        return cls(rates, model.long_prompt_threshold, long_rates)

    def rates_for(self, prompt_tokens: int) -> Rates:
        if self.long_rates is not None and prompt_tokens > self.long_threshold:
            return self.long_rates
        return self.rates

    def applied(self, prompt_tokens: int) -> Rates:
        """The four rates actually charged for a prompt of this size, none left empty."""
        rates = self.rates_for(prompt_tokens)
        return Rates(
            rates.input,
            rates.output,
            _or(rates.cache_read, rates.input),
            _or(rates.cache_write, rates.input),
        )

    def cost(self, usage: Usage) -> Decimal:
        rates = self.applied(usage.prompt)
        total = (
            usage.input * rates.input
            + usage.output * rates.output
            + usage.cache_read * rates.cache_read
            + usage.cache_write * rates.cache_write
        )
        return (total / MILLION).quantize(PLACES, rounding=ROUND_UP)

    def highest_cost(self, prompt_tokens: int, output_tokens: int) -> Decimal:
        """The most one attempt can cost: the whole prompt written to the cache, all output
        used, at the long prices if the prompt could be that long."""
        rates = self.rates_for(prompt_tokens)
        dearest_input = max(rates.input, _or(rates.cache_write, rates.input))
        total = prompt_tokens * dearest_input + output_tokens * rates.output
        return (total / MILLION).quantize(PLACES, rounding=ROUND_UP)


def _or(value, default):
    return default if value is None else value
