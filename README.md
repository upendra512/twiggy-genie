# Twiggy Genie

A safety-first AI food ordering system for India AI Open, AI Engineer · Build.

Genie and external MCP clients share the same authenticated commerce tools. Commerce policy checks, not the language model, enforce dietary restrictions, allergens, budget, availability, user isolation and checkout confirmation.

## Development status

Initial scaffold. Implementation, deployment, and evaluation results are pending. No measured outcomes are claimed.

## Planned interfaces

- `POST /api/eval/token`: fresh evaluation identity with diet, allergens, city, and budget.
- `/mcp`: authenticated Streamable HTTP endpoint for search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order, cancel_order.
- Web assistant with live cart, visible tool calls and explicit user confirmation.

## AI usage log

- 22 December: ChatGPT assisted with initial architecture, risk analysis, implementation scaffolding, and planned tests. The candidate must review and understand the code before submitting.
