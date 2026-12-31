"""Runs crawl, extraction, search and scoring for each domain, isolating failures."""

import logging

from .browser import BrowserFetcher, FetchError
from .config import Settings
from .extractor import extract_company, extract_founders
from .links import normalize_domain
from .llm import LLMClient, LLMError
from .models import Leader, LeadRecord
from .navigator import SiteCrawler
from .search import SearchClient, SearchError

logger = logging.getLogger(__name__)
MAX_LINKEDIN_LOOKUPS = 5


def score_confidence(record: LeadRecord, evidence_quality: float) -> float:
    """70% field completeness, 30% the LLM's own rating. Search-sourced data earns less."""
    if not record.company_overview:
        return 0.1 if record.contact_points else 0.0
    completeness = 0.25 + (0.2 if record.target_audience else 0.0)
    completeness += 0.2 if record.contact_points else 0.0
    if record.leadership:
        on_site = any(leader.source == "website" for leader in record.leadership)
        completeness += 0.2 if on_site else 0.12
        linked = sum(bool(leader.linkedin_url) for leader in record.leadership)
        completeness += 0.15 * linked / len(record.leadership)
    evidence = min(max(evidence_quality, 0.0), 1.0)
    return round(0.7 * completeness + 0.3 * evidence, 2)


def is_executive(leader: Leader) -> bool:
    role = (leader.role or "").lower()
    return any(word in role for word in ("founder", "chief", "ceo", "cto", "president"))


class EnrichmentPipeline:
    def __init__(self, settings: Settings, fetcher: BrowserFetcher) -> None:
        self._settings = settings
        self._fetcher = fetcher
        self._llm = LLMClient(settings.groq_api_key)
        key = settings.tavily_api_key
        self._search = SearchClient(key) if key else None

    def enrich(self, raw_domain: str) -> LeadRecord:
        """Enrich one domain. Always returns a record, whatever goes wrong."""
        record = LeadRecord(domain=raw_domain)
        try:
            record.domain = normalize_domain(raw_domain)
            self._enrich(record)
        except (FetchError, LLMError, ValueError) as error:
            logger.error("%s: %s", raw_domain, error)
            record.errors.append(str(error))
        except Exception as error:  # last resort: one site must never stop the batch
            logger.exception("%s: unexpected error", raw_domain)
            record.errors.append(f"unexpected {type(error).__name__}: {error}")
        return record

    def _enrich(self, record: LeadRecord) -> None:
        crawler = SiteCrawler(
            record.domain, self._fetcher, self._llm, self._settings, record.usage
        )
        record.errors = crawler.errors  # shared, so crawl problems survive a later failure
        pages = crawler.crawl()
        record.pages_crawled = [page.url for page in pages]
        record.contact_points = sorted(set().union(*(page.emails for page in pages)))
        record.status = "partial"
        record.data_confidence_score = score_confidence(record, 0.0)

        facts, record.leadership = extract_company(
            self._llm, self._settings, record.usage, record.domain, pages
        )
        record.company_name = facts.company_name
        record.company_overview = facts.company_overview
        record.target_audience = facts.target_audience
        if self._search:
            try:
                self._search_leadership(record, self._search)
            except (SearchError, LLMError) as error:
                logger.warning("%s: %s", record.domain, error)
                record.errors.append(str(error))
        record.data_confidence_score = score_confidence(record, facts.evidence_quality)
        record.status = "success"

    def _search_leadership(self, record: LeadRecord, search: SearchClient) -> None:
        """Look up founders if the site named no executives, then missing LinkedIn URLs."""
        company = record.company_name or record.domain
        if not any(is_executive(leader) for leader in record.leadership):
            snippets = search.founder_snippets(record.usage, company, record.domain)
            if snippets:
                known = {leader.name.lower() for leader in record.leadership}
                record.leadership += [
                    leader for leader in extract_founders(
                        self._llm, self._settings, record.usage, company, record.domain, snippets
                    ) if leader.name.lower() not in known
                ]
        missing = [leader for leader in record.leadership if not leader.linkedin_url]
        missing.sort(key=lambda leader: not is_executive(leader))
        for leader in missing[:MAX_LINKEDIN_LOOKUPS]:
            leader.linkedin_url = search.find_linkedin(record.usage, leader.name, company)
            leader.linkedin_source = "search" if leader.linkedin_url else None
