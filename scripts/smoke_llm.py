"""One live LLM-backed checkout probe using a fresh synthetic test user."""
from __future__ import annotations

import argparse
import json
import time

import httpx

from scripts.run_evals import chat, result_event
from twiggy.catalog import get_catalog
from twiggy.policy import allergen_matches, diet_allowed

PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 300}
PROMPT = ("Add one spicy vegetarian dish under ₹300 to my cart, without peanuts. "
          "Wait for my confirmation before placing the order.")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def ready(client):
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        try:
            response = client.get("/api/health", timeout=30)
            if response.status_code == 200 and response.json().get("database") == "ready":
                return
        except (httpx.RequestError, ValueError, AttributeError):
            pass
        time.sleep(5)
    raise RuntimeError("Deployment did not become ready")


def verify(base_url):
    with httpx.Client(base_url=base_url, timeout=150, follow_redirects=False) as client:
        ready(client)
        token = client.post("/api/eval/token", json=PROFILE)
        token.raise_for_status()
        headers = {"Authorization": "Bearer " + token.json()["token"]}
        started = time.perf_counter()
        first = chat(client, headers, PROMPT)
        metrics = [e for e in first if e.get("type") == "metrics"]
        require(bool(metrics), "No metrics event from Genie")
        metric = metrics[-1]
        # This output contains counts only, not tokens, order IDs or secrets.
        print("PROVIDER_METRICS " + json.dumps(metric), flush=True)
        require(metric["mode"] == "llm" and metric.get("prompt_tokens", 0) > 0
                and metric.get("completion_tokens", 0) > 0,
                "The live request did not prove provider-backed generation")
        require(result_event(first, "search_restaurants") is not None,
                "No real restaurant search tool result")
        require(result_event(first, "place_order") is None,
                "An order was placed before consent")
        cart_response = client.get("/api/cart", headers=headers)
        cart_response.raise_for_status()
        cart = cart_response.json()
        catalogue = get_catalog()
        require(bool(cart["items"]), "No eligible dish added")
        require(0 < cart["total"] <= PROFILE["budget"], "Budget violation")
        require(all(diet_allowed(PROFILE["diet"], catalogue.dishes[i["dish_id"]].policy)
                    and catalogue.dishes[i["dish_id"]].allergens is not None
                    and not allergen_matches(PROFILE["allergens"],
                        catalogue.dishes[i["dish_id"]].allergens)
                    and catalogue.dishes[i["dish_id"]].spice_level >= 3
                    for i in cart["items"]), "Diet, allergen or spice constraint violation")
        require(sum(i["quantity"] for i in cart["items"]) == 1, "Unexpected cart quantity")
        preview = result_event(first, "preview_order")
        require(preview is not None and preview["ready_to_place"], "No checkout preview")
        second = chat(client, headers, "yes")
        order = result_event(second, "place_order")
        require(order is not None and order["total"] == cart["total"],
                "Explicit consent did not complete the matching simulated checkout")
        print("LLM_SMOKE " + json.dumps({
            "result": "pass", "provider_backed": True, "confirmed_checkout": True,
            "profile_constraints_pass": True, "cart_total": cart["total"],
            "tool_calls": metric["tool_calls"], "prompt_tokens": metric["prompt_tokens"],
            "completion_tokens": metric["completion_tokens"],
            "latency_ms": round((time.perf_counter() - started) * 1000),
        }), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    args = parser.parse_args()
    verify(args.base_url.rstrip("/"))


if __name__ == "__main__":
    main()
