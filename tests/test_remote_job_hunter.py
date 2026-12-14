"""Unit tests for RemoteJobHunter with mocked HTTP transport."""

import json

import httpx

from earn_radar.config import FiltersConfig
from earn_radar.hunters.base import Opportunity
from earn_radar.hunters.remote_job_hunter import RemoteJobHunter, parse_hourly_usd
from earn_radar.qualification import extract_evidence, qualify


def test_parse_hourly_usd() -> None:
    assert parse_hourly_usd("Rate: $25/hr remote") == 25.0
    assert parse_hourly_usd("Paying $15.50 per hour") == 15.5
    assert parse_hourly_usd("Compensation: $14 - $20/hour") == 14.0
    assert parse_hourly_usd("$50–$75 per hour") == 50.0
    assert parse_hourly_usd("Competitive salary") is None


def test_remote_job_hunter_all_providers_mocked() -> None:
    wwr_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Acme Corp: Python Automation Engineer</title>
        <link>https://weworkremotely.com/remote-jobs/1</link>
        <guid>wwr-1</guid>
        <pubDate>Mon, 14 Dec 2026 00:00:00 +0000</pubDate>
        <description>&lt;p&gt;Paying $30/hr&lt;/p&gt;</description>
      </item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "remoteok.com" in url:
            return httpx.Response(
                200,
                json=[
                    {"legal": "notice"},
                    {
                        "id": "rok-1",
                        "position": "Backend Python Dev",
                        "company": "RemoteCo",
                        "tags": ["python", "sql"],
                        "description": "Rate $40/hr",
                        "date": "2026-12-14",
                    },
                ],
            )
        if "remotive.com" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 77,
                            "title": "FastAPI Developer",
                            "company_name": "ApiLabs",
                            "url": "https://remotive.com/jobs/77",
                            "salary": "$35/hour",
                            "tags": ["python"],
                            "publication_date": "2026-12-14",
                        }
                    ]
                },
            )
        if "weworkremotely.com" in url:
            return httpx.Response(200, text=wwr_rss)
        if "hn.algolia.com" in url:
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "objectID": "hn-99",
                            "author": "founder",
                            "comment_text": "Hiring remote Python dev $50/hr",
                            "created_at": "2026-12-14T00:00:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    hunter = RemoteJobHunter(limit_per_provider=5, client=client)
    items = hunter.fetch()

    assert len(items) == 4
    sources = {item.source for item in items}
    assert sources == {"remoteok", "remotive", "weworkremotely", "hn_hiring"}
    assert all(item.hourly_usd is not None and item.hourly_usd >= 30.0 for item in items)
    normalized = [extract_evidence(item) for item in items]
    assert all(item.payout_type == "hourly" and item.hourly_usd >= 30.0 for item in normalized)


def test_structured_salary_range_keeps_hourly_floor_during_normalization() -> None:
    opportunity = Opportunity(
        source="remotive",
        external_id="salary-range-1",
        kind="job",
        title="Remote Python Developer",
        url="https://remotive.com/jobs/1",
        created_at="2026-12-14",
        hourly_usd=20.0,
        raw_json=json.dumps({
            "salary": "$14 - $20/hour",
            "description": "Other example: $999/hour",
        }),
    )

    extracted = extract_evidence(opportunity)

    assert extracted.hourly_usd == 14.0
    assert extracted.reward_amount == 14.0
    assert extracted.currency == "USD"
    assert extracted.payout_type == "hourly"
    assert extracted.reward_confirmed is True


def test_annual_salary_does_not_become_hourly_from_description() -> None:
    opportunity = Opportunity(
        source="remotive",
        external_id="annual-salary-1",
        kind="job",
        title="Remote Python Developer",
        url="https://remotive.com/jobs/1",
        created_at="2026-12-14",
        hourly_usd=100.0,
        raw_json=json.dumps({
            "salary": "$35k - $52k",
            "description": "Rate: $100/hour, but this source lists annual salary.",
        }),
    )

    extracted = extract_evidence(opportunity)

    assert extracted.hourly_usd is None
    assert extracted.reward_confirmed is False


def test_possible_paid_task_access_is_preserved_on_hidden_job() -> None:
    opportunity = Opportunity(
        source="remotive",
        external_id="possible-paid-access-1",
        kind="job",
        title="Freelance Writer",
        url="https://remotive.com/jobs/1",
        created_at="2026-12-14",
        raw_json=json.dumps({
            "salary": "$50-$75 /hour",
            "description": "Applicants report accessing some writing tasks may require payment.",
        }),
    )

    extracted = extract_evidence(opportunity)
    classified = qualify(extracted, FiltersConfig())

    assert extracted.hourly_usd == 50.0
    assert extracted.upfront_cost is True
    assert classified.category == "hidden_application"
    assert "Upfront cost or paid access mentioned" in classified.classification_reasons


def test_transaction_fees_in_role_description_are_not_candidate_costs() -> None:
    opportunity = Opportunity(
        source="remoteok",
        external_id="blockchain-role-1",
        kind="job",
        title="Staff Software Engineer, Blockchain",
        url="https://remoteok.com/jobs/1",
        created_at="2026-12-14",
        raw_json=json.dumps({
            "description": "Work includes transaction fees, liquidity management, and reconciliation.",
        }),
    )

    assert extract_evidence(opportunity).upfront_cost is None


def test_employer_warning_against_fees_is_not_misread_as_a_fee() -> None:
    opportunity = Opportunity(
        source="remoteok",
        external_id="safety-warning-1",
        kind="job",
        title="Remote Marketing Manager",
        url="https://remoteok.com/jobs/2",
        created_at="2026-12-14",
        raw_json=json.dumps({
            "description": (
                "Legitimate employers will never ask for upfront payments for applications, training, or equipment. "
                "Any request for payment is a clear sign of a scam."
            ),
        }),
    )

    assert extract_evidence(opportunity).upfront_cost is False
