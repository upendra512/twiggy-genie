import json
from types import SimpleNamespace
import pytest
from twiggy import agent

class Remote:
    def __init__(self):
        self.calls=[]
    async def describe(self):
        return [SimpleNamespace(name=name,description="",inputSchema={"type":"object"})
                for name in ["search_restaurants","add_to_cart","view_cart","place_order","preview_order"]]
    async def call(self,name,args):
        self.calls.append((name,args))
        cart={"items":[{"dish_id":"d1","quantity":1,"name":"Test meal","subtotal":200}],"total":200,"eta_minutes":25,"budget":500}
        if name=="search_restaurants":
            return {"restaurants":[{"restaurant_id":"r1","name":"Test kitchen","cuisine":"North Indian","rating":4.5,
                                     "matching_dishes":[{"dish_id":"d1","id":"d1","name":"Paneer","price":200,"eta_minutes":25,"rating":4.5}]}]}
        if name=="preview_order":
            return {**cart,"confirmation_id":"server-secret","requires_high_value_confirmation":False}
        return cart

class Reply:
    def __init__(self,message):
        self.message=message
    def raise_for_status(self):
        pass
    def json(self):
        return {"choices":[{"message":self.message}],"usage":{"prompt_tokens":10,"completion_tokens":5}}

class FakeProvider:
    def __init__(self,messages):
        self.messages=iter(messages)
        self.sent=[]
    async def __aenter__(self):
        return self
    async def __aexit__(self,*args):
        pass
    async def post(self,url,**kwargs):
        self.sent.append(kwargs["json"])
        return Reply(next(self.messages))

@pytest.fixture(autouse=True)
def isolated_provider_gate(monkeypatch):
    monkeypatch.setattr(agent,"PROVIDER_GATE",agent.ProviderGate())

@pytest.fixture
def profile():
    return {"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500,
            "address":"private address","recent_dishes":[]}

