from decimal import Decimal
import pytest
from twiggy.policy import DishPolicy, violations, budget_allowed, allergen_matches

D = Decimal

def dish(diet="veg",jain=False,allergens=(),available=True):
    return DishPolicy(diet,jain,allergens,available,D("199"))

@pytest.mark.parametrize("profile,diet,jain,allowed",[
    ("veg","veg",False,True),("veg","eggetarian",False,False),
    ("veg","nonveg",False,False),("jain","veg",False,False),
    ("jain","veg",True,True),("jain","nonveg",True,False),
    ("eggetarian","eggetarian",False,True),("eggetarian","nonveg",False,False),
    ("nonveg","nonveg",False,True),("nonveg",None,False,False),
])
def test_diet_matrix(profile,diet,jain,allowed):
    assert ("DIET_VIOLATION" not in violations(profile,[],dish(diet,jain))) == allowed

def test_allergen_aliases_and_missing_catalogue_metadata():
    assert allergen_matches(["groundnuts"],["Peanut"])
    assert allergen_matches(["peanut"],["nuts"])
    assert allergen_matches(["dairy"],["milk"])
    assert "UNKNOWN_ALLERGENS" in violations("veg",["peanuts"],dish(allergens=None))
    assert not violations("veg",["peanuts"],dish(allergens=[]))

def test_price_cap_cannot_be_relaxed_by_model():
    assert budget_allowed(D("300"),D("500"),D("300"))
    assert not budget_allowed(D("301"),D("500"),D("300"))
    assert not budget_allowed(D("501"),D("500"),D("1000"))
    assert not budget_allowed(D("1"),D("NaN"))

def test_closed_item():
    assert "DISH_UNAVAILABLE" in violations("veg",[],dish(available=False))
