from __future__ import annotations

from .base import LLMProvider, ProviderConfig


def get_provider(cfg: ProviderConfig) -> LLMProvider:
    # google / groq / openrouter are OpenAI-compatible endpoints with a preset base URL
    if cfg.provider in ("vllm", "openai_compatible", "google", "groq", "openrouter"):
        from .openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(cfg)
    if cfg.provider == "anthropic":
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider(cfg)
    raise ValueError(f"unknown provider {cfg.provider!r}")
