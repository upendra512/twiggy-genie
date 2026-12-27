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
    assert result["recent_dishes"]==[]  # no stale cross-city favourite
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

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_group_invite_scoped_and_revoked(identities):
    from fastapi.testclient import TestClient
    from twiggy.app import app
    a,b,token,_=identities
    client=TestClient(app)
    auth={"Authorization":"Bearer "+token}
    created=client.post("/api/groups",headers=auth)
    assert created.status_code==200
    invite=created.json()["invite"]
    guest={"X-Group-Invite":invite}
    from twiggy.auth import digest
    with db.session() as s:
        row=s.get(db.GroupInvite,digest(invite))
        assert row.owner_id==a and row.digest!=invite
    assert client.get("/api/profile",headers=guest).status_code==401
    assert client.get("/api/cart",headers={"Authorization":"Bearer "+invite}).status_code==401
    assert client.post("/api/orders",headers=guest,json={"confirmation_id":invite}).status_code==401
    assert client.get("/api/group/cart",headers={"X-Group-Invite":"invalid"}).status_code==400
    data=client.get("/api/group/search",headers=guest).json()
    assert data["restaurants"]
    safe=choose(a)
    added=client.post("/api/group/items",headers=guest,json={"dish_id":safe["id"]})
    assert added.status_code==200 and added.json()["total"]==safe["price"]
    assert not commerce.view_cart(b)["items"]
    assert "address" not in added.json()
    assert "user_id" not in added.json()
    preview=commerce.preview_order(a)
    # Mutations through a guest must invalidate an existing approval.
    assert client.post("/api/group/items",headers=guest,json={"dish_id":safe["id"]}).status_code==200
    with pytest.raises(commerce.CommerceError):
        commerce.place_order(a,preview["confirmation_id"])
    fresh=commerce.preview_order(a)
    commerce.place_order(a,fresh["confirmation_id"])
    assert client.get("/api/group/cart",headers=guest).status_code==400

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_group_guardrails_expiry_and_rotation(identities):
    a,b,_,_=identities
    invite=commerce.create_group(a)["invite"]
    cat=get_catalog()
    rids={r.id for r in cat.restaurants.values() if r.city=="Bengaluru" and r.is_open}
    nonveg=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="nonveg")
    peanut=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="veg"
                and allergen_matches(["peanut"],d.allergens or []))
    for d,code in [(nonveg,"DIET_VIOLATION"),(peanut,"ALLERGEN_VIOLATION")]:
        with pytest.raises(commerce.CommerceError) as ex:
            commerce.group_add(invite,d.id)
        assert ex.value.code==code
    safe=choose(a)
    # Budget is cumulative across owner and guest edits.
    commerce.add_to_cart(a,safe["id"],quantity=1,budget=safe["price"])
    with pytest.raises(commerce.CommerceError) as ex:
        commerce.group_add(invite,safe["id"])
    assert ex.value.code=="BUDGET_EXCEEDED"
    rotated=commerce.create_group(a)["invite"]
    assert rotated!=invite
    with pytest.raises(commerce.CommerceError):
        commerce.group_cart(invite)
    commerce.revoke_group(b)
    assert commerce.group_cart(rotated)["items"]
    from twiggy.auth import digest
    with db.session(write=True) as s:
        s.get(db.GroupInvite,digest(rotated)).expires_at=time.time()-1
    with pytest.raises(commerce.CommerceError):
        commerce.group_add(rotated,safe["id"])
    current=commerce.create_group(a)["invite"]
    commerce.update_profile(a,Profile(city="Delhi",diet="jain",allergens=["peanut"],budget=400))
    with pytest.raises(commerce.CommerceError):
        commerce.group_cart(current)

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_stricter_cart_policy_applies_to_other_clients_and_resets(identities):
    token=create_identity(Profile(diet="nonveg",allergens=[],city="Bengaluru",budget=5000))
    uid=resolve_token("Bearer "+token)
    cat=get_catalog()
    rids={r.id for r in cat.restaurants.values() if r.city=="Bengaluru" and r.is_open}
    safe=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="veg"
              and d.allergens is not None and not allergen_matches(["peanut"],d.allergens))
    peanut=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="veg"
                and allergen_matches(["peanut"],d.allergens or []))
    nonveg=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="nonveg"
                and d.allergens is not None and not allergen_matches(["peanut"],d.allergens))
    cart=commerce.add_to_cart(uid,safe.id,diet="veg",exclude_allergens=["groundnuts"])
    invite=commerce.create_group(uid)["invite"]
    for d,code in [(peanut,"ALLERGEN_VIOLATION"),(nonveg,"DIET_VIOLATION")]:
        with pytest.raises(commerce.CommerceError) as ex:
            commerce.group_add(invite,d.id)
        assert ex.value.code==code
        # A second API/MCP client cannot loosen a recorded cart constraint.
        with pytest.raises(commerce.CommerceError) as ex:
            commerce.add_to_cart(uid,d.id,diet="nonveg",exclude_allergens=[])
        assert ex.value.code==code
    assert commerce.view_cart(uid)==cart
    for results in (commerce.group_search(invite),commerce.search_restaurants(uid,diet="nonveg")):
        dishes=[d for r in results["restaurants"] for d in r["matching_dishes"]]
        assert dishes and all(d["veg_type"] in {"veg","jain"} and d["allergens"] is not None
                              and not allergen_matches(["peanut"],d["allergens"]) for d in dishes)
    with db.session() as session:
        policy=session.get(db.CartPolicy,uid)
        assert policy.diet=="veg" and policy.allergens==["peanut"]
    commerce.add_to_cart(uid,safe.id,action="remove",quantity=0)
    with db.session() as session:
        assert session.get(db.CartPolicy,uid) is None
    # The account policy has not changed; clearing the cart starts a new order.
    assert commerce.add_to_cart(uid,peanut.id)["items"][0]["dish_id"]==peanut.id

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_tightening_preview_invalidates_older_quote_and_survives_restart(identities):
    uid=resolve_token("Bearer "+create_identity(Profile(diet="nonveg",city="Bengaluru",budget=5000,allergens=[])))
    cat=get_catalog()
    rids={r.id for r in cat.restaurants.values() if r.city=="Bengaluru" and r.is_open}
    safe=next(d for d in cat.dishes.values() if d.restaurant_id in rids and d.veg_type=="veg"
              and d.allergens is not None and not allergen_matches(["peanut"],d.allergens))
    commerce.add_to_cart(uid,safe.id)
    first=commerce.preview_order(uid)
    stricter=commerce.preview_order(uid,diet="veg",exclude_allergens=["peanut"],budget=safe.price)
    assert stricter["revision"]>first["revision"] and stricter["budget"]==safe.price
    with pytest.raises(commerce.CommerceError,match="Confirmation"):
        commerce.place_order(uid,first["confirmation_id"])
    # A brand-new SQLAlchemy session sees the persisted restrictions.
    with db.session() as session:
        assert session.get(db.CartPolicy,uid).allergens==["peanut"]
    assert commerce.place_order(uid,stricter["confirmation_id"])["status"]=="PLACED"
    with db.session() as session:
        assert session.get(db.CartPolicy,uid) is None

