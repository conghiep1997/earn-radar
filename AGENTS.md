# AGENTS.md — Orchestration & Quality Standards (`earn-radar`)

## 1. Core Principles
- **Spec-First (`superpowers`):** Always create a concise plan before writing production code. Whenever you create a plan, including for a plan-only request, read the `superpowers` skill and follow its Writing Plans workflow before drafting the plan.
- **Never Trust Unverified Output:** Every implementation must pass unit/integration tests (`pytest`, `npm test`, `node --test`) and an independent higher-tier model (`pro`) review/audit before reporting done.
- **Final Deliverables Only:** Always deliver complete, ready-to-use outputs (no rough drafts or placeholders).

## 2. Security, Sandbox & Malware Gate
- **Sandbox / Isolated Environment First:** Always run untrusted or cloned third-party repositories inside an isolated sandbox, container (Docker), or dedicated virtual environment — **never** execute unverified `npm install`, `pip install`, or build scripts directly on the host/main environment to prevent malware/virus or credential theft.
- Before running or installing any cloned repository, inspect `package.json` (`preinstall`/`postinstall`), `pyproject.toml`, `Makefile`, and shell scripts for obfuscated payloads, unexpected network calls, or `.env`/wallet/key exfiltration.
- Never commit `.env`, `*.db`, API tokens, or private keys.

## 3. Qualification & Filtering (`earn-radar`)
- Only alert on opportunities with **confirmed** `reward_usd` (`>= $1`) or `hourly_usd` (`>= $5/hr`), matching `target_stacks`, and **no** upfront deposit/entry fee. Do not use priority scores for qualification, ordering, or notifications.
- Verify GitHub issues are still `OPEN` before prepping or coding.
- Token bounties are allowed only with independently verified asset identity, fresh USD conversion >= $1, verified liquidity and no upfront spending. Missing evidence stays review_needed.

## 4. Vision & UI Tasks
- Use a vision-optimized model (e.g. Terra / Pro-vision) whenever verifying UI, screenshots, or visual layouts.
