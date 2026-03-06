import logging
import time

import anthropic

from src.config import settings

logger = logging.getLogger(__name__)

_client: anthropic.Anthropic | None = None
_async_client: anthropic.AsyncAnthropic | None = None

MAX_RETRIES = 6
RETRY_DELAYS = [4, 8, 16, 32, 64, 120]  # seconds


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    return _client


def get_async_client() -> anthropic.AsyncAnthropic:
    global _async_client
    if _async_client is None:
        _async_client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    return _async_client


def _cacheable_system(system: str) -> list[dict]:
    """Wrap system prompt with cache_control for Anthropic prompt caching.

    Cached system prompts cost 90% less on cache hits (5-minute TTL,
    auto-extended on each hit). First call pays a 25% write premium.
    """
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]


def chat(
    prompt: str,
    system: str = "",
    model: str | None = None,
    max_tokens: int = 1024,
    temperature: float = 0.3,
    stop_sequences: list[str] | None = None,
) -> str:
    client = get_client()
    messages = [{"role": "user", "content": prompt}]
    kwargs: dict = {
        "model": model or settings.synthesis_model,
        "max_tokens": max_tokens,
        "messages": messages,
        "temperature": temperature,
    }
    if system:
        kwargs["system"] = _cacheable_system(system)
    if stop_sequences:
        kwargs["stop_sequences"] = stop_sequences

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(**kwargs)
            if not response.content:
                return ""
            usage = response.usage
            cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
            if cache_read:
                logger.debug("Prompt cache hit: %d tokens read from cache", cache_read)
            return response.content[0].text
        except anthropic.RateLimitError:
            if attempt < MAX_RETRIES - 1:
                delay = RETRY_DELAYS[attempt]
                logger.warning("Rate limited, retrying in %ds (attempt %d/%d)", delay, attempt + 1, MAX_RETRIES)
                time.sleep(delay)
            else:
                raise
        except anthropic.APIConnectionError:
            if attempt < MAX_RETRIES - 1:
                delay = RETRY_DELAYS[attempt]
                logger.warning("API connection error, retrying in %ds (attempt %d/%d)", delay, attempt + 1, MAX_RETRIES)
                time.sleep(delay)
            else:
                raise


async def achat(
    prompt: str,
    system: str = "",
    model: str | None = None,
    max_tokens: int = 1024,
    temperature: float = 0.3,
) -> str:
    import asyncio

    client = get_async_client()
    messages = [{"role": "user", "content": prompt}]
    kwargs: dict = {
        "model": model or settings.synthesis_model,
        "max_tokens": max_tokens,
        "messages": messages,
        "temperature": temperature,
    }
    if system:
        kwargs["system"] = _cacheable_system(system)

    for attempt in range(MAX_RETRIES):
        try:
            response = await client.messages.create(**kwargs)
            if not response.content:
                return ""
            usage = response.usage
            cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
            if cache_read:
                logger.debug("Prompt cache hit: %d tokens read from cache", cache_read)
            return response.content[0].text
        except anthropic.RateLimitError:
            if attempt < MAX_RETRIES - 1:
                delay = RETRY_DELAYS[attempt]
                logger.warning("Rate limited, retrying in %ds (attempt %d/%d)", delay, attempt + 1, MAX_RETRIES)
                await asyncio.sleep(delay)
            else:
                raise
        except anthropic.APIConnectionError:
            if attempt < MAX_RETRIES - 1:
                delay = RETRY_DELAYS[attempt]
                logger.warning("API connection error, retrying in %ds (attempt %d/%d)", delay, attempt + 1, MAX_RETRIES)
                await asyncio.sleep(delay)
            else:
                raise
