"""Verify a running Twiggy deployment using real HTTP and the official MCP SDK.

Only fresh synthetic eval identities and simulated orders are created.
Run: python -m scripts.smoke_live --base-url https://YOUR-HOST
"""
import argparse
import asyncio
import json
import time
from urllib.parse import urlsplit

import httpx

from twiggy.mcp_client import MCPCallError, connect
from twiggy.policy import allergen_matches

TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}
PROFILE = {"diet": "veg", "allergens": ["peanut"],
           "city": "Bengaluru", "budget": 500}


def validate_url(value):
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
        raise ValueError("Supply the base origin, without credentials or a path")
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    ):
        raise ValueError("Public deployments must use HTTPS")
    return value.rstrip("/")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


async def rejected(remote, name, arguments):
    try:
        await remote.call(name, arguments)
    except MCPCallError:
        return
    raise RuntimeError(f"{name} unexpectedly succeeded")


async def verify(base_url):
    async with httpx.AsyncClient(timeout=120, follow_redirects=False) as http:
        # Free hosts may need time to wake. Do not hide an unready deployment.
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            try:
                health = await http.get(base_url + "/api/health", timeout=30)
                # A sleeping free host can initially return an HTML wake-up page.
                if health.status_code == 200 and health.json().get("database") == "ready":
                    break
            except (httpx.RequestError, ValueError, AttributeError):
                pass
            await asyncio.sleep(5)
        else:
            raise RuntimeError("Deployment readiness probe failed after cold-start grace period")
        require(health.json().get("database") == "ready", "Database is not ready")
        require(health.json().get("restaurants") == 120
                and health.json().get("dishes") == 3000, "Official catalogue missing")
        page = await http.get(base_url + "/")
        require(page.status_code == 200 and "Twiggy Genie" in page.text, "Web UI unavailable")
        unauth = await http.post(base_url + "/mcp", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/list"
        }, headers={"Accept": "application/json, text/event-stream"})
        require(unauth.status_code == 401, "Unauthenticated MCP was not rejected")

        async def new_bearer():
            response = await http.post(base_url + "/api/eval/token", json=PROFILE)
            response.raise_for_status()
            return "Bearer " + response.json()["token"]

        owner, stranger = await new_bearer(), await new_bearer()

    endpoint = base_url + "/mcp"
    async with connect(owner, endpoint) as first, connect(stranger, endpoint) as second:
        definitions = await first.describe()
        require({tool.name for tool in definitions} == TOOLS, "MCP tool contract mismatch")
        require(all(tool.inputSchema and tool.outputSchema for tool in definitions),
                "MCP schemas missing")
        require(not (await first.call("view_cart"))["items"], "New owner cart is not empty")
        results = await first.call("search_restaurants", {"max_price": 500, "limit": 10})
        dishes = [dish for restaurant in results["restaurants"]
                  for dish in restaurant["matching_dishes"]]
        require(bool(dishes), "No eligible dish returned for demo profile")
        require(all(dish["veg_type"] in {"veg", "jain"} and dish["allergens"] is not None
                    and not allergen_matches(PROFILE["allergens"], dish["allergens"])
                    and 0 < dish["price"] <= PROFILE["budget"] for dish in dishes),
                "Search returned a diet, allergen, or budget violation")

        dish = dishes[0]
        menu = await first.call("get_menu", {"restaurant_id": dish["restaurant_id"]})
        require(dish["dish_id"] in {d["dish_id"] for d in menu["dishes"]},
                "Search and menu disagree")
        cart = await first.call("add_to_cart", {"dish_id": dish["dish_id"], "quantity": 1})
        require(cart["total"] == dish["price"], "Cart price does not match catalogue")
        require(not (await second.call("view_cart"))["items"], "Cross-user cart leak")
        # Older hosted versions may not expose this optional amendment yet.
        edit_schema = next(tool.inputSchema for tool in definitions if tool.name == "add_to_cart")
        stale_revision_blocked = "expected_revision" in edit_schema.get("properties", {})
        if urlsplit(base_url).hostname in {"127.0.0.1", "localhost", "::1"}:
            require(stale_revision_blocked, "Revision-aware cart edit schema missing")
        if stale_revision_blocked:
            await rejected(first, "add_to_cart", {"dish_id": dish["dish_id"], "quantity": 0,
                                                 "action": "remove", "expected_revision": cart["revision"] - 1})
            require(await first.call("view_cart") == cart, "Stale edit changed the cart")

        batch_supported = "additional_items" in edit_schema.get("properties", {})
        if urlsplit(base_url).hostname in {"127.0.0.1", "localhost", "::1"}:
            require(batch_supported, "Atomic batch schema missing")
        if batch_supported:
            cheap=min(dishes,key=lambda d:d["price"])
            require(cheap["price"]*2<=PROFILE["budget"], "No affordable batch smoke candidate")
            empty=await second.call("view_cart")
            await rejected(second,"add_to_cart",{"dish_id":cheap["dish_id"],"quantity":1,
                "additional_items":[{"dish_id":"nonexistent-smoke-test","quantity":1}],
                "expected_revision":empty["revision"]})
            require(await second.call("view_cart")==empty,"Rejected batch partially changed cart")
            batch=await second.call("add_to_cart",{"dish_id":cheap["dish_id"],"quantity":1,
                "additional_items":[{"dish_id":cheap["dish_id"],"quantity":1}],
                "expected_revision":empty["revision"]})
            require(batch["items"][0]["quantity"]==2 and batch["total"]==cheap["price"]*2,
                    "Atomic batch did not preserve both quantities")
            require(await first.call("view_cart")==cart,"Batch crossed ownership boundary")
        await rejected(first, "place_order", {"confirmation_id": "invalid"})
        preview = await first.call("preview_order")
        require(preview["ready_to_place"] and preview["total"] == cart["total"],
                "Preview differs from cart")
        if batch_supported:
            receipt=preview["safety_checks"]
            require(receipt["revision"]==cart["revision"] and receipt["diet"]==PROFILE["diet"]
                    and receipt["allergen_metadata_only"],"Authoritative checkout receipt missing")
        args = {"confirmation_id": preview["confirmation_id"]}
        await rejected(second, "place_order", args)
        order = await first.call("place_order", args)
        require(order["total"] == cart["total"] and order["status"] == "PLACED",
                "Simulated placement inconsistent")
        track = await first.call("track_order", {"order_id": order["order_id"]})
        require(track["status"] in {"PLACED", "ACCEPTED", "PREPARING"},
                "Tracking returned an unexpected status")
        cancelled = await first.call("cancel_order", {"order_id": order["order_id"]})
        require(cancelled["status"] == "CANCELLED", "Cancellation failed")
        await rejected(first, "place_order", args)
        await rejected(second, "track_order", {"order_id": order["order_id"]})
        await rejected(second, "cancel_order", {"order_id": order["order_id"]})
        require(not (await first.call("view_cart"))["items"], "Cart not cleared after ordering")

    print(json.dumps({"result": "pass", "catalogue": "120 restaurants / 3000 dishes",
                      "mcp_tools": 8, "auth_isolation": True, "replay_blocked": True,
                      "simulated_checkout": True, "cancellation": True, "stale_revision_blocked": stale_revision_blocked, "batch_verified": batch_supported}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    asyncio.run(verify(validate_url(args.base_url)))


if __name__ == "__main__":
    main()
