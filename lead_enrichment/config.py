"""Runtime settings, read from the environment (.env)."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    groq_api_key: str
    tavily_api_key: str | None = None
    extraction_model: str = "openai/gpt-oss-120b"
    navigation_model: str = "openai/gpt-oss-20b"
    max_pages: int = 6  # including the homepage
    max_navigation_steps: int = 3
    # Kept low because Groq counts input + reserved output against tokens/minute.
    max_context_tokens: int = 4500
    page_timeout_ms: int = 25_000


def load_settings() -> Settings:
    """Build settings from the environment, failing early on a missing key."""
    load_dotenv()
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise ValueError("GROQ_API_KEY is missing. Copy .env.example to .env and add it.")
    return Settings(
        groq_api_key=key,
        tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip() or None,
        extraction_model=os.getenv("EXTRACTION_MODEL") or Settings.extraction_model,
        navigation_model=os.getenv("NAVIGATION_MODEL") or Settings.navigation_model,
        max_pages=int(os.getenv("MAX_PAGES") or Settings.max_pages),
        max_context_tokens=int(os.getenv("MAX_CONTEXT_TOKENS") or Settings.max_context_tokens),
    )
