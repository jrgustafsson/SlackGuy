import logging
import time

import anthropic

from src.config import settings

logger = logging.getLogger(__name__)

_client: anthropic.Anthropic | None = None
_async_client: anthropic.AsyncAnthropic | None = None
_gemini_client = None  # Lazy-loaded google.genai.Client

MAX_RETRIES = 6
RETRY_DELAYS = [4, 8, 16, 32, 64, 120]  # seconds
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"


def _is_gemini(model: str | None) -> bool:
    return bool(model and model.startswith("gemini-"))


def _is_usage_limit_error(exc: Exception) -> bool:
    """Detect hard Anthropic usage-limit blocks (not transient rate limits)."""
    msg = str(exc).lower()
    return "usage limit" in msg or "api usage limit" in msg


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


def _get_gemini_client():
    global _gemini_client
    if _gemini_client is None:
        from google import genai
        _gemini_client = genai.Client(api_key=settings.google_api_key)
    return _gemini_client


def _cacheable_system(system: str) -> list[dict]:
    """Wrap system prompt with cache_control for Anthropic prompt caching.

    Cached system prompts cost 90% less on cache hits (5-minute TTL,
    auto-extended on each hit). First call pays a 25% write premium.
    """
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]


def _gemini_chat_sync(
    prompt: str, system: str, model: str, max_tokens: int, temperature: float,
    stop_sequences: list[str] | None = None,
) -> str:
    """Synchronous Gemini chat via google-genai."""
    from google.genai import types

    client = _get_gemini_client()
    contents = []
    if system:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=f"[System] {system}")]))
        contents.append(types.Content(role="model", parts=[types.Part.from_text(text="Understood.")]))
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=prompt)]))

    config_kwargs: dict = {
        "temperature": temperature,
        "max_output_tokens": max_tokens,
    }
    if stop_sequences:
        config_kwargs["stop_sequences"] = stop_sequences

    for attempt in range(MAX_RETRIES):
        try:
            response = client.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(**config_kwargs),
            )
            return getattr(response, "text", "") or ""
        except Exception as e:
            if ("rate" in str(e).lower() or "429" in str(e) or "quota" in str(e).lower()) and attempt < MAX_RETRIES - 1:
                delay = RETRY_DELAYS[attempt]
                logger.warning("Gemini rate limited, retrying in %ds (attempt %d/%d)", delay, attempt + 1, MAX_RETRIES)
                time.sleep(delay)
            else:
                raise


def chat(
    prompt: str,
    system: str = "",
    model: str | None = None,
    max_tokens: int = 1024,
    temperature: float = 0.3,
    stop_sequences: list[str] | None = None,
) -> str:
    resolved_model = model or settings.synthesis_model
    logger.info("chat() model=%s, prompt_len=%d", resolved_model, len(prompt))
    if _is_gemini(resolved_model):
        return _gemini_chat_sync(prompt, system, resolved_model, max_tokens, temperature, stop_sequences)

    client = get_client()
    messages = [{"role": "user", "content": prompt}]
    kwargs: dict = {
        "model": resolved_model,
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
        except (anthropic.BadRequestError, anthropic.APIStatusError) as e:
            if _is_usage_limit_error(e) and settings.google_api_key:
                logger.warning("Anthropic usage limit hit, falling back to Gemini (%s)", GEMINI_FALLBACK_MODEL)
                return _gemini_chat_sync(prompt, system, GEMINI_FALLBACK_MODEL, max_tokens, temperature, stop_sequences)
            raise


async def _gemini_achat(
    prompt: str, system: str, model: str, max_tokens: int, temperature: float,
) -> str:
    """Async Gemini chat via google-genai."""
    import asyncio
    from google.genai import types

    client = _get_gemini_client()
    contents = []
    if system:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=f"[System] {system}")]))
        contents.append(types.Content(role="model", parts=[types.Part.from_text(text="Understood.")]))
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=prompt)]))

    for attempt in range(MAX_RETRIES):
        try:
            response = await client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(
                    temperature=temperature,
                    max_output_tokens=max_tokens,
                ),
            )
            return getattr(response, "text", "") or ""
        except Exception as e:
            if ("rate" in str(e).lower() or "429" in str(e) or "quota" in str(e).lower()) and attempt < MAX_RETRIES - 1:
                delay = RETRY_DELAYS[attempt]
                logger.warning("Gemini rate limited, retrying in %ds (attempt %d/%d)", delay, attempt + 1, MAX_RETRIES)
                await asyncio.sleep(delay)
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

    resolved_model = model or settings.synthesis_model
    logger.info("achat() model=%s, prompt_len=%d", resolved_model, len(prompt))
    if _is_gemini(resolved_model):
        return await _gemini_achat(prompt, system, resolved_model, max_tokens, temperature)

    client = get_async_client()
    messages = [{"role": "user", "content": prompt}]
    kwargs: dict = {
        "model": resolved_model,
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
        except (anthropic.BadRequestError, anthropic.APIStatusError) as e:
            if _is_usage_limit_error(e) and settings.google_api_key:
                logger.warning("Anthropic usage limit hit, falling back to Gemini (%s)", GEMINI_FALLBACK_MODEL)
                return await _gemini_achat(prompt, system, GEMINI_FALLBACK_MODEL, max_tokens, temperature)
            raise
