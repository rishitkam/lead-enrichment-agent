"""Failure handling, using fake browser and LLM objects (no network)."""

import json
from types import SimpleNamespace

import pytest

from lead_enrichment.browser import FetchedPage, FetchError
from lead_enrichment.config import Settings
from lead_enrichment.llm import LLMError, PromptTooLargeError
from lead_enrichment.models import CompanyExtraction, ExtractedPerson
from lead_enrichment.pipeline import EnrichmentPipeline

HOME = """<title>Acme</title><main>Acme builds rockets for schools.</main>
<a href="/about">About</a><a href="mailto:hi@acme.io">x</a>"""
ABOUT = "<title>About</title><main><p>Jane Doe</p><p>CEO</p></main>"
FACTS = CompanyExtraction(
    company_name="Acme", company_overview="One. Two.", target_audience="Schools",
    leadership=[ExtractedPerson(name="Jane Doe", role="CEO", relationship="works_here", linkedin_url=None)],
    evidence_quality=0.9,
)


class FakeFetcher:
    def __init__(self, site):
        self.site = site

    def fetch(self, url):
        page = self.site.get(url, FetchError("not_found", url, "HTTP 404"))
        if isinstance(page, Exception):
            raise page
        return FetchedPage(url, page)


class FakeLLM:
    """Visits the /about page (first candidate), then finishes."""

    def __init__(self, chat_error=None, extract_errors=()):
        self.chat_error, self.extract_errors, self.turn = chat_error, list(extract_errors), 0

    def chat(self, usage, *, messages, **_):
        if self.chat_error:
            raise self.chat_error
        self.turn += 1
        name, arguments = "finish", "{}"
        if self.turn == 1:
            state = json.loads(messages[1]["content"].split("\n", 1)[1])
            about = next(c["id"] for c in state["candidates"] if c["url"].endswith("/about"))
            name, arguments = "visit_pages", json.dumps({"ids": [about, 999]})
        call = SimpleNamespace(id="1", function=SimpleNamespace(name=name, arguments=arguments))
        return SimpleNamespace(tool_calls=[call])

    def extract(self, usage, **_):
        if self.extract_errors:
            raise self.extract_errors.pop(0)
        return FACTS


def run(site, llm, domain="acme.io"):
    pipeline = EnrichmentPipeline(Settings(groq_api_key="test"), FakeFetcher(site))
    pipeline._llm = llm
    return pipeline.enrich(domain)


SITE = {"https://acme.io": HOME, "https://acme.io/about": ABOUT}


def test_agent_happy_path():
    record = run(SITE, FakeLLM())
    assert record.status == "success"
    assert record.pages_crawled == ["https://acme.io", "https://acme.io/about"]
    assert record.contact_points == ["hi@acme.io"]
    assert record.leadership[0].name == "Jane Doe"
    assert 0 < record.data_confidence_score <= 1


def test_privacy_page_is_checked_when_no_email_was_found():
    home = HOME.replace("mailto:hi@acme.io", "/privacy")
    privacy = "<title>Privacy</title><main>Write to privacy@acme.io</main>"
    record = run({**SITE, "https://acme.io": home, "https://acme.io/privacy": privacy}, FakeLLM())
    assert record.contact_points == ["privacy@acme.io"]


def test_navigation_failure_falls_back_to_ranked_links():
    record = run(SITE, FakeLLM(chat_error=LLMError("rate limited")))
    assert record.status == "success"
    assert "https://acme.io/about" in record.pages_crawled
    assert any("navigation fallback" in e for e in record.errors)


def test_extraction_failure_keeps_scraped_emails():
    record = run(SITE, FakeLLM(extract_errors=[LLMError("down")]))
    assert record.status == "partial"
    assert record.contact_points == ["hi@acme.io"]


def test_oversized_prompt_is_shrunk_and_retried():
    record = run(SITE, FakeLLM(extract_errors=[PromptTooLargeError("413")]))
    assert record.status == "success"


@pytest.mark.parametrize("error", [
    FetchError("blocked", "https://acme.io", "HTTP 403"),
    FetchError("timeout", "https://acme.io"),
    RuntimeError("browser exploded"),
])
def test_dead_site_returns_failed_record(error):
    record = run({"https://acme.io": error}, FakeLLM())
    assert record.status == "failed" and record.errors


def test_invalid_domain_returns_failed_record():
    assert run({}, FakeLLM(), domain="not a domain").status == "failed"
