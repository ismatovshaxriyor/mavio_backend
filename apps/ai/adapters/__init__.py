"""The only modules that know a provider."""

from django.views.decorators.debug import sensitive_variables

from apps.ai import transport
from apps.ai.adapters.anthropic import AnthropicAdapter
from apps.ai.adapters.compatible import CompatibleAdapter
from apps.ai.adapters.gemini import GeminiAdapter
from apps.ai.adapters.openai import OpenAIAdapter

ADAPTERS = {
    "anthropic": AnthropicAdapter,
    "openai": OpenAIAdapter,
    "gemini": GeminiAdapter,
    "openai_compatible": CompatibleAdapter,
}


@sensitive_variables()
def build(adapter: str, *, api_key: str, base_url: str = ""):
    """`base_url` is used by the compatible adapter only; the others have a fixed address."""
    if adapter != "openai_compatible":
        base_url = transport.BASE_URLS[adapter]
    return ADAPTERS[adapter](api_key=api_key, base_url=base_url)
