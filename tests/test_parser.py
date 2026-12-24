"""Tests for Workday URL and HTML normalization."""

from workday_discovery.parser import (
    extract_workday_hostname,
    extract_workday_portals_from_html,
    parse_workday_url,
)


def test_parse_pod_subdomain_with_locale() -> None:
    portal = parse_workday_url("https://3m.wd1.myworkdayjobs.com/en-US/Search?q=engineer")
    assert portal is not None
    assert portal.host == "3m.wd1.myworkdayjobs.com"
    assert portal.tenant == "3m"
    assert portal.site_id == "Search"
    assert portal.pod == "wd1"
    assert portal.portal_type == "myworkdayjobs"
    assert portal.cxs_url == "https://3m.wd1.myworkdayjobs.com/wday/cxs/3m/Search/jobs"

    jobs_site = parse_workday_url("https://acme.wd5.myworkdayjobs.com/Jobs")
    assert jobs_site is not None
    assert jobs_site.site_id == "Jobs"


def test_parse_podless_subdomain_job_deeplink() -> None:
    portal = parse_workday_url(
        "https://reddyice.myworkdayjobs.com/ReddyIceExternal/job/Anniston/Class-A-Driver_JR24863/apply"
    )
    assert portal is not None
    assert portal.host == "reddyice.myworkdayjobs.com"
    assert portal.tenant == "reddyice"
    assert portal.site_id == "ReddyIceExternal"
    assert portal.pod is None
    assert portal.portal_type == "myworkdayjobs"


def test_parse_myworkdaysite_with_and_without_locale() -> None:
    p1 = parse_workday_url("https://wd1.myworkdaysite.com/de-DE/recruiting/avnet/External/job/123")
    assert p1 is not None
    assert p1.host == "wd1.myworkdaysite.com"
    assert p1.tenant == "avnet"
    assert p1.site_id == "External"
    assert p1.pod == "wd1"
    assert p1.portal_type == "myworkdaysite"
    assert p1.cxs_url == "https://wd1.myworkdaysite.com/wday/cxs/avnet/External/jobs"

    p2 = parse_workday_url("https://wd5.myworkdaysite.com/recruiting/whitecase/External")
    assert p2 is not None
    assert p2.tenant == "whitecase"
    assert p2.site_id == "External"


def test_parse_custom_cname_cxs_url() -> None:
    portal = parse_workday_url("https://jobs.examplecorp.com/wday/cxs/examplecorp/External_Careers/jobs")
    assert portal is not None
    assert portal.host == "jobs.examplecorp.com"
    assert portal.tenant == "examplecorp"
    assert portal.site_id == "External_Careers"
    assert portal.portal_type == "custom_cxs"


def test_rejects_nonprod_and_invalid_urls() -> None:
    assert parse_workday_url("https://viscofan.impl-wd103.myworkdayjobs.com/External") is None
    assert parse_workday_url("https://acme.dr-wd108.myworkdayjobs.com/Careers") is None
    assert parse_workday_url("https://acme.cp2-wd10.myworkdayjobs.com/Careers") is None
    assert parse_workday_url("https://3m.wd1.myworkdayjobs.com/") is None
    assert parse_workday_url("https://3m.wd1.myworkdayjobs.com/robots.txt") is None
    assert parse_workday_url("https://wd5.myworkdayjobs.com/External") is None

    # Included when explicitly requested
    impl = parse_workday_url("https://viscofan.impl-wd103.myworkdayjobs.com/External", include_nonprod=True)
    assert impl is not None
    assert impl.is_nonprod is True

    # Malformed IPv6 / invalid bracket URLs must return None rather than raising ValueError
    assert parse_workday_url("https://[broken") is None
    assert extract_workday_hostname("https://[broken") is None
    malformed_html = '<a href="https://[broken">Bad</a><a href="https://good.wd5.myworkdayjobs.com/Ext">Good</a>'
    extracted = extract_workday_portals_from_html(malformed_html, "https://example.edu/careers")
    assert [p.portal_key for p in extracted] == ["good.wd5.myworkdayjobs.com|good|ext"]


def test_extract_workday_hostname() -> None:
    assert extract_workday_hostname("nvidia.wd5.myworkdayjobs.com") == ("nvidia.wd5.myworkdayjobs.com", "nvidia", "wd5")
    assert extract_workday_hostname("reddyice.myworkdayjobs.com") == ("reddyice.myworkdayjobs.com", "reddyice", None)
    assert extract_workday_hostname("wd5.myworkdayjobs.com") is None
    assert extract_workday_hostname("viscofan.impl-wd103.myworkdayjobs.com") is None


def test_extract_portals_from_html_links_iframes_and_cxs() -> None:
    html = """
    <html>
      <body>
        <a href="https://acme.wd5.myworkdayjobs.com/en-US/Acme_Careers">Jobs</a>
        <iframe src="https://wd1.myworkdaysite.com/en-US/recruiting/acme/Internships"></iframe>
        <script>
          const api = "/wday/cxs/customtenant/CustomSite/jobs";
          const legacy = "https:\\/\\/beta.wd3.myworkdayjobs.com\\/BetaJobs";
        </script>
      </body>
    </html>
    """
    portals = extract_workday_portals_from_html(html, "https://jobs.customco.com/careers")
    keys = {p.portal_key for p in portals}
    assert "acme.wd5.myworkdayjobs.com|acme|acme_careers" in keys
    assert "wd1.myworkdaysite.com|acme|internships" in keys
    assert "jobs.customco.com|customtenant|customsite" in keys
    assert "beta.wd3.myworkdayjobs.com|beta|betajobs" in keys
