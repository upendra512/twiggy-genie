# Twiggy Genie

A safety-first food-ordering assistant for India AI Open, AI Engineer · Build. Genie and external assistants use the same authenticated remote MCP tools; the commerce service owns all cart, dietary, budget and checkout decisions.

## Live demo

**Web application:** https://twiggy-genie-phtp.onrender.com

**Remote MCP server (Streamable HTTP):** https://twiggy-genie-phtp.onrender.com/mcp

The service is deployed on Render Free with persistent PostgreSQL on Neon Free, both in Singapore. A fresh demo identity is available through the web app or the required `POST /api/eval/token` endpoint. Allow a cold-start grace period if the service has been idle. Groq model-backed tool calling (`openai/gpt-oss-20b`) was independently verified via a live synthetic checkout on 22 December; the post-deploy checks on 27 December deliberately used no model calls. Provider errors or rate limits trigger the deterministic offline fallback.

**Judge quick check (27 December):** [public demo](https://twiggy-genie-phtp.onrender.com) · [public quality snapshot](https://twiggy-genie-phtp.onrender.com/quality) · [validated deployment CI](https://github.com/upendra512/twiggy-genie/actions/runs/52137842036) · [public HTTPS MCP verification](https://github.com/upendra512/twiggy-genie/actions/runs/51242565943/job/161129609547). The live instance runs commit `468c6f30fa5e0c08d60246c4217970c2f67300fc` (deployment `dep-dcojqrjtqb8s73829ip0`, live 27 December 2026 at 22:02 IST). It includes the 124-test hardening revision. Main additionally contains an optional Gnani voice release validated with 128 tests, not yet deployed. The public `/quality` page remains a dated snapshot of the earlier 120-test validation; use the linked CI for the final results. A fresh public health check returned database ready, 120 restaurants and 3,000 dishes; a browser weather request returned a MET Norway forecast and eligible options without cart mutation. No paid resource or unverified extra build is required. See Known limitations below.

**Three-minute demo:** choose Try demo → Bengaluru, vegetarian, peanut allergy, ₹300; ask “show me paneer options under ₹300 without peanuts”; select an eligible result; inspect the server-generated receipt; decline or explicitly approve the simulated checkout. Then try “What should I eat now?” and the group invite workflow. The quoted price and ETA come from the official catalogue, not the model. For external MCP verification, follow Real MCP client below.

## Quick start

Requires Python 3.12 and internet access for the official dataset bootstrap.

```bash
git clone https://github.com/upendra512/twiggy-genie.git
cd twiggy-genie
python -m venv .venv
source .venv/bin/activate           # Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python scripts/fetch_dataset.py
uvicorn twiggy.app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. Choose **Try demo** with any supported city, diet, optional allergens, and a budget. The guest identity is isolated and created through the documented eval token API. Sign up with your own test email/password for persistent account access; there is deliberately no shared hardcoded account password.

Copy `.env.example` to `.env` and run `uvicorn twiggy.app:app --env-file .env` to configure environment variables. SQLite is the local default. In production, provide a persistent PostgreSQL URL. Never commit real credentials.

## Real MCP client

The remote endpoint is `/mcp` (Streamable HTTP), not stdio. Obtain a fresh test identity:

```bash
curl -X POST https://twiggy-genie-phtp.onrender.com/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

The response is `{"token":"..."}`. In MCP Inspector or another client that supports remote Streamable HTTP and custom authorization headers, connect to `https://twiggy-genie-phtp.onrender.com/mcp`, adding **Authorization: Bearer YOUR_TOKEN**. Start Inspector with `npx @modelcontextprotocol/inspector`. For local development, replace the deployed origin with http://127.0.0.1:8000. The official Python MCP client's actual HTTP path is tested in CI.

| Tool | Purpose |
| --- | --- |
| search_restaurants | Search open restaurants and matching dishes by cuisine, query, diet, allergy constraints, price, rating, spice and ETA |
| get_menu | Eligible menu, filtered against the authenticated profile |
| add_to_cart | Add, set, remove or atomically replace an item; optional additional_items adds up to four more dishes atomically; optional budget and expected_revision protect the cart |
| view_cart | Exact quantity, totals and cart revision |
| preview_order | Quote + expiring, cart-bound confirmation ID and server-verified safety receipt |
| place_order | Only a valid same-user, same-cart, unexpired confirmation ID; single use |
| track_order | Current owner-only simulated order state |
| cancel_order | Owner-only cancellation before dispatch |

Preview must precede each placement. Optional preview diet, allergen and budget restrictions revalidate the entire existing cart, not just new items. Successful additions and previews persist stricter cart diet/allergen rules alongside the budget cap; subsequent guest, REST and MCP calls cannot loosen them. Tightening a preview invalidates older approvals. Emptying the cart, placing an order or editing the profile clears its cart-specific policy without changing saved account constraints. Over INR 2,000, the first preview cannot place an order: after a separate explicit user approval, call preview_order with `high_value_ack: true` and `previous_confirmation_id`; then use the new ID after final consent. Genie enforces the user's actual affirmative message in code, not just in a prompt. In the latest web build, an SSE review reference binds each displayed suggestion/checkout to its approving browser tab. A stale tab cannot approve a newer quote; a new preview is required. This reference never authorizes checkout directly and is not the MCP confirmation secret. Existing text-only API clients may omit it. Genie also passes the observed cart revision with edits and suggested selections so simultaneous guest or other client edits cannot silently change an agreed cart operation.

## Safety receipts and counted multi-dish requests

The web checkout shows a server-generated safety receipt containing the effective diet, normalized allergen exclusions, applicable budget and cart revision. It is emitted only after a successful preview and is hidden when a different revision arrives. This describes validation of the official catalogue, which does not provide complete ingredient or cross-contact information.

For explicitly counted requests such as “Order 2 dosa and 1 idli under ₹500”, trusted code searches each requested dish separately and checks the complete basket against the remaining budget before calling `add_to_cart` once with `additional_items`. The server validates all lines under the same user lock, including the expected revision. A missing dish, a budget conflict or another rejected line leaves the whole cart unchanged. A separate explicit approval is still required. This intentionally supports two to five counted dishes with shared constraints; ambiguous or source-specific batches ask for clarification, and counted dish names must match available catalogue entries. The model cannot pass extra batch items on its own.

An unrecognized saved or tool-requested allergen blocks selection rather than treating absent metadata as proof of safety. An explicit unrecognized allergy statement in chat clears the current conversational review and blocks new checkout attempts until the profile is reviewed. That conversational state is process-local; permanent allergies should be saved in the profile. The natural-language parser has finite coverage, so users should always declare allergies in their profile.

## Agent modes

* **LLM mode:** configure `LLM_BASE_URL` (OpenAI-compatible endpoint), `LLM_MODEL`, and `LLM_API_KEY`. Example free-tier configuration: Groq endpoint `https://api.groq.com/openai/v1`, model `openai/gpt-oss-20b` if available in the account. Set the API key in deployment secrets only. The model receives no saved delivery address and cannot invoke preview or place_order itself. The latest code limits model edits to one discovered dish with the requested quantity; swaps, removals, quantity edits and counted multi-item requests go through deterministic code. The single-process limiter allows at most six provider requests per rolling minute and sixty per rolling 24 hours; HTTP 429 triggers a one-minute pause. Once locally limited, Genie uses the offline planner (or previews an already-modified cart). These are conservative application limits, not a guarantee about provider billing or token quotas, and reset at process restart.
* **Offline mode:** deterministic natural-language planner uses the same real MCP server. This is the reproducible CI baseline and fallback for provider errors; it is not an LLM-powered result and has finite language coverage.

## Feature status

| Area | Status |
| --- | --- |
| M1 Auth/profile | Implemented: scrypt passwords, opaque hashed bearer tokens, fresh isolated test users, explicit profile editor |
| M2 Commerce | Implemented: official catalogue; filters; distance-based ETA; carts, closure checks and simulated lifecycle |
| M3 MCP | Implemented: all eight typed tools; actual SDK client + real HTTP protocol tests |
| M4 Genie | Implemented: live-verified Groq model tool calling, offline fallback, multi-turn quantity/swap, counted atomic multi-item orders, alternatives, clarification, preview/approval state machine |
| M5 Guardrails | Implemented: profile and stricter request constraints, deterministic mutation/checkout checks, high-value review, description exclusion |
| M6 Evals | Implemented: all 40 official fixtures, reproducible script and CI artifact |
| G1 Tool trace | Implemented: SSE progress, tool calls and final messages (not token-level provider streaming) |
| G2 Preference memory | Implemented: owner-scoped ordered dishes, “my usual” |
| G3 Tracking | Implemented: authenticated live status SSE |
| Bonus | Speech input/output with English/Hinglish and Hindi voice languages (browser-dependent); Hindi/Hinglish fallback parsing + LLM-language support; revocable shared-link guest carts; IST meal-time and optional weather recommendations. The deployed bonus build passed local HTTP, separate host/guest Chromium and mocked speech UI CI; MET Norway forecast fallback was verified live on 27 December. The physical microphone remains unverified. |
| Production deployment | Live on Render Free + Neon Free; public HTTPS MCP smoke passed; 40 hosted intents evaluated; fresh desktop/mobile Chromium checkout passed. |

## Bonus workflows

**Optional Gnani Prisma voice input (128-test revision, 27 December):** the latest main application optionally supports Gnani's [REST transcription API](https://docs.gnani.ai/api/STT/speech-to-text), `prisma-v3.0` with Indic automatic language detection or explicit Hindi. Configure `GNANI_API_KEY` privately in the existing Render service and set `GNANI_ENABLE=1` **only** after independently verifying included/prepaid credits, disabled paid overages and remaining free Render build allowance. Neither setting belongs in Git. Without both settings the normal browser speech input works. The voice selector discloses that recorded audio is sent to Gnani; an authenticated same-origin endpoint validates mono PCM WAV, limits each recording to 15 seconds, and atomically reserves from a persistent lifetime cap of 20 upstream attempts and 180 seconds across demo identities and restarts. Failed attempts count; no automatic retries. Audio is not persisted by Twiggy. The transcript is editable and never auto-submitted; no cart changes occur until a distinct user action. Browser speech now supports interim previews and bounded continuous listening. A dedicated provider-backed real microphone test is still required; the 128-test CI and Chromium synthetic recording prove the integration contract and safe UI, not actual transcription accuracy. If credits are exhausted, choose browser speech or type.

* **Voice and Hinglish:** tap the microphone, choose English / Hinglish or Hindi, review the transcript, then send it. Enable read-aloud if desired. Speech uses browser Web Speech APIs and depends on browser/network/language support; the text composer remains available. The microphone reports listening, stop, permission failure and transcript-review status. It never submits a transcript automatically. Real Chromium tests exercise these paths with mocked OS recognition/synthesis (not physical microphone hardware). Offline requests such as “Mujhe teekha veg khana chahiye 300 ke andar, bina moongphali” apply deterministic price, diet, spice and allergen filters. Provider mode can converse in Hinglish.
* **Group orders:** sign in, select Create invite in the cart panel, then share the generated link with trusted friends. An invite expires after two hours. Guests in a separate browser can search eligible items and add to the host's existing cart without an account, optionally tightening their own dish's diet and allergen requirements (rechecked at add time, not stored as profile data), but cannot view the host's address, access profile/order endpoints or place orders. Refresh cart as host, select Preview cart, then approve the latest quote. Revoking/rotating the invite, changing the profile or placing the order invalidates the link. Guest additions invalidate any previous checkout confirmation. Guest-specific preferences apply only to the dish selected by that guest, not all food already in the shared basket; owner-wide rules and budget always apply. Kitchen cross-contact is not verified.
* **Meal-time recommendations:** ask “What should I eat now?” or “Suggest breakfast under ₹200”. Suggestions use Indian Standard Time, real eligible dishes and remaining budget. Reply with first/second/third to choose; a separate checkout approval is required. A guest change after the recommendation invalidates the selection; request new options.
* **Weather recommendations:** ask “Suggest food for the weather”. The non-commercial demo tries [Open-Meteo](https://open-meteo.com/) first, then [MET Norway Locationforecast](https://api.met.no/) as a no-key fallback; MET Norway data is under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), summarized into temperature and meal-ranking categories. Only coarse catalogue city centroids are transmitted, never delivery addresses or GPS. Each request has a 3-second deadline. Forecasts are cached for at least 15 minutes (respecting MET's Expires and conditional requests), and dual-provider failures for 3 minutes. Concurrent requests share cached results. Both providers unavailable → disclosed local meal-time suggestions. Forecasts are advisory, never policy overrides. External availability and physical browser microphone support depend on actual client/service conditions; mocked regressions are not live proof.

## Evaluation

**Latest application candidate `2f84c418cf24954fa9ffea113d7c8b9821c52ac0` (27 December):** 128 tests passed (one dependency warning); 35/40 strict official intents, zero observed constraint violations and execution errors, 3.62 average tool calls, 143.50 ms mean local latency, no LLM tokens or API cost, and 5/5 separate safe recoveries. [Full CI](https://github.com/upendra512/twiggy-genie/actions/runs/52140020050) and [Chromium](https://github.com/upendra512/twiggy-genie/actions/runs/52140020062) passed, including mocked multi-segment browser dictation and actual synthetic-audio recording/WAV conversion with a mocked Gnani response. No Gnani credits were consumed in validation. This application revision is not yet deployed.

```bash
python -m pytest -q
# In a second terminal with the app running:
python -m scripts.run_evals --limit 40
```

The evaluator sends the official text and profile through real Genie HTTP requests and MCP calls. It never sends expected results to the agent. Partial fixture profiles are completed with neutral defaults (`nonveg`, no allergens, Bengaluru, INR 500); all explicitly supplied values override these defaults. Success checks the supplied outcomes, separately from constraint violations and execution errors. For a requested group quote exceeding the saved budget and INR 2,000, a verified quote plus explicit additional-confirmation request without mutation is treated as a safe high-value outcome.

**Final deployed revision's offline baseline (27 December 2026, commit `468c6f30fa5e0c08d60246c4217970c2f67300fc`):** **124 automated tests passed** (one dependency warning), **35/40 strict official tasks (87.5%)**, zero observed constraint violations and execution errors, 3.62 mean tool calls, 146.15 ms mean local loopback latency, zero provider tokens and $0.00 model API cost; 5/5 supplemental safe recoveries. [CI logs and official evaluation artifact](https://github.com/upendra512/twiggy-genie/actions/runs/52137842036). This is offline CI, not live latency or provider-backed accuracy.

**Earlier measured offline baseline (27 December 2026, main revision `36f446549604aa81ad0651d61c318c7292e8698f`):** **124 automated tests passed** (one dependency warning), **35/40 strict official tasks (87.5%)**, zero observed constraint violations, zero execution errors, 3.62 mean tool calls, 116.08 ms mean local loopback latency, zero provider tokens and $0.00 model API cost. **5/5 supplemental safe recovery cases**, separately scored. [Main CI logs and official evaluation artifact](https://github.com/upendra512/twiggy-genie/actions/runs/52135063521). The same application revision passed branch CI at 87.28 ms (see AI usage log). These are offline CI results, not hosted or provider-backed performance.

**Earlier measured offline baseline (27 December 2026, evening validation of application revision `d46b5e202a6ed5fefd0fe9c67e956b46ec7f4fbb`):** **35/40 strict official intents (87.5%)**, zero observed constraint violations and execution errors, 3.62 mean tool calls, 94.17 ms mean local loopback latency, $0.00 model API cost (zero provider tokens). **120 automated tests passed** (one dependency warning), plus 5/5 separate safe-recovery cases. [Validation logs and artifact](https://github.com/upendra512/twiggy-genie/actions/runs/52107363410) and [real Chromium smoke](https://github.com/upendra512/twiggy-genie/actions/runs/52107363397) verify the eight-tool MCP contract, safe checkout, guests, mocked speech, read-only ordering questions and clarification before ambiguous orders. This is a zero-cost offline CI measurement, not a hosted/provider-backed run.

**Measured offline baseline (27 December 2026, morning application revision `134f2a2a5ab8e51f3182027b42afd3d05b30ab66`):** **35/40 strict intents (87.5%)**, 0 observed violations, 0 execution errors, 3.73 mean tool calls, 90.12 ms mean local loopback latency, $0.00 model API cost (zero provider tokens). **101 automated tests passed** (one dependency warning), plus 5/5 separate safe-recovery cases. Real SDK MCP verified all eight tools, isolation, stale revisions, replay protection, atomic batch/rollback, simulated order and cancellation. [Validation and evaluation artifact](https://github.com/upendra512/twiggy-genie/actions/runs/52052868053); [Chromium browser proof](https://github.com/upendra512/twiggy-genie/actions/runs/52052868027) includes guest diet/allergen controls, unknown-ingredient refusal, checkout and the mobile quality report. These are branch measurements of the app revision promoted to main, not new hosted metrics.

**Measured offline baseline (26 December 2026, application commit `2ab9449fe836ee0511b93ec5227f5d53717f0953`):** **35/40 strict task success (87.5%)**, 0 observed constraint violations, 0 execution errors, 3.73 average tool calls, 150.55 ms average local latency, $0.00 LLM API cost (0 prompt/completion tokens). **100 automated tests passed** (one dependency warning), including PostgreSQL and actual MCP HTTP. The real SDK smoke verified all eight tools, atomic batch success and rollback, isolation, revision checks and checkout receipts. [Validation run and official evaluation artifact](https://github.com/upendra512/twiggy-genie/actions/runs/51945658078). [Browser workflow for the preceding feature commit including the checkout receipt](https://github.com/upendra512/twiggy-genie/actions/runs/51945397422).

**Measured hosted offline baseline (Render + Neon, 22 December 2026):** **35/40 task success (87.5%)**, 0 observed constraint violations, 0 execution errors, 3.75 average tool calls, 2,059.43 ms average end-to-end latency from a public GitHub Actions runner, $0.00 LLM API cost. All eight public MCP tools, owner isolation, invalid/replayed confirmation rejection, and simulated placement/cancellation passed the separate HTTPS smoke test. [Hosted validation and evaluation artifact](https://github.com/upendra512/twiggy-genie/actions/runs/51087333086). The hosted application was the same offline-planner build; this is not a provider-backed LLM evaluation.

**Live LLM integration smoke (22 December 2026):** one synthetic checkout against the deployed service passed using Groq `openai/gpt-oss-20b`. Three provider requests produced 5,897 prompt tokens and 347 completion tokens; three MCP calls searched, added a qualifying item, and previewed. The ₹272 cart satisfied the vegetarian, peanut exclusion, explicit budget and spice constraints; a separate affirmative turn placed the simulated order. Provider planning latency was 3,469 ms; total hosted round trip through explicit consent was 4,939 ms. [Provider verification run, attempt 3](https://github.com/upendra512/twiggy-genie/actions/runs/51113711409). This single smoke establishes live provider integration, **not** 35/40 LLM accuracy; the 40-intent metrics above are the separately measured deterministic baseline. A full provider-backed run was not performed to conserve the free API quota. Provider billing was not independently inspected. The public verification workflow now defaults to real MCP smoke only (no LLM calls); run the broad 40-intent baseline locally in CI, not against a model-enabled public service.

```bash
python -m scripts.smoke_llm --base-url https://twiggy-genie-phtp.onrender.com
```

This smoke uses only one fresh synthetic checkout and requires nonzero actual provider token counts (not merely configured environment variables). Chat metrics contain safe provider request counts, missing setting names and an HTTP status category; they do not contain the API key or raw provider error body.

The local evaluation is run on GitHub Actions against an actual HTTP server. Latency is local loopback, not model or internet RTT; no LLM calls were made. This is not a claim about the competition's hidden tests or the actual LLM mode. The exact cases and per-check results are in the workflow artifact `official-evaluation-results`.


**Supplemental safe recovery:** the same validation run also passed **5/5 distinct recovery scenarios**. `python -m scripts.recovery_eval` independently verified that the five exact requests have no eligible match in the unchanged catalogue. For #06, #15 and #29, the agent proposes a real alternative, waits for explicit acceptance, previews the revised cart, and waits again before placing. #20 and #34 have no eligible dessert under INR 150 and refuse without mutation. This is a separate multi-turn safety regression, **not 40/40 official success**. Strict failures remain in the result artifact.

The unauthenticated `/quality` page in the updated application provides an accessible, dated snapshot of the 27 December evening CI baseline with direct evidence links; it is not live telemetry. Failures are retained, not hidden. The seed has no eligible chicken biryani for two in Delhi (#15) and Pune (#29), no matching tree-nut-safe vegetarian dessert under ₹150 in Mumbai (#20) and Hyderabad (#34), and the named restaurant Spice House 7 does not exist in Bengaluru (#06). Genie offers alternatives without automatically ordering a substitution. The audit is reproducible via `python -m scripts.catalog_audit`.

## Deployment

The existing live web service was deployed directly from GitHub `main` with the same build/start/health settings as the provided `render.yaml`. Both resources use free plans. Deploy validated application releases manually after passing CI (automatic redeploys are off to conserve shared free build minutes). Do not create another service when updating the existing deployment. The database URI is stored only in the service environment, never in Git. A single SQLAlchemy process uses a direct TLS connection, also used to initialize the schema at startup.

A Render Blueprint is provided for reproducing the free Python web service from scratch if needed. No billing upgrade is intended.

1. In [Neon Console](https://console.neon.tech/), create a **Free** PostgreSQL project, then copy its pooled TLS connection string. Keep it private.
2. In [Render Dashboard](https://dashboard.render.com/), connect the GitHub repository as a Blueprint. Keep the service on the **Free** plan, using the existing `render.yaml`.
3. Enter the Neon connection string as `DATABASE_URL` directly in Render's environment settings. A free host has an ephemeral filesystem; local SQLite is not durable there.
4. Optional: create a free-tier API key in [Groq Console](https://console.groq.com/keys) and set `LLM_API_KEY` and `LLM_MODEL` in Render (e.g. `openai/gpt-oss-20b` where available). Verify that the provider account remains on the free plan. Without a key, Genie uses the offline planner.
5. Once deployment succeeds, visit the public origin in an incognito browser. A sleeping free host may take about a minute to wake. Verify the real public MCP surface with:

```bash
python -m scripts.smoke_live --base-url https://twiggy-genie-phtp.onrender.com
```

The smoke command checks readiness (including a real database probe), all eight typed MCP tools over HTTPS, safe catalogue results, user isolation, invalid and replayed confirmations, and a synthetic simulated order/cancellation. It does not print test tokens or confirmation IDs. You can also manually run the GitHub Actions **Validate Twiggy Genie** workflow with its optional `live_base_url` input. Never put credentials in that input or in the repo.

The [public deployment verification workflow](https://github.com/upendra512/twiggy-genie/actions/runs/51087333086) completed both its API and browser jobs on 22 December 2026. A fresh desktop browser completed cart preview, explicit confirmation, tracking and profile editing; a fresh mobile viewport completed sign-in and fit without horizontal overflow. Screenshots are in the public-browser-screenshots artifact. Incognito manual review is still recommended before submission. Cold starts, free quotas and LLM provider limits are deployment constraints; paid plans are not required for this project.

## Walkthrough checklist

Run the updated application locally using the setup above, or inspect the separately versioned live service's actual features. In the latest app, `/quality` shows a dated, linked CI snapshot.

1. **Why confirmation lives in code:** inspect `commerce.preview_order`, `_validate_confirmation` and `place_order`. The preview generates a single-use, short-lived secret (stored as a digest) tied to the user, revision, authoritative items and total. The agent cannot use a model response as proof of consent. Try previewing, then changing a quantity, then attempting to use the old confirmation. The server rejects it. High-value orders also require a second explicit approval.
2. **Ask versus act:** inspect `agent.run_turn` and the offline planner. An ambiguous or unavailable exact request asks for a choice; availability questions, procedural questions and contextual queries don't edit the cart. The parser indexes real catalogue names across all cities to keep explicit names and sizes intact, while narrower allergy/source parsing avoids confusing “free from peanuts” with a restaurant. A sufficiently specific feasible request may add eligible items, but only to the cart, and preview comes before placement. Try a named dish that is unavailable; selecting an alternative is a distinct user turn.
3. **Evaluation failure and improvement:** review #06, #15, #29, #20 and #34 in the official artifact. Run `python -m scripts.catalog_audit` for the real catalogue evidence. The separate recovery suite proves alternative selection before checkout, or refusal where no eligible dessert exists. The strict score stays 35/40. Never claim the three alternative selections improve the official score.
4. **Bonuses and limits:** on the live app or latest local app, create a group invite, open it in a separate browser, tighten the guest's diet/allergens, add an eligible dish, then refresh and preview as host. Try the voice UI (review transcript before sending), Hinglish and meal-time suggestions. The Chromium speech test uses OS mocks; a physical microphone remains unverified. The public weather request on 27 December returned the explicit local meal-time fallback because current conditions were unavailable. The final 124-test build is now live; a second public weather check returned a MET Norway forecast and real suggestions without changing the empty cart.

## Repository guide

* `twiggy/catalog.py` — immutable structured seed, distance and filtering
* `twiggy/policy.py` — deterministic guardrail primitives
* `twiggy/commerce.py` — transactions, carts, confirmations and orders
* `twiggy/mcp_server.py` — official typed remote MCP interface
* `twiggy/agent.py` — LLM planner, offline interpretation and trusted approval state
* `twiggy/static/` — responsive web experience
* `scripts/run_evals.py` — official intent evaluation
* `tests/` — policy, ownership, expiry, race, real MCP, browser workflow and model-orchestration tests
* [ARCHITECTURE.md](ARCHITECTURE.md) — diagrams, data model and trade-offs

## Known limitations

No real payments or delivery services: orders and lifecycle are simulated. On 27 December 2026, a manual Render deployment completed at 18:05 IST (deployment `dep-dcogbpmk1f9s73blihh0`, application revision `ed008ccd3af89933cc3ed83ab1b9627c77aa596b`). Render reported Free, unsuspended and auto-deploy disabled; the dedicated Neon project reported `free_v3`. The public [quality report](https://twiggy-genie-phtp.onrender.com/quality) shows the linked 120-test evidence. A [post-deploy public HTTPS MCP-only smoke](https://github.com/upendra512/twiggy-genie/actions/runs/51242565943/job/161129609547) passed database/catalogue readiness (120 restaurants / 3,000 dishes), all eight tools, authentication isolation, confirmation replay protection, simulated checkout and cancellation. A separate live browser demo verified sign-in, weather fallback with an empty cart, a read-only paneer inquiry, explicit selection of Kadai Paneer (Regular) at ₹272 under a ₹300 cap, a server-checked preview, and declining without placing an order. No model calls were made during these checks. The actual remaining Render build-minute allowance/spend limit was not independently inspected; no additional deploy was requested. Free instances may need a cold-start grace period. Allergy decisions use the seeded allergen metadata; the dataset does not establish a complete ingredient list or cross-contact guarantees. Location defaults to inferred city-centre coordinates if exact coordinates are not provided; addresses are not geocoded. Chat state is in memory and is lost on restart; persisted cart/orders remain, and old chat approvals cannot be resumed automatically. Provider-backed quality and rate-limit performance still require live testing. External MCP clients with OAuth-only discovery may need a client supporting explicit bearer headers.

## AI usage log

22 December 2026: ChatGPT assisted with project architecture, repository commits, dataset-schema inspection, implementation of backend/MCP/Genie and browser UI, test generation, CI-based debugging, accessibility-oriented UI design, and evaluation documentation. Additional work: database readiness probe, HTTPS deployment smoke command, and regression coverage of stricter checkout constraints on an existing cart. Deployed on free Render and Neon services and added a public HTTPS verification workflow. Added live provider smoke, sanitized error/status diagnostics and associated tests; verified actual Groq tool use after correcting non-secret settings. Added context-aware meal and weather ranking, a hash-only scoped group capability with cart ownership and revision checks, host/guest UIs, Hindi/Hinglish safety parsing and voice language selection, separate-browser tests, and supplemental unavailable-intent recovery tests. The candidate needs to independently review, run, and understand the implementation and trade-offs before submission and the personal walkthrough.


23 December 2026: ChatGPT assisted with persistent stricter cart constraints across guest/server clients, evidence-bound model planning, numeric budget/ETA separation, safer swaps and memory filtering, coalesced and tested optional weather requests, regression tests and a quota-safe public verification workflow. The unchanged strict evaluation reproduced 35/40 and all five supplemental recovery cases passed. No paid model call or redeploy was made for this build.

24 December 2026: ChatGPT assisted with whole-token dish and named-source evidence checks for both planners, prevention of cancellation from ambiguous/negated instructions, explicit UUID tracking/cancellation, quantity edits and named removal, accessible review-only voice input, and Chromium recognition/synthesis mocks. Six additional regressions passed in CI (50 total); the unchanged strict score remains 35/40, with 5/5 separate safe recovery cases. No provider calls or deployment were made for this build.

25 December 2026: ChatGPT assisted with explicit clause-scoped allergy exclusions (including free-of and allergy synonyms), requested-quantity and named-swap checks, prevention of read-only/negated cart actions and repeated model mutations, a conservative provider request limiter and 429 backoff, cache/security headers and duplicate-bearer rejection, and 15 additional automated regression cases. Both branch workflows passed; 35/40 unchanged strict intents and 5/5 supplemental recovery cases. No live model call or redeploy was made for this build.


26 December 2026: ChatGPT assisted with a separate per-review web chat reference, stale-tab approval/decline/selection rejection (including high-value second approval), fail-closed orphaned affirmative/ordinal responses, and optional revision-aware cart mutation across MCP and REST. Added four automated regressions, direct MCP stale-write verification and a same-account two-tab Chromium test. The first browser run failed because Playwright's convenience page did not permit adding a second page in its context; reran with an explicit shared context. The corrected application passed 69 tests, 35/40 strict intents (unchanged) and 5/5 supplemental recovery cases, and Chromium smoke. The existing public deployment passed a separate no-model MCP smoke; no provider call or redeploy was made.


26 December 2026 (afternoon): ChatGPT assisted with atomic counted additions over the existing eight-tool contract, full-basket budget preflight, model batch-payload rejection, a server-generated checkout safety receipt, conservative clarification of ambiguous multi-item requests, and fail-closed unsupported allergy handling. Added 31 automated regression cases since the morning baseline plus direct SDK batch success/rollback and receipt verification, and Chromium receipt assertions. The application passed 100 tests, 35/40 unchanged strict official intents with zero observed constraint violations or execution errors, and 5/5 separate safe-recovery tests. The prior feature revision passed Chromium. No paid service, provider request, fixture change or deployment was made.


27 December 2026: ChatGPT assisted with per-guest dish restrictions (typed JSON search and mutation, no alteration of host saved preferences or persisted cart policy), privacy-conscious browser controls and stale search invalidation, a dated accessible quality report with linked evaluation evidence, and one automated end-to-end guest regression. The first browser run failed when the new eligible guest choice exceeded an earlier ₹200 chat limit, which correctly blocked checkout. Aligning the browser scenario's explicit cap with the saved ₹350 limit preserved the guardrail; the corrected revision passed 101 tests, the strict and recovery suites, real MCP and Chromium. The existing public HTTPS smoke passed separately; no new provider request, paid resource, fixture change or deployment was made.


27 December 2026 (evening): ChatGPT assisted with a catalogue-derived exact dish/size phrase index; conservative handling of availability, ordering-mechanics and ambiguous turns; extended negation and explicit allergy statement detection; separation of allergy exclusions from restaurant source clauses; and model menu evidence checks for cuisine-only requests. Added 19 regression cases and an actual Chromium test that proves availability questions and ambiguous requests leave the cart empty. The first branch validation failed because the existing weather test double lacked the new catalogue name lookup method (119 passed, one failed); the double was corrected to match the real interface without changing its weather assertions. The next branch passed all 120 tests, 35/40 official strict cases, zero observed violations and 5/5 supplemental recoveries. Average calls decreased to 3.62. The quality page now links these measured results. No official fixture, paid resource, live provider request or deployment was changed for this revision.


27 December 2026 (post-deploy): the latest application was observed live after a manual deployment. ChatGPT verified the public quality report, real HTTPS MCP smoke (job 161129609547), and real-browser non-mutating recommendation, explicit selection, checkout receipt and decline. Current weather was unavailable and the UI transparently provided meal-time suggestions without a cart mutation. Render and Neon reported free plans. No new provider smoke was attempted and no further deployment, billing change or paid resource was requested. This README-only update records those observations.

27 December 2026 (final hardening): ChatGPT assisted with bounded, independently attributed forecast-provider failover and caching, explicit disclosure of forecast rather than observed conditions, catalogue-derived unambiguous plural-name matching, and deterministic recovery from ungrounded model prose. No official fixture was modified. The first candidate (`3bb3bdc`) passed 123 tests and failed one new test because its quantity-helper input was not normalized. Corrected the test to mirror the production call; [the complete re-run](https://github.com/upendra512/twiggy-genie/actions/runs/52134859432) on `3277c0f34838b9dcacc6e5ad6f7cbbf7548640d0` passed **124 tests**, one dependency warning, **35/40 strict official successes**, zero observed constraint violations and execution errors, **5/5 supplemental recoveries**, 3.62 average tool calls, 87.28 ms average offline latency, zero model tokens and $0 API cost. External forecast and physical microphone availability are not proven by mocked tests. The public deployment remained on the previously verified application commit pending confirmation of remaining free Render build allowance; this CI run is not a production deployment.

27 December 2026 (final release verification): the Render dashboard reports manual deploy `dep-dcojqrjtqb8s73829ip0` live, commit `468c6f30fa5e0c08d60246c4217970c2f67300fc`, on the existing Free service, with auto-deploy off. ChatGPT confirmed the public `/api/health` response (database ready, 120 restaurants, 3,000 dishes) and a real browser contextual request in a fresh vegetarian demo profile with a ₹500 budget. The response attributed a 22°C mild forecast to MET Norway and offered three actual catalogue choices; the cart remained empty. No Groq requests, checkout, new deployment, or billing setting changes were initiated by ChatGPT during this verification. Physical microphone hardware and a fresh final-release external MCP smoke remain separate checks; earlier release public MCP verification and final-release CI are linked above.

27 December 2026 (voice quality): the candidate's physical microphone test exposed inaccurate Indian-English/Hinglish browser transcription. ChatGPT assisted with continuous dictation, provisional transcript review and detailed permission/device errors; then added optional Gnani Prisma REST transcription with private configuration, authenticated WAV validation, a persistent lifetime credit reservation, no automatic upstream retries, and explicit editable review. Four additional automated tests and a synthetic Chromium recording path passed. The provider was mocked during validation; actual Gnani speech accuracy and account charging were not verified, and no provider call or extra deployment was made.
