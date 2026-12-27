"""Immutable catalogue seeded directly from the organiser's exact JSON schema."""
from __future__ import annotations

import json
import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Iterable
from twiggy.policy import DishPolicy, normalize, violations

DESSERT_TERMS=("dessert","gulab jamun","rasmalai","kheer","jalebi","ice cream","kulfi","cake","cheesecake","cupcake","brownie","halwa","mousse","pudding","sweet","rabri")

def name_matches(name: str, query: str) -> bool:
    """Match whole tokens, allowing ordinary singular/plural dish names."""
    words=set(normalize(name).split())
    for term in normalize(query).split():
        variants={term,term+"s",term+"es"}
        if term.endswith("s") and len(term)>3:
            variants.add(term[:-1])
        if term.endswith("es") and len(term)>4:
            variants.add(term[:-2])
        if not words.intersection(variants):
            return False
    return True

def dessert_matches(name: str,cuisine: str) -> bool:
    return cuisine=="Desserts" or any(name_matches(name,term) for term in DESSERT_TERMS)

def diet_from_dataset(value: str) -> str | None:
    return {
        "veg":"veg","vegetarian":"veg","jain":"jain",
        "egg":"eggetarian","eggetarian":"eggetarian","eggitarian":"eggetarian",
        "nonveg":"nonveg","non veg":"nonveg","non vegetarian":"nonveg",
    }.get(normalize(value))

@dataclass(frozen=True)
class Restaurant:
    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    is_open: bool
    open_hours: str
    price_band: int

@dataclass(frozen=True)
class Dish:
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str,...] | None
    price: int
    prep_minutes: int
    rating: float

    @property
    def policy(self) -> DishPolicy:
        return DishPolicy(diet_from_dataset(self.veg_type),self.jain_friendly,self.allergens,True,Decimal(self.price))