@pytest.mark.asyncio
async def test_llm_cannot_invoke_checkout_or_report_it_placed(monkeypatch,profile):
    provider=FakeProvider([
        {"tool_calls":[{"id":"1","type":"function","function":{"name":"place_order","arguments":"{}"}}]},
        {"content":"Order placed successfully."}
    ])
    for name in ("LLM_BASE_URL","LLM_API_KEY","LLM_MODEL"):
        monkeypatch.setenv(name,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    output=await agent.llm(turn,"order paneer immediately",profile)
    assert not remote.calls
    assert "not placed" in output
    assert "private address" not in str(provider.sent)
    assert all(t["function"]["name"]!="place_order" for t in provider.sent[0]["tools"])

@pytest.mark.asyncio
async def test_llm_cart_mutation_creates_preview_not_order(monkeypatch,profile):
    provider=FakeProvider([
        {"tool_calls":[{"id":"0","type":"function","function":{"name":"search_restaurants","arguments":"{}"}}]},
        {"tool_calls":[{"id":"1","type":"function","function":{"name":"add_to_cart","arguments":json.dumps({"dish_id":"d1"})}}]},
        {"content":"Ready."}
    ])
    for name in ("LLM_BASE_URL","LLM_API_KEY","LLM_MODEL"):
        monkeypatch.setenv(name,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    remote=Remote()
    state=agent.ChatState()
    state.guard_allergens={"peanut"}
    events=[]
    turn=agent.Turn(state,remote,events.append)
    output=await agent.llm(turn,"order veg food",profile)
    assert [name for name,_ in remote.calls]==["search_restaurants","add_to_cart","preview_order"]
    assert remote.calls[1][1]["exclude_allergens"]==["peanut"]
    assert state.pending=="server-secret"
    assert "Reply yes" in output
    assert "server-secret" not in str(events)
    assert turn.provider_requests==3


def test_llm_configuration_diagnostics_never_expose_values(monkeypatch):
    for name in agent.LLM_ENV:
        monkeypatch.delenv(name,raising=False)
    assert set(agent.missing_llm_settings())==set(agent.LLM_ENV)
    monkeypatch.setenv("LLM_API_KEY","fake-secret-not-for-logs")
    monkeypatch.setenv("LLM_MODEL","   ")
    assert agent.missing_llm_settings()==["LLM_MODEL","LLM_BASE_URL"]
    monkeypatch.setenv("LLM_MODEL","model")
    monkeypatch.setenv("LLM_BASE_URL","https://example.test")
    assert agent.missing_llm_settings()==[]


def test_provider_failure_diagnostics_only_report_status():
    import httpx
    request=httpx.Request("POST","https://example.test",headers={"Authorization":"Bearer secret"})
    response=httpx.Response(429,text="private provider error detail",request=request)
    error=httpx.HTTPStatusError("private detail",request=request,response=response)
    assert agent.provider_error_code(error)=="http_429"
    assert agent.provider_error_code(httpx.ConnectTimeout("private detail"))=="transport_error"
    assert agent.provider_error_code(ValueError("private detail"))=="invalid_provider_response"

@pytest.mark.asyncio
async def test_model_cannot_use_unseen_dish_or_relax_exact_search(monkeypatch,profile):
    provider=FakeProvider([
        {"tool_calls":[{"id":"1","type":"function","function":{"name":"search_restaurants","arguments":json.dumps({"query":"chicken roll","max_eta_minutes":90,"min_spice_level":0})}}]},
        {"tool_calls":[{"id":"2","type":"function","function":{"name":"add_to_cart","arguments":json.dumps({"dish_id":"invented-roll"})}}]},
        {"content":"I'll try this substitute."}
    ])
    for name in ("LLM_BASE_URL","LLM_API_KEY","LLM_MODEL"):
        monkeypatch.setenv(name,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    class NoExactMatches(Remote):
        async def call(self,name,args):
            self.calls.append((name,args))
            if name=="view_cart":
                return {"items":[],"total":0,"budget":500,"eta_minutes":0}
            if name=="search_restaurants":
                return {"restaurants":[]}
            raise AssertionError("An unseen dish must never be passed to a cart mutation")
    remote=NoExactMatches()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.llm(turn,"order spicy chicken biryani within 30 minutes",profile)
    assert remote.calls[0][0]=="search_restaurants"
    assert remote.calls[0][1]["query"]=="chicken biryani"
    assert remote.calls[0][1]["max_eta_minutes"]==30
    assert remote.calls[0][1]["min_spice_level"]==3
    assert not any(n=="add_to_cart" for n,_ in remote.calls)
    assert turn.state.pending is None and not turn.mutated
    assert "couldn't find" in answer.casefold()

@pytest.mark.asyncio
async def test_order_lifecycle_never_guesses_explicit_id_or_cancels_on_questions(profile):
    first="00000000-0000-4000-8000-000000000001"
    second="00000000-0000-4000-8000-000000000002"

    class Orders(Remote):
        async def call(self,name,args):
            self.calls.append((name,args))
            return {"order_id":args["order_id"],"status":"CANCELLED" if name=="cancel_order" else "PREPARING"}

    remote=Orders()
    state=agent.ChatState(last_order=first,pending="preview")
    turn=agent.Turn(state,remote,lambda _:None)
    for text in ("Don't cancel my order","Can I cancel my order?","How do I cancel my order?","Cancel my checkout"):
        await agent.offline(turn,text,profile)
    assert remote.calls==[]
    assert state.pending is None
    await agent.offline(turn,"track order "+second,profile)
    assert remote.calls==[("track_order",{"order_id":second})]
    await agent.offline(turn,"cancel order "+first+" or "+second,profile)
    assert len(remote.calls)==1
    assert state.order_lookup=="cancel"
    await agent.offline(turn,second,profile)
    assert remote.calls[-1]==("cancel_order",{"order_id":second})
    assert state.order_lookup is None
    assert "cancel_order" not in agent.MODEL_TOOLS

@pytest.mark.asyncio
async def test_dish_identity_not_satisfied_by_restaurant_metadata(profile):
    class Ambiguous(Remote):
        async def call(self,name,args):
            self.calls.append((name,args))
            if name=="view_cart":
                return {"items":[],"total":0,"budget":500,"eta_minutes":0}
            if name=="search_restaurants":
                return {"restaurants":[{"restaurant_id":"r1","name":"Chicken Biryani Cafe","cuisine":"Biryani","rating":4.5,
                    "matching_dishes":[{"id":"roll","dish_id":"roll","name":"Chicken Roll","price":200,"rating":4.5,"eta_minutes":25}]}]}
            raise AssertionError("No substitute may be added without approval")
    remote=Ambiguous()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    response=await agent.offline(turn,"Order chicken biryani",profile)
    assert "alternative" in response and "not added" in response
    assert len(turn.state.suggestions)==1
    assert turn.state.suggestions[0]["dish_id"]=="roll"
    assert all(name!="add_to_cart" for name,_ in remote.calls)

def test_explicit_dish_and_source_are_independent_filters(profile):
    filters,_=agent.parse_filters("Order paneer from Spice House 7 under ₹500",profile)
    identity=agent.identity_search("Order paneer from Spice House 7 under ₹500",profile,filters)
    assert identity==("spice house 7","paneer")
    assert filters["query"]=="paneer"
    assert agent.eligible_identity({"name":"Spice House 7","cuisine":"North Indian"},{"name":"Paneer Tikka"},identity)
    assert not agent.eligible_identity({"name":"Spice House 70","cuisine":"North Indian"},{"name":"Paneer Tikka"},identity)
    assert not agent.eligible_identity({"name":"Spice House 7","cuisine":"North Indian"},{"name":"Dal Fry"},identity)
    assert agent.name_matches("Vegetable Dosas","dosa")
    assert not agent.name_matches("Chicken Rolls","chicken biryani")

@pytest.mark.asyncio
async def test_model_metadata_candidate_is_not_addable(monkeypatch,profile):
    provider=FakeProvider([
        {"tool_calls":[{"id":"1","type":"function","function":{"name":"search_restaurants","arguments":"{}"}}]},
        {"tool_calls":[{"id":"2","type":"function","function":{"name":"add_to_cart","arguments":json.dumps({"dish_id":"roll"})}}]},
        {"content":"I'll add the roll instead."}
    ])
    for key in agent.LLM_ENV:
        monkeypatch.setenv(key,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    class MetadataOnly(Remote):
        async def call(self,name,args):
            self.calls.append((name,args))
            if name=="view_cart":
                return {"items":[],"total":0,"budget":500,"eta_minutes":0}
            if name=="search_restaurants":
                return {"restaurants":[{"restaurant_id":"r1","name":"Biryani Cafe","cuisine":"Biryani","rating":4.5,
                    "matching_dishes":[{"id":"roll","dish_id":"roll","name":"Paneer Roll","price":200,"rating":4.5,"eta_minutes":25}]}]}
            raise AssertionError("Metadata-only candidate cannot be added")
    remote=MetadataOnly()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.llm(turn,"Order a paneer biryani",profile)
    assert "alternative" in answer
    assert not turn.mutated and turn.state.pending is None
    assert "roll" not in provider.sent[1]["messages"][-1]["content"]

@pytest.mark.asyncio
async def test_quantity_edits_and_named_removal_require_correct_cart_target(profile):
    remote=Remote()
    state=agent.ChatState()
    turn=agent.Turn(state,remote,lambda _:None)
    await agent.offline(turn,"Make it one",profile)
    assert remote.calls[1]==("add_to_cart",{"dish_id":"d1","quantity":1,"action":"set"})
    remote.calls.clear()
    response=await agent.offline(turn,"Make it 51",profile)
    assert "between 1 and 50" in response
    assert [name for name,_ in remote.calls]==["view_cart"]
    remote.calls.clear()
    response=await agent.offline(turn,"Remove paneer",profile)
    assert "name an item" in response
    assert [name for name,_ in remote.calls]==["view_cart"]

@pytest.mark.asyncio
async def test_run_turn_routes_order_lifecycle_outside_model(monkeypatch,profile):
    from contextlib import asynccontextmanager
    oid="00000000-0000-4000-8000-000000000001"
    class Orders(Remote):
        async def call(self,name,args):
            self.calls.append((name,args))
            return {"order_id":args["order_id"],"status":"PREPARING"}
    remote=Orders()
    @asynccontextmanager
    async def fake_connect(*args):
        yield remote
    monkeypatch.setattr(agent,"connect",fake_connect)
    monkeypatch.setattr(agent,"STATES",{})
    for name in agent.LLM_ENV:
        monkeypatch.setenv(name,"test")
    async def fail_model(*args):
        raise AssertionError("Order lifecycle requests must never reach the provider")
    monkeypatch.setattr(agent,"llm",fail_model)
    events=[]
    await agent.run_turn("test-user","token","Where is my order?",profile,events.append)
    assert not remote.calls
    assert agent.state_for("test-user").order_lookup=="track"
    await agent.run_turn("test-user","token",oid,profile,events.append)
    assert remote.calls==[("track_order",{"order_id":oid})]
    assert events[-1]["provider_requests"]==0
    await agent.run_turn("test-user","token","Don't cancel order "+oid,profile,events.append)
    assert len(remote.calls)==1

def provider_call(name,args,call_id="call"):
    return {"id":call_id,"type":"function","function":{"name":name,"arguments":json.dumps(args)}}

def configure_provider(monkeypatch,messages):
    provider=FakeProvider(messages)
    for key in agent.LLM_ENV:
        monkeypatch.setenv(key,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    return provider

@pytest.mark.asyncio
async def test_model_cannot_add_wrong_quantity_and_fallback_keeps_requested_count(monkeypatch,profile):
    configure_provider(monkeypatch,[
        {"tool_calls":[provider_call("search_restaurants",{})]},
        {"tool_calls":[provider_call("add_to_cart",{"dish_id":"d1","quantity":5})]},
        {"content":"Ready."},
    ])
    class EmptyCart(Remote):
        async def call(self,name,args):
            if name=="view_cart":
                self.calls.append((name,args))
                return {"items":[],"budget":500,"total":0,"eta_minutes":0}
            return await super().call(name,args)
    remote=EmptyCart()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.llm(turn,"Order two paneer dishes",profile)
    edits=[args for name,args in remote.calls if name=="add_to_cart"]
    assert len(edits)==1 and edits[0]["quantity"]==2
    assert turn.mode=="llm_safe_fallback"
    assert "Reply yes" in answer

@pytest.mark.asyncio
async def test_model_cannot_make_second_mutation_or_remove_unrequested_item(monkeypatch,profile):
    configure_provider(monkeypatch,[
        {"tool_calls":[provider_call("view_cart",{}, "cart"),provider_call("search_restaurants",{},"search")]},
        {"tool_calls":[provider_call("add_to_cart",{"dish_id":"d1","action":"remove","quantity":0},"remove"),
                       provider_call("add_to_cart",{"dish_id":"d1"},"add"),
                       provider_call("add_to_cart",{"dish_id":"d1"},"double")]},
        {"content":"Ready."},
    ])
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.llm(turn,"Order paneer",profile)
    edits=[args for name,args in remote.calls if name=="add_to_cart"]
    assert edits==[{"dish_id":"d1"}]
    assert turn.state.pending is not None and "Reply yes" in answer

@pytest.mark.asyncio
async def test_read_only_and_negated_requests_never_edit_cart(monkeypatch,profile):
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    for text in ("Do you have paneer?","What is the price of paneer?","Don't add paneer","Never remove paneer"):
        await agent.offline(turn,text,profile)
    assert not any(name in {"add_to_cart","preview_order","place_order"} for name,_ in remote.calls)
    assert turn.state.pending is None
    assert agent.mutation_negated("do not make it two")

@pytest.mark.asyncio
async def test_named_swap_preserves_quantity_and_rejects_mismatched_target(profile):
    class Cart(Remote):
        async def call(self,name,args):
            if name=="view_cart":
                self.calls.append((name,args))
                return {"items":[{"dish_id":"old","name":"Masala Dosa","quantity":2,"subtotal":200},
                                 {"dish_id":"other","name":"Dal","quantity":1,"subtotal":50}],
                        "total":250,"budget":500,"eta_minutes":25}
            return await super().call(name,args)
    remote=Cart()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.offline(turn,"Replace biryani with paneer",profile)
    assert "Which cart item" in answer and not turn.mutated
    await agent.offline(turn,"Replace dosa with paneer",profile)
    edits=[args for name,args in remote.calls if name=="add_to_cart"]
    assert len(edits)==1
    assert edits[0]["replace_dish_id"]=="old" and edits[0]["quantity"]==2

@pytest.mark.asyncio
async def test_fresh_less_spicy_request_is_not_a_swap(profile):
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    await agent.offline(turn,"Order something less spicy",profile)
    edits=[args for name,args in remote.calls if name=="add_to_cart"]
    assert len(edits)==1 and "replace_dish_id" not in edits[0]
    assert next(args for name,args in remote.calls if name=="search_restaurants")["max_spice_level"]==2

def test_provider_gate_rolling_caps_and_backoff():
    gate=agent.ProviderGate(per_minute=2,per_day=3)
    assert gate.reserve(100) and gate.reserve(101)
    assert not gate.reserve(102)
    assert gate.reserve(160)
    assert not gate.reserve(220)
    gate.backoff(86501)
    assert not gate.reserve(86502)
    assert gate.reserve(86561)

@pytest.mark.asyncio
async def test_provider_gate_uses_offline_without_network_calls(monkeypatch,profile):
    provider=configure_provider(monkeypatch,[])
    monkeypatch.setattr(agent,"PROVIDER_GATE",agent.ProviderGate(per_minute=0))
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    await agent.llm(turn,"Order paneer",profile)
    assert not provider.sent
    assert turn.provider_requests==0 and turn.provider_error=="local_provider_request_limit"
    assert turn.mode=="llm_safe_fallback" and turn.state.pending is not None

@pytest.mark.asyncio
async def test_unbound_or_ambiguous_affirmation_never_reaches_model(monkeypatch,profile):
    from contextlib import asynccontextmanager
    remote=Remote()
    @asynccontextmanager
    async def connection(*args):
        yield remote
    monkeypatch.setattr(agent,"connect",connection)
    monkeypatch.setattr(agent,"STATES",{})
    for name in agent.LLM_ENV:
        monkeypatch.setenv(name,"test")
    async def fail_model(*args):
        raise AssertionError("An unbound yes must not reach model tools")
    monkeypatch.setattr(agent,"llm",fail_model)
    events=[]
    await agent.run_turn("u","token","yes",profile,events.append,review_id="")
    assert "no active checkout" in events[-2]["text"]
    await agent.run_turn("u","token","first",profile,events.append,review_id="old-review")
    assert "no active suggestions" in events[-2]["text"]
    state=agent.state_for("u")
    state.suggestions=[{"dish_id":"a"},{"dish_id":"b"}]
    state.review_id="displayed"
    await agent.run_turn("u","token","haan",profile,events.append,review_id="displayed")
    assert "Which of the listed" in events[-2]["text"]
    assert state.suggestions and not remote.calls
    await agent.run_turn("u","token","no thanks",profile,events.append,review_id=state.review_id)
    assert not state.suggestions and state.review_id is None
    assert not remote.calls


@pytest.mark.asyncio
async def test_old_tab_cannot_approve_or_decline_new_high_value_review(monkeypatch,profile):
    from contextlib import asynccontextmanager
    class Checkout(Remote):
        async def call(self,name,args):
            if name=="place_order":
                self.calls.append((name,args))
                return {"order_id":"id","total":2500,"eta_minutes":20,"status":"PLACED"}
            result=await super().call(name,args)
            if name=="preview_order":
                result.update(total=2500,requires_high_value_confirmation=not args.get("high_value_ack",False),
                              confirmation_id="second-secret" if args.get("high_value_ack") else "first-secret")
            return result
    remote=Checkout()
    @asynccontextmanager
    async def connection(*args):
        yield remote
    monkeypatch.setattr(agent,"connect",connection)
    monkeypatch.setattr(agent,"STATES",{})
    state=agent.state_for("u")
    state.pending="first-secret"
    state.high_value=True
    state.review_id="first-review"
    events=[]
    await agent.run_turn("u","token","yes",profile,events.append,review_id="first-review")
    assert state.pending=="second-secret" and not state.high_value
    current=state.review_id
    assert current and current!="first-review"
    assert not any("second-secret" in json.dumps(e) for e in events)
    before=list(remote.calls)
    for text,review in [("yes","first-review"),("no","first-review"),("confirm","")]:
        events.clear()
        await agent.run_turn("u","token",text,profile,events.append,review_id=review)
        assert "no longer current" in events[-2]["text"]
        assert not any(e["type"]=="review" for e in events)
        assert state.pending=="second-secret" and state.review_id==current
    assert remote.calls==before
    await agent.run_turn("u","token","yes",profile,events.append,review_id=current)
    assert ("place_order",{"confirmation_id":"second-secret"}) in remote.calls
    assert state.pending is None and state.review_id is None

@pytest.mark.parametrize("text,expected",[
    ("Order 2 dosa and 1 idli under ₹500",[(2,"dosa"),(1,"idli")]),
    ("Add two masala dosa plus one paneer tikka without peanuts",[(2,"masala dosa"),(1,"paneer tikka")]),
    ("Order 2 dosa and 1 idli from a named restaurant",[]),
    ("Order 51 dosa and 1 idli",[]),
    ("Order 2 dosa and 0 idli",[]),
    ("Order 2 dosa and 1 impossible mystery",[]),
    ("Order 2 dosa without peanuts and almonds",None),
    ("Order spicy and vegetarian food",None),
    ("Order dosa and idli",[]),
    ("Order 2 dosa and idli",[]),
    ("Order paneer without peanuts and almonds",None),
])
def test_counted_batch_parser(text,expected):
    assert agent.batch_request(text)==expected

@pytest.mark.asyncio
@pytest.mark.parametrize("scenario",["success","missing","over_budget"])
async def test_counted_batch_preflights_every_item(profile,scenario):
    class BatchRemote(Remote):
        async def call(self,name,args):
            self.calls.append((name,args))
            if name=="search_restaurants":
                if scenario=="missing" and args["query"]=="idli":
                    return {"restaurants":[]}
                d={"id":args["query"],"dish_id":args["query"],"name":args["query"],
                   "price":200 if scenario=="over_budget" else 100,"rating":4.5,"eta_minutes":20}
                return {"restaurants":[{"name":"Kitchen","cuisine":"South Indian","matching_dishes":[d]}]}
            cart={"items":[],"total":0,"budget":500,"eta_minutes":0,"revision":7}
            if name=="add_to_cart":
                assert args["expected_revision"]==7
                assert args["dish_id"]=="dosa" and args["quantity"]==2
                assert args["additional_items"]==[{"dish_id":"idli","quantity":1}]
                assert args["budget"]==500
                return {**cart,"revision":8}
            if name=="preview_order":
                return {**cart,"revision":8,"confirmation_id":"secret","requires_high_value_confirmation":False,
                        "safety_checks":{"diet":"veg","allergens":["peanut"],"budget":500,
                                         "revision":8,"allergen_metadata_only":True}}
            return cart
    remote=BatchRemote()
    events=[]
    turn=agent.Turn(agent.ChatState(),remote,events.append)
    response=await agent.offline(turn,"Order 2 dosa and 1 idli under ₹500",profile)
    names=[n for n,_ in remote.calls]
    if scenario=="success":
        assert names==["view_cart","search_restaurants","search_restaurants","add_to_cart","preview_order"]
        assert turn.state.pending=="secret"
        receipt=next(e["checks"] for e in events if e["type"]=="safety_receipt")
        assert receipt["revision"]==8 and "secret" not in str(events)
    else:
        assert "add_to_cart" not in names and "preview_order" not in names
        assert "Nothing has been added" in response and turn.state.pending is None

@pytest.mark.asyncio
async def test_model_cannot_smuggle_an_extra_batch_item(monkeypatch,profile):
    provider=FakeProvider([
        {"tool_calls":[{"id":"s","type":"function","function":{"name":"search_restaurants","arguments":"{}"}}]},
        {"tool_calls":[{"id":"a","type":"function","function":{"name":"add_to_cart","arguments":json.dumps(
            {"dish_id":"d1","additional_items":[{"dish_id":"unknown","quantity":1}]})}}]},
        {"content":"Done"}
    ])
    for key in agent.LLM_ENV: monkeypatch.setenv(key,"test")
    monkeypatch.setattr(agent.httpx,"AsyncClient",lambda **kwargs:provider)
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    await agent.llm(turn,"order paneer",profile)
    assert all(not args.get("additional_items") for name,args in remote.calls if name=="add_to_cart")

@pytest.mark.parametrize("text,expected",[
    ("I am allergic to coconut",True),
    ("I am allergic to peanuts and coconut",True),
    ("I am intolerant to onion",True),
    ("I am allergic to peanuts and almonds",False),
    ("I am allergic to peanuts and want dosa",False),
    ("Order food without peanuts",False),
    ("I have a severe coconut allergy",True),
    ("I have a coconut and peanut allergy",True),
    ("My mustard allergy is severe",True),
    ("I have a peanut and almond allergy",False),
    ("I have an allergy to peanuts",False),
    ("We suffer from a dairy intolerance",False),
    ("Our cashew allergy is severe",False),
])
def test_unverified_allergy_detection(text,expected):
    assert agent.unverified_allergy(agent.normalize(text)) is expected

@pytest.mark.asyncio
async def test_unverified_allergy_invalidates_pending_chat_review(monkeypatch,profile):
    from contextlib import asynccontextmanager
    remote=Remote()
    @asynccontextmanager
    async def connection(*args):
        yield remote
    monkeypatch.setattr(agent,"connect",connection)
    monkeypatch.setattr(agent,"STATES",{})
    state=agent.state_for("u")
    state.pending="previous-secret"
    state.review_id="old-review"
    events=[]
    await agent.run_turn("u","token","I am allergic to coconut",profile,events.append,review_id="old-review")
    assert state.pending is None and state.review_id is None
    assert "unverified allergy" in state.guard_allergens
    assert "cannot verify" in events[-2]["text"]
    assert not remote.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("text",[
    "Can I order paneer under ₹300?",
    "How do I order paneer?",
    "What can I order under ₹300?",
    "Is it possible to add paneer?",
    "I don't want to order paneer",
    "Paneer order mat karo",
    "Please order something",
    "I'm hungry",
    "Hello Genie",
])
async def test_question_negation_and_ambiguity_do_not_request_provider_or_mutate(monkeypatch,profile,text):
    for name in agent.LLM_ENV:
        monkeypatch.setenv(name,"test")
    def unexpected_provider(**kwargs):
        raise AssertionError("A read-only or ambiguous turn must not invoke the provider")
    monkeypatch.setattr(agent.httpx,"AsyncClient",unexpected_provider)
    remote=Remote()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.llm(turn,text,profile)
    assert answer
    assert turn.provider_requests==0 and turn.state.pending is None and not turn.mutated
    assert not any(n in {"add_to_cart","preview_order","place_order"} for n,_ in remote.calls)


def test_allergy_clause_is_not_a_restaurant_source(profile):
    text="Order paneer free from peanuts under ₹300"
    filters,budget=agent.parse_filters(text,profile)
    assert filters["exclude_allergens"]==["peanut"] and budget==300
    assert agent.identity_search(text,profile,filters)==(None,"paneer")
    text="Order paneer from Spice House 7 no peanuts under ₹300"
    filters,_=agent.parse_filters(text,profile)
    assert agent.identity_search(text,profile,filters)==("spice house 7","paneer")
    assert filters["exclude_allergens"]==["peanut"]


@pytest.mark.asyncio
async def test_model_menu_cannot_supply_wrong_cuisine(monkeypatch,profile):
    configure_provider(monkeypatch,[
        {"tool_calls":[provider_call("get_menu",{"restaurant_id":"r1"},"menu")]},
        {"tool_calls":[provider_call("add_to_cart",{"dish_id":"d1"},"add")]},
        {"content":"Ready."},
    ])
    class WrongCuisine(Remote):
        async def describe(self):
            return [*await super().describe(),SimpleNamespace(name="get_menu",description="",inputSchema={"type":"object"})]
        async def call(self,name,args):
            self.calls.append((name,args))
            if name=="get_menu":
                return {"restaurant":{"name":"Other restaurant","cuisine":"North Indian"},
                        "dishes":[{"dish_id":"d1","id":"d1","name":"Paneer","price":100,"rating":4.5,"eta_minutes":20}]}
            if name=="view_cart":
                return {"items":[],"total":0,"budget":500,"eta_minutes":0}
            if name=="search_restaurants":
                return {"restaurants":[]}
            raise AssertionError("A different cuisine must not be added automatically")
    remote=WrongCuisine()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.llm(turn,"Order Chinese food",profile)
    assert answer and not turn.mutated and turn.state.pending is None
    assert not any(n=="add_to_cart" for n,_ in remote.calls)


def test_catalogue_native_name_and_size_preserve_requested_identity(profile):
    from twiggy.catalog import get_catalog
    cat=get_catalog()
    examples=[d for d in cat.dishes.values() if "(" in d.name and len(agent.normalize(d.name).split())>2]
    assert examples
    # Pick a real multiword name from the seed rather than inserting a dish.
    dish=next(d for d in examples if agent.name_matches(d.name,"dosa"))
    text=f"Order {dish.name} under ₹500"
    filters,_=agent.parse_filters(text,profile)
    identity=agent.identity_search(text,profile,filters)
    assert identity==(None,agent.normalize(dish.name))
    assert agent.eligible_identity({"name":"Test source","cuisine":"South Indian"},{"name":dish.name},identity)
    other=next(d for d in examples if agent.name_matches(d.name,"dosa") and not agent.name_matches(d.name,identity[1]))
    assert not agent.eligible_identity({"name":"Test source","cuisine":"South Indian"},{"name":other.name},identity)

@pytest.mark.asyncio
async def test_model_text_only_availability_claim_is_not_returned(monkeypatch,profile):
    configure_provider(monkeypatch,[{"content":"Imaginary paneer costs ₹1 and arrives in 1 minute."}])
    class NoAvailability(Remote):
        async def call(self,name,args):
            self.calls.append((name,args))
            if name=="view_cart":return {"items":[],"total":0,"budget":500,"eta_minutes":0}
            if name=="search_restaurants":return {"restaurants":[]}
            raise AssertionError("No speculative cart mutation")
    remote=NoAvailability()
    turn=agent.Turn(agent.ChatState(),remote,lambda _:None)
    answer=await agent.llm(turn,"Order paneer",profile)
    assert "Imaginary" not in answer
    assert "couldn't find" in answer.casefold()
    assert turn.mode=="llm_safe_fallback" and turn.provider_requests==1
    assert not turn.mutated and turn.state.pending is None

def test_catalogue_plural_alias_preserves_multiword_and_size(profile):
    import re
    from twiggy.catalog import get_catalog
    cat=get_catalog()
    candidate=next(d for d in cat.dishes.values()
                   if re.search(r" dosa\s*\(",d.name,re.I))
    plural=re.sub(r" dosa(?=\s*\()", " dosas",candidate.name,flags=re.I)
    filters,_=agent.parse_filters(f"Order two {plural} under ₹500",profile)
    assert filters["query"]==agent.normalize(candidate.name)
    assert agent.requested_quantity(agent.normalize(f"Order two {plural} under ₹500"))==2
