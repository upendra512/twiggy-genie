from datetime import datetime,timezone
import pytest
from twiggy.contextual import meal_period,context_request,weather_kind,contextual_rank
from twiggy.agent import ChatState,Turn,contextual

def test_meal_period_uses_indian_time():
    assert meal_period(datetime(2026,12,22,2,0,tzinfo=timezone.utc))=="breakfast"
    assert meal_period(datetime(2026,12,22,7,0,tzinfo=timezone.utc))=="lunch"
    assert meal_period(datetime(2026,12,22,11,0,tzinfo=timezone.utc))=="snack"
    assert meal_period(datetime(2026,12,22,14,0,tzinfo=timezone.utc))=="dinner"
    assert meal_period(datetime(2026,12,22,19,0,tzinfo=timezone.utc))=="late-night"
    assert context_request("What should I eat now?")=="now"
    assert context_request("Suggest breakfast under ₹200")=="breakfast"
    assert context_request("Suggest food for the weather")=="weather"
    assert context_request("Order chicken biryani for two") is None
    assert weather_kind(32,0)=="hot"
    assert weather_kind(13,0)=="cold"
    assert weather_kind(32,65)=="rainy"

def dish(id,name,rating=4.4,price=100):
    return {"id":id,"name":name,"price":price,"rating":rating,"eta_minutes":20}

def test_rank_prioritizes_the_context_and_deduplicates():
    dishes=[dish("a","Paneer tikka",4.9),dish("b","Idli"),dish("c","Idli",4.2),dish("d","Soup")]
    assert [d["id"] for d in contextual_rank(dishes,"breakfast")][:1]==["b"]
    assert [d["id"] for d in contextual_rank(dishes,"dinner",{"kind":"rainy"})][:1]==["d"]
    assert len(contextual_rank(dishes,"breakfast"))==3

@pytest.mark.asyncio
async def test_contextual_suggestions_do_not_mutate_and_keep_budget():
    class Remote:
        def __init__(self):self.calls=[]
        async def call(self,name,args):
            self.calls.append(name)
            if name=="view_cart":return {"items":[],"budget":300,"total":100}
            assert name=="search_restaurants"
            assert args["max_price"]==200
            assert args["diet"]=="veg"
            assert args["exclude_allergens"]==["peanut"]
            return {"restaurants":[{"matching_dishes":[dish("m","Idli"),dish("p","Dosa",price=150)]}]}
    remote=Remote()
    state=ChatState()
    turn=Turn(state,remote,lambda e:None)
    text=await contextual(turn,"Suggest breakfast, vegetarian, no peanuts under 300",{"budget":500,"city":"Delhi"},"breakfast")
    assert "Nothing has been added" in text
    assert remote.calls==["view_cart","search_restaurants"]
    assert len(state.suggestions)==2
    assert all(s["budget"]==300 and s["exclude_allergens"]==["peanut"] for s in state.suggestions)

def test_hinglish_guardrail_parsing():
    from twiggy.agent import parse_filters
    filters,budget=parse_filters("Mujhe teekha veg khana chahiye 300 ke andar, bina moongphali",{"budget":500})
    assert budget==300
    assert filters["diet"]=="veg"
    assert filters["min_spice_level"]==3
    assert filters["exclude_allergens"]==["peanut"]
    filters,_=parse_filters("mujhe paneer chahiye, kam teekha, peanut nahi",{"budget":500})
    assert filters["max_spice_level"]==2
    assert filters["exclude_allergens"]==["peanut"]
    filters,_=parse_filters("suggest a veg meal, no nuts",{"budget":500})
    assert filters["exclude_allergens"]==["nuts"]

