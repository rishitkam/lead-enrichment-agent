# Lead Enrichment Agent

Takes a list of company domains, browses each site with a headless browser, and writes
structured lead data (overview, ICP, public emails, leadership, confidence score) to JSON.

Uses Playwright, Groq (`gpt-oss-120b` for extraction, `gpt-oss-20b` for navigation),
Pydantic and Tavily.

## Setup

Requires Python 3.11+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
```

Then fill in `.env`:

| Variable | Required | Purpose |
|---|---|---|
| `GROQ_API_KEY` | yes | LLM calls ([get a key](https://console.groq.com/keys)) |
| `TAVILY_API_KEY` | no | Finds founders and LinkedIn URLs missing from the site ([get a key](https://app.tavily.com)) |
| `EXTRACTION_MODEL`, `NAVIGATION_MODEL` | no | Override the Groq models. They must support strict JSON schema and tool calling respectively |
| `MAX_PAGES` | no | Page budget per domain, default 6 |
| `MAX_CONTEXT_TOKENS` | no | Approximate site text sent for extraction, default 4500 |

## Run

```bash
python main.py                                  # the 3 test domains
python main.py stripe.com linear.app -o out.json
python -m pytest                                # offline tests, no keys needed
```

[output.json](output.json) is a real run on the three test domains.

## How it works

```
domain -> homepage -> agent picks pages (tool calls) -> clean text -> LLM extraction
       -> grounding checks -> Tavily for missing founders/LinkedIn -> score -> output.json
```

| Module | Responsibility |
|---|---|
| `browser.py` | Playwright fetching, retries, detection of 404s, bot blocks and empty pages |
| `links.py` | Finds and ranks internal links |
| `navigator.py` | Tool-calling loop that chooses pages, with a rule-based fallback |
| `cleaner.py` | HTML to markdown, email and LinkedIn harvesting, token budget |
| `llm.py` | Groq client: strict schemas, rate-limit retries, token and cost tracking |
| `extractor.py` | Prompts, and removal of anything the source does not support |
| `search.py` | Tavily lookups and LinkedIn profile matching |
| `pipeline.py` | Runs the steps for each domain, isolates failures, scores confidence |

### Design choices

- **The agent picks ids, not URLs.** It can only open links that code has already vetted, and
  it is capped at 3 steps and the page budget.
- **Emails come from code, not the LLM.** They are matched in the page and must be on the
  company's domain. If none turn up, contact and privacy pages are checked.
- **Names must be in the source text.** Website LinkedIn URLs must be too. Names that appear
  only as the author of a quotation are dropped, because they are usually customers.
- **Search results are labelled.** `source` and `linkedin_source` say `website` or `search`.
  A profile is accepted only if the name matches and the result mentions the company.

### Failure handling

| Problem | Result |
|---|---|
| Subpage 404, timeout or block | Logged in `errors`, crawl continues |
| Homepage unreachable | Record with `status: "failed"`, next domain runs |
| Navigation LLM fails | Falls back to the highest-ranked links |
| Rate limit or server error | Waits as told by `retry-after`, up to 4 attempts |
| Prompt too large | Context is halved and retried |
| Extraction fails | `status: "partial"`, scraped emails are kept |
| Search fails or has no key | Site data is kept |

Bot challenges are detected and reported, not bypassed.

### Confidence score

70% field completeness and 30% the LLM's own rating of the evidence. Completeness weights:
overview 0.25, ICP 0.20, emails 0.20, leadership 0.20 (0.12 if found only by search),
share of leaders with a LinkedIn URL 0.15.

## Limitations

- LLM output varies slightly between runs, including which non-founder staff are listed.
- Search-sourced people and profiles are strong matches, not verified facts.
- Cost covers Groq tokens at the prices in `llm.py` (checked 31 Dec 2026), not Tavily credits.
- `robots.txt` is not checked. Add that before crawling at scale.
- Domains run one at a time to stay within Groq's tokens-per-minute limits.
