"""Describe real catalogue availability without modifying it."""
from collections import defaultdict
from twiggy.catalog import get_catalog
from twiggy.policy import allergen_matches
cat=get_catalog()
for city in sorted(cat.city_centers):
    restaurants=[r for r in cat.restaurants.values() if r.city.casefold()==city]
    opened=[r for r in restaurants if r.is_open]
    print("CITY",city,"open",len(opened),"total",len(restaurants))
    print(" restaurants:",[(r.name,r.cuisine,r.is_open) for r in restaurants])
    inventory=defaultdict(list)
    for r in opened:
        for d in cat.menus[r.id]:
            base=d.name.split(" (",1)[0]
            inventory[base].append(d)
    print(" dish ranges:",[(name,min(d.price for d in ds),max(d.price for d in ds)) for name,ds in sorted(inventory.items())])
    dessert_safe=[d for name,ds in inventory.items() for d in ds
                  if cat.restaurants[d.restaurant_id].cuisine=="Desserts" and d.veg_type=="veg"
                  and not allergen_matches(["tree_nut"],d.allergens or [])]
    print(" tree-nut-free vegetarian dessert range:",
          min((d.price for d in dessert_safe),default=None),max((d.price for d in dessert_safe),default=None))
