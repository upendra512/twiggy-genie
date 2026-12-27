"""Contextual suggestions from real catalogue names; weather is optional and coarse."""
from __future__ import annotations
import time
import asyncio
import re
import math
import logging
from email.utils import parsedate_to_datetime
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
MET_CACHE={}
LOGGER=logging.getLogger(__name__)
MET_URL="https://api.met.no/weatherapi/locationforecast/2.0/compact"
MET_AGENT="TwiggyGenie/1.0 https://github.com/upendra512/twiggy-genie"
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

def valid_temperature(value):
    temp=float(value)
    if not math.isfinite(temp) or not -80<=temp<=65:
        raise ValueError("invalid temperature")
    return temp

def met_expiry(headers):
    try:
        return max(900,(parsedate_to_datetime(headers["Expires"])-datetime.now(timezone.utc)).total_seconds())
    except (KeyError,TypeError,ValueError,OverflowError):
        return 900

async def open_meteo(client,center):
    response=await client.get("https://api.open-meteo.com/v1/forecast",
        params={"latitude":round(center[0],2),"longitude":round(center[1],2),
                "current":"temperature_2m,weather_code"})
    response.raise_for_status()
    cur=response.json()["current"]
    temp=valid_temperature(cur["temperature_2m"])
    code=int(cur["weather_code"])
    if code not in {0,1,2,3,45,48,51,53,55,56,57,61,63,65,66,67,71,73,75,77,80,81,82,85,86,95,96,99}:
        raise ValueError("invalid weather code")
    return {"temperature":round(temp),"kind":weather_kind(temp,code),"source":"Open-Meteo"}

async def met_norway(client,key,center):
    previous=MET_CACHE.get(key)
    if previous and previous[0]>time.monotonic():
        return previous[2],previous[0]-time.monotonic()
    headers={"User-Agent":MET_AGENT}
    if previous and previous[1]:
        headers["If-Modified-Since"]=previous[1]
    response=await client.get(MET_URL,params={"lat":round(center[0],2),"lon":round(center[1],2)},headers=headers)
    ttl=met_expiry(response.headers)
    if response.status_code==304 and previous:
        value=previous[2]
    else:
        response.raise_for_status()
        data=response.json()["properties"]["timeseries"][0]["data"]
        temp=valid_temperature(data["instant"]["details"]["air_temperature"])
        symbol=(data.get("next_1_hours") or data.get("next_6_hours") or {})["summary"]["symbol_code"]
        if not isinstance(symbol,str) or not symbol:
            raise ValueError("invalid weather symbol")
        kind=("rainy" if "rain" in symbol or "thunder" in symbol else
              "cold" if "snow" in symbol or "sleet" in symbol else weather_kind(temp,0))
        value={"temperature":round(temp),"kind":kind,"source":"MET Norway"}
    modified=response.headers.get("Last-Modified") or (previous[1] if previous else None)
    MET_CACHE[key]=(time.monotonic()+ttl,modified,value)
    return value,ttl

async def city_weather(city,center):
    """Two bounded, no-key forecasts; only public catalogue centroids are sent."""
    if not center:return None
    key=normalize(city)
    lock=CACHE_LOCKS.setdefault(key,asyncio.Lock())
    async with lock:
        cached=CACHE.get(key)
        if cached and cached[0]>time.monotonic():return cached[1]
        errors=(httpx.HTTPError,ValueError,TypeError,KeyError,IndexError,OverflowError,asyncio.TimeoutError)
        value=None
        ttl=180
        async with httpx.AsyncClient(timeout=3,follow_redirects=True) as client:
            try:
                value=await asyncio.wait_for(open_meteo(client,center),3)
                ttl=900
            except errors as exc:
                LOGGER.info("Open-Meteo forecast unavailable: %s",type(exc).__name__)
                try:
                    value,ttl=await asyncio.wait_for(met_norway(client,key,center),3)
                except errors as exc:
                    LOGGER.info("MET Norway forecast unavailable: %s",type(exc).__name__)
        CACHE[key]=(time.monotonic()+ttl,value)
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