def distance_km(lat1: float,lng1: float,lat2: float,lng2: float) -> float:
    lat1,lat2 = math.radians(lat1),math.radians(lat2)
    delta_lat=lat2-lat1
    delta_lng=math.radians(lng2-lng1)
    a=math.sin(delta_lat/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin(delta_lng/2)**2
    return 6371*2*math.asin(math.sqrt(min(1,max(0,a))))

def find_file(root: Path,name: str) -> Path:
    paths=sorted(root.rglob(name))
    if len(paths)!=1:
        raise RuntimeError(f"Expected exactly one {name} under {root}; run scripts/fetch_dataset.py")
    return paths[0]

class Catalog:
    def __init__(self, restaurants: list[Restaurant], dishes: list[Dish]):
        self.restaurants={r.id:r for r in restaurants}
        self.dishes={d.id:d for d in dishes}
        if len(self.restaurants)!=len(restaurants) or len(self.dishes)!=len(dishes):
            raise ValueError("Duplicate catalogue identifiers")
        # Index the actual seed names once, including their un-sized names.
        # Scan all cities so a named dish unavailable in the current city
        # remains an exact request rather than becoming a generic substitute.
        self.dish_names=set()
        aliases=defaultdict(set)
        for dish in dishes:
            full=normalize(dish.name)
            base=normalize(re.sub(r"\s*\([^()]*\)\s*$","",dish.name))
            self.dish_names.update(n for n in (full,base) if n)
            if base:
                last=base.split()[-1]
                if not last.endswith("s"):
                    plural=base+("es" if last.endswith(("ch","sh","x","z")) else "s")
                    aliases[plural].add(base)
                    if full.startswith(base+" "):
                        aliases[plural+full[len(base):]].add(full)
        # Only unambiguous aliases from actual seed names; literal names win.
        self.dish_aliases={alias:next(iter(names)) for alias,names in aliases.items()
                           if len(names)==1 and alias not in self.dish_names}
        self.max_dish_words=max((len(n.split()) for n in self.dish_names | self.dish_aliases.keys()),default=0)
        self.menus=defaultdict(list)
        for dish in dishes:
            if dish.restaurant_id not in self.restaurants:
                raise ValueError("Unknown restaurant for dish")
            self.menus[dish.restaurant_id].append(dish)
        cities=defaultdict(list)
        for r in restaurants:
            cities[normalize(r.city)].append(r)
        self.city_centers={
            k:(sum(r.lat for r in rows)/len(rows),sum(r.lng for r in rows)/len(rows))
            for k,rows in cities.items()
        }

    def named_dish(self,text: str) -> str|None:
        """Return the longest contiguous name actually present in the seed."""
        words=normalize(text).split()
        for length in range(min(len(words),self.max_dish_words),0,-1):
            for start in range(len(words)-length+1):
                phrase=" ".join(words[start:start+length])
                if phrase in self.dish_names:
                    return phrase
                if phrase in self.dish_aliases:
                    return self.dish_aliases[phrase]
        return None

    @classmethod
    def load(cls,root: Path):
        restaurants=[]
        for row in json.loads(find_file(root,"restaurants.json").read_text(encoding="utf-8-sig")):
            # Descriptions are deliberately excluded at ingestion. They can contain prompt injections.
            restaurants.append(Restaurant(**{k:row[k] for k in Restaurant.__dataclass_fields__}))
        dishes=[]
        for row in json.loads(find_file(root,"dishes.json").read_text(encoding="utf-8-sig")):
            safe={k:row[k] for k in Dish.__dataclass_fields__}
            safe["allergens"]=tuple(safe["allergens"]) if isinstance(safe["allergens"],list) else None
            dishes.append(Dish(**safe))
        return cls(restaurants,dishes)

    def eta(self,dish: Dish,city: str,latitude: float | None=None,longitude: float | None=None) -> int:
        r=self.restaurants[dish.restaurant_id]
        center=self.city_centers[normalize(city)]
        lat,lng=(latitude,longitude) if latitude is not None and longitude is not None else center
        # Fixed simulated handling time plus route distance at average 25 km/h.
        return dish.prep_minutes+5+math.ceil(distance_km(lat,lng,r.lat,r.lng)*60/25)

    def dish_view(self,dish: Dish,user) -> dict:
        return {
            "id":dish.id,"dish_id":dish.id,"restaurant_id":dish.restaurant_id,
            "name":dish.name,"veg_type":dish.veg_type,"jain_friendly":dish.jain_friendly,
            "spice_level":dish.spice_level,"allergens":list(dish.allergens) if dish.allergens is not None else None,
            "price":dish.price,"prep_minutes":dish.prep_minutes,"rating":dish.rating,
            "eta_minutes":self.eta(dish,user.city,user.latitude,user.longitude),
        }

    def restaurant_view(self,r: Restaurant) -> dict:
        return {"id":r.id,"restaurant_id":r.id,"name":r.name,"city":r.city,
                "cuisine":r.cuisine,"rating":r.rating,"is_open":r.is_open,
                "price_band":r.price_band,"open_hours":r.open_hours}

    def eligible(self,dish: Dish,user,exclude_allergens: Iterable[str]=(),diet: str | None=None):
        r=self.restaurants[dish.restaurant_id]
        if normalize(r.city)!=normalize(user.city) or not r.is_open:
            return False
        if violations(user.diet,tuple(user.allergens)+tuple(exclude_allergens),dish.policy):
            return False
        if diet is not None and violations(diet,(),dish.policy):
            return False
        return True

    def menu(self,restaurant_id: str,user,*,query: str="",diet: str | None=None,
             max_price: float | None=None,min_rating: float=0,max_eta_minutes: int | None=None,
             min_spice_level: int=0,max_spice_level: int=5,exclude_allergens: list[str] | None=None):
        r=self.restaurants.get(restaurant_id)
        if r is None or normalize(r.city)!=normalize(user.city):
            return []
        max_price=min(user.budget_paise/100,max_price) if max_price is not None else user.budget_paise/100
        result=[]
        search=normalize(query)
        for d in self.menus[restaurant_id]:
            if not self.eligible(d,user,exclude_allergens or [],diet):
                continue
            if d.price>max_price or d.rating<min_rating or not min_spice_level<=d.spice_level<=max_spice_level:
                continue
            if search=="dessert":
                if not dessert_matches(d.name,r.cuisine):
                    continue
            elif search and not any(name_matches(field,search) for field in (d.name,r.name,r.cuisine)):
                continue
            view=self.dish_view(d,user)
            if max_eta_minutes is not None and view["eta_minutes"]>max_eta_minutes:
                continue
            result.append(view)
        return sorted(result,key=lambda d:(bool(search) and search!="dessert" and not name_matches(d["name"],search),-d["rating"],d["eta_minutes"],d["price"],d["id"]))

    def search(self,user,*,query: str="",cuisine: str="",city: str | None=None,diet: str | None=None,
               max_price: float | None=None,min_rating: float=0,max_eta_minutes: int | None=None,
               min_spice_level: int=0,max_spice_level: int=5,exclude_allergens: list[str] | None=None,
               limit: int=10):
        if city and normalize(city)!=normalize(user.city):
            return []
        result=[]
        for r in self.restaurants.values():
            if normalize(r.city)!=normalize(user.city) or not r.is_open or r.rating<min_rating:
                continue
            if cuisine and normalize(cuisine) not in normalize(r.cuisine):
                continue
            menu=self.menu(r.id,user,query=query,diet=diet,max_price=max_price,
                           max_eta_minutes=max_eta_minutes,min_spice_level=min_spice_level,
                           max_spice_level=max_spice_level,exclude_allergens=exclude_allergens)
            if menu:
                result.append({**self.restaurant_view(r),"min_price":min(d["price"] for d in menu),
                               "eta_minutes":min(d["eta_minutes"] for d in menu),
                               "matching_dishes":menu[:5]})
        return sorted(result,key=lambda r:(-r["rating"],r["eta_minutes"],r["min_price"],r["id"]))[:limit]

@lru_cache(maxsize=1)
def get_catalog() -> Catalog:
    return Catalog.load(Path(os.getenv("DATASET_DIR","data")))
