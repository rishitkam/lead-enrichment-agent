"""Domain normalisation plus discovery and ranking of internal links."""

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

# Highest matching weight wins. Matched against whole words of the path and anchor text.
KEYWORD_WEIGHTS: dict[str, int] = {
    "leadership": 100, "team": 95, "founders": 95, "about": 90, "company": 85,
    "contact": 80, "people": 70, "pricing": 60, "support": 45, "press": 40,
    "careers": 35, "customers": 30, "security": 25, "enterprise": 25,
    "privacy": 20, "legal": 15,
}
FALLBACK_PATHS = ("/about", "/company", "/team", "/contact", "/pricing")
SKIP_SECTIONS = {"blog", "docs", "changelog", "events", "templates", "login", "signin", "signup"}
SKIP_SUBDOMAINS = ("docs.", "forms.", "status.", "community.", "learning.")
LOCALE_RE = re.compile(r"[a-z]{2}(?:-[a-z]{2})?")
SKIP_EXTENSIONS = (".pdf", ".png", ".jpg", ".svg", ".zip", ".xml", ".json", ".txt", ".md", ".mp4")


@dataclass(frozen=True)
class Link:
    url: str
    text: str
    score: int


def normalize_domain(value: str) -> str:
    """Turn 'https://www.Example.com/x' into 'example.com'; raise ValueError if invalid."""
    value = value.strip().lower()
    host = urlsplit(value if "://" in value else f"https://{value}").hostname or ""
    host = host.removeprefix("www.")
    if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]+", host):
        raise ValueError(f"Invalid domain: {value!r}")
    return host


def canonical_url(url: str) -> str:
    """Drop query, fragment and trailing slash so duplicates compare equal."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def is_internal(url: str, domain: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme in ("http", "https") and (host == domain or host.endswith(f".{domain}"))


def score_link(url: str, text: str) -> int:
    """Rank a link by keyword, preferring shallow paths. Zero means not relevant."""
    parts = urlsplit(url)
    path = parts.path.lower()
    segments = [s for s in path.split("/") if s]
    if not segments or path.endswith(SKIP_EXTENSIONS) or SKIP_SECTIONS & set(segments):
        return 0
    # Translated copies (/jp/about) and documentation repeat or dilute the main site.
    if LOCALE_RE.fullmatch(segments[0]) or parts.netloc.startswith(SKIP_SUBDOMAINS):
        return 0
    words = set(re.findall(r"[a-z]+", path))
    # Long anchors are usually card blurbs, where keywords appear by accident.
    if len(text) <= 40:
        words |= set(re.findall(r"[a-z]+", text.lower()))
    best = max((KEYWORD_WEIGHTS.get(w, 0) for w in words), default=0)
    return max(best - 10 * (len(segments) - 1), 1) if best else 0


def discover_links(html: str, base_url: str, domain: str) -> list[Link]:
    """Return relevant internal links from a page, best first."""
    found: dict[str, Link] = {}
    for anchor in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        try:
            url = canonical_url(urljoin(base_url, anchor["href"].strip()))
            if not is_internal(url, domain):
                continue
        except ValueError:  # malformed href
            continue
        text = anchor.get_text(" ", strip=True)
        link = Link(url, text[:60], score_link(url, text))
        if link.score and (url not in found or link.score > found[url].score):
            found[url] = link
    return sorted(found.values(), key=lambda item: -item.score)


def fallback_links(home_url: str) -> list[Link]:
    """Conventional paths, tried when the homepage does not link to them."""
    return [Link(canonical_url(urljoin(home_url, p)), "(guessed path)", 50) for p in FALLBACK_PATHS]
