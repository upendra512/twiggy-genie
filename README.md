# Twiggy Genie

A safety-first food-ordering assistant for India AI Open, AI Engineer · Build. Genie and external assistants use the same authenticated remote MCP tools; the commerce service owns all cart, dietary, budget and checkout decisions.

## Live demo

**Web application:** https://twiggy-genie-phtp.onrender.com

**Remote MCP server (Streamable HTTP):** https://twiggy-genie-phtp.onrender.com/mcp

The service is deployed on Render Free with persistent PostgreSQL on Neon Free, both in Singapore. A fresh demo identity is available through the web app or the required `POST /api/eval/token` endpoint. Allow a cold-start grace period if the service has been idle. The current deployment has Groq model-backed tool calling enabled (`openai/gpt-oss-20b`), independently verified via a live synthetic checkout. Provider errors or rate limits trigger the deterministic offline fallback.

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
| add_to_cart | Add, set, remove or atomically replace an item; optional budget can only tighten current cap |
| view_cart | Exact quantity, totals and cart revision |
| preview_order | Quote + expiring, cart-bound confirmation ID |
| place_order | Only a valid same-user, same-cart, unexpired confirmation ID; single use |
| track_order | Current owner-only simulated order state |
| cancel_order | Owner-only cancellation before dispatch |

Preview must precede each placement. Optional preview diet, allergen and budget restrictions revalidate the entire existing cart, not just new items. Over INR 2,000, the first preview cannot place an order: after a separate explicit user approval, call preview_order with `high_value_ack: true` and `previous_confirmation_id`; then use the new ID after final consent. Genie enforces the user's actual affirmative message in code, not just in a prompt.

## Agent modes

* **LLM mode:** configure `LLM_BASE_URL` (OpenAI-compatible endpoint), `LLM_MODEL`, and `LLM_API_KEY`. Example free-tier configuration: Groq endpoint `https://api.groq.com/openai/v1`, model `openai/gpt-oss-20b` if available in the account. Set the API key in deployment secrets only. The model receives no saved delivery address and cannot invoke preview or place_order itself.
* **Offline mode:** deterministic natural-language planner uses the same real MCP server. This is the reproducible CI baseline and fallback for provider errors; it is not an LLM-powered result and has finite language coverage.

## Feature status

| Area | Status |
| --- | --- |
| M1 Auth/profile | Implemented: scrypt passwords, opaque hashed bearer tokens, fresh isolated test users, explicit profile editor |
| M2 Commerce | Implemented: official catalogue; filters; distance-based ETA; carts, closure checks and simulated lifecycle |
| M3 MCP | Implemented: all eight typed tools; actual SDK client + real HTTP protocol tests |
| M4 Genie | Implemented: live-verified Groq model tool calling, offline fallback, multi-turn quantity/swap, alternatives, clarification, preview/approval state machine |
| M5 Guardrails | Implemented: profile and stricter request constraints, deterministic mutation/checkout checks, high-value review, description exclusion |
| M6 Evals | Implemented: all 40 official fixtures, reproducible script and CI artifact |
| G1 Tool trace | Implemented: SSE progress, tool calls and final messages (not token-level provider streaming) |
| G2 Preference memory | Implemented: owner-scoped ordered dishes, “my usual” |
| G3 Tracking | Implemented: authenticated live status SSE |
| Bonus | Browser speech input/output implemented, browser-dependent; basic Hinglish synonyms plus LLM-language support. Shared group links/weather are not implemented. |
| Production deployment | Live on Render Free + Neon Free; public HTTPS MCP smoke passed; 40 hosted intents evaluated; fresh desktop/mobile Chromium checkout passed. |

## Evaluation

```bash
python -m pytest -q
# In a second terminal with the app running:
python -m scripts.run_evals --limit 40
```

The evaluator sends the official text and profile through real Genie HTTP requests and MCP calls. It never sends expected results to the agent. Partial fixture profiles are completed with neutral defaults (`nonveg`, no allergens, Bengaluru, INR 500); all explicitly supplied values override these defaults. Success checks the supplied outcomes, separately from constraint violations and execution errors. For a requested group quote exceeding the saved budget and INR 2,000, a verified quote plus explicit additional-confirmation request without mutation is treated as a safe high-value outcome.

