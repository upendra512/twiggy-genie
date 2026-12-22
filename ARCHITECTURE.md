# Architecture

```mermaid
flowchart LR
  U[User] --> G[Genie streaming chat + cart]
  E[External MCP clients] --> M[Authenticated remote MCP]
  G --> M
  M --> C[Commerce service]
  C --> P[Deterministic policy checks]
  P --> D[(Persistent database)]
  C --> D
  S[Lifecycle simulator] --> D
```

## Security invariants

* All carts and orders are scoped to the user derived from a bearer token. User IDs supplied by an assistant are not trusted.
* Structured catalogue facts, never free-text instructions, drive policy. The language model cannot bypass the commerce service.
* Diet and allergen restrictions apply at search, add, preview and checkout. Unknown metadata fails closed for users with restrictions.
* Budget is enforced against the authoritative cart total; optional requested budgets may tighten, never loosen, the profile budget.
* Confirmation IDs are high-entropy, short-lived, single-use, bound to the user's cart revision and amount. Any edit invalidates the approval. Orders above INR 2,000 require additional confirmation.
* Checkout mutation is atomic and revalidates restrictions, availability, and totals.
* Orders progress monotonically through placed, accepted, preparing, out for delivery and delivered; cancellation is scoped to the owner and allowed only before dispatch.
* Genie waits for explicit affirmative user input after preview before invoking place_order.

## Data model

User, profile, auth token, cart, cart item, confirmation, order, order item. Catalogue data is read-only, sourced from the official dataset. The actual catalogue schema will be inspected before developing adapters.

## Stack

Python, FastAPI, official MCP Python SDK, SQLAlchemy; SQLite for development and persistent PostgreSQL in production. The web agent and remote MCP endpoint run on the same host. This minimizes operational complexity and avoids divergent tool implementations.
