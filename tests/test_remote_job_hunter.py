"""Unit tests for RemoteJobHunter with mocked HTTP transport."""

import json

import httpx
import pytest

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


def test_jobicy_discovers_all_roles_locations_and_employment_types_for_review() -> None:
    listings = [
        {"id": 1, "jobTitle": "Portuguese translator", "jobGeo": "Brazil", "jobType": ["Full-Time"]},
        {"id": 2, "jobTitle": "Logo designer", "jobGeo": "Europe", "jobType": ["Contract"]},
        {"id": 3, "jobTitle": "Fortran maintainer", "jobGeo": "Anywhere", "jobType": ["Part-Time"]},
        {"id": 4, "jobTitle": "Assistant", "jobGeo": "", "jobType": []},
    ]
    listings = [{**row, "url": f"https://jobicy.com/jobs/{row['id']}",
                 "jobDescription": "Pay USD 0.25/hour. Contact employer to apply."} for row in listings]

    def handler(request):
        assert request.url.path == "/api/jobs"
        assert dict(request.url.params) == {"count": "100"}
        return httpx.Response(200, json={"success": True, "jobs": listings})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hunter = RemoteJobHunter(providers=["jobicy"], limit_per_provider=10, client=client)
        rows = hunter.fetch()

    assert hunter.errors == []
    assert [row.title for row in rows] == [row["jobTitle"] for row in listings]
    assert [json.loads(row.raw_json)["jobGeo"] for row in rows] == ["Brazil", "Europe", "Anywhere", ""]
    assert all(qualify(extract_evidence(row), FiltersConfig()).category != "action_now" for row in rows)


def test_jobicy_still_validates_listing_identity_deduplicates_and_respects_limit() -> None:
    row = {"id": 1, "jobTitle": "Writer", "url": "https://jobicy.com/jobs/1"}

    def handler(request):
        return httpx.Response(200, json={"success": True, "jobs": [
            None, {**row, "id": True}, {**row, "url": "https://untrusted.example/jobs/1"},
            row, row, {**row, "id": 2, "url": "https://jobicy.com/jobs/2"},
            {**row, "id": 3, "url": "https://jobicy.com/jobs/3"},
        ]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = RemoteJobHunter(providers=["jobicy"], limit_per_provider=2, client=client).fetch()

    assert [row.external_id for row in rows] == ["1", "2"]


@pytest.mark.parametrize("legacy_dict", [False, True])
@pytest.mark.parametrize("screening", ["An interview is required.", "Complete an assessment before starting."])
def test_lever_preserves_pay_and_screening_in_list_sections(monkeypatch, legacy_dict, screening):
    monkeypatch.setattr(RemoteJobHunter, "LEVER_BOARDS", (
        ("example", "https://api.lever.co/v0/postings/example", "https://jobs.lever.co/example/"),
    ))
    section = {"text": "Compensation and process", "content": f"<ul><li>Pay USD 0.50/hour.</li><li>{screening}</li></ul>"}
    row = {
        "id": "listing-1", "text": "Translator", "hostedUrl": "https://jobs.lever.co/example/listing-1",
        "workplaceType": "remote", "descriptionPlain": "Translate original materials. No upfront costs.",
        "lists": section if legacy_dict else [None, "invalid", {"content": 12}, section],
    }
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=[row]))) as client:
        [opportunity] = RemoteJobHunter(providers=["lever"], client=client).fetch()

    description = json.loads(opportunity.raw_json)["description"]
    assert "Compensation and process" in description
    assert "Pay USD 0.50/hour." in description
    assert screening in description
    assert "<li>" not in description
    extracted = extract_evidence(opportunity)
    assert extracted.hourly_usd == 0.5
    assert extracted.reward_confirmed is True
    assert qualify(extracted, FiltersConfig()).category != "action_now"
    if "interview" in screening:
        assert extracted.requires_interview is True
    else:
        assert extracted.requires_application is True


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


@pytest.mark.parametrize('pay', [
    {'salaryPeriod': 'yearly'},
    {'salaryCurrency': 'CAD'},
    {'salaryMin': 0},
    {'salaryMin': True},
    {'salaryMin': '8'},
    {'salaryMin': float('inf')},
    {'salaryMax': 7},
    {'jobDescription': 'Training rate $2/hour. Regular rate $8/hour.'},
    {'jobDescription': 'Salary $8 per day.'},
])
def test_jobicy_rejects_invalid_or_non_usd_hourly_pay(pay) -> None:
    opportunity = Opportunity(
        source='jobicy', external_id='1', kind='job', title='Data entry in Excel',
        url='https://jobicy.com/jobs/1', created_at='', raw_json=json.dumps({
            'salaryCurrency': 'USD', 'salaryPeriod': 'hourly', 'salaryMin': 8, 'salaryMax': 12,
            'description': 'Example rate: $99/hour. No application required. No interview.',
            **pay,
        }),
    )

    extracted = extract_evidence(opportunity)

    assert extracted.hourly_usd is None
    assert extracted.reward_confirmed is False
    assert qualify(extracted, FiltersConfig()).category == 'hidden_application'


@pytest.mark.parametrize(('description', 'rate'), [
    ('Pay A$8/hr', None),
    ('Pay $8/hr', None),
    ('Pay USD 8–12/hr', 8),
    ('Pay US$8/hr', 8),
    ('Pay 8 USD/hour', 8),
])
def test_jobicy_text_only_pay_requires_explicit_usd(description, rate) -> None:
    opportunity = Opportunity(
        source='jobicy', external_id='1', kind='job', title='Data entry in Excel',
        url='https://jobicy.com/jobs/1', created_at='', raw_json=json.dumps({'jobDescription': description}),
    )

    extracted = extract_evidence(opportunity)

    assert extracted.hourly_usd == rate
    assert extracted.reward_confirmed is (rate is not None)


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