def test_private_http_responses_are_not_cacheable_and_duplicate_bearers_rejected(identities):
    from fastapi.testclient import TestClient
    from twiggy.app import app
    _,_,a,b=identities
    client=TestClient(app)
    response=client.get("/api/profile",headers={"Authorization":"Bearer "+a})
    assert response.status_code==200
    assert response.headers["cache-control"]=="no-store"
    assert response.headers["x-content-type-options"]=="nosniff"
    duplicate=client.get("/api/profile",headers=[("Authorization","Bearer "+a),("Authorization","Bearer "+b)])
    assert duplicate.status_code==401 and duplicate.headers["cache-control"]=="no-store"
    unauthorized=client.post("/mcp",json={})
    assert unauthorized.status_code==401 and unauthorized.headers["cache-control"]=="no-store"
    for path in ("/","/group","/quality"):
        response=client.get(path)
        assert response.status_code==200
        assert response.headers["x-frame-options"]=="DENY"
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["referrer-policy"]=="no-referrer"

@pytest.mark.asyncio
@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
async def test_chat_free_of_allergens_preserves_strict_rules_against_real_catalogue(identities,monkeypatch):
    from contextlib import asynccontextmanager
    from twiggy import agent
    from twiggy.mcp_client import MCPCallError
    token=create_identity(Profile(diet="nonveg",city="Bengaluru",allergens=[],budget=500))
    uid=resolve_token("Bearer "+token)
    available=commerce.search_restaurants(uid,diet="veg",exclude_allergens=["gluten","peanut"],max_price=500,limit=30)["restaurants"]
    class LocalCommerce:
        async def call(self,name,args):
            try:
                return getattr(commerce,name)(uid,**args)
            except commerce.CommerceError as exc:
                raise MCPCallError(str(exc)) from exc
    @asynccontextmanager
    async def connection(*args):
        yield LocalCommerce()
    monkeypatch.setattr(agent,"connect",connection)
    monkeypatch.setattr(agent,"STATES",{})
    for name in agent.LLM_ENV:
        monkeypatch.delenv(name,raising=False)
    events=[]
    await agent.run_turn(uid,"Bearer "+token,"Order gluten-free vegetarian food without peanuts under ₹500",commerce.profile_view(uid),events.append)
    assert not any(e.get("name")=="place_order" for e in events)
    cart=commerce.view_cart(uid)
    if available:
        assert cart["items"] and cart["total"]<=500
        assert all(i["veg_type"] in {"veg","jain"} and i["allergens"] is not None
                   and not allergen_matches(["gluten","peanut"],i["allergens"]) for i in cart["items"])
        assert agent.state_for(uid).pending
        await agent.run_turn(uid,"Bearer "+token,"yes",commerce.profile_view(uid),events.append)
        assert any(e.get("type")=="order" and e["order"]["status"]=="PLACED" for e in events)
    else:
        assert not cart["items"] and agent.state_for(uid).pending is None

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_expected_revision_rejects_stale_rest_and_swap_without_mutation(identities):
    from fastapi.testclient import TestClient
    from twiggy.app import app
    uid,_,token,_=identities
    safe=choose(uid)
    before=commerce.add_to_cart(uid,safe["id"])
    invite=commerce.create_group(uid)["invite"]
    after=commerce.group_add(invite,safe["id"])
    assert after["revision"]>before["revision"]
    with pytest.raises(commerce.CommerceError) as exc:
        commerce.add_to_cart(uid,safe["id"],action="set",quantity=1,expected_revision=before["revision"])
    assert exc.value.code=="STALE_CART"
    client=TestClient(app)
    stale=client.post("/api/cart/items",headers={"Authorization":"Bearer "+token},
                      json={"dish_id":safe["id"],"quantity":1,"replace_dish_id":safe["id"],
                            "expected_revision":before["revision"]})
    assert stale.status_code==400 and stale.json()["error"]=="STALE_CART"
    assert commerce.view_cart(uid)==after
    updated=commerce.add_to_cart(uid,safe["id"],action="set",quantity=1,expected_revision=after["revision"])
    assert updated["items"][0]["quantity"]==1
    assert updated["revision"]>after["revision"]


