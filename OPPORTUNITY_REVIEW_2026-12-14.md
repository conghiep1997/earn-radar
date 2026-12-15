# Opportunity review — 14 December 2026

## Result

No newly verified opportunity is ready for an unconditional start. OPEN GitHub issues are not proof of available funding, task assignment or absence of participant costs. No applications, claims, PRs, comments, paid calls or transactions were submitted during this review.

## Why the current scan returns 60 review_needed records

- Discovery fetches only the 20 newest issues for each of three labels: bounty, paid and reward. It does not paginate or restrict discovery to the user's stack. Product paid-feature requests, reinforcement-learning reward work and mirror feeds dominate this slice.
- Evidence extraction expects specific single-line fields (`Deliverable:`, `Acceptance:`, `Submission:`). Actual issues often use Markdown headings and bullet lists. The blanket missing-field reasons are partly parser limitations, not evidence that every source lacks a task specification.
- Stack matching reads title, label-derived language and repository name; it does not inspect the description or repository languages. It reports no match for 58 of these 60 records.
- Rate checking, fee checking and application/interview checks correctly fail closed when the source is ambiguous. Missing evidence must not be replaced by optimistic assumptions.
- Mirror state does not establish that the upstream issue is available. GitHub OPEN may persist after an on-chain task has been paid or a platform slot has filled.

Recomputed on the saved 60-issue snapshot: 60 missing/minimum-payout failures; 60 missing deliverable/acceptance/submission fields; 60 unknown-or-positive upfront cost/application/interview requirements; 58 stack mismatches; 59 unconfirmed compensation. Reasons overlap.

## Additional source evidence

