"""Contextual suggestions from real catalogue names; weather is optional and coarse."""
from __future__ import annotations
import time
import asyncio
import re
import math
from datetime import datetime,timezone,timedelta
import httpx
from twiggy.policy import normalize

IST=timezone(timedelta(hours=5,minutes=30))
CATEGORIES={
    "breakfast":("idli","dosa","uttapam","poha","upma","paratha","sandwich","vada"),
    "lunch":("thali","biryani","rice","dal","paneer","roti","noodles","chicken"),
    "snack":("samosa","chaat","roll","momos","puri","pakora","sandwich","vada"),
    "dinner":("thali","biryani","rice","dal","paneer","roti","soup","chicken"),
    "late-night":("soup","sandwich","roll","momos","salad","dosa"),
}
WEATHER_TERMS={
    "hot":("salad","juice","lassi","curd","raita","ice cream","shake"),
    "rainy":("soup","pakora","samosa","tea","momos"),
    "cold":("soup","dal","khichdi","tikka","tea"),
    "mild":(),
}
CACHE={}
CACHE_LOCKS={}
def meal_period(now=None):
    hour=(now or datetime.now(timezone.utc)).astimezone(IST).hour
    if 5<=hour<11:return "breakfast"
    if 11<=hour<15:return "lunch"
    if 15<=hour<18:return "snack"
    if 18<=hour<23:return "dinner"
    return "late-night"

def context_request(text):
    q=normalize(text)
    if not re.search(r"\b(?:suggest|recommend|what should i eat|what to eat|ideas|options)\b",q):
        return None
    if re.search(r"\b(?:weather|rainy|temperature)\b",q):
        return "weather"
    for term in CATEGORIES:
        if re.search(r"\b"+re.escape(term.replace("-"," "))+r"s?\b",q):
            return term
    if re.search(r"\b(?:right now|now|this time|time of day)\b",q):
        return "now"
    return None

def weather_kind(temperature,code):
    if 51<=code<=67 or 80<=code<=82 or 95<=code<=99:return "rainy"
    if 71<=code<=77 or code in {85,86}:return "cold"
    if temperature>=30:return "hot"
    if temperature<=18:return "cold"
    return "mild"

async def city_weather(city,center):
    """Cache success and failure per catalog city to limit free API requests.

    Only the public catalog city centroid is shared, never a user's address.
    """
    if not center:return None
    key=normalize(city)
    lock=CACHE_LOCKS.setdefault(key,asyncio.Lock())
    async with lock:
        # Concurrent requests from the same service city share one forecast
        # request instead of each consuming the free endpoint's allowance.
        cached=CACHE.get(key)
        if cached and cached[0]>time.monotonic():return cached[1]
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                response=await client.get("https://api.open-meteo.com/v1/forecast",
                 params={"latitude":round(center[0],2),"longitude":round(center[1],2),
                         "current":"temperature_2m,weather_code"})
                response.raise_for_status()
                cur=response.json()["current"]
                temp=float(cur["temperature_2m"])
                code=int(cur["weather_code"])
                if not math.isfinite(temp):raise ValueError("invalid temperature")
                value={"temperature":round(temp),"kind":weather_kind(temp,code)}
        except (httpx.HTTPError,ValueError,TypeError,KeyError,OverflowError):
            value=None
        CACHE[key]=(time.monotonic()+(900 if value else 180),value)
        return value

def contextual_rank(dishes,period,weather=None):
    terms=CATEGORIES.get(period,())
    weather_terms=WEATHER_TERMS.get((weather or {}).get("kind"),())
    def score(d):
        name=normalize(d["name"])
        return (-(2*sum(term in name for term in weather_terms)+sum(term in name for term in terms)),
                -d["rating"],d["eta_minutes"],d["price"],d["id"])
    # Deduplicate names to make options meaningfully different.
    ranked=[]
    seen=set()
    for d in sorted(dishes,key=score):
        name=normalize(d["name"])
        if name not in seen:
            seen.add(name)
            ranked.append(d)
    return ranked
