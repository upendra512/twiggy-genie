from types import SimpleNamespace
from pathlib import Path
import pytest
from twiggy.catalog import Catalog,get_catalog,diet_from_dataset,distance_km
from twiggy.policy import allergen_matches
from twiggy.catalog import find_file

@pytest.fixture
def official_catalog():
    if not Path("data").exists():
        pytest.skip("Run scripts/fetch_dataset.py to test official seed")
    return get_catalog()

def test_official_counts_and_diet_enums(official_catalog):
    cat=official_catalog
    assert len(cat.restaurants)==120
    assert len(cat.dishes)==3000
    assert len(cat.city_centers)==6
    assert all(diet_from_dataset(d.veg_type) for d in cat.dishes.values())

def test_catalogue_safe_filters(official_catalog):
    cat=official_catalog
    user=SimpleNamespace(city="Bengaluru",latitude=None,longitude=None,diet="veg",
                         allergens=["peanut"],budget_paise=50000)
    results=cat.search(user,max_price=300,min_spice_level=3,limit=30)
    assert results
    for r in results:
        assert r["is_open"]
        assert "description" not in r
        for d in r["matching_dishes"]:
            assert d["veg_type"]=="veg"
            assert d["price"]<=300
            assert d["spice_level"]>=3
            assert not allergen_matches(["peanut"],d["allergens"])
            assert d["eta_minutes"]>=d["prep_minutes"]

def test_distance():
    assert distance_km(12,77,12,77)==0
    assert 100<distance_km(12,77,13,77)<120
