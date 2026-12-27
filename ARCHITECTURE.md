# Twiggy Genie — Architecture

## Design

```mermaid
flowchart LR
  User[User] --> Web[Genie web interface]
  External[Claude / Cursor / MCP client] --> MCP[Remote /mcp Streamable HTTP]
  Web --> Chat[Chat orchestration + approval state]
  Chat -. constrained planning .-> Model[Optional LLM provider]
  Chat --> Client[Official MCP client]
  Client --> MCP
  MCP --> Auth[Bearer verification]
  Auth --> Commerce[Commerce service]
  Commerce --> Policy[Deterministic policies]
  Commerce --> DB[(SQLite / PostgreSQL)]
  Commerce --> Catalogue[Structured seed catalogue]
  Commerce --> Simulator[Order lifecycle simulator]
  Web -. SSE tracking .-> Commerce
  Guest[Invited guest browser] --> Scoped[Group invite validation]
  Scoped --> Commerce
  Chat -. City centroid forecast .-> Weather[Open-Meteo / MET Norway optional]
```

The web agent communicates with the same remote MCP endpoint as an external assistant. There is one commerce authorization boundary, not two divergent implementations.

## Checkout state machine

```mermaid
stateDiagram-v2
  [*] --> Cart
  Cart --> Previewed: preview_order
  Previewed --> Cart: any mutation / profile update / expiry
  Previewed --> AdditionalReview: total > INR 2000
  AdditionalReview --> FinalPreview: explicit yes + new bound preview
  FinalPreview --> Cart: mutation or expiry
  FinalPreview --> Placed: explicit yes + valid token
  Previewed --> Placed: explicit yes + valid token and normal value
  Placed --> [*]
```

A confirmation is an opaque 256-bit random secret whose digest is stored in the DB. A confirmation row records the user, cart revision, canonical quote hash, total amount, expiration and used flag. Checkout re-reads authoritative items and policy inside a transaction, consumes the confirmation and empties the cart atomically. PostgreSQL locks the user row; SQLite serializes write transactions with BEGIN IMMEDIATE. Tests exercise simultaneous replay attempts on both engines. The agent's confirmation state is separate: only explicit user approval after a displayed preview triggers checkout, and a higher-risk order needs two approvals. Accepting a recommendation creates a preview rather than an order. The browser also receives a separate random, non-authorizing review reference via SSE. It sends the reference it actually displayed when replying; an old or empty reference cannot approve, decline, or select a newer review in a different tab. The reference is not the database confirmation secret. Text-only authenticated chat clients may omit it for backwards compatibility; an unbound affirmative without any active review cannot reach the model.

## Atomic counted additions and checkout evidence

An optional `additional_items` list on the existing `add_to_cart` tool (maximum four additional lines) and REST edit schema extends the original single-dish input without adding a ninth MCP tool. The shared commerce transaction locks the account, checks the observed revision, aggregates all requested quantities, validates the complete basket and only then writes the cart. No partial additions are committed. Genie routes explicit counted multi-item requests through deterministic selection and budget checks; model-generated additions cannot use this extension. Unclear multi-item requests ask for quantities rather than silently selecting only one.

Checkout preview includes `safety_checks` with the effective diet, normalized allergen exclusions, budget and revision from the same validated transaction. SSE renders the receipt only for that cart revision. The receipt contains no confirmation token; confirmation and order placement remain separate. The metadata limitation is shown in the UI. Unrecognized declared allergens fail closed, and explicit unrecognized allergy statements invalidate the in-memory chat review. Users should persist allergies in their profile; the seed does not establish complete ingredients or cross-contact.

## Data model

```mermaid
erDiagram
  USER ||--o{ AUTH_TOKEN : owns
  USER ||--o{ GROUP_INVITE : creates
  USER ||--o| CART_POLICY : constrains
  USER ||--o{ CART_ITEM : owns
  USER ||--o{ CONFIRMATION : requests
  USER ||--o{ ORDER : owns
  ORDER ||--o{ ORDER_ITEM : contains
  RESTAURANT ||--o{ DISH : serves
  DISH ||--o{ CART_ITEM : references
```

| Table | Fields and decisions |
| --- | --- |
| User | UUID; unique optional email; salted scrypt password hash; city, address, optional coordinates, diet/allergens, budget in paise, cart revision and optional stricter cart cap |
| AuthToken | SHA-256 digest, owner foreign key, expiration; generated per login/test profile |
| GroupInvite | SHA-256 digest of 256-bit random capability, owner FK, two-hour expiry; revoked on rotation, profile mutation, owner checkout or explicit revoke |
| CartPolicy | Owner FK as primary key; optional stricter diet and canonical allergen set; a new table created by SQLAlchemy at startup, no destructive migration |
| CartItem | Composite owner+dish ID key, quantity; price sourced from immutable catalogue |
| Confirmation | Token digest, owner, revision, quote hash, total in paise, expiry, used and high-value approval |
| Order | UUID, owner, status, total and ETA snapshot, creation and cancellation times |
| OrderItem | Order FK, dish ID/name snapshot, quantity and unit price |
| Catalogue | 120 restaurants and 3,000 dishes in immutable structured memory, loaded from the official dataset |

