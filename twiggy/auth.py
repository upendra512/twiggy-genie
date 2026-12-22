"""Authentication and validated profiles for web and MCP clients."""
from __future__ import annotations
import hashlib
import hmac
import secrets
import time
import uuid
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from twiggy.db import User,AuthToken,session
from twiggy.policy import canonical_allergen

class AuthError(Exception):
    pass

class Profile(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True,extra="forbid")
    diet: Literal["veg","jain","eggetarian","nonveg"]
    allergens: list[str] = Field(default_factory=list,max_length=32)
    city: str = Field(min_length=1,max_length=100)
    budget: Decimal = Field(gt=0,le=100000,max_digits=10,decimal_places=2)
    address: str = Field(default="",max_length=500)
    latitude: float | None = Field(default=None,ge=-90,le=90)
    longitude: float | None = Field(default=None,ge=-180,le=180)

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls,v):
        if any(not a.strip() or len(a)>100 for a in v):
            raise ValueError("Invalid allergen")
        return sorted(set(canonical_allergen(a) for a in v))

def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def hash_password(password: str) -> str:
    if len(password)<8 or len(password)>256:
        raise AuthError("Password must contain 8 to 256 characters")
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(),salt=salt,n=2**14,r=8,p=1,dklen=32)
    return salt.hex()+":"+key.hex()

def verify_password(password: str, stored: str) -> bool:
    if len(password)>256:
        return False
    try:
        salt,key = stored.split(":")
        actual=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=2**14,r=8,p=1,dklen=32)
        return hmac.compare_digest(actual,bytes.fromhex(key))
    except (ValueError,TypeError):
        return False

def issue_token(db,user_id: str) -> str:
    token=secrets.token_urlsafe(32)
    db.add(AuthToken(digest=digest(token),user_id=user_id,expires_at=time.time()+7*86400))
    return token

def create_identity(profile: Profile,email: str | None=None,password: str | None=None) -> str:
    email=email.strip().casefold() if email else None
    if email and ("@" not in email or len(email)>254 or password is None):
        raise AuthError("Valid email and password required")
    uid=str(uuid.uuid4())
    try:
        with session(write=True) as db:
            db.add(User(id=uid,email=email,password_hash=hash_password(password) if password is not None else None,
                        city=profile.city,address=profile.address,diet=profile.diet,
                        allergens=profile.allergens,budget_paise=int(profile.budget*100),
                        latitude=profile.latitude,longitude=profile.longitude,cart_revision=0,created_at=time.time()))
            db.flush()
            return issue_token(db,uid)
    except IntegrityError as exc:
        raise AuthError("Account already exists") from exc

def login(email: str,password: str) -> str:
    with session(write=True) as db:
        user=db.scalar(select(User).where(User.email==email.strip().casefold()))
        if user is None or not user.password_hash or not verify_password(password,user.password_hash):
            raise AuthError("Invalid email or password")
        return issue_token(db,user.id)

def resolve_token(bearer: str) -> str:
    if not bearer.startswith("Bearer "):
        raise AuthError("Bearer token required")
    token=bearer[7:].strip()
    if not token or len(token)>128:
        raise AuthError("Invalid bearer token")
    with session() as db:
        stored=db.get(AuthToken,digest(token))
        if stored is None or stored.expires_at<=time.time():
            raise AuthError("Invalid or expired bearer token")
        return stored.user_id
