import pytest

from lead_enrichment.browser import classify
from lead_enrichment.cleaner import CleanPage, build_context, clean_html, select_lines
from lead_enrichment.extractor import ground_people
from lead_enrichment.links import discover_links, normalize_domain, score_link
from lead_enrichment.models import CompanyExtraction, ExtractedPerson
from lead_enrichment.search import pick_profile

HTML = """<html><head><title>Acme</title><style>.x{}</style></head><body>
<nav>Menu item</nav><script>var a = 1</script>
<main><h1>We build rockets</h1><p>Jane Doe</p><p>CEO</p>
<a href="https://linkedin.com/in/janedoe?trk=1">in</a></main>
<footer><a href="mailto:Sales@acme.io?subject=hi">Email</a> you@example.com
<a href="/about/">About us</a><a href="/blog/about-x">Post</a>
<a href="https://other.com/about">Other</a><a href="http://[bad">x</a></footer></body></html>"""


def test_clean_html_strips_noise_but_keeps_contacts():
    page = clean_html(HTML, "https://acme.io", "acme.io")
    assert "We build rockets" in page.text
    assert "Menu item" not in page.text and "var a" not in page.text
    assert page.emails == {"sales@acme.io"}
    assert page.linkedin_urls == {"https://www.linkedin.com/in/janedoe"}
    assert "https://www.linkedin.com/in/janedoe" in page.text


def test_discover_links_keeps_relevant_internal_links():
    links = discover_links(HTML, "https://acme.io/", "acme.io")
    assert [link.url for link in links] == ["https://acme.io/about"]


def test_shallow_links_rank_higher():
    assert score_link("https://a.io/about", "") > score_link("https://a.io/x/y/about", "")


def test_translations_and_docs_are_skipped():
    assert score_link("https://a.io/jp/about", "") == 0
    assert score_link("https://docs.a.io/support", "") == 0


@pytest.mark.parametrize("raw", ["https://www.Vapi.ai/x", "vapi.ai", " VAPI.AI "])
def test_normalize_domain(raw):
    assert normalize_domain(raw) == "vapi.ai"


@pytest.mark.parametrize("raw", ["", "not a domain", "localhost"])
def test_normalize_domain_rejects_garbage(raw):
    with pytest.raises(ValueError):
        normalize_domain(raw)


@pytest.mark.parametrize(("status", "title", "text", "kind"), [
    (404, "", "", "not_found"),
    (200, "404 - Page not found", "x" * 500, "not_found"),
    (403, "", "", "blocked"),
    (200, "Just a moment...", "", "blocked"),
    (502, "", "", "http"),
    (200, "Home", "short", "empty"),
])
def test_classify_problems(status, title, text, kind):
    assert classify(status, title, text)[0] == kind


def test_classify_accepts_normal_page():
    assert classify(200, "Home", "useful text " * 50) is None


def test_select_lines_keeps_leadership_within_budget():
    text = "\n".join([f"filler line {i}" for i in range(500)] + ["Jane Doe", "Co-founder"])
    selected = select_lines(text, 500)
    assert len(selected) <= 500 and "Jane Doe" in selected and "filler line 0" in selected


def test_build_context_respects_budget():
    pages = [CleanPage(f"https://a.io/{i}", "t", "\n".join(f"{i} row {j}" for j in range(3000)))
             for i in range(5)]
    assert len(build_context(pages, 1000)) <= 1000 * 4 + 20


def test_ground_people_drops_invented_data():
    people = [
        ExtractedPerson(name="Jane Doe", role="CEO", relationship="works_here",
                        linkedin_url="https://linkedin.com/in/fake"),
        ExtractedPerson(name="Made Up", role="CTO", relationship="works_here", linkedin_url=None),
        ExtractedPerson(name="Happy Client", role="VP", relationship="customer_testimonial",
                        linkedin_url=None),
    ]
    leaders = ground_people(people, "Jane Doe, CEO. Happy Client, VP", "website")
    assert [(p.name, p.linkedin_url) for p in leaders] == [("Jane Doe", None)]


def test_pick_profile_requires_name_and_company():
    def result(title, url="https://in.linkedin.com/in/jane-doe"):
        return {"title": title, "url": url, "content": ""}

    assert pick_profile([result("Jane Doe - Acme")], "Jane Doe", "Acme").endswith("/jane-doe")
    assert pick_profile([result("Jane Doe - Other")], "Jane Doe", "Acme") is None
    assert pick_profile([result("John Doe - Acme")], "Jane Doe", "Acme") is None
    company_page = result("Jane Doe Acme", "https://linkedin.com/company/acme")
    assert pick_profile([company_page], "Jane Doe", "Acme") is None


def test_pick_profile_uses_url_slug_and_own_posts():
    def result(url, title, content):
        return {"url": url, "title": title, "content": content}

    url = "https://www.linkedin.com/in/janedoe"
    assert pick_profile([result(url, url, "# Jane D\nCEO at Acme")], "Jane Doe", "Acme") == url
    own = result("https://www.linkedin.com/posts/jdoe_hello-activity-1", "Jane Doe posted on LinkedIn",
                 "# Jane Doe\u2019s Post\nCEO @ Acme")
    about = result("https://www.linkedin.com/posts/bob_hi-activity-2", "Acme CEO Jane Doe speaks", "")
    assert pick_profile([about, own], "Jane Doe", "Acme").endswith("/in/jdoe")
    assert pick_profile([about], "Jane Doe", "Acme") is None


def test_testimonial_authors_are_not_leadership():
    quote = "Acme halved our support costs and our customers noticed the difference right away."
    html = f'<main><p>"{quote}"</p><p>Happy Client</p><p>VP of Software</p><h2>Team</h2></main>'
    text = clean_html(html, "https://acme.io", "acme.io").text
    assert "[QUOTED PERSON] Happy Client" in text and "\n## Team" in text
    person = ExtractedPerson(name="Happy Client", role="VP of Software",
                             relationship="works_here", linkedin_url=None)
    assert ground_people([person], text, "website") == []


def test_schema_meets_groq_strict_rules():
    schema = CompanyExtraction.model_json_schema()
    for node in [schema, *schema["$defs"].values()]:
        assert node["additionalProperties"] is False
        assert set(node["required"]) == set(node["properties"])