Profile editing is an explicit authenticated REST action, not an MCP tool available to the planner. It clears the current cart and invalidates prior previews. Historical preferences are derived from the current user's non-cancelled orders, ranked by quantity and recency, then filtered for current city, availability, diet, allergens and price before suggesting the top three.

## Guardrails

* **Identity:** bearer token resolves to exactly one user. All cart and order queries use the resolved owner; assistants never provide an authorization user ID.
* **Diet and allergies:** normalize synonyms, apply the profile and any stricter requested constraints. Reject missing/unknown relevant metadata, forbidden diet, allergens, and closed restaurants at mutation and checkout. Successful add/preview persists accumulated stricter rules on the cart under the user lock, so a later guest or external client cannot weaken them. Clearing the cart, placing an order, or changing the profile clears only the cart-specific rules. Tightened previews invalidate older quote revisions.
* **Budget:** use integer paise and authoritative prices. Extra requested budgets tighten the stored cap. A group request that exceeds the stored budget produces a quote/review rather than a silent budget increase.
* **Prompt injection:** untrusted restaurant descriptions are deliberately omitted at ingestion. The model sees bounded structured fields only, never confirmation tokens, raw descriptions or stored delivery addresses. Unknown IDs are rejected and actual tool outputs are authoritative.
* **Agent:** model can propose reads/cart changes but its tool list does not include checkout/preview. The deterministic orchestration manages confirmation. The model may add only one exact dish discovered through authenticated search/menu results in the current turn, with the parsed requested quantity (one by default). The deterministic planner handles quantity edits, removals and named swaps; a named swap must resolve to exactly one current cart item and preserves its quantity unless the replacement request explicitly changes it. Read-only questions and negated cart actions do not mutate the cart. Clause-scoped parsing recognizes common free-of/allergy expressions and avoids misreading unrelated dishes as excluded allergens. Whole-word dish matching and a separate named-source match prevent unrelated dishes from becoming evidence just because a restaurant name or cuisine matched a broad search. Explicit parsed query/ETA/spice/rating filters constrain the model's search; empty exact searches fall back to deterministic consent-first alternatives. Order tracking and cancellation are routed outside the provider: an explicit UUID is never replaced with the last order, and a cancellation question or negation never calls the cancellation tool. Numeric price parsing is separate from delivery-time parsing. Tool result and message events are streamed via SSE.
* **HTTP:** private REST/MCP responses are marked no-store; duplicate Authorization headers are rejected on both transports. Browser documents use a same-origin script/connect policy, no framing, no referrer, and nosniff. Browser recognition/synthesis remains opt-in.
* **Concurrency:** row-level locking + transaction boundaries prevent two concurrent placements with the same confirmation. Cart edits optionally carry the expected revision from view_cart; the commerce transaction rejects stale edits before modifying any quantity or policy. Genie binds offline edits and suggested choices to the revision it observed, including guest changes and atomic replacements. Cancel/track check owner and advance permitted states only.

The offline parser indexes real catalogue dish names (including un-sized and full sized variants) and retains the longest matching contiguous phrase, without dropping recognized protein constraints. The index covers all catalogue cities so a known dish missing locally is not silently generalized. Exact dish/source evidence is separately checked before a model or offline planner may add it. Availability and procedure questions, common negated requests, and underspecified requests take deterministic non-mutating branches rather than relying on model interpretation. Explicit allergy suffixes as well as prefix clauses are recognized, and unknown explicit allergy statements fail closed. A cuisine-only request cannot be bypassed by the model reading an unrelated restaurant menu.

## Optional Gnani speech input

The browser records a bounded clip only after a microphone action, converts it to mono PCM WAV at 16 kHz, and POSTs it to authenticated `/api/voice/transcribe`. The server checks the media type, body length, WAV parameters and duration before a single REST request to the fixed Gnani endpoint. `GNANI_API_KEY` never reaches the browser; `GNANI_ENABLE=1` is an explicit paid-overage-disabled account configuration prerequisite. The `voice_quota` table stores an atomic persistent lifetime reservation (maximum 20 attempts and 180 seconds globally, including failed attempts) that does not reset on process restart or fresh demo tokens. No audio is saved in Twiggy's storage; users are told that stopping recording sends audio to Gnani. Returned text is rendered as an editable user draft, never a chat request or checkout authorization. Browser-native speech remains the zero-provider-credit fallback, now with interim text, graceful stop and a bounded session. Provider and synthetic browser tests do not establish real microphone or multilingual transcription accuracy.

## Shared group carts and contextual suggestions

