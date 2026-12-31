"""HTML to compact markdown, plus contact details harvested without an LLM."""

import re
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from markdownify import markdownify

NOISE_TAGS = (
    "script", "style", "svg", "noscript", "template", "iframe", "nav", "footer",
    "form", "button", "img", "picture", "video", "canvas", "link", "meta",
)
NOISE_SELECTOR = (
    '[role="navigation"], [role="dialog"], [id*="cookie" i], [class*="cookie" i], [hidden]'
)
EMAIL_RE = re.compile(r"[a-z0-9][a-z0-9._%+-]*@(?:[a-z0-9-]+\.)+[a-z]{2,}", re.I)
LINKEDIN_RE = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[^/?#\s\"'<>)]+", re.I)
PRIORITY_RE = re.compile(
    r"\b(co-?founder|founder|founded|ceo|cto|coo|cfo|cpo|chief|president|vp|vice president|"
    r"head of|leadership|linkedin\.com/in)\b", re.I,
)
PLACEHOLDER_DOMAINS = {"example.com", "example.org", "email.com", "domain.com", "company.com",
                       "acme.com", "yourcompany.com", "test.com"}
CHARS_PER_TOKEN = 4
QUOTED_PERSON = "[QUOTED PERSON]"
MIN_QUOTE_CHARS = 60


@dataclass
class CleanPage:
    url: str
    title: str
    text: str
    emails: set[str] = field(default_factory=set)
    linkedin_urls: set[str] = field(default_factory=set)


def normalize_linkedin(url: str) -> str | None:
    """Canonical profile URL, or None if this is not a personal profile."""
    match = LINKEDIN_RE.match(url.strip())
    if not match:
        return None
    return "https://www.linkedin.com/in/" + urlsplit(match.group()).path.split("/")[2]


def find_emails(text: str, domain: str) -> set[str]:
    """Emails on the company's own domain, which filters out samples and vendors."""
    found = {m.lower().rstrip(".") for m in EMAIL_RE.findall(text)}
    return {
        e for e in found
        if (host := e.split("@")[1]) not in PLACEHOLDER_DOMAINS
        and (host == domain or host.endswith(f".{domain}"))
    }


def clean_html(html: str, url: str, domain: str) -> CleanPage:
    """Strip boilerplate and convert the remaining content to markdown."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    linkedin: set[str] = set()
    email_sources = [soup.get_text(" ")]

    # Footers hold most contact links, so harvest before removing them.
    for anchor in soup.find_all("a", href=True):
        href = unescape(anchor["href"])
        if href.lower().startswith("mailto:"):
            email_sources.append(unquote(href[7:]).split("?")[0])
        if profile := normalize_linkedin(href):
            linkedin.add(profile)
            anchor.append(f" {profile} ")
    emails = find_emails("\n".join(email_sources), domain)

    for tag in soup.find_all(NOISE_TAGS):
        tag.decompose()
    for tag in soup.select(NOISE_SELECTOR):
        if tag.name not in ("html", "body", "main"):
            tag.decompose()
    for tag in soup.find_all("header"):
        if not tag.find_parent(["main", "article", "section"]):
            tag.decompose()

    markdown = markdownify(str(soup.body or soup), strip=["a"], heading_style="ATX")
    return CleanPage(url, title, dedupe_lines(mark_quotes(markdown)), emails, linkedin)


def mark_quotes(text: str) -> str:
    """Tag the short lines after a long quotation, which credit whoever said it.

    Without this, a customer's "VP of Engineering" looks like one of the company's own.
    """
    marked = []
    credit_lines = 0
    for line in filter(None, (raw.strip() for raw in text.splitlines())):
        body = line.lstrip("#>*_ ")
        if body.startswith(('"', "\u201c")) and len(body) >= MIN_QUOTE_CHARS:
            credit_lines = 3
        elif credit_lines and len(line) < MIN_QUOTE_CHARS and not line.startswith("#"):
            line = f"{QUOTED_PERSON} {line}"
            credit_lines -= 1
        else:
            credit_lines = 0
        marked.append(line)
    return "\n".join(marked)


def dedupe_lines(text: str, seen: set[str] | None = None) -> str:
    """Collapse whitespace and drop repeats (carousels, banners, shared blocks)."""
    seen = set() if seen is None else seen
    kept = []
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if len(line) < 2 or not re.search(r"\w", line):
            continue
        # Short lines such as "CEO" may legitimately repeat between people.
        if len(line) > 40:
            if line in seen:
                continue
            seen.add(line)
        elif kept and kept[-1] == line:
            continue
        kept.append(line)
    return "\n".join(kept)


def select_lines(text: str, max_chars: int) -> str:
    """Fit text to a budget: leadership lines and their neighbours first, then the top."""
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    priority = [
        j for i, line in enumerate(lines) if PRIORITY_RE.search(line)
        for j in range(max(0, i - 2), min(len(lines), i + 3))
    ]
    chosen: set[int] = set()
    used = 0

    def take(indices: list[int], limit: int) -> None:
        nonlocal used
        for i in indices:
            cost = len(lines[i]) + 1
            if i not in chosen and used + cost <= limit:
                chosen.add(i)
                used += cost

    take(priority, int(max_chars * 0.6))
    take(list(range(len(lines))), max_chars)
    return "\n".join(lines[i] for i in sorted(chosen))


def build_context(pages: list[CleanPage], max_tokens: int) -> str:
    """Join pages within a token budget; space unused by short pages goes to longer ones."""
    pages = [page for page in pages if page.text]
    seen: set[str] = set()
    texts = [dedupe_lines(page.text, seen) for page in pages]
    remaining = max_tokens * CHARS_PER_TOKEN
    selected: dict[int, str] = {}
    by_length = sorted(range(len(pages)), key=lambda i: len(texts[i]))
    for position, i in enumerate(by_length):
        share = remaining // (len(by_length) - position)
        head = f"## PAGE: {pages[i].url}\nTitle: {pages[i].title}\n"
        selected[i] = head + select_lines(texts[i], max(share - len(head), 0))
        remaining -= len(selected[i])
    return "\n\n".join(selected[i] for i in range(len(pages)))
