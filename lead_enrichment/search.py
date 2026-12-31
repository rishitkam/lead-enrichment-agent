"""Tavily search for founders and LinkedIn profiles missing from the company site."""

import logging
import re
import unicodedata
from typing import Any

import httpx

from .cleaner import normalize_linkedin
from .models import Usage

logger = logging.getLogger(__name__)
POST_RE = re.compile(r"linkedin\.com/posts/([^/_?#]+)_", re.I)
SEARCH_URL = "https://api.tavily.com/search"


class SearchError(Exception):
    """The search provider failed."""


def _plain(text: str) -> str:
    """Lowercase ASCII, so accents and curly quotes do not affect matching."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _plain(text)))


def pick_profile(results: list[dict[str, Any]], name: str, company: str) -> str | None:
    """Return the first profile that matches the person's full name and mentions the company.

    Direct profile hits win. Otherwise a post written by the person is used, because its URL
    (/posts/<slug>_...) carries the author's profile slug.
    """
    from_posts: str | None = None
    for item in results:
        url, title = item.get("url") or "", item.get("title") or ""
        content = item.get("content") or ""
        if not _words(company) <= _words(f"{title} {content}"):
            continue
        heading = (content.strip().splitlines() or [""])[0][:120]
        if profile := normalize_linkedin(url):
            slug = re.sub(r"[^a-z0-9]", "", profile.rsplit("/", 1)[1].lower())
            parts = re.findall(r"[a-z0-9]+", _plain(name))
            shown = _words(title) | _words(heading)
            # Some profiles shorten the surname ("Jordan D"); then the slug must spell it out.
            if set(parts) <= shown or (slug == "".join(parts) and parts[0] in shown):
                return profile
        elif from_posts is None and (post := POST_RE.search(url)):
            byline = re.compile(rf"{re.escape(_plain(name))}(?:'?s post| posted on linkedin)")
            if byline.search(_plain(f"{title}\n{heading}")):
                from_posts = f"https://www.linkedin.com/in/{post.group(1)}"
    return from_posts


class SearchClient:
    def __init__(self, api_key: str) -> None:
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def _search(self, usage: Usage, query: str, **options: Any) -> list[dict[str, Any]]:
        try:
            response = httpx.post(
                SEARCH_URL, headers=self._headers, timeout=20,
                json={"query": query, "max_results": 5, **options},
            )
            response.raise_for_status()
            results = response.json().get("results", [])
        except (httpx.HTTPError, ValueError) as error:
            raise SearchError(f"Tavily search failed: {error}") from error
        usage.search_calls += 1
        return results

    def find_linkedin(self, usage: Usage, name: str, company: str) -> str | None:
        results = self._search(
            usage, f'"{name}" {company} LinkedIn', include_domains=["linkedin.com"]
        )
        return pick_profile(results, name, company)

    def founder_snippets(self, usage: Usage, company: str, domain: str) -> str:
        """Search text about the company's founders, trimmed for the LLM."""
        results = self._search(usage, f"{company} ({domain}) founders CEO CTO")
        return "\n\n".join(
            f"{r.get('title') or ''}\n{(r.get('content') or '')[:900]}" for r in results
        )
