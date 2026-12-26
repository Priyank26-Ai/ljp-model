from functools import lru_cache

from app.ai.base import AIError, AIProvider
from app.config import get_settings

_override: AIProvider | None = None


@lru_cache
def _build() -> AIProvider:
    s = get_settings()
    if s.ai_provider == "fake":
        from app.ai.fake import FakeProvider

        return FakeProvider()
    if s.ai_provider == "gemini":
        from app.ai.gemini import GeminiProvider

        return GeminiProvider()
    if s.ai_provider == "nvidia":
        from app.ai.nvidia import NvidiaProvider

        return NvidiaProvider()
    raise AIError(f"Unknown AI_PROVIDER '{s.ai_provider}'")


def get_ai_provider() -> AIProvider:
    return _override if _override is not None else _build()


def set_ai_provider(provider: AIProvider | None) -> None:
    """Test hook: force a provider (None restores the configured one)."""
    global _override
    _override = provider