def test_eta_is_not_a_money_amount_and_decimal_budget_is_preserved():
    from twiggy.agent import parse_filters,explicit_budget_amount
    filters,budget=parse_filters("Order spicy food within 30 minutes, under ₹299.50, no peanuts",{"budget":500})
    assert budget==299.50 and filters["max_eta_minutes"]==30
    assert filters["exclude_allergens"]==["peanut"]
    filters,budget=parse_filters("Show vegetarian options within 25 mins",{"budget":500})
    assert budget==500 and filters["max_eta_minutes"]==25
    assert explicit_budget_amount("within 25 minutes")==None
    assert explicit_budget_amount("under INR 2,000, please")==2000
    assert explicit_budget_amount("under ₹300, ideally less than 250")==250
    filters,budget=parse_filters("Find paneer rated above 4.5, no fish or tree nuts",{"budget":500})
    assert filters["min_rating"]==4.5 and filters["query"]=="paneer"
    assert set(filters["exclude_allergens"])=={"fish","tree_nut"}

@pytest.mark.asyncio
async def test_weather_success_is_coalesced_and_only_coarse_city_coordinates_are_sent(monkeypatch):
    import asyncio
    from twiggy import contextual as module
    # Import the module rather than the agent's identically named function.
    monkeypatch.setattr(module,"CACHE",{})
    monkeypatch.setattr(module,"CACHE_LOCKS",{})
    monkeypatch.setattr(module,"MET_CACHE",{})
    requests=[]
    class Reply:
        def raise_for_status(self): pass
        def json(self): return {"current":{"temperature_2m":32.1,"weather_code":65}}
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def get(self,url,params):
            requests.append((url,params))
            await asyncio.sleep(0.01)
            return Reply()
    monkeypatch.setattr(module.httpx,"AsyncClient",lambda **kw:Client())
    results=await asyncio.gather(*[module.city_weather("Delhi",(28.61234,77.20123)) for _ in range(6)])
    assert results==[{"temperature":32,"kind":"rainy","source":"Open-Meteo"}]*6
    assert len(requests)==1
    assert requests[0][1]=={"latitude":28.61,"longitude":77.2,"current":"temperature_2m,weather_code"}
    assert await module.city_weather("delhi",(28.61234,77.20123))==results[0]
    assert len(requests)==1
    assert module.weather_kind(3,73)=="cold"

@pytest.mark.asyncio
async def test_weather_failure_is_cached_and_suggestions_disclose_fallback(monkeypatch):
    import httpx
    from twiggy import contextual as module, agent
    monkeypatch.setattr(module,"CACHE",{})
    monkeypatch.setattr(module,"CACHE_LOCKS",{})
    monkeypatch.setattr(module,"MET_CACHE",{})
    calls=[]
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def get(self,*args,**kwargs):
            calls.append(1)
            raise httpx.ConnectTimeout("temporary outage")
    monkeypatch.setattr(module.httpx,"AsyncClient",lambda **kw:Client())
    assert await module.city_weather("Delhi",(28.61,77.2)) is None
    assert await module.city_weather("Delhi",(28.61,77.2)) is None
    assert len(calls)==2
    class Catalogue:
        city_centers={"delhi":(28.61,77.2)}
        def named_dish(self,text):
            assert "weather" in text
            return None
    monkeypatch.setattr(agent,"get_catalog",lambda:Catalogue())
    class Remote:
        async def call(self,name,args):
            if name=="view_cart":return {"items":[],"budget":300,"total":0}
            assert name=="search_restaurants"
            return {"restaurants":[{"matching_dishes":[dish("m","Idli")]}]}
    turn=Turn(ChatState(),Remote(),lambda _:None)
    text=await agent.contextual(turn,"Suggest food for the weather",{"budget":300,"city":"Delhi"},"weather")
    assert "weather unavailable" in text and "Nothing has been added" in text
    assert len(turn.state.suggestions)==1 and len(calls)==2

