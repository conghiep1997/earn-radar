"""Unit tests for RemoteJobHunter with mocked HTTP transport."""

import httpx

from earn_radar.hunters.remote_job_hunter import RemoteJobHunter, parse_hourly_usd


def test_parse_hourly_usd() -> None:
    assert parse_hourly_usd("Rate: $25/hr remote") == 25.0
    assert parse_hourly_usd("Paying $15.50 per hour") == 15.5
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