The owner issues one active invite; token possession authorizes only safe guest search, cart view and add. The token is placed in the browser URL fragment and sent in the dedicated `X-Group-Invite` header. It is never an account bearer credential. An invite does not return private profile data or order IDs. Host-side creation/revocation, guest cart mutation, profile update and owner checkout acquire the same owning-user row lock. Guest edits call the shared internal cart mutation operation, so authoritative diet, allergies, availability, quantity, accumulated budget and revision validation cannot be bypassed; placed orders revoke invites and any cart edit invalidates prior previews. Guests may additionally send a dietary preference and declared allergens in the JSON bodies of `POST /api/group/search` and `POST /api/group/items`. The server intersects guest search with saved host/cart restrictions and independently revalidates the selected dish at addition time under the owner lock. These guest preferences apply only to their proposed dish and are not stored, nor do they certify the full shared basket or kitchen cross-contact. The original GET search and basic addition contract remain compatible. Only the host can preview/confirm/place; guests cannot remove existing items. The owner should share links only with trusted friends, and the guest cart is intentionally shared. Host cart refresh is manual to keep free-tier database requests bounded.

Contextual recommendations call the authenticated MCP view_cart and search_restaurants tools and rank returned safe candidates by cuisine/name, Indian Standard Time meal period and optional weather. Only the coarse catalogue city centroid is used for optional Open-Meteo and MET Norway forecasts. Each provider attempt has a three-second deadline; the second is tried only when the first is unavailable or invalid. Successful responses are cached in-process for at least 15 minutes, respecting MET Expires and conditional Last-Modified requests; transient dual-provider failures for 3 minutes. A per-city async lock coalesces concurrent requests. Responses identify the source and label the data as a summarized forecast; dual failure discloses the fallback to time-only suggestions. Provider failure logs contain only fixed source names and exception classes. Recommendations create pending choices, not cart mutations; selection creates a fresh preview and explicit checkout approval remains separate. Offline Hindi/Hinglish parsing maps common terms to hard filters; browser speech is opt-in, and unsupported speech APIs fall back to text. Recognition can be stopped; status announcements communicate listening or microphone failure. The final transcript is editable and never auto-submitted. Read-aloud is separate and opt-in.

## ETA and order simulator

ETA in minutes = dish prep minutes + 5 minutes handling + ceiling(distance_km × 60 / 25). Distance is haversine distance between the restaurant and explicit user coordinates, or the mean seeded restaurant coordinates for the city when absent. This is a deterministic travel estimate, not real-time routing. Cart ETA is the maximum item ETA and can include multiple restaurants.

The authoritative dataset is_open flag decides whether a restaurant accepts orders. Simulator statuses advance based on elapsed wall-clock time: PLACED, ACCEPTED (4s), PREPARING (12s), OUT_FOR_DELIVERY (24s), DELIVERED (45s). These are accelerated for demonstration. Track/cancel requests persist the derived status, and SSE pushes changes.

## Trade-offs and deployment

* Python/FastAPI and official MCP Python SDK allow a single deployable process, typed schemas and real client testing.
* SQLAlchemy supports SQLite for repeatable tests and PostgreSQL for production persistence. The free web host's local filesystem must not be used as durable order storage.
* Catalogue is immutable and small enough for memory; no embedding database is needed to guarantee exact hard constraints.
* An external model is optional and configurable; the offline planner is an honest, zero-cost baseline. Provider quality requires a real configured key. An LLM never changes policy, owns confirmation tokens or performs payment. A single-process rolling cap (six requests/minute, sixty requests/24 hours), plus a sixty-second backoff on provider HTTP 429, limits model traffic. Requests refused by the local cap use offline planning or safe preview of an existing mutation. This counter resets at restart and is not a provider-side billing or quota guarantee.
* In-memory chat state is bounded and safe to discard on process restart; carts and orders persist. Production scaling would move conversation state into a durable store and add rate limiting, observability and stronger abuse controls.
* A public evaluation token endpoint is intentional for the organiser's test contract; it creates isolated synthetic users, not privileged access.

## Reproducible quality

CI tests policies, real seed filtering, per-user ownership, quote validity/expiry, double approval, race conditions, PostgreSQL integration, MCP discovery and tool calls, real-agent HTTP and provider orchestration (mocked, no LLM cost). A separate Chromium workflow exercises the responsive UI, group carts and review-only speech/Hinglish interaction with mocked OS speech APIs, and produces screenshots. Real microphone capture and hardware speech output are not established by this test. A lightweight public verification workflow exercises all eight MCP tools without invoking a model; its browser job is opt-in. The official intent runner checks the given expected outcomes and reports incomplete tasks and constraints separately. Separate tests exercise five unavailable exact requests, showing that safe alternatives require a separate selection before checkout or that infeasible desserts are refused. This supplemental recovery score does not overwrite the strict fixture score.
