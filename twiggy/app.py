"""Single deployable ASGI app. Run: uvicorn twiggy.app:app."""
import asyncio
import json
import httpx
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated,Literal
from fastapi import Depends,FastAPI,Header,HTTPException,Request
from fastapi.responses import FileResponse,HTMLResponse,JSONResponse,StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from sqlalchemy import text
from starlette.datastructures import MutableHeaders
from sqlalchemy.exc import SQLAlchemyError
from twiggy import commerce,db,voice
from twiggy.agent import run_turn,state_for
from twiggy.auth import AuthError,Profile,create_identity,login,resolve_token
from twiggy.catalog import get_catalog
from twiggy.db import initialize
from twiggy.mcp_server import AdditionalItem,MCPBearerMiddleware,mcp
from twiggy.policy import normalize

@asynccontextmanager
async def lifespan(app):
    initialize()
    get_catalog()
    async with mcp.session_manager.run():
        yield

app=FastAPI(title="Twiggy Genie",lifespan=lifespan)
app.add_middleware(MCPBearerMiddleware)

class SecurityHeadersMiddleware:
    """Protect browser documents and stop private API/MCP data being cached."""
    def __init__(self,app):
        self.app=app

    async def __call__(self,scope,receive,send):
        if scope["type"]!="http":
            await self.app(scope,receive,send)
            return
        path=scope["path"]
        async def protected_send(message):
            if message["type"]=="http.response.start":
                headers=MutableHeaders(scope=message)
                headers["X-Content-Type-Options"]="nosniff"
                headers["Referrer-Policy"]="no-referrer"
                if path.startswith("/api/") or path.rstrip("/")=="/mcp" or path=="/group":
                    headers["Cache-Control"]="no-store"
                if path in {"/","/group","/quality"}:
                    headers["X-Frame-Options"]="DENY"
                    headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            await send(message)
        await self.app(scope,receive,protected_send)

app.add_middleware(SecurityHeadersMiddleware)

def authenticate(request:Request,authorization:Annotated[str|None,Header()]=None):
    try:
        if len(request.headers.getlist("authorization"))!=1:
            raise AuthError("Exactly one bearer token required")
        return resolve_token(authorization or "")
    except AuthError as exc:
        raise HTTPException(401,str(exc),headers={"WWW-Authenticate":"Bearer"}) from exc

UserID=Annotated[str,Depends(authenticate)]

@app.exception_handler(AuthError)
async def auth_error(request:Request,exc:AuthError):
    return JSONResponse({"error":"AUTH_ERROR","message":str(exc)},status_code=400)

@app.exception_handler(commerce.CommerceError)
async def commerce_error(request:Request,exc:commerce.CommerceError):
    return JSONResponse({"error":exc.code,"message":str(exc)},status_code=400)

def validate_city(profile:Profile):
    if normalize(profile.city) not in get_catalog().city_centers:
        raise HTTPException(422,"City is not in the Twiggy service area")

class Signup(BaseModel):
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=8,max_length=256)
    profile:Profile

class Login(BaseModel):
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=1,max_length=256)

@app.post("/api/eval/token")
def eval_token(profile:Profile):
    validate_city(profile)
    return {"token":create_identity(profile)}

@app.post("/api/auth/signup",status_code=201)
def signup(request:Signup):
    validate_city(request.profile)
    return {"token":create_identity(request.profile,request.email,request.password)}

@app.post("/api/auth/login")
def login_user(request:Login):
    return {"token":login(request.email,request.password)}

@app.get("/api/voice/status")
def voice_status(uid:UserID):
    return {"gnani_enabled":voice.enabled()}

