"use strict";
const invite=new URLSearchParams(location.hash.slice(1)).get("invite")||"";
const $=id=>document.getElementById(id);
const money=n=>"₹"+Number(n).toFixed(0);
const status=text=>{$("guestStatus").textContent=text};
const node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e};
let busy=false;
async function api(path,options={}){
  if(!invite)throw Error("Missing invitation. Ask the host for a new link.");
  const r=await fetch(path,{...options,headers:{"X-Group-Invite":invite,"Content-Type":"application/json"},cache:"no-store",referrerPolicy:"no-referrer"});
  const data=await r.json();
  if(!r.ok)throw Error(data.message||"Invitation expired or request blocked.");
  return data;
}
function cart(data){
  $("items").replaceChildren();
  if(!data.items.length)$("items").append(node("p","empty","No items yet."));
  for(const i of data.items){
    const line=node("div","cart-line");line.append(node("div","",i.quantity+" × "+i.name),node("strong","",money(i.subtotal)));$("items").append(line);
  }
  $("total").textContent=money(data.total);
  $("remaining").textContent=money(Math.max(0,data.budget-data.total));
}
async function refresh(){cart(await api("/api/group/cart"))}
function filters(){
  return {query:$("query").value,diet:$("guestDiet").value||null,
    exclude_allergens:$("guestAllergens").value.split(",").map(s=>s.trim()).filter(Boolean)};
}
async function search(){
  const selected=filters(),snapshot=JSON.stringify(selected);
  $("results").replaceChildren();
  const data=await api("/api/group/search",{method:"POST",body:snapshot});
  if(snapshot!==JSON.stringify(filters()))return false;
  $("results").replaceChildren();
  for(const restaurant of data.restaurants){
    const card=node("div","cart-line"),left=node("div");left.append(node("h3","",restaurant.name));
    for(const d of restaurant.matching_dishes){
      const row=node("div","cart-line"),label=node("div","",d.name+" · "+money(d.price)+" · "+d.eta_minutes+" min"),b=node("button","quiet","Add");
      b.type="button";b.setAttribute("aria-label","Add "+d.name);
      b.addEventListener("click",async()=>{if(busy||snapshot!==JSON.stringify(filters()))return;busy=true;b.disabled=true;try{
        cart(await api("/api/group/items",{method:"POST",body:JSON.stringify({dish_id:d.id,quantity:1,diet:selected.diet,exclude_allergens:selected.exclude_allergens})}));
        status(d.name+" added. The host must review the updated cart.");await search();
      }catch(e){status(e.message)}finally{busy=false;b.disabled=false}});
      row.append(label,b);left.append(row);
    }
    card.append(left);$("results").append(card);
  }
  if(!data.restaurants.length)$("results").append(node("p","empty","No eligible dishes for these restrictions and the remaining budget."));
  return true;
}
for(const field of ["query","guestDiet","guestAllergens"]){
  $(field).addEventListener("input",()=>{$("results").replaceChildren();status("Preferences changed. Search again before adding.")});
}
$("searchForm").addEventListener("submit",async e=>{e.preventDefault();if(busy)return;busy=true;try{await refresh();if(await search())status("Showing eligible dishes. Select Add to contribute.")}catch(e){status(e.message)}finally{busy=false}});
$("refresh").addEventListener("click",async()=>{if(busy)return;busy=true;try{await refresh();if(await search())status("Shared cart updated.")}catch(e){$("results").replaceChildren();status(e.message)}finally{busy=false}});
(async()=>{busy=true;try{await refresh();if(await search())status("Invitation active. You can add items, but only the host can check out.")}catch(e){status(e.message);$("searchForm").classList.add("hidden")}finally{busy=false}})();
