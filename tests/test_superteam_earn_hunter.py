import httpx
import pytest

from earn_radar.config import FiltersConfig
from earn_radar.hunters.superteam_earn_hunter import SuperteamEarnHunter
from earn_radar.qualification import extract_evidence, qualify


def test_superteam_reads_open_bounties_without_category_filter_and_keeps_pools_unconfirmed():
    calls = []
    listing = {
        "id": "listing-1", "slug": "python-tool", "type": "bounty",
        "title": "Build a Python tool", "rewardAmount": 20, "token": "USDC",
        "deadline": "2099-01-01T00:00:00.000Z",
    }
    detail = {
        **listing, "status": "OPEN", "description": "Build a Python tool. No upfront fees.",
        "isPublished": True, "isPrivate": False, "isWinnersAnnounced": False,
        "publishedAt": "2026-12-14T00:00:00Z", "rewards": {"1": 15, "2": 5},
        "skills": [{"skills": "Backend", "subskills": ["Python"]}],
        "sponsor": {"name": "Example"}, "eligibility": [], "requirements": [],
    }

    def handler(request):
        calls.append(str(request.url))
        if request.url.path.endswith("/api/listings"):
            assert request.url.params["status"] == "open"
            assert "category" not in request.url.params
            return httpx.Response(200, json=[listing, {**listing, "id": "closed", "slug": "closed", "type": "project"}])
        return httpx.Response(200, json=detail)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = SuperteamEarnHunter(target_stacks=["python"], client=client).fetch()

    assert len(rows) == 1
    row = qualify(extract_evidence(rows[0]), FiltersConfig(target_stacks=["python"]))
    assert row.source_state == "open"
    assert row.deadline == "2099-01-01T00:00:00.000Z"
    assert row.currency == "USDC"
    assert row.reward_usd is None
    assert row.category == "review_needed"
    assert "Superteam Earn bounty is competitive" in " ".join(row.classification_reasons)
    assert len(calls) == 2


def test_superteam_discards_expired_and_non_open_listings():
    listing = {
        "id": "old", "slug": "old", "type": "bounty", "title": "Old Python task",
        "rewardAmount": 50, "token": "USDC", "deadline": "2000-01-01T00:00:00Z",
    }

    def handler(request):
        if request.url.path.endswith("/api/listings"):
            return httpx.Response(200, json=[listing])
        return httpx.Response(200, json={**listing, "status": "OPEN", "isPublished": True,
            "isPrivate": False, "isWinnersAnnounced": False})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert SuperteamEarnHunter(client=client).fetch() == []


@pytest.mark.parametrize("skill", ["Writing", "Design", "Translation", "Community"])
def test_superteam_discovers_non_development_work_with_eligibility_intact(skill):
    listing = {
        "id": skill, "slug": skill.lower(), "type": "bounty", "title": f"{skill} task",
        "rewardAmount": 0.50, "token": "USDC", "deadline": "2099-01-01T00:00:00Z",
    }
    detail = {
        **listing, "status": "OPEN", "isPublished": True, "isPrivate": False,
        "isWinnersAnnounced": False, "description": "Submit original work. No upfront costs.",
        "skills": [{"skills": skill}], "eligibility": ["English fluency required"],
    }

    def handler(request):
        if request.url.path.endswith("/api/listings"):
            assert dict(request.url.params) == {"status": "open"}
            return httpx.Response(200, json=[listing])
        return httpx.Response(200, json=detail)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = SuperteamEarnHunter(client=client).fetch()

    assert len(rows) == 1
    assert rows[0].language == skill
    assert "English fluency required" in rows[0].raw_json
    assert qualify(extract_evidence(rows[0]), FiltersConfig()).category != "action_now"


@pytest.mark.parametrize("amount", [None, "Infinity"])
def test_superteam_missing_or_nonfinite_pool_never_uses_first_rank_as_total(amount):
    listing = {
        "id": "unknown", "slug": "unknown", "type": "bounty", "title": "Python task",
        "rewardAmount": amount, "token": "USDC", "deadline": "2099-01-01T00:00:00Z",
    }

    def handler(request):
        if request.url.path.endswith("/api/listings"):
            return httpx.Response(200, json=[listing])
        return httpx.Response(200, json={**listing, "status": "OPEN", "isPublished": True,
            "isPrivate": False, "isWinnersAnnounced": False, "rewards": {"1": 15, "2": 5}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = SuperteamEarnHunter(target_stacks=["python"], client=client).fetch()

    assert len(rows) == 1
    extracted = extract_evidence(rows[0])
    assert extracted.reward_amount is None
    assert extracted.currency == ""
    assert extracted.deadline == "2099-01-01T00:00:00Z"


def test_superteam_requires_public_unannounced_verified_bounty_flags():
    listing = {
        "id": "flagged", "slug": "flagged", "type": "bounty", "title": "Python task",
        "rewardAmount": 20, "token": "USDC", "deadline": "2099-01-01T00:00:00Z",
    }
    flags = [
        {"type": "project"}, {"isPublished": False},
        {"isPrivate": True}, {"isWinnersAnnounced": True},
        {"isWinnersAnnounced": None}, {"isWinnersAnnounced": "missing"},
        {"winnersAnnouncedAt": "2026-12-14T00:00:00Z"},
    ]
    for change in flags:
        def handler(request):
            if request.url.path.endswith("/api/listings"):
                return httpx.Response(200, json=[listing])
            detail = {**listing, "status": "OPEN", "isPublished": True,
                "isPrivate": False, "isWinnersAnnounced": False, **change}
            return httpx.Response(200, json=detail)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            assert SuperteamEarnHunter(client=client).fetch() == []