@app.post("/api/voice/transcribe")
async def voice_transcribe(request:Request,uid:UserID,language:Literal["indic-auto","hi-IN","en-IN"]="indic-auto"):
    if not voice.enabled():
        raise HTTPException(503,"Gnani is not enabled; use browser speech or type")
    if request.headers.get("content-type","").split(";")[0].strip()!="audio/wav":
        raise HTTPException(415,"Expected audio/wav")
    data=bytearray()
    try:
        async with asyncio.timeout(10):
            async for chunk in request.stream():
                if len(data)+len(chunk)>voice.MAX_BYTES:
                    raise HTTPException(413,"Recording exceeds 15 seconds")
                data.extend(chunk)
    except asyncio.TimeoutError:
        raise HTTPException(408,"Audio upload timed out") from None
    try:
        seconds=voice.duration(bytes(data))
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None
    if not await asyncio.to_thread(voice.reserve,seconds):
        raise HTTPException(429,"Gnani demo credit cap reached; use browser speech or type")
    try:
        transcript=await asyncio.wait_for(voice.transcribe(bytes(data),language),25)
    except (httpx.HTTPError,ValueError,TypeError,KeyError,asyncio.TimeoutError):
        raise HTTPException(502,"Gnani transcription unavailable; use browser speech or type") from None
    return {"transcript":transcript}

@app.get("/api/profile")
def profile(uid:UserID):
    return commerce.profile_view(uid)

@app.put("/api/profile")
async def edit_profile(data:Profile,uid:UserID):
    validate_city(data)
    state=state_for(uid)
    async with state.lock:
        result=commerce.update_profile(uid,data)
        state.history.clear()
        state.pending=None
        state.review_id=None
        state.order_lookup=None
        state.high_value=False
        state.guard_allergens.clear()
        state.guard_diet=None
        state.guard_budget=None
        state.last_filters.clear()
        state.suggestions.clear()
        return result

@app.get("/api/health")
def health():
    catalog=get_catalog()
    # A live process is not necessarily ready to accept authenticated orders.
    # Probe the configured database and never expose connection details.
    try:
        with db.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status":"unavailable","database":"unreachable"},status_code=503,
                            headers={"Cache-Control":"no-store"})
    return JSONResponse({"status":"ok","database":"ready","restaurants":len(catalog.restaurants),
                         "dishes":len(catalog.dishes)},headers={"Cache-Control":"no-store"})

@app.get("/api/restaurants")
def restaurants(uid:UserID,query:str="",cuisine:str="",max_price:float|None=None,
                max_eta_minutes:int|None=None,min_rating:float=0):
    return commerce.search_restaurants(uid,query=query,cuisine=cuisine,max_price=max_price,
                                       max_eta_minutes=max_eta_minutes,min_rating=min_rating)

@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id:str,uid:UserID,query:str=""):
    return commerce.get_menu(uid,restaurant_id,query=query)

# Invite tokens are carried in a dedicated request header, never in URLs,
# and cannot be used as an account/MCP bearer token.
GroupToken=Annotated[str,Header(alias="X-Group-Invite",min_length=1,max_length=128)]

def private_json(data):
    return JSONResponse(data,headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})

@app.post("/api/groups")
def create_group(uid:UserID):
    return private_json(commerce.create_group(uid))

@app.delete("/api/groups")
def revoke_group(uid:UserID):
    return private_json(commerce.revoke_group(uid))

@app.get("/api/group/cart")
def guest_cart(invite:GroupToken):
    return private_json(commerce.group_cart(invite))

@app.get("/api/group/search")
def guest_search(invite:GroupToken,query:str=""):
    return private_json(commerce.group_search(invite,query[:120]))

class GuestPreferences(BaseModel):
    diet:Literal["veg","jain","eggetarian","nonveg"]|None=None
    exclude_allergens:list[Annotated[str,Field(min_length=1,max_length=80)]]=Field(default_factory=list,max_length=20)

class GroupSearch(GuestPreferences):
    query:str=Field(default="",max_length=120)

# Use a JSON body for optional guest restrictions rather than exposing them
# in URLs. Keep the original GET search for existing clients.
@app.post("/api/group/search")
def guest_filtered_search(data:GroupSearch,invite:GroupToken):
    return private_json(commerce.group_search(invite,data.query,data.diet,data.exclude_allergens))

class GroupAddition(GuestPreferences):
    dish_id:str=Field(min_length=1,max_length=100)
    quantity:int=Field(default=1,ge=1,le=10)

@app.post("/api/group/items")
def add_group_item(data:GroupAddition,invite:GroupToken):
    return private_json(commerce.group_add(invite,data.dish_id,data.quantity,data.diet,data.exclude_allergens))

