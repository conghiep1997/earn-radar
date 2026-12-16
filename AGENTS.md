# AGENTS.md — Orchestration & Quality Standards (`earn-radar`)

## 1. Core Principles
- **Spec-First (`superpowers`):** Always create a concise plan before writing production code. Whenever you create a plan, including for a plan-only request, read the `superpowers` skill and follow its Writing Plans workflow before drafting the plan.
- **Never Trust Unverified Output:** Every implementation must pass unit/integration tests (`pytest`, `npm test`, `node --test`) and an independent higher-tier model (`pro`) review/audit before reporting done.
- **Final Deliverables Only:** Always deliver complete, ready-to-use outputs (no rough drafts or placeholders).
- **Own the Task End to End:** When the user asks to find and complete a qualifying task, search, verify the task and reward, implement it, run its tests, review the change, and submit the requested PR. Do not stop after reporting candidates or ask the user to perform steps already authorized.
- **Do Not Reconfirm Clear Authorization:** Treat the user's explicit task instructions and permissions in the conversation as authorization for the requested actions, including opening a PR when requested. Ask only when a material decision cannot be resolved from the task or when an action is outside the granted scope. Report concrete blockers and continue any independent work.
- **Verify Before Choosing:** Check the original task and current reward terms, issue state, claims or assignees, and open PRs addressing the same acceptance criteria. An unrelated open PR is not a duplicate. If no candidate meets the user's criteria after a broad search, state the specific checks and evidence that prevented implementation.
- **Finish With Evidence:** Report the delivered change, test commands and results, review outcome, and PR link. Do not describe work as complete while a required check or submission remains pending.

## 2. Security, Sandbox & Malware Gate
- **Sandbox / Isolated Environment First:** Always run untrusted or cloned third-party repositories inside an isolated sandbox, container (Docker), or dedicated virtual environment — **never** execute unverified `npm install`, `pip install`, or build scripts directly on the host/main environment to prevent malware/virus or credential theft.
- Before running or installing any cloned repository, inspect `package.json` (`preinstall`/`postinstall`), `pyproject.toml`, `Makefile`, and shell scripts for obfuscated payloads, unexpected network calls, or `.env`/wallet/key exfiltration.
- Never commit `.env`, `*.db`, API tokens, or private keys.

## 3. Qualification & Filtering (`earn-radar`)
- Search all technologies and skill areas, including non-programming work. `target_stacks: []` means unrestricted. Only alert on opportunities with **confirmed positive** `reward_usd` or `hourly_usd`, **no** upfront deposit/entry fee, no interview and a verified path to start now. Self-service registration/submission is allowed; waiting for hiring approval is not immediate work. Do not apply a fixed minimum pay target; the user accepts suitable paid work at any positive rate. Do not use priority scores for qualification, ordering, or notifications.
- Verify GitHub issues are still `OPEN` before prepping or coding.
- Token bounties are allowed only with independently verified asset identity, a fresh positive USD conversion, verified liquidity and no upfront spending. Missing evidence stays review_needed.

## 4. Vision & UI Tasks
- Use a vision-optimized model (e.g. Terra / Pro-vision) whenever verifying UI, screenshots, or visual layouts.
