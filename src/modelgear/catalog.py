"""Providers the control page knows, so connecting one needs only a key.

Addresses checked against the live services on 2026-12-21. Any other service that speaks the
Anthropic or OpenAI format can be added by its address.
"""

from __future__ import annotations

from dataclasses import dataclass

from modelgear.config import Provider


@dataclass(frozen=True)
class Known:
    label: str
    base_url: str
    key_page: str | None = None
    format: str = "openai"
    auth: str = "bearer"
    note: str = ""
    models_url: str | None = None  # where it lists its models, if not in the usual place
    key_env: str | None = None

    def provider(self) -> Provider:
        return Provider(
            base_url=self.base_url, format=self.format, auth=self.auth, key_env=self.key_env
        )


CATALOG = {
    "anthropic": Known(
        "Anthropic",
        "https://api.anthropic.com",
        "https://platform.claude.com/settings/keys",
        format="anthropic",
        auth="x-api-key",
        note="Claude models",
        key_env="ANTHROPIC_API_KEY",
    ),
    "openai": Known(
        "OpenAI",
        "https://api.openai.com/v1",
        "https://platform.openai.com/api-keys",
        note="GPT models",
        key_env="OPENAI_API_KEY",
    ),
    "gemini": Known(
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "https://aistudio.google.com/apikey",
        note="Gemini models",
        key_env="GEMINI_API_KEY",
    ),
    "openrouter": Known(
        "OpenRouter",
        "https://openrouter.ai/api",
        "https://openrouter.ai/settings/keys",
        format="anthropic",
        note="Hundreds of models with one key, some free",
        key_env="OPENROUTER_API_KEY",
    ),
    "groq": Known(
        "Groq",
        "https://api.groq.com/openai/v1",
        "https://console.groq.com/keys",
        note="Open models, very fast",
        key_env="GROQ_API_KEY",
    ),
    "deepseek": Known(
        "DeepSeek",
        "https://api.deepseek.com/anthropic",
        "https://platform.deepseek.com/api_keys",
        format="anthropic",
        auth="x-api-key",
        note="Low-cost models",
        models_url="https://api.deepseek.com/models",
        key_env="DEEPSEEK_API_KEY",
    ),
    "mistral": Known(
        "Mistral",
        "https://api.mistral.ai/v1",
        "https://console.mistral.ai/api-keys",
        note="Mistral models",
        key_env="MISTRAL_API_KEY",
    ),
    "cerebras": Known(
        "Cerebras",
        "https://api.cerebras.ai/v1",
        "https://cloud.cerebras.ai",
        note="Open models, very fast",
        key_env="CEREBRAS_API_KEY",
    ),
    "together": Known(
        "Together AI",
        "https://api.together.xyz/v1",
        "https://api.together.ai/settings/api-keys",
        note="Many open models",
        key_env="TOGETHER_API_KEY",
    ),
    "fireworks": Known(
        "Fireworks",
        "https://api.fireworks.ai/inference/v1",
        "https://app.fireworks.ai/settings/users/api-keys",
        note="Many open models",
        key_env="FIREWORKS_API_KEY",
    ),
    "xai": Known(
        "xAI",
        "https://api.x.ai/v1",
        "https://console.x.ai",
        note="Grok models",
        key_env="XAI_API_KEY",
    ),
    "sarvam": Known(
        "Sarvam AI",
        "https://api.sarvam.ai/v1",
        "https://dashboard.sarvam.ai",
        note="Made for Indian languages",
        key_env="SARVAM_API_KEY",
    ),
    "ollama": Known(
        "Ollama",
        "http://localhost:11434/v1",
        auth="none",
        note="Models on this computer, no key needed",
    ),
    "lmstudio": Known(
        "LM Studio",
        "http://localhost:1234/v1",
        auth="none",
        note="Models on this computer, no key needed",
    ),
}


def models_url(name: str, provider: Provider) -> str:
    known = CATALOG.get(name)
    if known and known.models_url and known.base_url == provider.base_url:
        return known.models_url
    return provider.base_url + ("/v1/models" if provider.format == "anthropic" else "/models")
