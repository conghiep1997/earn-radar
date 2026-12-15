"""Discover public Superteam Earn development bounties for manual review."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from earn_radar.hunters.base import BaseHunter, Opportunity

BASE_URL = "https://earn.superteam.fun"
LISTINGS_URL = f"{BASE_URL}/api/listings"


class SuperteamEarnHunter(BaseHunter):
    """Read public listings; prize pools are never treated as guaranteed pay."""

    source_name = "superteam_earn"

    def __init__(self, limit: int = 20, target_stacks: list[str] | None = None, client: httpx.Client | None = None):
        self.limit = max(1, min(limit, 100))
        self.target_stacks = target_stacks or []
        self._external_client = client
        self.errors: list[str] = []

    def fetch(self) -> list[Opportunity]:
        self.errors.clear()
        client = self._external_client or httpx.Client(timeout=20, follow_redirects=True)
        try:
            try:
                response = client.get(LISTINGS_URL, params={"status": "open", "category": "Development"})
                response.raise_for_status()
                listings = response.json()
                if not isinstance(listings, list):
                    raise ValueError("unexpected listings response")
            except (httpx.HTTPError, ValueError):
                self.errors.append("Superteam Earn listings could not be fetched or parsed")
                return []

            rows: list[Opportunity] = []
            seen: set[str] = set()
            for listing in listings:
                if not isinstance(listing, dict) or listing.get("type") != "bounty":
                    continue
                slug = str(listing.get("slug") or "").strip()
                external_id = str(listing.get("id") or slug).strip()
                if not slug or not external_id or external_id in seen:
                    continue
                seen.add(external_id)
                try:
                    detail_response = client.get(f"{BASE_URL}/api/listings/details/{slug}")
                    detail_response.raise_for_status()
                    detail = detail_response.json()
                except (httpx.HTTPError, ValueError):
                    self.errors.append(f"Superteam Earn listing could not be verified: {slug}")
                    continue
                if (
                    not isinstance(detail, dict)
                    or str(detail.get("status", "")).upper() != "OPEN"
                    or detail.get("type") != "bounty"
                    or detail.get("isPublished") is not True
                    or detail.get("isPrivate") is not False
                    or detail.get("isWinnersAnnounced") is not False
                    or detail.get("winnersAnnouncedAt") is not None
                ):
                    continue

                deadline = str(detail.get("deadline") or listing.get("deadline") or "")
                try:
                    deadline_dt = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
                    if deadline_dt.tzinfo is None:
                        deadline_dt = deadline_dt.replace(tzinfo=timezone.utc)
                except ValueError:
                    deadline_dt = None
                if deadline_dt is None:
                    self.errors.append(f"Superteam Earn listing has no valid deadline: {slug}")
                    continue
                if deadline_dt <= datetime.now(timezone.utc):
                    continue

                title = str(detail.get("title") or listing.get("title") or "Superteam Earn bounty")
                description = BeautifulSoup(str(detail.get("description") or ""), "html.parser").get_text(" ", strip=True)
                amount = detail.get("rewardAmount", listing.get("rewardAmount"))
                token = str(detail.get("token", listing.get("token", "")) or "")
                rewards = detail.get("rewards", {})
                try:
                    pool_value = float(amount)
                    pool_valid = math.isfinite(pool_value) and pool_value > 0
                except (TypeError, ValueError):
                    pool_valid = False
                reward_text = (
                    f"Reward: {amount} {token}. This is a competitive prize pool; submitting does not guarantee payment."
                    if pool_valid else
                    "Prize pool amount is unavailable. This is a competitive bounty; submitting does not guarantee payment."
                )
                if isinstance(rewards, dict) and rewards:
                    prize_text = ", ".join(f"rank {rank}: {value} {token}" for rank, value in rewards.items())
                    reward_text += f" Prize distribution: {prize_text}."
                extra_terms = json.dumps({
                    "eligibility": detail.get("eligibility"),
                    "requirements": detail.get("requirements"),
                }, ensure_ascii=False)
                body = f"{reward_text}\n{description}\n{extra_terms}"
                skills = detail.get("skills", [])
                skill_names = []
                for skill in skills if isinstance(skills, list) else []:
                    if isinstance(skill, dict):
                        if skill.get("skills"):
                            skill_names.append(str(skill["skills"]))
                        subskills = skill.get("subskills", [])
                        if isinstance(subskills, list):
                            skill_names.extend(str(value) for value in subskills)
                searchable = f"{title} {description} {body} {' '.join(skill_names)}".casefold()
                skill_names.extend(
                    stack for stack in self.target_stacks
                    if stack.strip() and re.search(rf"(?<![a-z0-9]){re.escape(stack.strip().casefold())}(?![a-z0-9])", searchable)
                )
                sponsor = detail.get("sponsor") if isinstance(detail.get("sponsor"), dict) else {}
                url = f"{BASE_URL}/earn/listing/{slug}"
                payload = {
                    "id": external_id, "slug": slug, "status": "open", "state": "open", "title": title,
                    "deadline": deadline, "isPublished": detail.get("isPublished"),
                    "isPrivate": detail.get("isPrivate"), "isWinnersAnnounced": detail.get("isWinnersAnnounced"),
                    "body": body, "description": description, "reward_pool": amount,
                    "token": token, "prizes": rewards, "skills": skills,
                    "eligibility": detail.get("eligibility"), "requirements": detail.get("requirements"),
                    "listing_url": url,
                    "superteam_earn": {"competitive": True, "share_confirmed": False},
                }
                rows.append(Opportunity(
                    source=self.source_name, external_id=external_id, kind="bounty",
                    title=title, url=url,
                    repo_or_company=str(sponsor.get("name") or "Superteam Earn"),
                    language=", ".join(dict.fromkeys(skill_names)),
                    created_at=str(detail.get("publishedAt") or listing.get("publishedAt") or ""),
                    raw_json=json.dumps(payload, ensure_ascii=False), deadline=deadline or None,
                    source_state="open", verified_at=datetime.now(timezone.utc).isoformat(),
                ))
                if len(rows) >= self.limit:
                    break
            return rows
        finally:
            if self._external_client is None:
                client.close()
