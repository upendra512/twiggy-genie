"""Atomic commerce operations shared by REST, MCP, and production agent."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from decimal import Decimal
from sqlalchemy import select,func,delete
from twiggy.auth import Profile,digest
from twiggy.catalog import get_catalog
from twiggy.db import CartItem,Confirmation,Order,OrderItem,User,GroupInvite,CartPolicy,session
from twiggy.policy import CONFIRMATION_TTL_SECONDS,HIGH_VALUE_LIMIT,normalize,violations,canonical_allergen

class CommerceError(Exception):
    def __init__(self,code:str,message:str):
        super().__init__(message)
        self.code=code

def require_user(db,uid:str,lock:bool=False):
    stmt=select(User).where(User.id==uid)
    user=db.scalar(stmt.with_for_update() if lock else stmt)
    if user is None:
        raise CommerceError("UNAUTHORIZED","Unknown user")
    return user

def as_rupees(paise:int) -> float:
    return paise/100

def profile_view(uid:str):
    with session() as db:
        u=require_user(db,uid)
        return {"address":u.address,"city":u.city,"diet":u.diet,"allergens":u.allergens,
                "budget":as_rupees(u.budget_paise),"latitude":u.latitude,"longitude":u.longitude,
                "recent_dishes":_recent_dishes(db,u)}

def _recent_dishes(db,u):
    rows=db.execute(
        select(OrderItem.dish_id,func.sum(OrderItem.quantity).label("quantity"))
        .join(Order,OrderItem.order_id==Order.id)
        .where(Order.user_id==u.id,Order.status!="CANCELLED")
        .group_by(OrderItem.dish_id)
        .order_by(func.sum(OrderItem.quantity).desc(),func.max(Order.created_at).desc(),OrderItem.dish_id)
    ).all()
    # Memory is a recommendation, not an excuse to bypass today's policies.
    # Filter before limiting so an unavailable favourite doesn't hide others.
    cat=get_catalog()
    allergens,diet=_cart_constraints(db,u.id)
    eligible=[]
    for row in rows:
        dish=cat.dishes.get(row.dish_id)
        if dish is not None and dish.price*100<=_effective_budget(u) and cat.eligible(dish,u,allergens,diet):
            eligible.append({"dish_id":dish.id,"name":dish.name,"quantity":row.quantity})
            if len(eligible)==3:
                break
    return eligible

def update_profile(uid:str,profile:Profile):
    # Only an explicitly authenticated profile action may change saved policy.
    # Invalidating cart and approvals avoids cross-profile stale quotes.
    with session(write=True) as db:
        u=require_user(db,uid,True)
        for row in _cart_rows(db,uid):
            db.delete(row)
        _revoke_group(db,uid)
        _clear_cart_policy(db,uid)
        u.city=profile.city
        u.address=profile.address
        u.diet=profile.diet
        u.allergens=profile.allergens
        u.budget_paise=int(profile.budget*100)
        u.latitude=profile.latitude
        u.longitude=profile.longitude
        u.cart_budget_paise=None
        u.cart_revision+=1
    return profile_view(uid)

def search_restaurants(uid:str,**filters):
    with session() as db:
        u=require_user(db,uid)
        return {"restaurants":get_catalog().search(u,**_cart_filters(db,u,filters))}

def get_menu(uid:str,restaurant_id:str,**filters):
    with session() as db:
        u=require_user(db,uid)
        catalog=get_catalog()
        r=catalog.restaurants.get(restaurant_id)
        if r is None or normalize(r.city)!=normalize(u.city):
            raise CommerceError("NOT_FOUND","Restaurant not found in your city")
        return {"restaurant":catalog.restaurant_view(r),
                "dishes":catalog.menu(restaurant_id,u,**_cart_filters(db,u,filters))}

def _cart_rows(db,uid:str):
    return list(db.scalars(select(CartItem).where(CartItem.user_id==uid)).all())

def _effective_budget(u):
    return min(u.budget_paise,u.cart_budget_paise) if u.cart_budget_paise is not None else u.budget_paise

# All callers that persist or clear a cart policy hold the owning-user lock.
# Diet has a nested order in policy.diet_allowed: Jain ⊆ veg ⊆ egg ⊆ nonveg.
_DIET_RANK={"jain":0,"veg":1,"eggetarian":2,"nonveg":3}

def _cart_constraints(db,uid,exclude_allergens=(),diet=None):
    row=db.get(CartPolicy,uid)
    try:
        allergens=sorted({canonical_allergen(x) for x in [*(row.allergens if row else []),*(exclude_allergens or [])]})
    except ValueError as exc:
        raise CommerceError("INVALID_ALLERGEN","Allergen names must not be empty") from exc
    diets=[d for d in (row.diet if row else None,diet) if d is not None]
    return allergens,min(diets,key=_DIET_RANK.__getitem__) if diets else None

def _cart_filters(db,u,filters):
    result=dict(filters)
    result["exclude_allergens"],result["diet"]=_cart_constraints(db,u.id,result.get("exclude_allergens"),result.get("diet"))
    cap=as_rupees(_effective_budget(u))
    result["max_price"]=min(cap,result["max_price"]) if result.get("max_price") is not None else cap
    return result

def _save_cart_policy(db,uid,allergens,diet):
    row=db.get(CartPolicy,uid)
    if row is None:
        if not allergens and diet is None:
            return False
        db.add(CartPolicy(user_id=uid,allergens=allergens,diet=diet))
        return True
    if row.allergens==allergens and row.diet==diet:
        return False
    row.allergens=allergens
    row.diet=diet
    return True

def _clear_cart_policy(db,uid):
    row=db.get(CartPolicy,uid)
    if row is not None:
        db.delete(row)

def _snapshot(db,u):
    cat=get_catalog()
    items=[]
    total=0
    for row in sorted(_cart_rows(db,u.id),key=lambda row:row.dish_id):
        d=cat.dishes[row.dish_id]
        item={"dish_id":d.id,"id":d.id,"name":d.name,"restaurant_id":d.restaurant_id,
              "restaurant_name":cat.restaurants[d.restaurant_id].name,
              "quantity":row.quantity,"unit_price":d.price,"subtotal":d.price*row.quantity,
              "eta_minutes":cat.eta(d,u.city,u.latitude,u.longitude),
              "veg_type":d.veg_type,"allergens":list(d.allergens) if d.allergens is not None else None}
        total+=d.price*100*row.quantity
        items.append(item)
    return {"items":items,"total":as_rupees(total),"total_paise":total,
            "budget":as_rupees(_effective_budget(u)),"revision":u.cart_revision,
            "eta_minutes":max((i["eta_minutes"] for i in items),default=0)}

def _validate(u,quantities:dict[str,int],budget:int,exclude_allergens=(),diet=None):
    cat=get_catalog()
    amount=0
    for did,qty in quantities.items():
        d=cat.dishes.get(did)
        if d is None:
            raise CommerceError("DISH_NOT_FOUND","Dish not found")
        r=cat.restaurants[d.restaurant_id]
        if not r.is_open:
            raise CommerceError("RESTAURANT_CLOSED","Restaurant is closed")
        if normalize(r.city)!=normalize(u.city):
            raise CommerceError("WRONG_CITY","Restaurant is outside your city")
        errs=violations(u.diet,tuple(u.allergens)+tuple(exclude_allergens),d.policy)
        if diet is not None:
            errs+=violations(diet,(),d.policy)
        if errs:
            raise CommerceError(errs[0],"Dish violates a dietary, allergen, or availability restriction")
        if not 1<=qty<=50:
            raise CommerceError("INVALID_QUANTITY","Quantity must be between 1 and 50")
        amount+=d.price*100*qty
    if amount>budget:
        raise CommerceError("BUDGET_EXCEEDED","Cart would exceed the applicable budget")
    return amount

def add_to_cart(uid:str,dish_id:str,quantity:int=1,action:str="add",replace_dish_id:str|None=None,
                budget:float|None=None,exclude_allergens:list[str]|None=None,diet:str|None=None,
                expected_revision:int|None=None,additional_items:list[dict]|None=None):
    with session(write=True) as db:
        u=require_user(db,uid,True)
        return _edit_cart(db,u,dish_id,quantity,action,replace_dish_id,budget,exclude_allergens,diet,expected_revision,additional_items)

def _edit_cart(db,u,dish_id,quantity=1,action="add",replace_dish_id=None,budget=None,exclude_allergens=None,diet=None,
               expected_revision=None,additional_items=None):
    # Check under the same write lock as quantity/policy validation.
    if expected_revision is not None and expected_revision!=u.cart_revision:
        raise CommerceError("STALE_CART","Your cart changed since it was reviewed. Review the current cart and try again.")
    uid=u.id
    rows={row.dish_id:row for row in _cart_rows(db,uid)}
    quantities={k:row.quantity for k,row in rows.items()}
    if replace_dish_id is not None:
        if replace_dish_id not in quantities:
            raise CommerceError("NOT_IN_CART","Dish to replace is not in the cart")
        quantities.pop(replace_dish_id)
    if action=="add":
        quantities[dish_id]=quantities.get(dish_id,0)+quantity
    elif action=="set":
        if quantity==0:
            quantities.pop(dish_id,None)
        else:
            quantities[dish_id]=quantity
    elif action=="remove":
        quantities.pop(dish_id,None)
    else:
        raise CommerceError("INVALID_ACTION","Use add, set, or remove")
    if additional_items:
        if action!="add" or replace_dish_id is not None or len(additional_items)>4:
            raise CommerceError("INVALID_BATCH","A batch is an addition of at most five items, without replacement")
        for item in additional_items:
            did,qty=item["dish_id"],item["quantity"]
            if type(qty) is not int or not 1<=qty<=50:
                raise CommerceError("INVALID_QUANTITY","Quantity must be between 1 and 50")
            quantities[did]=quantities.get(did,0)+qty
    requested=int(Decimal(str(budget))*100) if budget is not None else None
    active_budget=_effective_budget(u)
    if requested is not None:
        active_budget=min(active_budget,requested)
    allergens,strict_diet=_cart_constraints(db,uid,exclude_allergens,diet)
    _validate(u,quantities,active_budget,allergens,strict_diet)
    for k,row in rows.items():
        if k not in quantities:
            db.delete(row)
        else:
            row.quantity=quantities[k]
    for k,qty in quantities.items():
        if k not in rows:
            db.add(CartItem(user_id=uid,dish_id=k,quantity=qty))
    if quantities:
        _save_cart_policy(db,uid,allergens,strict_diet)
        if requested is not None:
            u.cart_budget_paise=active_budget
    else:
        _clear_cart_policy(db,uid)
        u.cart_budget_paise=None
    u.cart_revision+=1
    db.flush()
    return _snapshot(db,u)

def view_cart(uid:str):
    with session() as db:
        return _snapshot(db,require_user(db,uid))

# Shared-link capability: only the owner can issue/revoke or check out. The
# token acts as a narrowly scoped guest credential, not an account bearer.
GROUP_TTL_SECONDS=7200

def _revoke_group(db,uid):
    db.execute(delete(GroupInvite).where(GroupInvite.owner_id==uid))

def create_group(uid):
    with session(write=True) as db:
        require_user(db,uid,True)
        _revoke_group(db,uid)
        token=secrets.token_urlsafe(32)
        expires=time.time()+GROUP_TTL_SECONDS
        db.add(GroupInvite(digest=digest(token),owner_id=uid,expires_at=expires))
        return {"invite":token,"expires_at":expires}

def revoke_group(uid):
    with session(write=True) as db:
        require_user(db,uid,True)
        _revoke_group(db,uid)
    return {"revoked":True}

def _group_owner(db,token,lock=False):
    if not token or len(token)!=43:
        raise CommerceError("INVALID_INVITE","Group link is invalid or expired")
    key=digest(token)
    invite=db.get(GroupInvite,key)
    if invite is None or invite.expires_at<=time.time():
        raise CommerceError("INVALID_INVITE","Group link is invalid or expired")
    u=require_user(db,invite.owner_id,lock)
    if lock:
        # All owner mutations acquire this same row lock, including revoke,
        # profile changes and place_order. Re-read after locking.
        db.expire(invite)
        fresh=db.scalar(select(GroupInvite).where(GroupInvite.digest==key).execution_options(populate_existing=True))
        if fresh is None or fresh.expires_at<=time.time():
            raise CommerceError("INVALID_INVITE","Group link is invalid or expired")
    return u

def group_cart(token):
    with session() as db:
        return _snapshot(db,_group_owner(db,token))

def group_search(token,query="",diet=None,exclude_allergens=None):
    with session() as db:
        u=_group_owner(db,token)
        cart=_snapshot(db,u)
        remaining=cart["budget"]-cart["total"]
        if remaining<=0:
            return {"restaurants":[]}
        return {"restaurants":get_catalog().search(u,**_cart_filters(db,u,{"query":query,"max_price":remaining,"limit":15,"diet":diet,"exclude_allergens":exclude_allergens}))}

def group_add(token,dish_id,quantity=1,diet=None,exclude_allergens=None):
    if not 1<=quantity<=10:
        raise CommerceError("INVALID_QUANTITY","Guest additions must contain 1 to 10 items")
    with session(write=True) as db:
        u=_group_owner(db,token,True)
        # Guest restrictions apply only to the requested dish. The host's
        # saved and cart-scoped restrictions still apply to the entire basket
        # in _edit_cart. Never persist a guest's private preferences.
        if diet is not None or exclude_allergens:
            dish=get_catalog().dishes.get(dish_id)
            if dish is None:
                raise CommerceError("DISH_NOT_FOUND","Dish not found")
            try:
                errors=violations(diet or "nonveg",exclude_allergens or (),dish.policy)
            except ValueError as exc:
                raise CommerceError("INVALID_ALLERGEN","Allergen names must not be empty") from exc
            if errors:
                raise CommerceError(errors[0],"Dish violates your selected restrictions")
        return _edit_cart(db,u,dish_id,quantity)

def _quote_hash(cart:dict) -> str:
    payload={"revision":cart["revision"],"total_paise":cart["total_paise"],
             "items":[[i["dish_id"],i["quantity"],i["unit_price"]] for i in cart["items"]]}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def _validate_confirmation(db,u,cart,confirmation_id):
    if not confirmation_id or len(confirmation_id)>128:
        raise CommerceError("INVALID_CONFIRMATION","A valid preview confirmation is required")
    conf=db.get(Confirmation,digest(confirmation_id))
    if (conf is None or conf.user_id!=u.id or conf.used or conf.expires_at<=time.time()
        or conf.revision!=u.cart_revision or conf.quote_hash!=_quote_hash(cart)
        or conf.total_paise!=cart["total_paise"]):
        raise CommerceError("INVALID_CONFIRMATION","Confirmation is expired, used, or does not match this cart")
    return conf

def preview_order(uid:str,high_value_ack:bool=False,previous_confirmation_id:str|None=None,
                  budget:float|None=None,exclude_allergens:list[str]|None=None,diet:str|None=None):
    with session(write=True) as db:
        u=require_user(db,uid,True)
        cart=_snapshot(db,u)
        if not cart["items"]:
            raise CommerceError("EMPTY_CART","Add dishes to the cart first")
        # A new chat constraint can be stricter than the saved profile even
        # when the cart was populated earlier. Validate at quote time too.
        cap=_effective_budget(u)
        if budget is not None:
            cap=min(cap,int(Decimal(str(budget))*100))
        allergens,strict_diet=_cart_constraints(db,uid,exclude_allergens,diet)
        _validate(u,{i["dish_id"]:i["quantity"] for i in cart["items"]},cap,allergens,strict_diet)
        high=cart["total_paise"]>int(HIGH_VALUE_LIMIT*100)
        if high and high_value_ack:
            if previous_confirmation_id is None:
                raise CommerceError("SECOND_CONFIRMATION_REQUIRED","Provide the previous high-value preview confirmation")
            previous=_validate_confirmation(db,u,cart,previous_confirmation_id)
            if previous.high_value_ack:
                raise CommerceError("INVALID_CONFIRMATION","Use the first high-value preview")
            previous.used=True
        # A successful preview can tighten the policy as well. Invalidate older
        # approvals when it changes, even if the item list is unchanged.
        changed=_save_cart_policy(db,uid,allergens,strict_diet)
        if cap<_effective_budget(u):
            u.cart_budget_paise=cap
            changed=True
        if changed:
            u.cart_revision+=1
            db.flush()
            cart=_snapshot(db,u)
        token=secrets.token_urlsafe(32)
        expires=time.time()+CONFIRMATION_TTL_SECONDS
        db.add(Confirmation(digest=digest(token),user_id=uid,revision=u.cart_revision,
                            quote_hash=_quote_hash(cart),total_paise=cart["total_paise"],expires_at=expires,
                            used=False,high_value_ack=not high or high_value_ack))
        return {**cart,"confirmation_id":token,"expires_at":expires,
                "requires_high_value_confirmation":high and not high_value_ack,
                "ready_to_place":not high or high_value_ack,
                "safety_checks":{"diet":min((u.diet,strict_diet or u.diet),key=_DIET_RANK.__getitem__),
                                 "allergens":sorted({canonical_allergen(x) for x in [*u.allergens,*allergens]}),
                                 "budget":as_rupees(cap),"revision":cart["revision"],
                                 "allergen_metadata_only":True}}

def place_order(uid:str,confirmation_id:str):
    with session(write=True) as db:
        u=require_user(db,uid,True)
        cart=_snapshot(db,u)
        conf=_validate_confirmation(db,u,cart,confirmation_id)
        if not cart["items"]:
            raise CommerceError("EMPTY_CART","Cart is empty")
        if cart["total_paise"]>int(HIGH_VALUE_LIMIT*100) and not conf.high_value_ack:
            raise CommerceError("SECOND_CONFIRMATION_REQUIRED","An additional high-value confirmation is required")
        allergens,strict_diet=_cart_constraints(db,uid)
        _validate(u,{i["dish_id"]:i["quantity"] for i in cart["items"]},_effective_budget(u),allergens,strict_diet)
        order=Order(id=str(uuid.uuid4()),user_id=uid,status="PLACED",total_paise=cart["total_paise"],
                    restaurant_ids=sorted({i["restaurant_id"] for i in cart["items"]}),
                    eta_minutes=cart["eta_minutes"],created_at=time.time())
        db.add(order)
        db.flush()
        for i in cart["items"]:
            db.add(OrderItem(order_id=order.id,dish_id=i["dish_id"],dish_name=i["name"],
                             quantity=i["quantity"],unit_price_paise=int(i["unit_price"]*100)))
        for row in _cart_rows(db,uid):
            db.delete(row)
        conf.used=True
        _revoke_group(db,uid)
        _clear_cart_policy(db,uid)
        u.cart_revision+=1
        u.cart_budget_paise=None
        return {"order_id":order.id,"status":order.status,"total":cart["total"],
                "eta_minutes":order.eta_minutes,"items":cart["items"]}

STATUSES=("PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED")
def advance_order(order:Order,now:float|None=None):
    # Accelerated simulated clock for a verifiable demo, no real payment/delivery.
    if order.status=="CANCELLED" or order.status=="DELIVERED":
        return
    elapsed=(time.time() if now is None else now)-order.created_at
    thresholds=(0,4,12,24,45)
    stage=max(i for i,t in enumerate(thresholds) if max(0,elapsed)>=t)
    order.status=STATUSES[max(stage,STATUSES.index(order.status))]

def _owned_order(db,uid,order_id):
    order=db.scalar(select(Order).where(Order.id==order_id,Order.user_id==uid).with_for_update())
    if order is None:
        raise CommerceError("ORDER_NOT_FOUND","Order not found")
    return order

def _order_view(db,order):
    rows=db.scalars(select(OrderItem).where(OrderItem.order_id==order.id)).all()
    return {"order_id":order.id,"status":order.status,"total":as_rupees(order.total_paise),
            "eta_minutes":order.eta_minutes,"created_at":order.created_at,
            "items":[{"dish_id":r.dish_id,"name":r.dish_name,"quantity":r.quantity,
                      "unit_price":as_rupees(r.unit_price_paise)} for r in rows]}

def track_order(uid:str,order_id:str):
    with session(write=True) as db:
        order=_owned_order(db,uid,order_id)
        advance_order(order)
        return _order_view(db,order)

def cancel_order(uid:str,order_id:str):
    with session(write=True) as db:
        order=_owned_order(db,uid,order_id)
        advance_order(order)
        if order.status=="CANCELLED":
            return _order_view(db,order)
        if order.status in ("OUT_FOR_DELIVERY","DELIVERED"):
            raise CommerceError("CANCELLATION_NOT_ALLOWED","Order has already been dispatched")
        order.status="CANCELLED"
        order.cancelled_at=time.time()
        return _order_view(db,order)
