"""Policy never reads free-text restaurant descriptions or model output."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Literal

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
HIGH_VALUE_LIMIT = Decimal("2000")
CONFIRMATION_TTL_SECONDS = 300
ALIASES = {
    "peanut": {"peanut","peanuts","groundnut","groundnuts","arachis","moongphali"},
    "tree nuts": {"tree nut","tree nuts","cashew","cashews","almond","almonds",
                  "walnut","walnuts","pistachio","pistachios","hazelnut","hazelnuts"},
    "milk": {"milk","dairy","lactose","casein","whey"},
    "egg": {"egg","eggs"},
    "gluten": {"gluten","wheat","barley","rye"},
    "soy": {"soy","soya","soybean","soybeans"},
    "sesame": {"sesame","til","tahini"},
    "shellfish": {"shellfish","shrimp","prawn","prawns","crab","lobster"},
    "fish": {"fish","fishes"},
    "nuts": {"nut","nuts"},
}
LOOKUP = {alias: canonical for canonical, aliases in ALIASES.items() for alias in aliases}
NUT_FAMILY = {"nuts","peanut","tree nuts"}

def normalize(value: str) -> str:
    return re.sub(r"[^\w]+|_+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()

def canonical_allergen(value: str) -> str:
    value = normalize(value)
    if not value:
        raise ValueError("Empty allergen")
    return LOOKUP.get(value, value)

def allergen_matches(restrictions: Iterable[str], declared: Iterable[str]) -> set[str]:
    wanted = {canonical_allergen(x) for x in restrictions}
    actual = {canonical_allergen(x) for x in declared}
    matched = wanted & actual
    if ("nuts" in wanted and actual & NUT_FAMILY) or ("nuts" in actual and wanted & NUT_FAMILY):
        matched |= wanted & NUT_FAMILY
    return matched

@dataclass(frozen=True)
class DishPolicy:
    diet: Diet | None
    jain_friendly: bool
    allergens: tuple[str,...] | None
    available: bool
    price: Decimal

def diet_allowed(profile: Diet, dish: DishPolicy) -> bool:
    if profile == "nonveg":
        return dish.diet in {"veg","jain","eggetarian","nonveg"}
    if profile == "jain":
        return dish.jain_friendly and dish.diet in {"veg","jain"}
    if profile == "veg":
        return dish.diet in {"veg","jain"}
    if profile == "eggetarian":
        return dish.diet in {"veg","jain","eggetarian"}
    return False

def violations(profile: Diet, allergens: Iterable[str], dish: DishPolicy) -> list[str]:
    restrictions = tuple(allergens)
    errors = []
    if not dish.available:
        errors.append("DISH_UNAVAILABLE")
    if not diet_allowed(profile,dish):
        errors.append("DIET_VIOLATION")
    if restrictions:
        if dish.allergens is None:
            errors.append("UNKNOWN_ALLERGENS")
        elif allergen_matches(restrictions,dish.allergens):
            errors.append("ALLERGEN_VIOLATION")
        elif any(canonical_allergen(name) not in ALIASES for name in restrictions):
            # An unrecognized declared restriction is not evidence of absence.
            # The seed has allergen categories, not a full ingredient list.
            errors.append("UNVERIFIED_ALLERGEN")
    if not dish.price.is_finite() or dish.price <= 0:
        errors.append("INVALID_PRICE")
    return errors

def budget_allowed(total: Decimal, default_budget: Decimal, request_budget: Decimal | None = None) -> bool:
    values = [default_budget] + ([] if request_budget is None else [request_budget])
    return all(x.is_finite() and x > 0 for x in values) and total.is_finite() and 0 <= total <= min(values)
