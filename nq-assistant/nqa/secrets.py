"""API keys and webhook URLs: Windows Credential Manager (via keyring), never settings.json."""
from __future__ import annotations

import os

SERVICE = "NQAssistant"
NAMES = ("databento_api_key", "discord_webhook", "ntfy_topic", "anthropic_api_key")


def _check(name: str) -> None:
    if name not in NAMES:
        raise KeyError(name)


def get(name: str) -> str | None:
    _check(name)
    if v := os.environ.get(f"NQA_{name.upper()}"):
        return v
    try:
        import keyring
        return keyring.get_password(SERVICE, name)
    except Exception:
        return None


def put(name: str, value: str) -> None:
    _check(name)
    import keyring
    if value:
        keyring.set_password(SERVICE, name, value)
    elif keyring.get_password(SERVICE, name) is not None:
        keyring.delete_password(SERVICE, name)


def status() -> dict[str, bool]:
    return {n: bool(get(n)) for n in NAMES}