@pytest.mark.asyncio
@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
async def test_group_change_invalidates_suggestion_even_for_same_tab(identities,monkeypatch):
    from contextlib import asynccontextmanager
    from twiggy import agent
    from twiggy.mcp_client import MCPCallError
    uid,_,token,_=identities
    safe=choose(uid)
    class LocalCommerce:
        async def call(self,name,args):
            try:
                return getattr(commerce,name)(uid,**args)
            except commerce.CommerceError as exc:
                raise MCPCallError(str(exc)) from exc
    @asynccontextmanager
    async def connection(*args):
        yield LocalCommerce()
    monkeypatch.setattr(agent,"connect",connection)
    monkeypatch.setattr(agent,"STATES",{})
    for name in agent.LLM_ENV:
        monkeypatch.delenv(name,raising=False)
    events=[]
    profile=commerce.profile_view(uid)
    await agent.run_turn(uid,"Bearer "+token,"Suggest breakfast",profile,events.append,review_id="")
    state=agent.state_for(uid)
    assert state.suggestions and state.review_id and state.pending is None
    assert state.suggestions[0]["expected_revision"]==commerce.view_cart(uid)["revision"]
    review=state.review_id
    invite=commerce.create_group(uid)["invite"]
    after=commerce.group_add(invite,safe["id"])
    events.clear()
    await agent.run_turn(uid,"Bearer "+token,"first",profile,events.append,review_id=review)
    assert commerce.view_cart(uid)==after
    assert not state.suggestions and state.pending is None
    assert any(e.get("type")=="message" and "cart changed" in e["text"] for e in events)
    assert not any(e.get("name")=="preview_order" for e in events)

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
@pytest.mark.parametrize("fault",["unknown","over_budget","diet","allergen","stale","invalid_qty","replacement"])
def test_atomic_batch_denial_leaves_entire_cart_unchanged(identities,fault):
    uid,other,_,_=identities
    cat=get_catalog()
    safe=choose(uid)
    before=commerce.view_cart(uid)
    extra={"dish_id":safe["id"],"quantity":1}
    kwargs={"expected_revision":before["revision"]}
    if fault=="unknown": extra["dish_id"]="not-a-real-dish"
    elif fault=="over_budget": kwargs["budget"]=safe["price"]
    elif fault=="diet":
        extra["dish_id"]=next(d.id for d in cat.dishes.values()
            if cat.restaurants[d.restaurant_id].city=="Bengaluru" and cat.restaurants[d.restaurant_id].is_open and d.veg_type=="nonveg")
    elif fault=="allergen":
        extra["dish_id"]=next(d.id for d in cat.dishes.values()
            if cat.restaurants[d.restaurant_id].city=="Bengaluru" and cat.restaurants[d.restaurant_id].is_open
            and d.veg_type=="veg" and allergen_matches(["peanut"],d.allergens or []))
    elif fault=="stale": kwargs["expected_revision"]=before["revision"]+1
    elif fault=="invalid_qty": extra["quantity"]=0
    elif fault=="replacement": kwargs["action"]="set"
    with pytest.raises(commerce.CommerceError):
        commerce.add_to_cart(uid,safe["id"],additional_items=[extra],**kwargs)
    assert commerce.view_cart(uid)==before
    assert not commerce.view_cart(other)["items"]

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_atomic_batch_preview_has_authoritative_safety_receipt(identities):
    uid,_,_,_=identities
    safe=choose(uid)
    cap=safe["price"]*2
    assert cap<=500
    initial=commerce.view_cart(uid)
    cart=commerce.add_to_cart(uid,safe["id"],additional_items=[{"dish_id":safe["id"],"quantity":1}],
                              budget=cap,expected_revision=initial["revision"])
    assert len(cart["items"])==1 and cart["items"][0]["quantity"]==2
    assert cart["revision"]==initial["revision"]+1
    preview=commerce.preview_order(uid)
    assert preview["safety_checks"]=={"diet":"veg","allergens":["peanut"],"budget":cap,
                                      "revision":cart["revision"],"allergen_metadata_only":True}
    order=commerce.place_order(uid,preview["confirmation_id"])
    assert order["items"][0]["quantity"]==2

