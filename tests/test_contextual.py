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
