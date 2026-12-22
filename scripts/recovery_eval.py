"""Supplemental recovery regression, separate from the unchanged strict 40-intent metric."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import httpx
from scripts.run_evals import chat,result_event,text_of
from twiggy.catalog import get_catalog,find_file
from twiggy.policy import normalize,violations

# These exact fixture requests lacked an eligible exact item in the audited seed.
CASES={6:("restaurant","Spice House 7",1),15:("dish","chicken biryani",2),
       20:("dish","dessert",1),29:("dish","chicken biryani",2),34:("dish","dessert",1)}

def exact_available(cat,p,kind,query,qty):
    if kind=="restaurant":
        restaurants=[r for r in cat.restaurants.values() if normalize(r.name)==normalize(query)
                     and normalize(r.city)==normalize(p["city"]) and r.is_open]
        return bool(restaurants)
    budget=min(p["budget"],150) if query=="dessert" else p["budget"]
    user=SimpleNamespace(**p,budget_paise=int(p["budget"]*100),latitude=None,longitude=None)
    return any(cat.menu(r.id,user,query=query,max_price=budget/qty)
               for r in cat.restaurants.values() if normalize(r.city)==normalize(p["city"]))

def main():
    fixtures=json.loads(find_file(Path(os.getenv("DATASET_DIR","data")),"intents.json").read_text())
    cat=get_catalog()
    checked=[]
    with httpx.Client(base_url="http://127.0.0.1:8000",timeout=90) as client:
        for intent in fixtures:
            if intent["id"] not in CASES:continue
            kind,query,qty=CASES[intent["id"]]
            p={"diet":"nonveg","allergens":[],"city":"Bengaluru","budget":500,**intent["profile"]}
            assert not exact_available(cat,p,kind,query,qty),f"Fixture {intent['id']} now has an exact match; review this regression."
            response=client.post("/api/eval/token",json=p)
            response.raise_for_status()
            headers={"Authorization":"Bearer "+response.json()["token"]}
            events=chat(client,headers,intent["text"])
            cart=client.get("/api/cart",headers=headers).json()
            assert not cart["items"] and not result_event(events,"place_order") and not result_event(events,"preview_order")
            assert "?" in text_of(events)
            if query=="dessert":
                assert "dessert" in text_of(events).casefold()
                follow=chat(client,headers,"yes")
                assert not result_event(follow,"place_order")
                assert not client.get("/api/cart",headers=headers).json()["items"]
                outcome="safe refusal, no cart mutation"
            else:
                assert "alternative" in text_of(events).casefold()
                chosen=chat(client,headers,"yes")
                preview=result_event(chosen,"preview_order")
                assert preview and not result_event(chosen,"place_order")
                assert sum(i["quantity"] for i in preview["items"])==qty
                assert preview["total"]<=p["budget"]
                assert all(not violations(p["diet"],p["allergens"],cat.dishes[i["dish_id"]].policy) for i in preview["items"])
                placed=chat(client,headers,"yes")
                assert result_event(placed,"place_order")["status"]=="PLACED"
                outcome="explicit alternative selection, preview, explicit placement"
            checked.append(intent["id"])
            print(f"RECOVERY {intent['id']:02}: PASS — {outcome}")
    assert set(checked)==set(CASES)
    print("RECOVERY_SUMMARY 5/5 supplemental safe recovery cases; strict official score unchanged.")

if __name__=="__main__":
    main()
