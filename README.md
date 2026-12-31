<div align="center">

# Lead Enrichment Agent

**Give it company domains. It browses their sites and returns structured, source-checked lead data.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-headless%20Chromium-2EAD33)
![Groq](https://img.shields.io/badge/Groq-gpt--oss--120b%20%7C%2020b-F55036)
![Pydantic](https://img.shields.io/badge/Pydantic-strict%20schemas-E92063?logo=pydantic&logoColor=white)
![Tavily](https://img.shields.io/badge/Tavily-LinkedIn%20lookup-6B4EFF)
![Tests](https://img.shields.io/badge/tests-33%20passing-2DA44E)
![Cost](https://img.shields.io/badge/LLM%20cost-under%20%240.003%20per%20domain-0969DA)

[Results](#results) · [Demo](#demo) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Edge cases](#edge-cases) · [Limitations](#limitations)

</div>

---

## Results

A real run on the three test domains. The full data is in [output.json](output.json).

![Extracted company data for the three test domains](docs/results.png)

| Domain | Confidence | Emails | Leaders | Tokens in / out | LLM cost |
|---|:---:|:---:|:---:|:---:|:---:|
| postman.com | 0.98 | 3 | 3 | 9,491 / 432 | $0.0027 |
| supabase.com | 0.82 | 5 | 2 | 8,473 / 522 | $0.0025 |
| vapi.ai | 0.92 | 1 | 2 | 6,737 / 533 | $0.0022 |

<details>
<summary><b>Terminal output of that run</b></summary>

![Terminal output of the run](docs/run.png)

</details>

<sub>Images are rendered from the actual log and JSON.</sub>

## Demo

[![Watch the demo video](docs/demo-preview.png)](https://cdn.jsdelivr.net/gh/rishitkam/lead-enrichment-agent@main/docs/demo.mp4)

[Watch the demo](https://cdn.jsdelivr.net/gh/rishitkam/lead-enrichment-agent@main/docs/demo.mp4)
(2:45, no audio, [source file](docs/demo.mp4)). It shows the repo and main code files, a live run on vapi.ai, the saved JSON,
the results for all three domains, and a run with two bad domains that still completes.

## Features

| | |
|---|---|
| **Agentic navigation** | An LLM chooses which pages to open through tool calls, within a page budget |
| **JavaScript rendering** | Headless Chromium, with scrolling to trigger lazy-loaded content |
| **Token filtering** | Raw HTML never reaches the LLM, only deduplicated markdown within a budget |
| **Strict output** | Groq's strict JSON Schema mode, validated again by Pydantic |
| **Source checks** | Names and URLs that are not in the source text are dropped |
| **LinkedIn lookup** | Tavily finds founders and profiles that the site does not list |
| **Cost tracking** | Tokens and estimated cost are logged for every domain |
| **Failure isolation** | One broken site never stops the batch |

## Quick start

Requires Python 3.11+.

```bash
git clone https://github.com/rishitkam/lead-enrichment-agent.git
cd lead-enrichment-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
```

Add your keys to `.env`:

| Variable | Required | Purpose |
|---|:---:|---|
| `GROQ_API_KEY` | Yes | LLM calls ([get a key](https://console.groq.com/keys)) |
| `TAVILY_API_KEY` | No | Founder and LinkedIn lookup ([get a key](https://app.tavily.com)). Skipped if empty |
| `EXTRACTION_MODEL` | No | Default `openai/gpt-oss-120b`. Must support strict JSON Schema |
| `NAVIGATION_MODEL` | No | Default `openai/gpt-oss-20b`. Must support tool calling |
| `MAX_PAGES` | No | Page budget per domain, default 6 |
| `MAX_CONTEXT_TOKENS` | No | Approximate site text sent for extraction, default 4500 |

Run it:

```bash
python main.py                                    # the 3 test domains
python main.py stripe.com linear.app -o out.json  # your own list
python -m pytest                                  # offline tests, no keys needed
```

## How it works

<p align="center"><img src="docs/architecture.png" width="520" alt="Flow: homepage, link ranking, agent-chosen pages, cleaned context, LLM extraction, source checks, search, scored output"></p>

| Module | Responsibility |
|---|---|
| [browser.py](lead_enrichment/browser.py) | Page fetching, retries, detection of 404s, bot blocks and empty pages |
| [links.py](lead_enrichment/links.py) | Domain validation, link discovery and ranking |
| [navigator.py](lead_enrichment/navigator.py) | Tool-calling loop with a rule-based fallback |
| [cleaner.py](lead_enrichment/cleaner.py) | HTML to markdown, email and LinkedIn harvesting, token budget |
| [llm.py](lead_enrichment/llm.py) | Groq client: schemas, rate-limit retries, cost tracking |
| [extractor.py](lead_enrichment/extractor.py) | Prompts and source checks |
| [search.py](lead_enrichment/search.py) | Tavily lookups and LinkedIn profile matching |
| [pipeline.py](lead_enrichment/pipeline.py) | Runs each domain, isolates failures, scores confidence |

### Design choices

- **The agent picks ids, not URLs.** It can only open links that code has already vetted, so it
  cannot invent pages or leave the site. It is capped at 3 steps.
- **Emails come from code, not the LLM.** They are matched in the page and must be on the
  company's own domain, which rules out invented addresses.
- **Two models.** The smaller one navigates and the larger one extracts, which keeps cost down.
- **Every person is labelled.** `source` and `linkedin_source` say `website` or `search`.

<details>
<summary><b>Example record</b></summary>

```json
{
  "name": "Nikhil Gupta",
  "role": "Founder & CTO",
  "linkedin_url": "https://www.linkedin.com/in/nikhilro",
  "source": "search",
  "linkedin_source": "search"
}
```

</details>

### Confidence score

70% field completeness plus 30% the LLM's own rating of the evidence.

| Field | Weight in completeness |
|---|:---:|
| Overview | 0.25 |
| Target audience | 0.20 |
| Emails | 0.20 |
| Leadership | 0.20, or 0.12 if found only by search |
| Share of leaders with a LinkedIn URL | 0.15 |

## Edge cases

### Failures

An unreachable domain and an invalid one fail cleanly, and the next domain still runs:

![A batch with two bad domains still completes](docs/failures.png)

| Problem | What happens |
|---|---|
| Subpage 404, timeout or block | Logged in `errors`, crawl continues |
| "Page not found" served with HTTP 200 | Detected from the page title |
| Bot challenge or HTTP 401/403/429 | Reported as `blocked`. It is not bypassed |
| Homepage unreachable | Retried, then tried with `www.`, then marked `failed` |
| Browser crash | Chromium is relaunched for the next page |
| Navigation LLM fails | Falls back to the top-ranked links |
| Rate limit or server error | Waits as told by `retry-after`, up to 4 attempts |
| Prompt too large | Context is halved and retried |
| Extraction fails | Marked `partial`, scraped emails are kept |
| Search fails or has no key | Site data is kept |
| Run interrupted | Finished domains are already saved |

### Data quality

Several of these came from checking early results by hand.

| Problem | Example | Fix |
|---|---|---|
| Customers mistaken for staff | A VP quoted in a testimonial on vapi.ai was listed as Vapi leadership | Names that appear only under a quotation are dropped |
| Email only in the legal pages | `support@vapi.ai` is on the privacy page | Contact and privacy pages are checked when no email is found |
| Founders not on the site | Supabase and Vapi | Found through search and labelled as such |
| Shortened LinkedIn names | "Jordan D" | Accepted only if the profile URL spells out the full name |
| Search returns a post, not a profile | Nikhil Gupta | Profile taken from the URL of the person's own post |
| Someone else with the same name | | The result must also mention the company |
| Sample and vendor emails | `you@example.com` | Only the company's own domain counts |
| Translated copies and docs | `/jp/company/...`, `docs.` | Skipped to save page budget |
| Repeated text | Carousels, banners | Deduplicated within and across pages |
| Instructions hidden in a page | | Prompts treat page text as untrusted data |

## Tests

33 offline tests use a fake browser and LLM, so they need no keys or network. They cover link
ranking, cleaning, token budgets, source checks, profile matching, schema rules, and recovery
from blocked sites, timeouts, LLM failures and oversized prompts.

## Limitations

- LLM output varies a little between runs, including the confidence score and which non-founder
  staff are listed.
- People and profiles found by search are strong matches, not verified facts.
- Cost covers Groq tokens at the prices in `llm.py` (checked 31 Dec 2026), not Tavily credits.
- `robots.txt` is not checked. Add that before crawling at scale.
- Domains run one at a time to stay within Groq's tokens-per-minute limits.