@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_unrecognized_allergy_fails_closed_for_search_and_cart(identities):
    uid,_,_,_=identities
    safe=choose(uid)
    assert commerce.search_restaurants(uid,exclude_allergens=["unlisted ingredient"])["restaurants"]==[]
    before=commerce.view_cart(uid)
    with pytest.raises(commerce.CommerceError) as exc:
        commerce.add_to_cart(uid,safe["id"],exclude_allergens=["unlisted ingredient"])
    assert exc.value.code=="UNVERIFIED_ALLERGEN"
    assert commerce.view_cart(uid)==before
    token=create_identity(Profile(diet="veg",allergens=["unlisted ingredient"],city="Bengaluru",budget=500))
    other=resolve_token("Bearer "+token)
    assert not commerce.search_restaurants(other)["restaurants"]
    with pytest.raises(commerce.CommerceError) as exc:
        commerce.add_to_cart(other,safe["id"])
    assert exc.value.code=="UNVERIFIED_ALLERGEN"


@pytest.mark.skipif(not Path("data").exists(),reason="Official dataset required")
def test_group_guest_restrictions_are_rechecked_without_rewriting_host_policy(identities):
    from fastapi.testclient import TestClient
    from twiggy.app import app
    from twiggy.policy import violations
    token=create_identity(Profile(diet="nonveg",allergens=["peanut"],city="Bengaluru",budget=5000))
    uid=resolve_token("Bearer "+token)
    client=TestClient(app)
    invite=commerce.create_group(uid)["invite"]
    headers={"X-Group-Invite":invite}
    cat=get_catalog()
    dishes=[dish for dish in cat.dishes.values()
            if cat.restaurants[dish.restaurant_id].city=="Bengaluru"
            and cat.restaurants[dish.restaurant_id].is_open
            and not violations("nonveg",["peanut"],dish.policy)]
    nonveg=next(d for d in dishes if d.veg_type=="nonveg")
    dairy=next(d for d in dishes if d.veg_type in {"veg","jain"} and allergen_matches(["milk"],d.allergens or []))
    before=commerce.add_to_cart(uid,nonveg.id)
    approval=commerce.preview_order(uid)
    # A guest may have a stricter profile than the host, but cannot change
    # existing food or loosen any owner restrictions.
    filters={"diet":"veg","exclude_allergens":["dairy"]}
    search=client.post("/api/group/search",headers=headers,json=filters)
    assert search.status_code==200 and search.headers["cache-control"]=="no-store"
    results=[d for r in search.json()["restaurants"] for d in r["matching_dishes"]]
    assert results
    assert all(not violations("veg",["milk","peanut"],cat.dishes[d["id"]].policy) for d in results)
    for blocked,expected in [(nonveg,"DIET_VIOLATION"),(dairy,"ALLERGEN_VIOLATION")]:
        response=client.post("/api/group/items",headers=headers,json={"dish_id":blocked.id,**filters})
        assert response.status_code==400 and response.json()["error"]==expected
        assert commerce.view_cart(uid)==before
    safe=results[0]
    invalid=client.post("/api/group/items",headers=headers,json={"dish_id":safe["id"],"diet":"anything"})
    assert invalid.status_code==422
    unknown={"exclude_allergens":["unverified ingredient"]}
    result=client.post("/api/group/search",headers=headers,json=unknown)
    assert result.status_code==200 and result.json()["restaurants"]==[]
    blocked=client.post("/api/group/items",headers=headers,json={"dish_id":safe["id"],**unknown})
    assert blocked.status_code==400 and blocked.json()["error"]=="UNVERIFIED_ALLERGEN"
    assert commerce.view_cart(uid)==before
    allowed=client.post("/api/group/items",headers=headers,json={"dish_id":safe["id"],**filters})
    assert allowed.status_code==200
    assert allowed.json()["revision"]>before["revision"]
    assert any(i["dish_id"]==nonveg.id for i in allowed.json()["items"])
    assert commerce.profile_view(uid)["diet"]=="nonveg"
    assert commerce.profile_view(uid)["allergens"]==["peanut"]
    with db.session() as session:
        assert session.get(db.CartPolicy,uid) is None
    with pytest.raises(commerce.CommerceError) as exc:
        commerce.place_order(uid,approval["confirmation_id"])
    assert exc.value.code=="INVALID_CONFIRMATION"
    # A guest explicitly selecting nonveg cannot override the host's allergy.
    peanut=next(d for d in cat.dishes.values()
                if cat.restaurants[d.restaurant_id].city=="Bengaluru"
                and cat.restaurants[d.restaurant_id].is_open
                and d.policy.available and allergen_matches(["peanut"],d.allergens or []))
    response=client.post("/api/group/items",headers=headers,json={"dish_id":peanut.id,"diet":"nonveg"})
    assert response.status_code==400 and response.json()["error"]=="ALLERGEN_VIOLATION"
    assert commerce.view_cart(uid)==allowed.json()
