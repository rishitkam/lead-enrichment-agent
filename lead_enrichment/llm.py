"""Groq client wrapper: retries, strict structured output and cost tracking."""

import logging
import time
from typing import Any, TypeVar

import groq
from groq import Groq
from pydantic import BaseModel, ValidationError

from .models import Usage

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# USD per 1M tokens (input, output): console.groq.com/docs/models, 31 Dec 2026.
PRICES: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-120b": (0.33, 0.71),
    "openai/gpt-oss-20b": (0.17, 0.36),
}
MAX_ATTEMPTS = 4
MAX_WAIT_SECONDS = 90.0


class LLMError(Exception):
    """The model could not produce a usable answer."""


class PromptTooLargeError(LLMError):
    """The request is over the model's size or per-minute token limit."""


def _retry_after(error: groq.APIStatusError, attempt: int) -> float:
    try:
        return float(error.response.headers["retry-after"]) + 1
    except (KeyError, ValueError):
        return 2.0**attempt


class LLMClient:
    def __init__(self, api_key: str) -> None:
        self._client = Groq(api_key=api_key, max_retries=0, timeout=60)

    def chat(self, usage: Usage, *, model: str, messages: list[Any], **options: Any) -> Any:
        """Send one request and return the message, adding its tokens to `usage`."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = self._client.chat.completions.create(
                    model=model, messages=messages, temperature=0,
                    reasoning_effort="low", **options,
                )
            except groq.APIStatusError as error:
                if error.status_code == 413:
                    raise PromptTooLargeError(str(error)) from error
                # 400 is retried only when the model itself produced malformed output.
                bad_generation = error.status_code == 400 and any(
                    code in str(error) for code in ("json_validate_failed", "tool_use_failed")
                )
                if not (error.status_code in (429, 498) or error.status_code >= 500
                        or bad_generation):
                    raise LLMError(f"Groq HTTP {error.status_code}: {error.message}") from error
                failure: Exception = error
                wait = _retry_after(error, attempt)
            except groq.APIConnectionError as error:  # includes timeouts
                failure, wait = error, 2.0**attempt
            else:
                self._record(usage, model, response.usage)
                return response.choices[0].message
            if attempt == MAX_ATTEMPTS or wait > MAX_WAIT_SECONDS:
                raise LLMError(f"Groq request failed: {failure}") from failure
            logger.warning("Groq %s, retrying in %.0fs", type(failure).__name__, wait)
            time.sleep(wait)
        raise AssertionError("unreachable")

    def extract(self, usage: Usage, *, model: str, system: str, user: str, schema: type[T]) -> T:
        """Return a validated `schema` instance using strict JSON Schema decoding."""
        message = self.chat(
            usage,
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_completion_tokens=1800,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__, "strict": True, "schema": schema.model_json_schema(),
                },
            },
        )
        try:
            return schema.model_validate_json(message.content or "")
        except ValidationError as error:
            raise LLMError(f"Invalid structured output: {error}") from error

    @staticmethod
    def _record(usage: Usage, model: str, tokens: Any) -> None:
        usage.llm_calls += 1
        if tokens is None:
            return
        usage.input_tokens += tokens.prompt_tokens
        usage.output_tokens += tokens.completion_tokens
        if model not in PRICES:
            logger.warning("No price for %s, so its cost is not included", model)
            return
        price_in, price_out = PRICES[model]
        cost = (tokens.prompt_tokens * price_in + tokens.completion_tokens * price_out) / 1e6
        usage.estimated_llm_cost_usd = round(usage.estimated_llm_cost_usd + cost, 6)
