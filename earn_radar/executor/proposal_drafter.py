"""Freelance proposal drafter (<150 words, technical-first)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from earn_radar.hunters.base import Opportunity


def load_profile(profile_path: Path = Path("my_profile.yaml")) -> dict[str, Any]:
    if not profile_path.exists():
        return {"name": "Engineer", "skills": ["Python", "Automation"], "portfolio": []}
    data = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def draft_proposal(opp: Opportunity, profile_path: Path = Path("my_profile.yaml")) -> str:
    """Generate a concise (<150 words) technical proposal."""
    profile = load_profile(profile_path)
    skills = ", ".join(str(s) for s in (profile.get("skills") or [])[:5]) or "Python, Backend"
    portfolio = profile.get("portfolio") or []
    demo_link = str(portfolio[0]) if portfolio else "available upon request"

    proposal = (
        f"Hi {opp.repo_or_company or 'team'},\n\n"
        f"I saw your posting for \"{opp.title}\" and can help ship this cleanly. "
        f"My core stack ({skills}) aligns directly with what you need.\n\n"
        f"Approach:\n"
        f"1. Audit the current workflow/codebase and lock down edge cases with automated tests.\n"
        f"2. Deliver a clean, maintainable implementation with clear documentation.\n\n"
        f"Relevant work: {demo_link}\n"
        f"Happy to share a quick technical breakdown or start right away.\n\n"
        f"Best,\n{profile.get('name', 'Engineer')}"
    )
    words = proposal.split()
    if len(words) > 145:
        proposal = " ".join(words[:145]) + "..."
    return proposal
