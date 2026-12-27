"""SQLAlchemy storage. SQLite for local tests; PostgreSQL for deployment."""
from __future__ import annotations
import os
from contextlib import contextmanager
from sqlalchemy import Boolean, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    email: Mapped[str | None] = mapped_column(String(254),unique=True,nullable=True)
    password_hash: Mapped[str | None] = mapped_column(Text,nullable=True)
    address: Mapped[str] = mapped_column(Text,default="")
    city: Mapped[str] = mapped_column(String(100))
    diet: Mapped[str] = mapped_column(String(20))
    allergens: Mapped[list] = mapped_column(JSON,default=list)
    budget_paise: Mapped[int] = mapped_column(Integer)
    latitude: Mapped[float | None] = mapped_column(Float,nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float,nullable=True)
    cart_revision: Mapped[int] = mapped_column(Integer,default=0)
    cart_budget_paise: Mapped[int | None] = mapped_column(Integer,nullable=True)
    created_at: Mapped[float] = mapped_column(Float)

class AuthToken(Base):
    __tablename__ = "auth_tokens"
    digest: Mapped[str] = mapped_column(String(64),primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"),index=True)
    expires_at: Mapped[float] = mapped_column(Float)

class GroupInvite(Base):
    """Hash-only capability. Sharing authorizes cart additions, not account access."""
    __tablename__ = "group_invites"
    digest: Mapped[str] = mapped_column(String(64),primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"),index=True)
    expires_at: Mapped[float] = mapped_column(Float)

class CartPolicy(Base):
    """Additional user-requested constraints for this non-empty cart."""
    __tablename__ = "cart_policies"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"),primary_key=True)
    diet: Mapped[str | None] = mapped_column(String(20),nullable=True)
    allergens: Mapped[list] = mapped_column(JSON,default=list)

class CartItem(Base):
    __tablename__ = "cart_items"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"),primary_key=True)
    dish_id: Mapped[str] = mapped_column(String(100),primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer)

class Confirmation(Base):
    __tablename__ = "confirmations"
    digest: Mapped[str] = mapped_column(String(64),primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"),index=True)
    revision: Mapped[int] = mapped_column(Integer)
    quote_hash: Mapped[str] = mapped_column(String(64))
    total_paise: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[float] = mapped_column(Float)
    used: Mapped[bool] = mapped_column(Boolean,default=False)
    high_value_ack: Mapped[bool] = mapped_column(Boolean,default=False)

class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"),index=True)
    status: Mapped[str] = mapped_column(String(20))
    total_paise: Mapped[int] = mapped_column(Integer)
    restaurant_ids: Mapped[list] = mapped_column(JSON)
    eta_minutes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[float] = mapped_column(Float)
    cancelled_at: Mapped[float | None] = mapped_column(Float,nullable=True)

class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(Integer,primary_key=True,autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"),index=True)
    dish_id: Mapped[str] = mapped_column(String(100))
    dish_name: Mapped[str] = mapped_column(String(250))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_paise: Mapped[int] = mapped_column(Integer)

class VoiceQuota(Base):
    """Persistent lifetime reservation counter for optional Gnani credits."""
    __tablename__ = "voice_quota"
    id: Mapped[int] = mapped_column(Integer,primary_key=True)
    calls: Mapped[int] = mapped_column(Integer,default=0)
    seconds: Mapped[int] = mapped_column(Integer,default=0)

def make_engine(url: str):
    if url.startswith("postgres://"):
        url = url.replace("postgres://","postgresql+psycopg://",1)
    elif url.startswith("postgresql://"):
        url = url.replace("postgresql://","postgresql+psycopg://",1)
    kwargs = {"pool_pre_ping":True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread":False,"timeout":30}
    engine = create_engine(url,**kwargs)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine,"connect")
        def enforce_foreign_keys(dbapi_connection, _):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine

engine = make_engine(os.getenv("DATABASE_URL","sqlite:///./twiggy.db"))

def initialize():
    Base.metadata.create_all(engine)

@contextmanager
def session(write: bool = False):
    with Session(engine,expire_on_commit=False) as db:
        try:
            # Serialize writes on SQLite; on PostgreSQL callers lock the owning user row.
            if write and engine.dialect.name == "sqlite":
                db.execute(text("BEGIN IMMEDIATE"))
            yield db
            if write:
                db.commit()
        except BaseException:
            db.rollback()
            raise