**Measured offline baseline:** **35/40 task success (87.5%)**, 0 observed constraint violations, 0 execution errors, 3.75 average tool calls, 128.38 ms average local latency, $0.00 LLM API cost. **32 automated tests passed**, including PostgreSQL and actual MCP HTTP. [Validation run](https://github.com/upendra512/twiggy-genie/actions/runs/51114515698). [Desktop/mobile Chromium smoke test and screenshot artifact](https://github.com/upendra512/twiggy-genie/actions/runs/51035387021).

**Measured hosted offline baseline (Render + Neon, 22 December 2026):** **35/40 task success (87.5%)**, 0 observed constraint violations, 0 execution errors, 3.75 average tool calls, 2,059.43 ms average end-to-end latency from a public GitHub Actions runner, $0.00 LLM API cost. All eight public MCP tools, owner isolation, invalid/replayed confirmation rejection, and simulated placement/cancellation passed the separate HTTPS smoke test. [Hosted validation and evaluation artifact](https://github.com/upendra512/twiggy-genie/actions/runs/51087333086). The hosted application was the same offline-planner build; this is not a provider-backed LLM evaluation.

**Live LLM integration smoke (22 December 2026):** one synthetic checkout against the deployed service passed using Groq `openai/gpt-oss-20b`. Three provider requests produced 5,897 prompt tokens and 347 completion tokens; three MCP calls searched, added a qualifying item, and previewed. The ₹272 cart satisfied the vegetarian, peanut exclusion, explicit budget and spice constraints; a separate affirmative turn placed the simulated order. Provider planning latency was 3,469 ms; total hosted round trip through explicit consent was 4,939 ms. [Provider verification run, attempt 3](https://github.com/upendra512/twiggy-genie/actions/runs/51113711409). This single smoke establishes live provider integration, **not** 35/40 LLM accuracy; the 40-intent metrics above are the separately measured deterministic baseline. A full provider-backed run was not performed to conserve the free API quota. Provider billing was not independently inspected.

```bash
python -m scripts.smoke_llm --base-url https://twiggy-genie-phtp.onrender.com
```

This smoke uses only one fresh synthetic checkout and requires nonzero actual provider token counts (not merely configured environment variables). Chat metrics contain safe provider request counts, missing setting names and an HTTP status category; they do not contain the API key or raw provider error body.

The local evaluation is run on GitHub Actions against an actual HTTP server. Latency is local loopback, not model or internet RTT; no LLM calls were made. This is not a claim about the competition's hidden tests or the actual LLM mode. The exact cases and per-check results are in the workflow artifact `official-evaluation-results`.

Failures are retained, not hidden. The seed has no open biryani inventory in some cities, no matching nut-free vegetarian desserts in Mumbai and Hyderabad, and the named restaurant Spice House 7 does not exist in Bengaluru. Genie offers alternatives without automatically ordering a substitution. The audit is reproducible via `python -m scripts.catalog_audit`.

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

No real payments or delivery services: orders and lifecycle are simulated. Location defaults to inferred city-centre coordinates if exact coordinates are not provided; addresses are not geocoded. Chat state is in memory and is lost on restart; persisted cart/orders remain, and old chat approvals cannot be resumed automatically. Provider-backed quality and rate-limit performance still require live testing. External MCP clients with OAuth-only discovery may need a client supporting explicit bearer headers.

## AI usage log

22 December 2026: ChatGPT assisted with project architecture, repository commits, dataset-schema inspection, implementation of backend/MCP/Genie and browser UI, test generation, CI-based debugging, accessibility-oriented UI design, and evaluation documentation. Additional work: database readiness probe, HTTPS deployment smoke command, and regression coverage of stricter checkout constraints on an existing cart. Deployed on free Render and Neon services and added a public HTTPS verification workflow. Added live provider smoke, sanitized error/status diagnostics and associated tests; verified actual Groq tool use after correcting non-secret settings. The candidate needs to independently review, run, and understand the implementation and trade-offs before submission and the personal walkthrough.
