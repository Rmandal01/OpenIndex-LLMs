"""Known providers, and building an adapter from a saved one. Keys live in the OS credential store."""

import ipaddress
from sqlite3 import Row
from urllib.parse import urlsplit

import keyring

from .. import limits
from .base import Provider
from .claude import Claude
from .openai_compat import OpenAICompatible
from .shared import SHARED, NotHere, Shared, only_shared

SERVICE = "Index"

PRESETS = [
    {"name": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1", "description": "GPT and o-series models"},
    {"name": "Anthropic", "kind": "anthropic", "base_url": "https://api.anthropic.com", "description": "Claude models"},
    {"name": "xAI", "kind": "openai", "base_url": "https://api.x.ai/v1", "description": "Grok models"},
    {
        "name": "Google Gemini", "kind": "openai", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "description": "Gemini models",
    },
    {"name": "DeepSeek", "kind": "openai", "base_url": "https://api.deepseek.com", "description": "DeepSeek chat and reasoning models"},
    {"name": "Mistral", "kind": "openai", "base_url": "https://api.mistral.ai/v1", "description": "Mistral and Codestral models"},
    {"name": "OpenRouter", "kind": "openai", "base_url": "https://openrouter.ai/api/v1", "description": "Hundreds of models with one key"},
]


def is_local(base_url: str) -> bool:
    host = urlsplit(base_url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_url(base_url: str) -> str:
    """Plain http would expose the key and the conversation, so it is only allowed on this machine."""
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query or parts.fragment:
        raise ValueError("Enter a full URL, like https://api.example.com/v1")
    if parts.scheme == "http" and not is_local(base_url):
        raise ValueError("Use https. Plain http is only allowed for servers on this computer.")
    if reason := limits.refused(base_url):
        raise ValueError(reason)
    return base_url.rstrip("/")


def build(kind: str, name: str, base_url: str, key: str | None) -> Provider:
    return Claude(name, base_url, key) if kind == "anthropic" else OpenAICompatible(name, base_url, key)


def from_row(row: Row) -> Provider:
    if row["id"] == SHARED and limits.current.provider:
        return Shared(limits.current.provider)
    if only_shared():
        return NotHere(row["name"])
    return build(row["kind"], row["name"], row["base_url"], keyring.get_password(SERVICE, row["id"]))


def save_key(provider_id: str, key: str) -> None:
    keyring.set_password(SERVICE, provider_id, key)


def delete_key(provider_id: str) -> None:
    if keyring.get_password(SERVICE, provider_id) is not None:
        keyring.delete_password(SERVICE, provider_id)
