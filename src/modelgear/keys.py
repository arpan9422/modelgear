"""Provider API keys: environment first, then the system keychain, then ~/.modelgear/.env."""

from __future__ import annotations

import os

import keyring
from dotenv import dotenv_values
from keyring.errors import KeyringError

from modelgear.config import Config, ConfigError, home

SERVICE = "modelgear"


def is_subscription_token(value: str) -> bool:
    """Claude login tokens. Anthropic does not allow other tools to route requests with them."""
    return value.startswith("sk-ant-oat")


def env_name(provider: str) -> str:
    return f"MODELGEAR_{provider.upper().replace('-', '_')}_API_KEY"


def find_key(provider: str, config: Config) -> tuple[str, str] | None:
    """Return (key, where it came from), or None."""
    names = [env_name(provider)]
    if extra := config.providers[provider].key_env:
        names.append(extra)

    found: tuple[str, str] | None = None
    for name in names:
        if value := os.environ.get(name, "").strip():
            found = value, f"environment variable {name}"
            break
    if not found:
        try:
            if value := keyring.get_password(SERVICE, provider):
                found = value, "system keychain"
        except KeyringError:
            pass  # no usable keychain, for example on a headless server
    if not found:
        env_file = home() / ".env"
        values = dotenv_values(env_file, interpolate=False) if env_file.exists() else {}
        for name in names:
            if value := (values.get(name) or "").strip():
                found = value, str(env_file)
                break
    if found and is_subscription_token(found[0]):
        raise ConfigError(
            f"The {provider} key from {found[1]} is a Claude subscription token. "
            "modelgear needs an API key from https://platform.claude.com."
        )
    return found


def load_keys(config: Config) -> dict[str, str]:
    return {p: found[0] for p in config.providers if (found := find_key(p, config))}


def save_key(provider: str, key: str) -> None:
    if is_subscription_token(key):
        raise ConfigError(
            "That is a Claude subscription token. modelgear needs an API key from "
            "https://platform.claude.com."
        )
    try:
        keyring.set_password(SERVICE, provider, key)
        stored = keyring.get_password(SERVICE, provider)
    except KeyringError:
        stored = None
    if stored != key:
        raise ConfigError(
            f"No system keychain is available. Put {env_name(provider)}=... in {home() / '.env'}"
        )


def delete_key(provider: str) -> bool:
    try:
        keyring.delete_password(SERVICE, provider)
        return True
    except KeyringError:
        return False
