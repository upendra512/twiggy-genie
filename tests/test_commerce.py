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

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_high_value_confirmation_and_expiry(identities):
    _,_,_,_=identities
    token=create_identity(Profile(diet="veg",allergens=[],city="Bengaluru",budget=5000))
    uid=resolve_token("Bearer "+token)
    d=choose(uid)
    qty=2000//d["price"]+1
    assert qty<=50
    cart=commerce.add_to_cart(uid,d["dish_id"],quantity=qty)
    assert cart["total"]>2000
    first=commerce.preview_order(uid)
    assert first["requires_high_value_confirmation"]
    with pytest.raises(commerce.CommerceError) as ex:
        commerce.place_order(uid,first["confirmation_id"])
    assert ex.value.code=="SECOND_CONFIRMATION_REQUIRED"
    with pytest.raises(commerce.CommerceError):
        commerce.preview_order(uid,high_value_ack=True)
    second=commerce.preview_order(uid,high_value_ack=True,previous_confirmation_id=first["confirmation_id"])
    assert second["ready_to_place"]
    from twiggy.auth import digest
    with db.session(write=True) as session:
        row=session.get(db.Confirmation,digest(second["confirmation_id"]))
        row.expires_at=time.time()-1
    with pytest.raises(commerce.CommerceError):
        commerce.place_order(uid,second["confirmation_id"])
    assert commerce.view_cart(uid)["items"]

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_concurrent_checkout_single_use(identities):
    from concurrent.futures import ThreadPoolExecutor
    uid,_,_,_=identities
    dish=choose(uid)
    commerce.add_to_cart(uid,dish["id"])
    preview=commerce.preview_order(uid)
    def attempt():
        try:
            return commerce.place_order(uid,preview["confirmation_id"])["order_id"]
        except commerce.CommerceError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        actual=list(pool.map(lambda _:attempt(),range(2)))
    assert sum(x is not None for x in actual)==1

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_profile_update_and_preference_memory(identities):
    a,b,_,_=identities
    d=choose(a)
    commerce.add_to_cart(a,d["id"])
    first=commerce.preview_order(a)
    order=commerce.place_order(a,first["confirmation_id"])
    assert commerce.profile_view(a)["recent_dishes"][0]["dish_id"]==d["id"]
    assert commerce.profile_view(b)["recent_dishes"]==[]
    commerce.add_to_cart(a,d["id"])
    stale=commerce.preview_order(a)
    new=Profile(diet="jain",allergens=["peanut"],city="Delhi",budget=350)
    result=commerce.update_profile(a,new)
    assert result["diet"]=="jain" and result["city"]=="Delhi"
    assert not commerce.view_cart(a)["items"]
    with pytest.raises(commerce.CommerceError):
        commerce.place_order(a,stale["confirmation_id"])

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_preview_rechecks_new_constraints_on_existing_cart(identities):
    token=create_identity(Profile(diet="nonveg",allergens=[],city="Bengaluru",budget=500))
    uid=resolve_token("Bearer "+token)
    cat=get_catalog()
    dish=next(d for d in cat.dishes.values()
              if cat.restaurants[d.restaurant_id].city=="Bengaluru"
              and cat.restaurants[d.restaurant_id].is_open
              and d.veg_type=="nonveg" and d.allergens and 1<d.price<=500)
    cart=commerce.add_to_cart(uid,dish.id)
    for constraints,code in [
        ({"diet":"veg"},"DIET_VIOLATION"),
        ({"exclude_allergens":[dish.allergens[0]]},"ALLERGEN_VIOLATION"),
        ({"budget":dish.price-1},"BUDGET_EXCEEDED"),
    ]:
        with pytest.raises(commerce.CommerceError) as ex:
            commerce.preview_order(uid,**constraints)
        assert ex.value.code==code
        assert commerce.view_cart(uid)==cart
    with db.session() as session:
        from sqlalchemy import select
        assert session.scalars(select(db.Confirmation).where(db.Confirmation.user_id==uid)).all()==[]


@pytest.mark.asyncio
async def test_genie_preview_carries_conversation_constraints():
    from twiggy.agent import ChatState,Turn
    from twiggy.mcp_client import MCPCallError

    class RejectingRemote:
        async def call(self,name,args):
            assert name=="preview_order"
            assert args=={"diet":"jain","exclude_allergens":["peanut"],"budget":250}
            raise MCPCallError("Unsafe existing cart")

    state=ChatState(guard_diet="jain",guard_allergens={"peanut"},guard_budget=250)
    turn=Turn(state,RejectingRemote(),lambda event: None)
    with pytest.raises(MCPCallError):
        await turn.preview()
    assert state.pending is None
