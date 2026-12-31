"""Headless Chromium fetcher that reports failures as typed errors."""

import logging
import re
import time
from dataclasses import dataclass
from types import TracebackType
from typing import Self

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, Route, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

logger = logging.getLogger(__name__)

BLOCKED_RESOURCES = {"image", "media", "font"}
CHALLENGE_RE = re.compile(
    r"just a moment|attention required|verify (?:that )?you are (?:a )?human|access denied|"
    r"checking your browser|unusual traffic|enable javascript and cookies", re.I,
)
NOT_FOUND_RE = re.compile(r"\b404\b|page not found|page (?:doesn.t|does not) exist", re.I)
MIN_TEXT_CHARS = 200
MAX_ATTEMPTS = 2


class FetchError(Exception):
    """A page could not be used. `kind` is not_found, blocked, timeout, http, empty or network."""

    def __init__(self, kind: str, url: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {url}" + (f" ({detail})" if detail else ""))
        self.kind = kind

    @property
    def retryable(self) -> bool:
        return self.kind in {"timeout", "network", "http"}


@dataclass(frozen=True)
class FetchedPage:
    url: str  # final URL, after redirects
    html: str


def classify(status: int, title: str, text: str) -> tuple[str, str] | None:
    """Return (kind, detail) if the response is not usable content, else None."""
    if status in (404, 410):
        return "not_found", f"HTTP {status}"
    if status in (401, 403, 429):
        return "blocked", f"HTTP {status}"
    # Challenge pages are short; a long article may mention these phrases harmlessly.
    if CHALLENGE_RE.search(title) or (len(text) < 1500 and CHALLENGE_RE.search(text)):
        return "blocked", "bot challenge"
    if status >= 400:
        return "http", f"HTTP {status}"
    if NOT_FOUND_RE.search(title):
        return "not_found", "soft 404"
    if len(text.strip()) < MIN_TEXT_CHARS:
        return "empty", "almost no visible text"
    return None


def _filter_resources(route: Route) -> None:
    if route.request.resource_type in BLOCKED_RESOURCES:
        route.abort()
    else:
        route.continue_()


class BrowserFetcher:
    """Owns one browser. Use as a context manager."""

    def __init__(self, timeout_ms: int) -> None:
        self._timeout = timeout_ms
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

    def __enter__(self) -> Self:
        self._playwright = sync_playwright().start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if self._browser:
                self._browser.close()
        except PlaywrightError:
            logger.debug("Browser was already closed")
        finally:
            if self._playwright:
                self._playwright.stop()

    def _new_context(self) -> BrowserContext:
        """Open an isolated context, relaunching Chromium if it has crashed."""
        if self._playwright is None:
            raise RuntimeError("BrowserFetcher must be used as a context manager")
        if self._browser is None or not self._browser.is_connected():
            self._browser = self._playwright.chromium.launch(headless=True)
        context = self._browser.new_context(locale="en-US")
        context.route("**/*", _filter_resources)
        return context

    def fetch(self, url: str) -> FetchedPage:
        """Load a page, retrying transient failures. Raises FetchError."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return self._fetch_once(url)
            except FetchError as error:
                if not error.retryable or attempt == MAX_ATTEMPTS:
                    raise
                logger.info("Retrying after %s", error)
                time.sleep(2 * attempt)
        raise AssertionError("unreachable")

    def _fetch_once(self, url: str) -> FetchedPage:
        context: BrowserContext | None = None
        try:
            context = self._new_context()
            page = context.new_page()
            response = page.goto(url, wait_until="domcontentloaded", timeout=self._timeout)
            self._settle(page)
            status = response.status if response else 200
            if problem := classify(status, page.title(), page.inner_text("body", timeout=5000)):
                raise FetchError(problem[0], url, problem[1])
            return FetchedPage(page.url, page.content())
        except PlaywrightTimeout as error:
            raise FetchError("timeout", url) from error
        except PlaywrightError as error:
            raise FetchError("network", url, str(error).splitlines()[0]) from error
        finally:
            if context:
                try:
                    context.close()
                except PlaywrightError:
                    logger.debug("Context was already closed")

    @staticmethod
    def _settle(page: Page) -> None:
        """Let client-side rendering finish and trigger lazy-loaded sections."""
        for _ in range(2):
            try:
                page.wait_for_load_state("networkidle", timeout=4000)
            except PlaywrightTimeout:
                pass  # analytics and sockets often keep the network busy
            page.evaluate("window.scrollTo(0, document.body?.scrollHeight ?? 0)")
            page.wait_for_timeout(500)