@pytest.mark.parametrize("utterance,expected,query",[
    ("Order gluten-free dosa without peanuts",{"gluten","peanut"},"dosa"),
    ("Fish curry, no peanuts",{"peanut"},"fish curry"),
    ("I'm allergic to cashews and shellfish, order paneer",{"tree_nut","shellfish"},"paneer"),
    ("Order egg-free dosa, avoid whey or sesame",{"egg","dairy","sesame"},"dosa"),
    ("Mujhe paneer chahiye, peanut nahi",{"peanut"},"paneer"),
])
def test_local_allergy_clauses_and_exact_dish_identity(utterance,expected,query):
    from twiggy.agent import parse_filters
    filters,_=parse_filters(utterance,{"budget":500})
    assert set(filters["exclude_allergens"])==expected
    assert filters["query"]==query

def test_quantity_and_budget_phrasing():
    from twiggy.agent import requested_quantity,explicit_budget_amount,invalid_budget
    assert requested_quantity("3 momos under 500")==3
    assert requested_quantity("order chicken biryani for two")==2
    assert requested_quantity("food for 30 minutes") is None
    assert explicit_budget_amount("no more than 275")==275
    assert invalid_budget("order dosa under ₹0")
    assert invalid_budget("order dosa under ₹-50")

@pytest.mark.asyncio
async def test_weather_secondary_honors_expiry_and_conditional_cache(monkeypatch):
    import httpx
    from email.utils import format_datetime
    from datetime import timedelta
    from twiggy import contextual as module
    monkeypatch.setattr(module,"CACHE",{})
    monkeypatch.setattr(module,"CACHE_LOCKS",{})
    monkeypatch.setattr(module,"MET_CACHE",{})
    calls=[]
    expiry=format_datetime(datetime.now(timezone.utc)+timedelta(hours=1))
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self,*args): pass
        async def get(self,url,params,headers=None):
            calls.append((url,params,headers))
            if "open-meteo.com" in url:
                raise httpx.ConnectTimeout("primary unavailable")
            request=httpx.Request("GET",url)
            if headers.get("If-Modified-Since"):
                return httpx.Response(304,request=request,headers={"Expires":expiry})
            return httpx.Response(200,request=request,headers={"Expires":expiry,"Last-Modified":expiry},
                json={"properties":{"timeseries":[{"data":{"instant":{"details":{"air_temperature":24}},
                      "next_1_hours":{"summary":{"symbol_code":"rain"}}}}]}})
    monkeypatch.setattr(module.httpx,"AsyncClient",lambda **kw:Client())
    expected={"temperature":24,"kind":"rainy","source":"MET Norway"}
    assert await module.city_weather("Delhi",(28.612345,77.20123))==expected
    assert len(calls)==2 and calls[1][1]=={"lat":28.61,"lon":77.2}
    assert "github.com/upendra512/twiggy-genie" in calls[1][2]["User-Agent"]
    assert module.MET_CACHE["delhi"][0]-module.time.monotonic()>3500
    module.CACHE.clear()
    assert await module.city_weather("Delhi",(28.61,77.2))==expected
    assert len(calls)==3  # no repeat MET request before Expires
    module.CACHE.clear()
    old=module.MET_CACHE["delhi"]
    module.MET_CACHE["delhi"]=(0,*old[1:])
    assert await module.city_weather("Delhi",(28.61,77.2))==expected
    assert len(calls)==5 and calls[-1][2]["If-Modified-Since"]==expiry

@pytest.mark.asyncio
async def test_malformed_forecast_never_becomes_a_weather_fact(monkeypatch):
    import httpx
    from twiggy import contextual as module
    monkeypatch.setattr(module,"CACHE",{})
    monkeypatch.setattr(module,"CACHE_LOCKS",{})
    monkeypatch.setattr(module,"MET_CACHE",{})
    class Client:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def get(self,url,**kwargs):
            return httpx.Response(200,request=httpx.Request("GET",url),
                json={"current":{"temperature_2m":"NaN","weather_code":0},"properties":{"timeseries":[]}})
    monkeypatch.setattr(module.httpx,"AsyncClient",lambda **kw:Client())
    assert await module.city_weather("Delhi",(28.61,77.2)) is None
