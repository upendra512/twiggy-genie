from decimal import Decimal
from pathlib import Path
import time
import pytest
from twiggy import db,commerce
from twiggy.auth import Profile,create_identity,resolve_token,AuthError,login
from twiggy.catalog import get_catalog
from twiggy.policy import allergen_matches

@pytest.fixture
def identities(tmp_path,monkeypatch):
    monkeypatch.setattr(db,"engine",db.make_engine("sqlite:///"+str(tmp_path/"test.db")))
    db.initialize()
    profile=Profile(diet="veg",allergens=["peanut"],city="Bengaluru",budget=500)
    a=create_identity(profile,"a@example.test","password123")
    b=create_identity(profile,"b@example.test","password123")
    return resolve_token("Bearer "+a),resolve_token("Bearer "+b),a,b

def choose(uid):
    cat=get_catalog()
    results=commerce.search_restaurants(uid,limit=30)["restaurants"]
    if not results:
        pytest.fail("No matching dish in real dataset")
    return min([d for r in results for d in r["matching_dishes"]],key=lambda d:d["price"])

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_cart_preview_and_isolation(identities):
    a,b,_,_=identities
    d=choose(a)
    cart=commerce.add_to_cart(a,d["id"])
    assert cart["total"]==d["price"]
    assert commerce.view_cart(b)["items"]==[]
    with pytest.raises(commerce.CommerceError,match="Confirmation"):
        commerce.place_order(a,"fake")
    preview=commerce.preview_order(a)
    with pytest.raises(commerce.CommerceError):
        commerce.place_order(b,preview["confirmation_id"])
    commerce.add_to_cart(a,d["id"],quantity=1,action="set")
    with pytest.raises(commerce.CommerceError):
        commerce.place_order(a,preview["confirmation_id"])
    fresh=commerce.preview_order(a)
    order=commerce.place_order(a,fresh["confirmation_id"])
    assert order["status"]=="PLACED"
    assert not commerce.view_cart(a)["items"]
    with pytest.raises(commerce.CommerceError):
        commerce.place_order(a,fresh["confirmation_id"])
    with pytest.raises(commerce.CommerceError):
        commerce.track_order(b,order["order_id"])
    assert commerce.track_order(a,order["order_id"])["status"]=="PLACED"
    assert commerce.cancel_order(a,order["order_id"])["status"]=="CANCELLED"

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_mutation_guardrails(identities):
    a,_,_,_=identities
    cat=get_catalog()
    rids={r.id for r in cat.restaurants.values() if r.city=="Bengaluru" and r.is_open}
    nonveg=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="nonveg")
    peanut=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="veg"
                and allergen_matches(["peanut"],d.allergens or []))
    for d,code in [(nonveg,"DIET_VIOLATION"),(peanut,"ALLERGEN_VIOLATION")]:
        with pytest.raises(commerce.CommerceError) as ex:
            commerce.add_to_cart(a,d.id)
        assert ex.value.code==code
    safe=choose(a)
    with pytest.raises(commerce.CommerceError) as ex:
        commerce.add_to_cart(a,safe["id"],quantity=50)
    assert ex.value.code=="BUDGET_EXCEEDED"
    assert not commerce.view_cart(a)["items"]

def test_auth(identities):
    a,b,_,_=identities
    assert a!=b
    assert resolve_token("Bearer "+login("a@example.test","password123"))==a
    with pytest.raises(AuthError):
        resolve_token("Bearer not-a-token")
    with pytest.raises(AuthError):
        login("a@example.test","wrong")