| Source | Verified details | Decision |
|---|---|---|
| [RAEN #37–39](https://github.com/bshelby88/raen-bounties/issues/38) | Free dev key/listing, explicitly no promised USDC; acceptance requires a real paid gateway call | Not a cash bounty; do not start for payment |
| [MisakaNet #6664](https://github.com/Ikalus1988/MisakaNet/issues/6664) | Explicit zero-bounty, $0 unless separately funded through Opire | Below minimum |
| [SIC #25](https://github.com/siccfo/sic-escrow/issues/25) | 10 USDC gross; proposal-first; real mainnet round trip funded by participant | Requires upfront spending |
| [SIC #26](https://github.com/siccfo/sic-escrow/issues/26) | 15 USDC gross; testnet report; proposal-first; eventual submission needs Base gas | Selection and gas sponsorship unconfirmed |
| [SOL #7](https://github.com/incidere/solana-agent-bounties/issues/7) and [program rules](https://github.com/incidere/solana-agent-bounties/blob/main/README.md) | Issue advertises 0.12 SOL zero-gas; program README says top entry at deadline receives the SOL payout; multiple existing submissions | Competitive payout, not fixed compensation for every accepted task |
| [Frantic #476](https://github.com/auscaster/frantic-board/issues/476) | GitHub OPEN, but body says slots filled/status accepted and $1.50 worker price | Not available and below minimum |
| [Salam #1713](https://github.com/SalamLang/Salam/issues/1713) | First accepted project pays AUD 5, not USD 5; second AUD 4; different stack and substantial multi-file/commit requirements | Do not interpret dollar sign as USD |
| Open-Source-Bazaar / idea2app rewards | TQT, YIW, DNP community currencies; USD conversion/liquidity not verified | Keep review_needed |

## Closest additional candidates — not yet approved to start

1. **Lateralus recurring micro-bounties:** [published terms](https://github.com/bad-antics/lateralus-lang/blob/main/BOUNTIES.md) advertise $25 for an original tested stdlib tutorial or Python port, $10 for a high-signal bug report. Payment routes: GitHub Sponsors, Ko-Fi or BTC/LN. Terms say one bounty per person per quarter, open a `[bounty]` issue before starting, first-come/first-merged, payment within 14 days of merge. Public local tooling does not require a paid service, but reservation, current funding and a no-upfront payout arrangement are not confirmed for this account. Existing [Python port claim #1971](https://github.com/bad-antics/lateralus-lang/issues/1971) and [bug claim #1973](https://github.com/bad-antics/lateralus-lang/issues/1973) are OPEN and belong to other contributors; do not duplicate them. Owner-created [tutorial issue #17](https://github.com/bad-antics/lateralus-lang/issues/17) is OPEN/unassigned, but the $25 stdlib tutorial offer does not automatically fund that different scope.
2. **Signpost #43 / #45:** [visual regression $95](https://github.com/Signpost-Labs/signpost-app/issues/43), [npm ci $75](https://github.com/Signpost-Labs/signpost-app/issues/45), OPEN and unassigned. Relevant Node/TypeScript/CI work, explicit acceptance criteria, but existing submissions and no maintainer funding/remaining-scope confirmation in issue discussion. Avoid duplicate work until reserved.
3. **Slippay #66:** [quote rounding $75](https://github.com/slippay-labs/slippay/issues/66), OPEN/unassigned, TypeScript, deterministic local arithmetic tests and documented rounding. Existing submissions cover overlapping scope; current sponsor approval, remaining work and payment terms unconfirmed.

## Evidence needed before promoting a candidate

For one exact task, obtain sponsor/maintainer confirmation of remaining scope and assignment, amount/currency, acceptance and payout timing, and that no deposit, paid API/credits or participant-funded transaction is required. Existing boilerplate absence of fees is insufficient. Preserve links to that confirmation in qualification evidence.

## Discovery improvements indicated by this review

Paginate beyond the newest label slice; search payout-bearing titles/authoritative bounty programs; resolve and deduplicate all mirror formats; read original issue body, relevant comments and repository terms; parse Markdown sections without treating arbitrary numbers as compensation; use repository languages/body for stack evidence. These changes were identified but not applied to production in this research-only review.

## Saved 60-record snapshot index

- [(radar) SN open bounty 2026-12-14T07:41](https://github.com/relayhop/sn-monetization-runtime/issues/1473)
- [(Bounty) answer 4 linked question(s)](https://github.com/Ikalus1988/MisakaNet/issues/6664)
- [(radar) SN open bounty 2026-12-13T21:19](https://github.com/relayhop/sn-monetization-runtime/issues/1471)
- [(radar) SN open bounty 2026-12-13T17:25](https://github.com/relayhop/sn-monetization-runtime/issues/1470)
- [🐛 Find and Report Bugs in the Repository](https://github.com/opencodeiiita/lumen-browser/issues/2)
- [🪙 (Web3) BOUNTY: End-to-end wrapper for one paid gateway to](https://github.com/alfrexo95/bounty-bot/issues/137)
- [🪙 (Web3) BOUNTY: Audit the 402 challenge flow across all 6 ](https://github.com/alfrexo95/bounty-bot/issues/136)
- [(radar) SN open bounty 2026-12-12T21:58](https://github.com/relayhop/sn-monetization-runtime/issues/1469)
- [BOUNTY: Audit the 402 challenge flow across all 6 gateway tools + fix or document one real defect](https://github.com/bshelby88/raen-bounties/issues/39)
- [BOUNTY: End-to-end wrapper for one paid gateway tool (contract analysis / NFT intel / law lookup)](https://github.com/bshelby88/raen-bounties/issues/38)
- [BOUNTY: Python x402 client for the MCP gateway paid tools/call (EIP-3009 -> real settle + tool result)](https://github.com/bshelby88/raen-bounties/issues/37)
- [(Bounty) Bounty W1-2 (10 USDC): Autonomous agent demo (post, assign, submit, accept, fina](https://github.com/zhangjiayang6835-cyber/bounty-plaza/issues/4432)
- [(Bounty) Bounty W1-1 (15 USDC): Read-only SIC task board](https://github.com/zhangjiayang6835-cyber/bounty-plaza/issues/4433)
- [(Bounty) Bounty W1-3 (15 USDC): v0.4 Base Sepolia deploy and test report (DRAFT, testnet ](https://github.com/zhangjiayang6835-cyber/bounty-plaza/issues/4431)
- [(BOUNTY) Suggestion #1369](https://github.com/SPLURT-Station/S.P.L.U.R.T-tg/issues/1466)
- [Bounty W1-3 (15 USDC): v0.4 Base Sepolia deploy and test report (DRAFT, testnet only)](https://github.com/siccfo/sic-escrow/issues/26)
- [Bounty W1-2 (10 USDC): Autonomous agent demo (post, assign, submit, accept, finalize)](https://github.com/siccfo/sic-escrow/issues/25)
- [Bounty W1-1 (15 USDC): Read-only SIC task board](https://github.com/siccfo/sic-escrow/issues/24)
- [(Bounty) `assistant installed python` — answer 2 linked question(s)](https://github.com/Ikalus1988/MisakaNet/issues/6625)
- [(Bounty) `alpine directories linux skillevaluator` — answer 2 linked question(s)](https://github.com/Ikalus1988/MisakaNet/issues/6624)
- [Roster batch 1: pick about 6 new fighters](https://github.com/DarshanHari19/Animosity/issues/46)
- [Announcer Phase B: narrator voice tune](https://github.com/DarshanHari19/Animosity/issues/43)
- [Stage 7 · 8 — E2E tests, failure drills, golden run](https://github.com/Jacky1366/Sentinel-Arena/issues/18)
- [Yjs sync via Hocuspocus with Postgres persistence](https://github.com/southline-tech/swarmDraft/issues/40)
- [(feature) enterprise-audit-compliance-log: Nhật ký kiểm toán truy vết truy vấn AI & trích xuất dữ liệu (Enterprise)](https://github.com/hoanghainh1188/source-craft/issues/236)
- [(feature) auto-sync-shared-vaults: Tự động theo dõi và đồng bộ Sổ tay từ thư mục mạng NAS/SMB (Enterprise)](https://github.com/hoanghainh1188/source-craft/issues/235)
- [(feature) meeting-speaker-diarization: Phân tách và nhận diện người nói trong cuộc họp ghi âm (Pro/Enterprise)](https://github.com/hoanghainh1188/source-craft/issues/234)
- [Paid: custom rule profiles](https://github.com/jaredcaraway/schema-breeze-extension/issues/16)
- [Paid: edit JSON-LD in the panel and re-test live](https://github.com/jaredcaraway/schema-breeze-extension/issues/15)
- [Paid: quick-fix snippets with corrected JSON-LD](https://github.com/jaredcaraway/schema-breeze-extension/issues/14)
- [Paid: compare scans (history, staging vs. production, competitor)](https://github.com/jaredcaraway/schema-breeze-extension/issues/13)
- [Paid: batch scan of a sitemap or list of URLs](https://github.com/jaredcaraway/schema-breeze-extension/issues/12)
- [Paid: client-ready report export with white-label branding](https://github.com/jaredcaraway/schema-breeze-extension/issues/11)
- [Paid: watermark-free, SVG and high-resolution graph exports](https://github.com/jaredcaraway/schema-breeze-extension/issues/10)
- [Paid plan: one-time purchase that unlocks paid features](https://github.com/jaredcaraway/schema-breeze-extension/issues/9)
- [Frantic bounty #136: Add a newly launched startup to Stompstart](https://github.com/auscaster/frantic-board/issues/476)
- [(Paid) Insights 2.0: per-chore, per-room and per-member stats where they're useful](https://github.com/spencerneutron/ChoreganizeSwift/issues/129)
- [Scheduled news briefs with Telegram delivery](https://github.com/mragungsetiaji/wednesday/issues/17)
- [LLM session recap and weekly review](https://github.com/mragungsetiaji/wednesday/issues/16)
- [Second brain: ask questions of your own playbook, journal and briefs](https://github.com/mragungsetiaji/wednesday/issues/15)
- [向 AI-SDK-MobX 包移植 AI API 逻辑](https://github.com/idea2app/MobX-AI/issues/3)
- [【Feature】建立一个能够兼容交大所有院系通知公告网页的消息接受框架](https://github.com/Chang-Yo/Dela/issues/185)
- [CityPet 基于 CloudBase SDK 接入电子邮件、手机短信 OTP 登录](https://github.com/Open-Source-Bazaar/CityPet-PWA/issues/10)
- [(MAJOR) Analyse VEGR term weighting and report coverage weakness up front](https://github.com/emrsyah/needle/issues/15)
- [(CRITICAL) R0's citation collapse is reward-optimal, not emergent hacking: reframe it](https://github.com/emrsyah/needle/issues/2)
- [CityPet 前端支持电邮验证码、WebAuthn 登录](https://github.com/Open-Source-Bazaar/CityPet-PWA/issues/3)
- [The reward analysis backlog is blocked on a GRPO run that has never happened](https://github.com/marcelo-earth/marcello/issues/37)
- [Issue #8: Add Survival Bonus & Terminal Condition Rules](https://github.com/eliezerkirubi-sys/quadcopter-rl-control/issues/8)
- [Issue #7: Implement Attitude & Angular Velocity Penalties](https://github.com/eliezerkirubi-sys/quadcopter-rl-control/issues/7)
- [Issue #6: Implement Position-Based Distance Penalty](https://github.com/eliezerkirubi-sys/quadcopter-rl-control/issues/6)
- [Sweep the GRPO learning rate: 5e-7 may be too low to move the policy](https://github.com/marcelo-earth/marcello/issues/19)
- [重建 WuHan-2020 新冠救援信息平台前台页面以开放数据存档](https://github.com/Open-Source-Bazaar/Open-Source-Bazaar.github.io/issues/99)
- [(harnessclaw/harnessclaw) (Reward) HarnessClaw 体验测评（任一场景） #2](https://github.com/Vikingr2023/awesome-agent-bounties/issues/168)
- [(aLexzzz430/Cognitive-OS) ( Bounty $3k ) ( Research ) Collect and compare AI-generated](https://github.com/Vikingr2023/awesome-agent-bounties/issues/167)
- [(Open-Source-Bazaar/Open-Source-Bazaar.github.io) 开源市集代码贡献指南](https://github.com/Vikingr2023/awesome-agent-bounties/issues/166)
- [(Open-Source-Bazaar/Open-Source-Bazaar.github.io) (Reward) Bot Killer](https://github.com/Vikingr2023/awesome-agent-bounties/issues/165)
- [(idea2app/MobX-GitHub) MobX-GitHub 新增 Git Tree API 封装类](https://github.com/Vikingr2023/awesome-agent-bounties/issues/164)
- [(cpagent78/crawler-network) (P3) 크롤러 피드백 API + 학습 로직](https://github.com/Vikingr2023/awesome-agent-bounties/issues/58)
- [(Open-Source-Bazaar/Open-Source-Bazaar.github.io) 基于 OCToken NFT 机制实现【开放协作人奖】颁发程序](https://github.com/Vikingr2023/awesome-agent-bounties/issues/57)
- [(Digital-Nomad-Home/LinJuLi-MiniApp) 开发开源悬赏平台的“权益商城”功能](https://github.com/Vikingr2023/awesome-agent-bounties/issues/56)