@app.get("/api/cart")
def cart(uid:UserID):
    return commerce.view_cart(uid)

class CartEdit(BaseModel):
    dish_id:str
    quantity:int=Field(default=1,ge=0,le=50)
    action:Literal["add","set","remove"]="add"
    replace_dish_id:str|None=None
    budget:float|None=Field(default=None,gt=0,le=100000,allow_inf_nan=False)
    exclude_allergens:list[str]|None=None
    diet:Literal["veg","jain","eggetarian","nonveg"]|None=None
    expected_revision:int|None=Field(default=None,ge=0)
    additional_items:list[AdditionalItem]|None=Field(default=None,max_length=4)

@app.post("/api/cart/items")
def edit_cart(data:CartEdit,uid:UserID):
    if data.action=="add" and data.quantity==0:
        raise HTTPException(422,"Quantity must be positive for add")
    return commerce.add_to_cart(uid,**data.model_dump())

class Preview(BaseModel):
    high_value_ack:bool=False
    previous_confirmation_id:str|None=None
    budget:float|None=Field(default=None,gt=0,le=100000,allow_inf_nan=False)
    exclude_allergens:list[str]|None=None
    diet:Literal["veg","jain","eggetarian","nonveg"]|None=None

@app.post("/api/orders/preview")
def preview(data:Preview,uid:UserID):
    return commerce.preview_order(uid,**data.model_dump())

class Placement(BaseModel):
    confirmation_id:str=Field(min_length=1,max_length=128)

@app.post("/api/orders")
def checkout(data:Placement,uid:UserID):
    return commerce.place_order(uid,data.confirmation_id)

@app.get("/api/orders/{order_id}")
def track(order_id:str,uid:UserID):
    return commerce.track_order(uid,order_id)

@app.delete("/api/orders/{order_id}")
def cancel(order_id:str,uid:UserID):
    return commerce.cancel_order(uid,order_id)

class ChatMessage(BaseModel):
    message:str=Field(min_length=1,max_length=2000)
    # Browser supplies the review it actually displayed (empty if none).
    # Optional for existing authenticated text-only API clients.
    review_id:str|None=Field(default=None,max_length=64)

def sse(event):
    return "data: "+json.dumps(event,ensure_ascii=False,separators=(",",":"))+"\n\n"

@app.post("/api/chat")
async def chat(data:ChatMessage,uid:UserID,authorization:Annotated[str,Header()]):
    user_profile=commerce.profile_view(uid)
    async def stream():
        queue=asyncio.Queue()
        async def worker():
            try:
                await run_turn(uid,authorization,data.message,user_profile,queue.put_nowait,review_id=data.review_id)
            except Exception:
                queue.put_nowait({"type":"message","text":"The assistant could not complete this request. Check your cart or order status before retrying."})
            finally:
                queue.put_nowait(None)
        task=asyncio.create_task(worker())
        try:
            while True:
                event=await queue.get()
                if event is None:
                    break
                yield sse(event)
            yield sse({"type":"done"})
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@app.get("/api/orders/{order_id}/events")
async def order_events(order_id:str,uid:UserID):
    commerce.track_order(uid,order_id)
    async def stream():
        last=None
        for _ in range(60):
            order=commerce.track_order(uid,order_id)
            if order["status"]!=last:
                yield sse({"type":"order","order":order})
                last=order["status"]
            if last in {"DELIVERED","CANCELLED"}:
                break
            await asyncio.sleep(2)
    return StreamingResponse(stream(),media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

STATIC=Path(__file__).parent/"static"

@app.get("/",response_class=HTMLResponse)
def index():
    page=STATIC/"index.html"
    return FileResponse(page) if page.exists() else HTMLResponse("<h1>Twiggy Genie</h1><p>Backend is online. Web client is under construction.</p>")

@app.get("/group",response_class=HTMLResponse)
def group_page():
    return FileResponse(STATIC/"group.html",headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})

@app.get("/quality",response_class=HTMLResponse)
def quality_page():
    return FileResponse(STATIC/"quality.html")

if STATIC.is_dir():
    app.mount("/static",StaticFiles(directory=STATIC),name="static")

# Keep this mount last so the host app owns /api and /.
app.mount("/",mcp.streamable_http_app())
