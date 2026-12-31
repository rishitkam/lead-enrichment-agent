"""Command line entry point: python main.py postman.com supabase.com vapi.ai"""

import argparse
import json
import logging
import sys
from pathlib import Path

from lead_enrichment.browser import BrowserFetcher
from lead_enrichment.config import load_settings
from lead_enrichment.models import LeadRecord
from lead_enrichment.pipeline import EnrichmentPipeline

DEFAULT_DOMAINS = ["postman.com", "supabase.com", "vapi.ai"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Turn company domains into structured lead data.")
    parser.add_argument("domains", nargs="*", default=DEFAULT_DOMAINS, help="e.g. postman.com")
    parser.add_argument("-o", "--output", type=Path, default=Path("output.json"))
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser.parse_args()


def write_output(records: list[LeadRecord], path: Path) -> None:
    data = [record.model_dump() for record in records]
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def print_summary(records: list[LeadRecord]) -> None:
    print(f"\n{'domain':<30}{'status':<10}{'conf':<7}{'emails':<8}{'people':<8}"
          f"{'tokens in/out':<16}cost")
    for r in records:
        tokens = f"{r.usage.input_tokens}/{r.usage.output_tokens}"
        print(f"{r.domain[:28]:<30}{r.status:<10}{r.data_confidence_score:<7}"
              f"{len(r.contact_points):<8}{len(r.leadership):<8}{tokens:<16}"
              f"${r.usage.estimated_llm_cost_usd:.5f}")


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore", "groq", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        settings = load_settings()
    except ValueError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2

    records: list[LeadRecord] = []
    with BrowserFetcher(settings.page_timeout_ms) as fetcher:
        pipeline = EnrichmentPipeline(settings, fetcher)
        for domain in dict.fromkeys(args.domains):
            records.append(pipeline.enrich(domain))
            write_output(records, args.output)  # save progress after every domain
    print_summary(records)
    print(f"\nSaved to {args.output}")
    return 0 if any(record.status != "failed" for record in records) else 1


if __name__ == "__main__":
    sys.exit(main())
