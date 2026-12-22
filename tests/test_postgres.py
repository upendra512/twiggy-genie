import os
from concurrent.futures import ThreadPoolExecutor
import pytest
from twiggy import db,commerce
from twiggy.auth import Profile,create_identity,resolve_token

@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"),reason="PostgreSQL test service not configured")
def test_postgresql_transaction_and_replay(monkeypatch):
    engine=db.make_engine(os.environ["TEST_POSTGRES_URL"])
    monkeypatch.setattr(db,"engine",engine)
    db.initialize()
    p=Profile(city="Bengaluru",diet="veg",allergens=["peanut"],budget=500)
    u=resolve_token("Bearer "+create_identity(p))
    other=resolve_token("Bearer "+create_identity(p))
    dish=commerce.search_restaurants(u,limit=5)["restaurants"][0]["matching_dishes"][0]
    commerce.add_to_cart(u,dish["dish_id"])
    assert commerce.view_cart(other)["items"]==[]
    p=commerce.preview_order(u)
    def attempt(_):
        try:
            return commerce.place_order(u,p["confirmation_id"])["order_id"]
        except commerce.CommerceError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        orders=list(pool.map(attempt,range(2)))
    assert sum(bool(x) for x in orders)==1
    assert not commerce.view_cart(u)["items"]
    engine.dispose()
