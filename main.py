"""
Rydex Demo — FastAPI backend
Run:  python main.py
API:  http://localhost:8000
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import math
import os
import random
import string
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr, field_validator
from sqlmodel import Field, Session, SQLModel, create_engine, select

# ─────────────────────────────────────────────────────────────────────────────
# Config
# ─────────────────────────────────────────────────────────────────────────────

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./rydex_demo.db")
SECRET_KEY = os.getenv("SECRET_KEY", "rydex-demo-secret-change-in-prod")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24
PORT = int(os.getenv("PORT", "8000"))

# Railway injects postgres:// but SQLAlchemy needs postgresql://
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

# SQLite needs check_same_thread=False; Postgres doesn't want that arg
if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
else:
    engine = create_engine(DATABASE_URL)
pwd_context = CryptContext(schemes=["sha256_crypt"], deprecated="auto")
security = HTTPBearer(auto_error=False)

# ─────────────────────────────────────────────────────────────────────────────
# Fixed toll list per route pair (from_address → to_address)
# ─────────────────────────────────────────────────────────────────────────────
TOLL_LIST: dict[tuple[str, str], float] = {
    ("Hitech City",   "Gachibowli"):       20.0,
    ("Gachibowli",    "Hitech City"):       20.0,
    ("Madhapur",      "Gachibowli"):        20.0,
    ("Gachibowli",    "Madhapur"):        20.0,
    ("Banjara Hills", "RGIA Airport"):        20.0,
    ("RGIA Airport",  "Banjara Hills"):       20.0,
    ("RGIA Airport", "Banjara Hills"):     40.0,
    ("Banjara Hills", "RGIA Airport"):   40.0,
    ("RGIA Airport", "Hitech City"):     30.0,
    ("Hitech City", "RGIA Airport"):   30.0,
    ("Kukatpally", "Secunderabad"): 30.0,
    ("Secunderabad", "Kukatpally"):    30.0,
    ("Jubilee Hills", "Gachibowli"):        25.0,
    ("Gachibowli", "Jubilee Hills"):         25.0,
    ("Ameerpet", "RGIA Airport"):   35.0,
    ("RGIA Airport", "Ameerpet"):         35.0,
}

def get_toll(from_addr: str, to_addr: str) -> float:
    return TOLL_LIST.get((from_addr, to_addr), 0.0)

# ─────────────────────────────────────────────────────────────────────────────
# Database Models
# ─────────────────────────────────────────────────────────────────────────────


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(unique=True, index=True)
    hashed_password: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class UserProfile(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", unique=True, index=True)
    name: str
    phone: Optional[str] = None
    is_driver: bool = False
    bio: Optional[str] = None
    reliability_score: float = 1.0
    total_rides_as_driver: int = 0
    total_rides_as_passenger: int = 0
    cancelled_rides: int = 0
    no_shows: int = 0
    average_rating: float = 5.0
    total_ratings: int = 0
    # Vehicle details (driver only)
    vehicle_type: Optional[str] = None   # auto | cab | bike
    vehicle_make: Optional[str] = None   # e.g. Maruti
    vehicle_model: Optional[str] = None  # e.g. Swift
    vehicle_color: Optional[str] = None  # e.g. White
    vehicle_plate: Optional[str] = None  # e.g. KA01AB1234
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Ride(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    driver_profile_id: int = Field(foreign_key="userprofile.id", index=True)
    from_address: str
    from_lat: float
    from_lng: float
    to_address: str
    to_lat: float
    to_lng: float
    departure_time: datetime
    flex_minutes_before: int = 15
    flex_minutes_after: int = 15
    total_seats: int
    seats_available: int
    estimated_distance_km: float
    estimated_fuel_cost_rs: float
    price_per_seat: float
    toll_amount: float = 0.0            # fixed toll for this route
    vehicle_type: Optional[str] = None  # auto | cab | bike (matches driver profile)
    status: str = "active"              # active | cancelled | completed
    preferences: Optional[str] = None
    is_recurring: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Booking(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    ride_id: int = Field(foreign_key="ride.id", index=True)
    passenger_profile_id: int = Field(foreign_key="userprofile.id", index=True)
    seats_requested: int = 1
    pickup_address: str
    pickup_lat: float
    pickup_lng: float
    drop_address: str
    drop_lat: float
    drop_lng: float
    status: str = "pending"  # pending | accepted | rejected | completed | cancelled | merge_request | no_show
    fare_amount: float
    fare_breakdown: Optional[str] = None
    payment_status: str = "unpaid"
    payment_method: Optional[str] = None  # upi | cash
    driver_note: Optional[str] = None
    passenger_note: Optional[str] = None
    match_score: float = 0.0
    pickup_detour_km: float = 0.0
    otp: Optional[str] = None
    is_backup: bool = False   # True if auto-booked as backup
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RideRating(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    booking_id: int = Field(foreign_key="booking.id", unique=True)
    rater_profile_id: int
    rated_profile_id: int
    stars: int  # 1-5
    comment: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ─────────────────────────────────────────────────────────────────────────────
# Pydantic schemas
# ─────────────────────────────────────────────────────────────────────────────


class RegisterRequest(BaseModel):
    email: str
    password: str
    name: str


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    profile: dict


class ProfileUpdateRequest(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    is_driver: Optional[bool] = None
    bio: Optional[str] = None
    vehicle_type: Optional[str] = None
    vehicle_make: Optional[str] = None
    vehicle_model: Optional[str] = None
    vehicle_color: Optional[str] = None
    vehicle_plate: Optional[str] = None


class OfferRideRequest(BaseModel):
    from_address: str
    from_lat: float
    from_lng: float
    to_address: str
    to_lat: float
    to_lng: float
    departure_time: datetime
    flex_minutes_before: int = 15
    flex_minutes_after: int = 15
    total_seats: int
    estimated_distance_km: float
    estimated_fuel_cost_rs: float
    price_per_seat: float
    preferences: Optional[str] = None
    is_recurring: bool = False


class SearchRidesRequest(BaseModel):
    from_address: str
    from_lat: float
    from_lng: float
    to_address: str
    to_lat: float
    to_lng: float
    departure_time: datetime
    flex_minutes_before: int = 60
    flex_minutes_after: int = 60
    seats_needed: int = 1
    vehicle_type: Optional[str] = None  # filter by vehicle type


class BookingRequest(BaseModel):
    ride_id: int
    seats_requested: int = 1
    pickup_address: str
    pickup_lat: float
    pickup_lng: float
    drop_address: str
    drop_lat: float
    drop_lng: float
    match_score: float = 0.0
    pickup_detour_km: float = 0.0
    passenger_note: Optional[str] = None
    is_merge_request: bool = False


class RespondBookingRequest(BaseModel):
    action: str  # accepted | rejected
    driver_note: Optional[str] = None


class CancelBookingRequest(BaseModel):
    reason: Optional[str] = None


class RateRequest(BaseModel):
    booking_id: int
    rated_profile_id: int
    stars: int
    comment: Optional[str] = None

    @field_validator("stars")
    @classmethod
    def stars_range(cls, v: int) -> int:
        if not 1 <= v <= 5:
            raise ValueError("stars must be 1-5")
        return v


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    R = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2) ** 2
    )
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _score_ride(
    ride: Ride,
    req_from_lat: float,
    req_from_lng: float,
    req_to_lat: float,
    req_to_lng: float,
    req_time: datetime,
) -> dict:
    pickup_km = haversine_km(req_from_lat, req_from_lng, ride.from_lat, ride.from_lng)
    drop_km = haversine_km(req_to_lat, req_to_lng, ride.to_lat, ride.to_lng)

    pickup_score = max(0.0, 1.0 - pickup_km / 5.0)
    drop_score = max(0.0, 1.0 - drop_km / 5.0)

    # Direction alignment
    ride_vec = (ride.to_lat - ride.from_lat, ride.to_lng - ride.from_lng)
    req_vec = (req_to_lat - req_from_lat, req_to_lng - req_from_lng)
    ride_len = math.hypot(*ride_vec)
    req_len = math.hypot(*req_vec)
    if ride_len > 0 and req_len > 0:
        cos_a = (ride_vec[0] * req_vec[0] + ride_vec[1] * req_vec[1]) / (
            ride_len * req_len
        )
        direction_score = max(0.0, cos_a)
    else:
        direction_score = 0.5

    # Time proximity
    ride_time = ride.departure_time
    if ride_time.tzinfo is None:
        ride_time = ride_time.replace(tzinfo=timezone.utc)
    if req_time.tzinfo is None:
        req_time = req_time.replace(tzinfo=timezone.utc)
    diff_min = abs((ride_time - req_time).total_seconds()) / 60
    time_score = max(0.0, 1.0 - diff_min / 120.0)

    total = 0.4 * pickup_score + 0.3 * drop_score + 0.2 * direction_score + 0.1 * time_score
    return {
        "match_score": round(total, 3),
        "pickup_distance_km": round(pickup_km, 2),
        "drop_distance_km": round(drop_km, 2),
        "direction_score": round(direction_score, 3),
        "time_score": round(time_score, 3),
    }


def _calc_fare(ride: Ride, seats: int, detour_km: float) -> tuple[float, str]:
    """
    Fare = (base fuel share per seat × seats) + toll (split by seats) + detour surcharge.
    Person causing detour pays the full detour cost; toll is split equally among all seats.
    """
    base = ride.price_per_seat * seats
    toll_per_seat = round(ride.toll_amount / max(ride.total_seats, 1), 2)
    toll_share = round(toll_per_seat * seats, 2)
    # Detour: ₹10/km, full cost on the person causing detour
    detour_cost = round(detour_km * 10.0, 2) if detour_km > 0.5 else 0.0
    total = round(base + toll_share + detour_cost, 2)
    parts = [f"Fuel share ({seats}×₹{ride.price_per_seat:.0f}): ₹{base:.0f}"]
    if toll_share > 0:
        parts.append(f"Toll share: ₹{toll_share:.0f}")
    if detour_cost > 0:
        parts.append(f"Detour ({detour_km:.1f} km): ₹{detour_cost:.0f}")
    parts.append(f"Total: ₹{total:.0f}")
    return total, " | ".join(parts)


def _gen_otp() -> str:
    return "".join(random.choices(string.digits, k=6))


def _update_reliability(profile: UserProfile) -> float:
    total = profile.total_rides_as_driver + profile.total_rides_as_passenger
    if total == 0:
        return 1.0
    cancel_rate = profile.cancelled_rides / max(1, total)
    noshow_rate = profile.no_shows / max(1, total)
    score = 0.5 * (1 - cancel_rate) + 0.1 * (1 - noshow_rate) + 0.4 * (profile.average_rating / 5.0)
    return round(max(0.0, min(1.0, score)), 3)


def _auto_backup_match(
    cancelled_booking: Booking, db: Session
) -> Optional[Booking]:
    """
    When a driver cancels a ride that has accepted bookings,
    find the next best active ride and auto-book the passenger.
    """
    ride = db.get(Ride, cancelled_booking.ride_id)
    if not ride:
        return None

    dep_time = ride.departure_time
    if dep_time.tzinfo is None:
        dep_time = dep_time.replace(tzinfo=timezone.utc)

    window_start = dep_time - timedelta(hours=2)
    window_end = dep_time + timedelta(hours=2)

    # Find active rides (not the cancelled one's driver) going in similar direction
    candidates = db.exec(
        select(Ride).where(
            Ride.status == "active",
            Ride.seats_available >= cancelled_booking.seats_requested,
            Ride.id != ride.id,
        )
    ).all()

    best_score = 0.0
    best_ride = None
    for r in candidates:
        dep = r.departure_time
        if dep.tzinfo is None:
            dep = dep.replace(tzinfo=timezone.utc)
        if not (window_start <= dep <= window_end):
            continue
        # Skip if same driver
        if r.driver_profile_id == ride.driver_profile_id:
            continue
        sc = _score_ride(
            r,
            cancelled_booking.pickup_lat,
            cancelled_booking.pickup_lng,
            cancelled_booking.drop_lat,
            cancelled_booking.drop_lng,
            dep_time,
        )
        if sc["match_score"] > best_score:
            best_score = sc["match_score"]
            best_ride = (r, sc)

    if not best_ride or best_score < 0.3:
        return None

    new_ride, sc = best_ride
    fare, breakdown = _calc_fare(new_ride, cancelled_booking.seats_requested, sc["pickup_distance_km"])

    new_booking = Booking(
        ride_id=new_ride.id,
        passenger_profile_id=cancelled_booking.passenger_profile_id,
        seats_requested=cancelled_booking.seats_requested,
        pickup_address=cancelled_booking.pickup_address,
        pickup_lat=cancelled_booking.pickup_lat,
        pickup_lng=cancelled_booking.pickup_lng,
        drop_address=cancelled_booking.drop_address,
        drop_lat=cancelled_booking.drop_lat,
        drop_lng=cancelled_booking.drop_lng,
        status="pending",
        fare_amount=fare,
        fare_breakdown=breakdown,
        match_score=sc["match_score"],
        pickup_detour_km=sc["pickup_distance_km"],
        otp=_gen_otp(),
        is_backup=True,
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    new_ride.seats_available -= cancelled_booking.seats_requested
    db.add(new_ride)
    db.add(new_booking)
    db.commit()
    db.refresh(new_booking)
    return new_booking


# ─────────────────────────────────────────────────────────────────────────────
# Auth
# ─────────────────────────────────────────────────────────────────────────────


def _hash_pw(pw: str) -> str:
    return pwd_context.hash(pw)


def _verify_pw(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def _create_token(user_id: int) -> str:
    exp = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    return jwt.encode({"sub": str(user_id), "exp": exp}, SECRET_KEY, algorithm=ALGORITHM)


def _decode_token(token: str) -> int:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return int(payload["sub"])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")


def get_db():
    with Session(engine) as session:
        yield session


def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    if creds is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user_id = _decode_token(creds.credentials)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def get_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> UserProfile:
    profile = db.exec(select(UserProfile).where(UserProfile.user_id == user.id)).first()
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found. Please create a profile.")
    return profile


def _profile_dict(p: UserProfile) -> dict:
    return {
        "id": p.id,
        "user_id": p.user_id,
        "name": p.name,
        "phone": p.phone,
        "is_driver": p.is_driver,
        "bio": p.bio,
        "reliability_score": p.reliability_score,
        "total_rides_as_driver": p.total_rides_as_driver,
        "total_rides_as_passenger": p.total_rides_as_passenger,
        "cancelled_rides": p.cancelled_rides,
        "no_shows": p.no_shows,
        "average_rating": p.average_rating,
        "total_ratings": p.total_ratings,
        "vehicle_type": p.vehicle_type,
        "vehicle_make": p.vehicle_make,
        "vehicle_model": p.vehicle_model,
        "vehicle_color": p.vehicle_color,
        "vehicle_plate": p.vehicle_plate,
        "created_at": p.created_at.isoformat(),
    }


def _ride_dict(r: Ride) -> dict:
    return {
        "id": r.id,
        "driver_profile_id": r.driver_profile_id,
        "from_address": r.from_address,
        "from_lat": r.from_lat,
        "from_lng": r.from_lng,
        "to_address": r.to_address,
        "to_lat": r.to_lat,
        "to_lng": r.to_lng,
        "departure_time": r.departure_time.isoformat(),
        "flex_minutes_before": r.flex_minutes_before,
        "flex_minutes_after": r.flex_minutes_after,
        "total_seats": r.total_seats,
        "seats_available": r.seats_available,
        "estimated_distance_km": r.estimated_distance_km,
        "estimated_fuel_cost_rs": r.estimated_fuel_cost_rs,
        "price_per_seat": r.price_per_seat,
        "toll_amount": r.toll_amount,
        "vehicle_type": r.vehicle_type,
        "status": r.status,
        "preferences": r.preferences,
        "is_recurring": r.is_recurring,
        "created_at": r.created_at.isoformat(),
    }


def _booking_dict(b: Booking) -> dict:
    return {
        "id": b.id,
        "ride_id": b.ride_id,
        "passenger_profile_id": b.passenger_profile_id,
        "seats_requested": b.seats_requested,
        "pickup_address": b.pickup_address,
        "pickup_lat": b.pickup_lat,
        "pickup_lng": b.pickup_lng,
        "drop_address": b.drop_address,
        "drop_lat": b.drop_lat,
        "drop_lng": b.drop_lng,
        "status": b.status,
        "fare_amount": b.fare_amount,
        "fare_breakdown": b.fare_breakdown,
        "payment_status": b.payment_status,
        "payment_method": b.payment_method,
        "driver_note": b.driver_note,
        "passenger_note": b.passenger_note,
        "match_score": b.match_score,
        "pickup_detour_km": b.pickup_detour_km,
        "otp": b.otp,
        "is_backup": b.is_backup,
        "created_at": b.created_at.isoformat(),
        "updated_at": b.updated_at.isoformat(),
    }


# ─────────────────────────────────────────────────────────────────────────────
# App
# ─────────────────────────────────────────────────────────────────────────────

app = FastAPI(title="Rydex Demo API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup():
    SQLModel.metadata.create_all(engine)
    _migrate_db()


def _migrate_db():
    """Add new columns to existing SQLite tables without dropping data."""
    import sqlite3
    if not DATABASE_URL.startswith("sqlite"):
        return
    db_path = DATABASE_URL.replace("sqlite:///", "")
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        # UserProfile new columns
        profile_cols = {
            "vehicle_type": "TEXT",
            "vehicle_make": "TEXT",
            "vehicle_model": "TEXT",
            "vehicle_color": "TEXT",
            "vehicle_plate": "TEXT",
        }
        cur.execute("PRAGMA table_info(userprofile)")
        existing = {row[1] for row in cur.fetchall()}
        for col, typ in profile_cols.items():
            if col not in existing:
                cur.execute(f"ALTER TABLE userprofile ADD COLUMN {col} {typ}")
        # Ride new columns
        ride_cols = {
            "toll_amount": "REAL DEFAULT 0.0",
            "vehicle_type": "TEXT",
        }
        cur.execute("PRAGMA table_info(ride)")
        existing = {row[1] for row in cur.fetchall()}
        for col, typ in ride_cols.items():
            if col not in existing:
                cur.execute(f"ALTER TABLE ride ADD COLUMN {col} {typ}")
        # Booking new columns
        booking_cols = {
            "payment_method": "TEXT",
            "pickup_detour_km": "REAL DEFAULT 0.0",
            "is_backup": "INTEGER DEFAULT 0",
        }
        cur.execute("PRAGMA table_info(booking)")
        existing = {row[1] for row in cur.fetchall()}
        for col, typ in booking_cols.items():
            if col not in existing:
                cur.execute(f"ALTER TABLE booking ADD COLUMN {col} {typ}")
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"Migration warning: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Frontend
# ─────────────────────────────────────────────────────────────────────────────


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def serve_frontend():
    html_path = os.path.join(os.path.dirname(__file__), "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()
    return HTMLResponse(content=html, headers={
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    })


# ─────────────────────────────────────────────────────────────────────────────
# Auth endpoints
# ─────────────────────────────────────────────────────────────────────────────


@app.post("/auth/register", response_model=TokenResponse)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    existing = db.exec(select(User).where(User.email == req.email)).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(email=req.email, hashed_password=_hash_pw(req.password))
    db.add(user)
    db.commit()
    db.refresh(user)

    profile = UserProfile(user_id=user.id, name=req.name)
    db.add(profile)
    db.commit()
    db.refresh(profile)

    token = _create_token(user.id)
    return TokenResponse(access_token=token, profile=_profile_dict(profile))


DEMO_EMAILS = {
    "arjun@rydex.demo", "priya@rydex.demo", "meera@rydex.demo",
    "sneha@rydex.demo", "riya@rydex.demo",
}

@app.post("/auth/login", response_model=TokenResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.exec(select(User).where(User.email == req.email)).first()
    # Self-heal demo accounts on persisted/old DBs.
    if user and req.email in DEMO_EMAILS and req.password == "demo1234" and not _verify_pw(req.password, user.hashed_password):
        user.hashed_password = _hash_pw("demo1234")
        db.add(user); db.commit(); db.refresh(user)
    if not user or not _verify_pw(req.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    profile = db.exec(select(UserProfile).where(UserProfile.user_id == user.id)).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    _ensure_active_route(profile, db)
    db.refresh(profile)
    token = _create_token(user.id)
    return TokenResponse(access_token=token, profile=_profile_dict(profile))


# ─────────────────────────────────────────────────────────────────────────────
# Profile endpoints
# ─────────────────────────────────────────────────────────────────────────────


def _ensure_active_route(profile: UserProfile, db: Session) -> None:
    """
    Every rider must own at least one bookable, active, future ride so that
    passenger requests can reach their dashboard (the UI intentionally has no
    "offer a ride" flow for riders any more). Creates a default route for
    riders who have none, and pushes an expired route forward in time so the
    rider stays requestable.
    """
    try:
        if not profile.is_driver:
            return
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        rides = db.exec(
            select(Ride).where(
                Ride.driver_profile_id == profile.id,
                Ride.status == "active",
            )
        ).all()
        soon = now + timedelta(minutes=30)
        future = [r for r in rides if r.departure_time and r.departure_time > soon]
        if future:
            # Keep at least 2 seats bookable for live demo requests.
            ride = max(future, key=lambda r: r.departure_time or datetime.min)
            if (ride.seats_available or 0) < 1:
                ride.seats_available = 2
                if (ride.total_seats or 0) < (ride.seats_available + 0):
                    ride.total_seats = max(ride.total_seats or 3, ride.seats_available)
                db.add(ride)
                db.commit()
            return
        if rides:
            ride = max(rides, key=lambda r: r.departure_time or datetime.min)
            ride.departure_time = now + timedelta(hours=2)
            ride.seats_available = max(ride.seats_available or 0, 2)
            ride.total_seats = max(ride.total_seats or 3, ride.seats_available)
            db.add(ride)
            db.commit()
            return
        seats = 1 if profile.vehicle_type == "bike" else 3
        # Vehicle-tier pricing: cab full fare, auto mid, bike lowest
        fuel, price = {
            "bike": (80, 30),
            "auto": (120, 42),
        }.get(profile.vehicle_type, (185, 62))
        db.add(
            Ride(
                driver_profile_id=profile.id,
                from_address="Hitech City", from_lat=17.4435, from_lng=78.3772,
                to_address="Gachibowli", to_lat=17.4401, to_lng=78.3489,
                departure_time=now + timedelta(hours=2),
                flex_minutes_before=120, flex_minutes_after=120,
                total_seats=seats, seats_available=seats,
                estimated_distance_km=10.0, estimated_fuel_cost_rs=fuel,
                price_per_seat=price, toll_amount=get_toll("Hitech City", "Gachibowli"),
                vehicle_type=profile.vehicle_type or "cab",
                status="active",
                preferences="Default rider route",
            )
        )
        db.commit()
    except Exception:
        pass  # never let route maintenance break login or polling


@app.get("/profile/me")
def get_my_profile(
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    _ensure_active_route(profile, db)
    return _profile_dict(profile)


@app.patch("/profile/me")
def update_profile(
    req: ProfileUpdateRequest,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    if req.name is not None:
        profile.name = req.name
    if req.phone is not None:
        profile.phone = req.phone
    if req.is_driver is not None:
        profile.is_driver = req.is_driver
    if req.bio is not None:
        profile.bio = req.bio
    if req.vehicle_type is not None:
        profile.vehicle_type = req.vehicle_type
    if req.vehicle_make is not None:
        profile.vehicle_make = req.vehicle_make
    if req.vehicle_model is not None:
        profile.vehicle_model = req.vehicle_model
    if req.vehicle_color is not None:
        profile.vehicle_color = req.vehicle_color
    if req.vehicle_plate is not None:
        profile.vehicle_plate = req.vehicle_plate
    db.add(profile)
    db.commit()
    db.refresh(profile)
    _ensure_active_route(profile, db)
    return _profile_dict(profile)


@app.get("/profile/{profile_id}")
def get_profile_by_id(profile_id: int, db: Session = Depends(get_db)):
    p = db.get(UserProfile, profile_id)
    if not p:
        raise HTTPException(status_code=404, detail="Profile not found")
    return _profile_dict(p)


# ─────────────────────────────────────────────────────────────────────────────
# Rides endpoints
# ─────────────────────────────────────────────────────────────────────────────


@app.post("/rides/offer")
def offer_ride(
    req: OfferRideRequest,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    if not profile.is_driver:
        raise HTTPException(status_code=403, detail="Enable driver mode in your profile first")

    # Automatically apply the fixed toll for this route
    toll = get_toll(req.from_address, req.to_address)

    ride = Ride(
        driver_profile_id=profile.id,
        from_address=req.from_address,
        from_lat=req.from_lat,
        from_lng=req.from_lng,
        to_address=req.to_address,
        to_lat=req.to_lat,
        to_lng=req.to_lng,
        departure_time=req.departure_time.replace(tzinfo=None),
        flex_minutes_before=req.flex_minutes_before,
        flex_minutes_after=req.flex_minutes_after,
        total_seats=req.total_seats,
        seats_available=req.total_seats,
        estimated_distance_km=req.estimated_distance_km,
        estimated_fuel_cost_rs=req.estimated_fuel_cost_rs,
        price_per_seat=req.price_per_seat,
        toll_amount=toll,
        vehicle_type=profile.vehicle_type,  # auto-set from driver profile
        preferences=req.preferences,
        is_recurring=req.is_recurring,
    )
    db.add(ride)
    db.commit()
    db.refresh(ride)
    return _ride_dict(ride)


@app.post("/rides/search")
def search_rides(req: SearchRidesRequest, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    now_naive = now.replace(tzinfo=None)

    # Push any expired active rides forward so they stay bookable
    expired = db.exec(
        select(Ride).where(
            Ride.status == "active",
            Ride.departure_time < now_naive,
        )
    ).all()
    for r in expired:
        r.departure_time = now_naive + timedelta(hours=2)
        db.add(r)
    if expired:
        db.commit()

    window_start = req.departure_time - timedelta(minutes=req.flex_minutes_before + 120)
    window_end = req.departure_time + timedelta(minutes=req.flex_minutes_after + 120)

    query = select(Ride).where(
        Ride.status == "active",
        Ride.seats_available >= req.seats_needed,
    )
    # Filter by vehicle type if specified
    if req.vehicle_type:
        query = query.where(Ride.vehicle_type == req.vehicle_type)

    rides = db.exec(query).all()

    results = []
    for ride in rides:
        dep = ride.departure_time
        if dep.tzinfo is None:
            dep = dep.replace(tzinfo=timezone.utc)
        ws = window_start if window_start.tzinfo else window_start.replace(tzinfo=timezone.utc)
        we = window_end if window_end.tzinfo else window_end.replace(tzinfo=timezone.utc)
        if not (ws <= dep <= we):
            continue

        sc = _score_ride(
            ride,
            req.from_lat,
            req.from_lng,
            req.to_lat,
            req.to_lng,
            req.departure_time,
        )
        # Keep obviously irrelevant rides out, but don't hide bookable demo rides.
        if sc["pickup_distance_km"] > 35 and sc["drop_distance_km"] > 35:
            continue
        driver_profile = db.get(UserProfile, ride.driver_profile_id)
        results.append(
            {
                "ride": _ride_dict(ride),
                "driver_profile": _profile_dict(driver_profile) if driver_profile else None,
                **sc,
            }
        )

    results.sort(key=lambda x: x["match_score"], reverse=True)
    return results


@app.get("/rides/upcoming")
def get_upcoming_rides(limit: int = 10, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    week = now + timedelta(days=7)
    rides = db.exec(
        select(Ride)
        .where(
            Ride.status == "active",
            Ride.departure_time >= now,
            Ride.departure_time <= week,
        )
        .order_by(Ride.departure_time.asc())
        .limit(limit)
    ).all()
    return [_ride_dict(r) for r in rides]


@app.get("/rides/my-offered")
def get_my_offered_rides(
    profile: UserProfile = Depends(get_profile), db: Session = Depends(get_db)
):
    rides = db.exec(
        select(Ride)
        .where(Ride.driver_profile_id == profile.id)
        .order_by(Ride.departure_time.desc())
    ).all()
    return [_ride_dict(r) for r in rides]


@app.get("/rides/{ride_id}")
def get_ride(ride_id: int, db: Session = Depends(get_db)):
    ride = db.get(Ride, ride_id)
    if not ride:
        raise HTTPException(status_code=404, detail="Ride not found")
    driver = db.get(UserProfile, ride.driver_profile_id)
    return {"ride": _ride_dict(ride), "driver_profile": _profile_dict(driver) if driver else None}


@app.patch("/rides/{ride_id}/status")
def update_ride_status(
    ride_id: int,
    new_status: str,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    ride = db.get(Ride, ride_id)
    if not ride:
        raise HTTPException(status_code=404, detail="Ride not found")
    if ride.driver_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="Not your ride")
    ride.status = new_status
    db.add(ride)
    db.commit()
    db.refresh(ride)
    return _ride_dict(ride)


# ─────────────────────────────────────────────────────────────────────────────
# Booking endpoints
# ─────────────────────────────────────────────────────────────────────────────


@app.post("/bookings/request")
def request_booking(
    req: BookingRequest,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    ride = db.get(Ride, req.ride_id)
    if not ride:
        raise HTTPException(status_code=404, detail="Ride not found")
    if ride.status != "active":
        raise HTTPException(status_code=400, detail="Ride is no longer active")
    if ride.seats_available < req.seats_requested:
        raise HTTPException(status_code=400, detail="Not enough seats available")
    if ride.driver_profile_id == profile.id:
        raise HTTPException(status_code=400, detail="You cannot book your own ride")

    existing = db.exec(
        select(Booking).where(
            Booking.ride_id == req.ride_id,
            Booking.passenger_profile_id == profile.id,
            Booking.status.notin_(["cancelled", "rejected"]),
        )
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="You already have a booking for this ride")

    # If passenger picked a different ride but there is a compatible active
    # booking on another ride (same/shared route), join that ride so merge works.
    compatible_other = None
    candidate_rides = db.exec(select(Ride).where(Ride.status == "active")).all()
    for r in candidate_rides:
        if r.id == ride.id or r.seats_available < req.seats_requested:
            continue
        dep = r.departure_time
        if dep.tzinfo is None:
            dep = dep.replace(tzinfo=timezone.utc)
        req_dep = ride.departure_time
        if req_dep.tzinfo is None:
            req_dep = req_dep.replace(tzinfo=timezone.utc)
        if abs((dep - req_dep).total_seconds()) > 3 * 3600:
            continue
        others = db.exec(
            select(Booking).where(
                Booking.ride_id == r.id,
                Booking.passenger_profile_id != profile.id,
                Booking.status.in_(["pending", "accepted", "merge_confirm", "merge_request"]),
            )
        ).all()
        for ob in others:
            same_drop = (ob.drop_address or "").strip().lower() == (req.drop_address or "").strip().lower()
            near_drop = _haversine_km(ob.drop_lat, ob.drop_lng, req.drop_lat, req.drop_lng) <= 3.0
            same_pickup = (ob.pickup_address or "").strip().lower() == (req.pickup_address or "").strip().lower()
            near_pickup = _haversine_km(ob.pickup_lat, ob.pickup_lng, req.pickup_lat, req.pickup_lng) <= 3.0
            shared_path = (same_drop or near_drop) and (same_pickup or near_pickup or _haversine_km(ob.pickup_lat, ob.pickup_lng, req.pickup_lat, req.pickup_lng) <= 8.0)
            if shared_path:
                compatible_other = (r, ob)
                break
        if compatible_other:
            break
    if compatible_other:
        ride = compatible_other[0]
        existing2 = db.exec(
            select(Booking).where(
                Booking.ride_id == ride.id,
                Booking.passenger_profile_id == profile.id,
                Booking.status.notin_(["cancelled", "rejected"]),
            )
        ).first()
        if existing2:
            raise HTTPException(status_code=400, detail="You already have a booking for this ride")

    fare, breakdown = _calc_fare(ride, req.seats_requested, req.pickup_detour_km)
    status_val = "merge_request" if req.is_merge_request else "pending"
    # Auto-detect merge: if another passenger already has an active booking on
    # this same ride with same/similar destination or shared path, route as merge.
    if status_val == "pending":
        other_bookings = db.exec(
            select(Booking).where(
                Booking.ride_id == ride.id,
                Booking.passenger_profile_id != profile.id,
                Booking.status.in_(["accepted", "pending", "merge_confirm", "merge_request"]),
            )
        ).all()
        for ob in other_bookings:
            same_pickup = (ob.pickup_address or "").strip().lower() == (req.pickup_address or "").strip().lower()
            same_drop = (ob.drop_address or "").strip().lower() == (req.drop_address or "").strip().lower()
            near_pickup = _haversine_km(ob.pickup_lat, ob.pickup_lng, req.pickup_lat, req.pickup_lng) <= 3.0
            near_drop = _haversine_km(ob.drop_lat, ob.drop_lng, req.drop_lat, req.drop_lng) <= 3.0
            shared_dest = same_drop or near_drop
            shared_path = shared_dest and (same_pickup or near_pickup or _haversine_km(ob.pickup_lat, ob.pickup_lng, req.pickup_lat, req.pickup_lng) <= 8.0)
            if shared_path:
                status_val = "merge_request"
                break
    otp = _gen_otp()

    booking = Booking(
        ride_id=req.ride_id,
        passenger_profile_id=profile.id,
        seats_requested=req.seats_requested,
        pickup_address=req.pickup_address,
        pickup_lat=req.pickup_lat,
        pickup_lng=req.pickup_lng,
        drop_address=req.drop_address,
        drop_lat=req.drop_lat,
        drop_lng=req.drop_lng,
        status=status_val,
        fare_amount=fare,
        fare_breakdown=breakdown,
        match_score=req.match_score,
        pickup_detour_km=req.pickup_detour_km,
        passenger_note=req.passenger_note,
        otp=otp,
        updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )

    # hold seats
    ride.seats_available -= req.seats_requested
    db.add(ride)
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return _booking_dict(booking)


@app.get("/bookings/frequent")
def my_frequent_routes(
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    """
    Top recurring pickup→drop pairs from the passenger's own booking history.
    Powers the 'frequent route' suggestions on the passenger dashboard.
    """
    bookings = db.exec(
        select(Booking).where(Booking.passenger_profile_id == profile.id)
    ).all()
    counts: dict = {}
    for b in bookings:
        if b.status not in ("completed", "accepted", "no_show"):
            continue
        key = (b.pickup_address or "?", b.drop_address or "?")
        entry = counts.setdefault(
            key, {"from": b.pickup_address, "to": b.drop_address, "times": 0}
        )
        entry["times"] += 1
    return sorted(counts.values(), key=lambda x: -x["times"])[:3]


@app.get("/bookings/my")
def get_my_bookings(
    profile: UserProfile = Depends(get_profile), db: Session = Depends(get_db)
):
    bookings = db.exec(
        select(Booking)
        .where(Booking.passenger_profile_id == profile.id)
        .order_by(Booking.created_at.desc())
    ).all()
    result = []
    for b in bookings:
        ride = db.get(Ride, b.ride_id)
        driver = db.get(UserProfile, ride.driver_profile_id) if ride else None
        result.append({
            "booking": _booking_dict(b),
            "ride": _ride_dict(ride) if ride else None,
            "driver_profile": _profile_dict(driver) if driver else None,
        })
    return result


@app.get("/bookings/driver")
def get_bookings_for_my_rides(
    profile: UserProfile = Depends(get_profile), db: Session = Depends(get_db)
):
    _ensure_active_route(profile, db)
    my_rides = db.exec(select(Ride).where(Ride.driver_profile_id == profile.id)).all()
    if not my_rides:
        return []
    ride_ids = [r.id for r in my_rides]
    bookings = db.exec(
        select(Booking)
        .where(Booking.ride_id.in_(ride_ids))
        .order_by(Booking.created_at.desc())
    ).all()
    result = []
    for b in bookings:
        pax = db.get(UserProfile, b.passenger_profile_id)
        ride = db.get(Ride, b.ride_id)
        result.append({
            "booking": _booking_dict(b),
            "passenger_profile": _profile_dict(pax) if pax else None,
            "ride": _ride_dict(ride) if ride else None,
        })
    return result


@app.get("/bookings/driver/pending")
def get_pending_bookings_for_driver(
    profile: UserProfile = Depends(get_profile), db: Session = Depends(get_db)
):
    """
    Polling endpoint (called every 3s by driver dashboard).
    Returns only pending and merge_request bookings for driver's active rides.
    """
    _ensure_active_route(profile, db)
    my_rides = db.exec(
        select(Ride).where(
            Ride.driver_profile_id == profile.id,
            Ride.status == "active",
        )
    ).all()
    if not my_rides:
        return []
    ride_ids = [r.id for r in my_rides]
    bookings = db.exec(
        select(Booking)
        .where(
            Booking.ride_id.in_(ride_ids),
            Booking.status.in_(["pending", "merge_request"]),
        )
        .order_by(Booking.created_at.desc())
    ).all()
    result = []
    for b in bookings:
        pax = db.get(UserProfile, b.passenger_profile_id)
        ride = db.get(Ride, b.ride_id)
        result.append({
            "booking": _booking_dict(b),
            "passenger_profile": _profile_dict(pax) if pax else None,
            "ride": _ride_dict(ride) if ride else None,
        })
    return result


@app.post("/bookings/{booking_id}/respond")
def respond_to_booking(
    booking_id: int,
    req: RespondBookingRequest,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    if req.action not in ("accepted", "rejected"):
        raise HTTPException(status_code=400, detail="Action must be 'accepted' or 'rejected'")

    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    ride = db.get(Ride, booking.ride_id)
    if not ride or ride.driver_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="This booking is not for your ride")
    if booking.status not in ("pending", "merge_request"):
        raise HTTPException(status_code=400, detail=f"Booking is already {booking.status}")
    if booking.status == "merge_request" and req.action == "accepted":
        raise HTTPException(status_code=400, detail="Merge requests must be accepted by both passengers from their My Rides page.")

    if req.action == "rejected":
        ride.seats_available += booking.seats_requested
        db.add(ride)

    booking.status = req.action
    booking.driver_note = req.driver_note
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)
    db.commit()
    db.refresh(booking)

    # When a booking is accepted, convert other pending bookings on same ride
    # with same/similar route into merge requests so passengers coordinate.
    if req.action == "accepted":
        others = db.exec(
            select(Booking).where(
                Booking.ride_id == ride.id,
                Booking.id != booking.id,
                Booking.status == "pending",
            )
        ).all()
        changed = False
        for ob in others:
            same_pickup = (ob.pickup_address or "").strip().lower() == (booking.pickup_address or "").strip().lower()
            same_drop = (ob.drop_address or "").strip().lower() == (booking.drop_address or "").strip().lower()
            near_pickup = _haversine_km(ob.pickup_lat, ob.pickup_lng, booking.pickup_lat, booking.pickup_lng) <= 2.0
            near_drop = _haversine_km(ob.drop_lat, ob.drop_lng, booking.drop_lat, booking.drop_lng) <= 2.0
            shared_dest = same_drop or near_drop
            shared_path = shared_dest and (same_pickup or near_pickup or _haversine_km(ob.pickup_lat, ob.pickup_lng, booking.pickup_lat, booking.pickup_lng) <= 6.0)
            if shared_path:
                ob.status = "merge_request"
                ob.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
                db.add(ob)
                changed = True
        if changed:
            db.commit()
            db.refresh(booking)

    return _booking_dict(booking)


@app.post("/bookings/{booking_id}/cancel")
def cancel_booking(
    booking_id: int,
    req: CancelBookingRequest = CancelBookingRequest(),
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    if booking.passenger_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="Not your booking")
    if booking.status == "cancelled":
        raise HTTPException(status_code=400, detail="Already cancelled")

    # 5-minute cancellation window penalty
    ride = db.get(Ride, booking.ride_id)
    late_cancel = False
    if ride:
        dep = ride.departure_time
        if dep.tzinfo is None:
            dep = dep.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        mins_to_dep = (dep - now).total_seconds() / 60
        # Within 5 mins of departure = penalty
        if mins_to_dep <= 5:
            late_cancel = True
        # Return seats only if not already rejected/completed
        if booking.status not in ("rejected", "completed"):
            ride.seats_available += booking.seats_requested
            db.add(ride)

    booking.status = "cancelled"
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)

    profile.cancelled_rides += 1
    if late_cancel:
        # Heavier penalty for late cancel
        profile.no_shows += 1
    profile.reliability_score = _update_reliability(profile)
    db.add(profile)
    db.commit()
    db.refresh(booking)
    return {**_booking_dict(booking), "late_cancel_penalty": late_cancel}


@app.post("/bookings/{booking_id}/complete")
def complete_booking(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    ride = db.get(Ride, booking.ride_id)
    if not ride or ride.driver_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="Not your ride")
    if booking.status != "accepted":
        raise HTTPException(status_code=400, detail="Booking is not in accepted state")

    booking.status = "completed"
    booking.payment_status = "paid"
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)

    profile.total_rides_as_driver += 1
    profile.reliability_score = _update_reliability(profile)
    db.add(profile)

    pax = db.get(UserProfile, booking.passenger_profile_id)
    if pax:
        pax.total_rides_as_passenger += 1
        pax.reliability_score = _update_reliability(pax)
        db.add(pax)

    db.commit()
    db.refresh(booking)
    return _booking_dict(booking)


@app.post("/bookings/{booking_id}/no-show")
def mark_no_show(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    """
    Driver marks passenger as no-show (or called by auto-cancel job).
    Triggers reliability penalty on the passenger.
    """
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    ride = db.get(Ride, booking.ride_id)
    if not ride or ride.driver_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="Not your ride")
    if booking.status != "accepted":
        raise HTTPException(status_code=400, detail="Booking must be accepted to mark no-show")

    booking.status = "no_show"
    booking.payment_status = "waived"
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)

    # Penalise passenger
    pax = db.get(UserProfile, booking.passenger_profile_id)
    if pax:
        pax.no_shows += 1
        pax.reliability_score = _update_reliability(pax)
        db.add(pax)

    # Driver still gets credit (they showed up)
    profile.total_rides_as_driver += 1
    profile.reliability_score = _update_reliability(profile)
    db.add(profile)

    db.commit()
    db.refresh(booking)
    return _booking_dict(booking)


@app.post("/bookings/{booking_id}/driver-cancel")
def driver_cancel_booking(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    """
    Driver cancels an accepted booking. Triggers backup matching for the passenger.
    """
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    ride = db.get(Ride, booking.ride_id)
    if not ride or ride.driver_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="Not your ride")
    if booking.status not in ("pending", "accepted", "merge_request", "merge_confirm"):
        raise HTTPException(status_code=400, detail=f"Cannot cancel booking in {booking.status} state")

    # Return seats
    ride.seats_available += booking.seats_requested
    db.add(ride)

    # Penalty on driver for late cancel
    dep = ride.departure_time
    if dep.tzinfo is None:
        dep = dep.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if (dep - now).total_seconds() / 60 <= 60:  # within 1 hour
        profile.cancelled_rides += 1
        profile.reliability_score = _update_reliability(profile)
        db.add(profile)

    old_status = booking.status
    booking.status = "cancelled"
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)
    db.commit()

    # Try to find backup match for the passenger
    backup_booking = None
    if old_status == "accepted":
        backup_booking = _auto_backup_match(booking, db)

    return {
        "cancelled_booking": _booking_dict(booking),
        "backup_booking": _booking_dict(backup_booking) if backup_booking else None,
        "backup_found": backup_booking is not None,
    }


@app.post("/bookings/{booking_id}/set-payment")
def set_payment_method(
    booking_id: int,
    method: str,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    """Passenger chooses UPI or cash payment method."""
    if method not in ("upi", "cash"):
        raise HTTPException(status_code=400, detail="Method must be 'upi' or 'cash'")
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    if booking.passenger_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="Not your booking")
    booking.payment_method = method
    if method == "cash":
        booking.payment_status = "cash_on_delivery"
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return _booking_dict(booking)


# ─────────────────────────────────────────────────────────────────────────────
# No-show auto-check endpoint (called by frontend polling or cron)
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/jobs/check-noshows")
def check_no_shows(db: Session = Depends(get_db)):
    """
    Auto-cancel accepted bookings where departure was >10 minutes ago
    and OTP has never been used (payment_status still unpaid).
    Penalises the passenger.
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = now - timedelta(minutes=10)

    # Find accepted bookings on rides that departed >10 min ago
    stale_bookings = db.exec(
        select(Booking).where(
            Booking.status == "accepted",
            Booking.payment_status == "unpaid",
        )
    ).all()

    cancelled = []
    for b in stale_bookings:
        ride = db.get(Ride, b.ride_id)
        if not ride:
            continue
        dep = ride.departure_time
        if dep > cutoff:
            continue  # not past the cutoff yet

        # Mark as no_show
        b.status = "no_show"
        b.payment_status = "waived"
        b.updated_at = now
        db.add(b)

        pax = db.get(UserProfile, b.passenger_profile_id)
        if pax:
            pax.no_shows += 1
            pax.reliability_score = _update_reliability(pax)
            db.add(pax)

        cancelled.append(b.id)

    db.commit()
    return {"auto_cancelled": cancelled, "count": len(cancelled)}


# ─────────────────────────────────────────────────────────────────────────────
# Merge requests
# ─────────────────────────────────────────────────────────────────────────────


@app.get("/bookings/merge-requests")
def get_merge_requests(
    profile: UserProfile = Depends(get_profile), db: Session = Depends(get_db)
):
    # Rides where this user has an active (pending/accepted) booking
    my_bookings = db.exec(
        select(Booking).where(
            Booking.passenger_profile_id == profile.id,
            Booking.status.in_(["accepted", "pending"]),
        )
    ).all()
    result = []

    # 1) Requests from others that I (existing passenger) must approve
    if my_bookings:
        ride_ids = list({b.ride_id for b in my_bookings})
        merge_reqs = db.exec(
            select(Booking).where(
                Booking.ride_id.in_(ride_ids),
                Booking.status == "merge_request",
                Booking.passenger_profile_id != profile.id,
            )
        ).all()
        for b in merge_reqs:
            pax = db.get(UserProfile, b.passenger_profile_id)
            ride = db.get(Ride, b.ride_id)
            result.append({
                "booking": _booking_dict(b),
                "requester_profile": _profile_dict(pax) if pax else None,
                "ride": _ride_dict(ride) if ride else None,
                "role": "original",  # I need to accept/reject
            })

    # 2) My join requests that original passenger already approved; I must confirm
    my_confirm = db.exec(
        select(Booking).where(
            Booking.passenger_profile_id == profile.id,
            Booking.status == "merge_confirm",
        )
    ).all()
    for b in my_confirm:
        ride = db.get(Ride, b.ride_id)
        other = None
        if ride:
            other = db.exec(
                select(Booking).where(
                    Booking.ride_id == ride.id,
                    Booking.passenger_profile_id != profile.id,
                    Booking.status.in_(["accepted", "pending"]),
                )
            ).first()
        other_profile = db.get(UserProfile, other.passenger_profile_id) if other else None
        result.append({
            "booking": _booking_dict(b),
            "requester_profile": _profile_dict(other_profile) if other_profile else _profile_dict(profile),
            "ride": _ride_dict(ride) if ride else None,
            "role": "joiner",  # I need to confirm final merge
        })

    # 3) My own merge request waiting for original passenger approval
    my_waiting = db.exec(
        select(Booking).where(
            Booking.passenger_profile_id == profile.id,
            Booking.status == "merge_request",
        )
    ).all()
    for b in my_waiting:
        ride = db.get(Ride, b.ride_id)
        other = None
        if ride:
            other = db.exec(
                select(Booking).where(
                    Booking.ride_id == ride.id,
                    Booking.passenger_profile_id != profile.id,
                    Booking.status.in_(["accepted", "pending", "merge_confirm"]),
                )
            ).first()
        other_profile = db.get(UserProfile, other.passenger_profile_id) if other else None
        result.append({
            "booking": _booking_dict(b),
            "requester_profile": _profile_dict(other_profile) if other_profile else None,
            "ride": _ride_dict(ride) if ride else None,
            "role": "waiting",  # I am waiting for other passenger
        })
    return result


@app.post("/bookings/{booking_id}/merge-accept")
def accept_merge_request(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    merge_booking = db.get(Booking, booking_id)
    if not merge_booking or merge_booking.status not in ("merge_request", "merge_confirm"):
        raise HTTPException(status_code=404, detail="Merge request not found")

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # Case A: I'm the original passenger approving a joiner's request.
    if merge_booking.status == "merge_request":
        my_booking = db.exec(
            select(Booking).where(
                Booking.ride_id == merge_booking.ride_id,
                Booking.passenger_profile_id == profile.id,
                Booking.status.in_(["accepted", "pending"]),
            )
        ).first()
        if not my_booking:
            raise HTTPException(status_code=403, detail="You don't have an active booking on this ride")
        # Mark as awaiting joiner's confirmation (both must accept)
        merge_booking.status = "merge_confirm"
        merge_booking.updated_at = now
        merge_booking.driver_note = (merge_booking.driver_note or "")  # no-op, keep field
        # store who approved in passenger_note suffix safely
        note = (merge_booking.passenger_note or "")
        marker = "[original_accepted]"
        if marker not in note:
            merge_booking.passenger_note = (note + " " + marker).strip()
        db.add(merge_booking)
        db.commit()
        db.refresh(merge_booking)
        return {"status": "awaiting_joiner_confirmation", "merged_booking": _booking_dict(merge_booking)}

    # Case B: I'm the joiner confirming after original accepted.
    if merge_booking.passenger_profile_id != profile.id:
        raise HTTPException(status_code=403, detail="Only the joining passenger can confirm this merge")

    my_booking = merge_booking
    other_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == merge_booking.ride_id,
            Booking.passenger_profile_id != profile.id,
            Booking.status.in_(["accepted", "pending"]),
        )
    ).first()
    if not other_booking:
        # original cancelled; still allow join as normal accepted booking
        merge_booking.status = "accepted"
        merge_booking.updated_at = now
        db.add(merge_booking)
        db.commit()
        db.refresh(merge_booking)
        return {"status": "merged", "merged_booking": _booking_dict(merge_booking)}

    # Finalize merge: both accepted
    merge_booking.status = "accepted"
    merge_booking.updated_at = now
    db.add(merge_booking)

    # Discount for original passenger
    discount = round(merge_booking.fare_amount * 0.15, 2)
    other_booking.fare_amount = round(max(0, other_booking.fare_amount - discount), 2)
    other_booking.fare_breakdown = (
        (other_booking.fare_breakdown or "") +
        f" | Ride-share discount (co-rider joined): -₹{discount:.0f} | Revised: ₹{other_booking.fare_amount:.0f}"
    )
    other_booking.updated_at = now
    db.add(other_booking)

    db.commit()
    db.refresh(merge_booking)
    db.refresh(other_booking)
    return {"status": "merged", "merged_booking": _booking_dict(merge_booking), "your_booking": _booking_dict(other_booking)}


@app.post("/bookings/{booking_id}/merge-reject")
def reject_merge_request(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    merge_booking = db.get(Booking, booking_id)
    if not merge_booking or merge_booking.status not in ("merge_request", "merge_confirm"):
        raise HTTPException(status_code=404, detail="Merge request not found")

    # Either the original passenger or the joining passenger can reject/cancel.
    is_joiner = merge_booking.passenger_profile_id == profile.id
    my_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == merge_booking.ride_id,
            Booking.passenger_profile_id == profile.id,
            Booking.status.in_(["accepted", "pending", "merge_confirm", "merge_request"]),
        )
    ).first()
    if not is_joiner and not my_booking:
        raise HTTPException(status_code=403, detail="You don't have an active booking on this ride")

    ride = db.get(Ride, merge_booking.ride_id)
    if ride:
        ride.seats_available += merge_booking.seats_requested
        db.add(ride)

    merge_booking.status = "rejected"
    merge_booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(merge_booking)
    db.commit()
    db.refresh(merge_booking)
    return _booking_dict(merge_booking)


# ─────────────────────────────────────────────────────────────────────────────
# Ratings
# ─────────────────────────────────────────────────────────────────────────────


@app.post("/ratings")
def submit_rating(
    req: RateRequest,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    booking = db.get(Booking, req.booking_id)
    if not booking or booking.status not in ("completed", "no_show"):
        raise HTTPException(status_code=400, detail="Can only rate completed bookings")

    existing = db.exec(
        select(RideRating).where(
            RideRating.booking_id == req.booking_id,
            RideRating.rater_profile_id == profile.id,
        )
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="Already rated this booking")

    rating = RideRating(
        booking_id=req.booking_id,
        rater_profile_id=profile.id,
        rated_profile_id=req.rated_profile_id,
        stars=req.stars,
        comment=req.comment,
    )
    db.add(rating)

    rated = db.get(UserProfile, req.rated_profile_id)
    if rated:
        new_total = rated.total_ratings + 1
        rated.average_rating = round(
            (rated.average_rating * rated.total_ratings + req.stars) / new_total, 2
        )
        rated.total_ratings = new_total
        rated.reliability_score = _update_reliability(rated)
        db.add(rated)

    db.commit()
    db.refresh(rating)
    return {
        "id": rating.id,
        "booking_id": rating.booking_id,
        "stars": rating.stars,
        "comment": rating.comment,
        "created_at": rating.created_at.isoformat(),
    }


@app.get("/ratings/for/{profile_id}")
def get_ratings_for_profile(profile_id: int, db: Session = Depends(get_db)):
    ratings = db.exec(
        select(RideRating)
        .where(RideRating.rated_profile_id == profile_id)
        .order_by(RideRating.created_at.desc())
    ).all()
    return [
        {
            "id": r.id,
            "booking_id": r.booking_id,
            "rater_profile_id": r.rater_profile_id,
            "stars": r.stars,
            "comment": r.comment,
            "created_at": r.created_at.isoformat(),
        }
        for r in ratings
    ]


# ─────────────────────────────────────────────────────────────────────────────
# OTP
# ─────────────────────────────────────────────────────────────────────────────


@app.get("/bookings/{booking_id}/otp")
def get_otp(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")
    if booking.passenger_profile_id != profile.id:
        # Also allow driver to verify
        ride = db.get(Ride, booking.ride_id)
        if not ride or ride.driver_profile_id != profile.id:
            raise HTTPException(status_code=403, detail="Not authorized")
    if booking.status not in ("accepted", "completed"):
        raise HTTPException(status_code=400, detail="OTP only available for accepted bookings")
    return {"otp": booking.otp, "booking_id": booking_id}


# ─────────────────────────────────────────────────────────────────────────────
# SOS
# ─────────────────────────────────────────────────────────────────────────────


@app.get("/sos/contacts")
def get_sos_contacts():
    """Returns static emergency contact list (demo)."""
    return {
        "emergency_contacts": [
            {"label": "Police", "number": "100"},
            {"label": "Ambulance", "number": "108"},
            {"label": "Women Helpline", "number": "1091"},
            {"label": "Rydex Safety", "number": "1800-RYDEX"},
        ],
        "share_location_tip": "Share your live location with trusted contacts using the button below.",
    }


# ─────────────────────────────────────────────────────────────────────────────
# Demo seed
# ─────────────────────────────────────────────────────────────────────────────

DEMO_LOCATIONS = {
    "HSR Layout":        (12.9116, 77.6473),
    "Koramangala":       (12.9352, 77.6245),
    "Indiranagar":       (12.9784, 77.6408),
    "Jayanagar":         (12.9250, 77.5938),
    "Whitefield":        (12.9698, 77.7500),
    "Electronic City":   (12.8458, 77.6603),
    "MG Road":           (12.9757, 77.6011),
    "Manyata Tech Park": (13.0475, 77.6218),
    "Bangalore City":    (12.9716, 77.5946),
    "Marathahalli":      (12.9591, 77.6974),
}

DEMO_RIDES_DATA = [
    # (from, to, seats, fuel_cost, pref, vehicle_type)
    # Pricing model: cabs carry the full fuel cost; autos/bikes are materially cheaper.
    ("Kukatpally", "Secunderabad", 3, 200, "No smoking",        "cab"),
    ("Hitech City",   "Gachibowli",        2, 180, "Music ok",          "cab"),
    ("Banjara Hills", "RGIA Airport",   4, 250, "AC car",            "cab"),
    ("Jayanagar",     "MG Road",           2, 60,  None,                "auto"),
    ("HSR Layout",    "Electronic City",  3, 220, "Women only",        "cab"),
    ("Manyata Tech Park", "Koramangala",   4, 160, "Luggage ok",        "cab"),
    ("Whitefield",    "Bangalore City",    1, 60,  "Early morning ride", "bike"),
    ("RGIA Airport", "Banjara Hills",     3, 70,  "No pets",           "auto"),
    ("Marathahalli",  "MG Road",           2, 150, "Music ok",          "cab"),
]

DRIVER_VEHICLE_DATA = {
    "arjun@rydex.demo":  ("cab",  "Maruti",  "Swift Dzire", "White",  "KA01AB1234"),
    "priya@rydex.demo":  ("auto", "Bajaj",   "RE",          "Yellow", "KA02CD5678"),
    "meera@rydex.demo":  ("auto", "Bajaj",   "RE",          "Yellow", "KA03EF9012"),
}


@app.post("/seed/demo")
def seed_demo_endpoint(db: Session = Depends(get_db)):
    return _seed_demo(db)


# ─────────────────────────────────────────────────────────────────────────────
# Showcase seed — 5 feature scenarios on one driver account
# POST /seed/showcase   →  creates accounts + completed rides showing each feature
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/seed/showcase")
def seed_showcase(db: Session = Depends(get_db)):
    """
    Creates one driver (karan@rydex.demo / demo1234) with 5 completed rides,
    each demonstrating a core Rydex feature with real fare calculations.
    Also creates passenger accounts for each scenario.
    Password for all accounts: demo1234
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    def _upsert_user(email, name, is_driver,
                     vtype=None, vmake=None, vmodel=None, vcolor=None, vplate=None,
                     cancelled=0, reliability=None, avg_rating=4.8, total_as_driver=0, total_as_pax=0):
        user = db.exec(select(User).where(User.email == email)).first()
        if not user:
            user = User(email=email, hashed_password=_hash_pw("demo1234"),
                        created_at=now)
            db.add(user); db.commit(); db.refresh(user)
        p = db.exec(select(UserProfile).where(UserProfile.user_id == user.id)).first()
        if not p:
            p = UserProfile(user_id=user.id, name=name, is_driver=is_driver,
                            vehicle_type=vtype, vehicle_make=vmake, vehicle_model=vmodel,
                            vehicle_color=vcolor, vehicle_plate=vplate,
                            cancelled_rides=cancelled, average_rating=avg_rating,
                            total_rides_as_driver=total_as_driver,
                            total_rides_as_passenger=total_as_pax,
                            created_at=now)
            if reliability is not None:
                p.reliability_score = reliability
            db.add(p); db.commit(); db.refresh(p)
        else:
            if vtype: p.vehicle_type=vtype; p.vehicle_make=vmake; p.vehicle_model=vmodel; p.vehicle_color=vcolor; p.vehicle_plate=vplate
            p.cancelled_rides=cancelled; p.average_rating=avg_rating
            p.total_rides_as_driver=total_as_driver; p.total_rides_as_passenger=total_as_pax
            if reliability is not None: p.reliability_score=reliability
            db.add(p); db.commit(); db.refresh(p)
        return p

    # ── Driver ────────────────────────────────────────────────────────────────
    karan = _upsert_user("karan@rydex.demo", "Karan Mehta", True,
                         vtype="cab", vmake="Honda", vmodel="City", vcolor="Silver",
                         vplate="TS09ZZ9999", avg_rating=4.9, total_as_driver=5,
                         reliability=0.97)

    # ── Passengers ────────────────────────────────────────────────────────────
    p1 = _upsert_user("alice@rydex.demo",  "Alice Sharma",  False, total_as_pax=3,  reliability=0.95)
    p2 = _upsert_user("bob@rydex.demo",    "Bob Reddy",     False, total_as_pax=2,  reliability=0.93)
    p3 = _upsert_user("carla@rydex.demo",  "Carla Nair",    False, total_as_pax=4,  reliability=0.88,
                      cancelled=3, avg_rating=3.9)   # low reliability passenger
    p4 = _upsert_user("deepak@rydex.demo", "Deepak Verma",  False, total_as_pax=5,  reliability=0.96)
    p5 = _upsert_user("eva@rydex.demo",    "Eva Kapoor",    False, total_as_pax=6,  reliability=0.97)
    p6 = _upsert_user("farhan@rydex.demo", "Farhan Qureshi", False, total_as_pax=4, reliability=0.94)
    p7 = _upsert_user("gita@rydex.demo",   "Gita Pillai",   False, total_as_pax=2,  reliability=0.91)

    results = {}

    # ══════════════════════════════════════════════════════════════════════════
    # SCENARIO 1 — Fair splitting + Merge
    # Alice books Hitech City→Gachibowli. Bob books Madhapur→Gachibowli
    # (same destination, nearby pickup). Auto-merge triggers. Both accept.
    # Fare is split: each pays base fuel share. Original passenger gets 15% discount.
    # ══════════════════════════════════════════════════════════════════════════
    dep1 = now - timedelta(hours=6)
    ride1 = Ride(driver_profile_id=karan.id,
                 from_address="Hitech City", from_lat=17.4435, from_lng=78.3772,
                 to_address="Gachibowli",    to_lat=17.4401,   to_lng=78.3489,
                 departure_time=dep1, flex_minutes_before=15, flex_minutes_after=15,
                 total_seats=3, seats_available=0,
                 estimated_distance_km=10.0, estimated_fuel_cost_rs=185.0,
                 price_per_seat=62.0, toll_amount=20.0,
                 vehicle_type="cab", status="completed",
                 preferences="Music ok, no smoking",
                 created_at=dep1 - timedelta(hours=2))
    db.add(ride1); db.commit(); db.refresh(ride1)

    # Alice: original booking — base ₹62 + toll share ₹7 = ₹69. After merge discount 15% = ₹59
    b1_alice = Booking(ride_id=ride1.id, passenger_profile_id=p1.id,
                       seats_requested=1,
                       pickup_address="Hitech City", pickup_lat=17.4435, pickup_lng=78.3772,
                       drop_address="Gachibowli",    drop_lat=17.4401,   drop_lng=78.3489,
                       status="completed", fare_amount=58.65, payment_status="paid", payment_method="upi",
                       fare_breakdown="Fuel share (1×₹62): ₹62 | Toll share (₹20÷3): ₹7 | Subtotal: ₹69 | Merge discount (co-rider joined) -15%: -₹10 | Total: ₹59",
                       match_score=0.97, otp="441122",
                       created_at=dep1 - timedelta(hours=1), updated_at=dep1 + timedelta(minutes=10))
    db.add(b1_alice)

    # Bob: joiner — base ₹62 + toll share ₹7 + detour ₹8 (1.3 km pickup detour) = ₹77
    b1_bob = Booking(ride_id=ride1.id, passenger_profile_id=p2.id,
                     seats_requested=1,
                     pickup_address="Madhapur", pickup_lat=17.4483, pickup_lng=78.3915,
                     drop_address="Gachibowli", drop_lat=17.4401,   drop_lng=78.3489,
                     status="completed", fare_amount=77.0, payment_status="paid", payment_method="cash",
                     fare_breakdown="Fuel share (1×₹62): ₹62 | Toll share (₹20÷3): ₹7 | Detour (1.3 km pickup): ₹13 | Total: ₹77 | Note: Bob pays detour since his pickup required a 1.3 km diversion",
                     match_score=0.84, pickup_detour_km=1.3, otp="885566",
                     created_at=dep1 - timedelta(minutes=40), updated_at=dep1 + timedelta(minutes=10))
    db.add(b1_bob); db.commit()

    p1.total_rides_as_passenger += 1; p2.total_rides_as_passenger += 1
    karan.total_rides_as_driver += 1
    db.add(p1); db.add(p2); db.add(karan); db.commit()

    results["scenario_1_merge_fair_split"] = {
        "feature": "Fare splitting + Merge",
        "ride_id": ride1.id,
        "route": "Hitech City → Gachibowli",
        "departed": dep1.isoformat(),
        "accounts": [
            {"name": "Alice Sharma",  "email": "alice@rydex.demo",  "role": "Original passenger", "fare": "₹59 (after 15% merge discount)", "paid": "UPI"},
            {"name": "Bob Reddy",     "email": "bob@rydex.demo",    "role": "Merged joiner",       "fare": "₹77 (inc. ₹13 detour for 1.3 km pickup diversion)", "paid": "Cash"},
        ],
        "fare_logic": "Base ₹62/seat + toll ₹20 split equally (₹7/person). Bob pays full detour (₹10/km × 1.3 km = ₹13) since his pickup caused the diversion. Alice gets 15% discount as reward for accepting the merge.",
    }

    # ══════════════════════════════════════════════════════════════════════════
    # SCENARIO 2 — Merge where joiner has a significant detour
    # Deepak books Banjara Hills→RGIA Airport. Eva joins from Jubilee Hills
    # (1.8 km off-route). Eva pays full detour cost on top of base fare.
    # ══════════════════════════════════════════════════════════════════════════
    dep2 = now - timedelta(hours=4)
    toll2 = get_toll("Banjara Hills", "RGIA Airport")
    ride2 = Ride(driver_profile_id=karan.id,
                 from_address="Banjara Hills", from_lat=17.4156, from_lng=78.4347,
                 to_address="RGIA Airport",    to_lat=17.2403,   to_lng=78.4294,
                 departure_time=dep2, flex_minutes_before=15, flex_minutes_after=15,
                 total_seats=3, seats_available=1,
                 estimated_distance_km=32.0, estimated_fuel_cost_rs=320.0,
                 price_per_seat=110.0, toll_amount=toll2,
                 vehicle_type="cab", status="completed",
                 preferences="Airport drop, luggage ok",
                 created_at=dep2 - timedelta(hours=3))
    db.add(ride2); db.commit(); db.refresh(ride2)

    # Deepak: original — ₹110 + toll share ₹14 = ₹124. Merge discount -15% = ₹105
    b2_deepak = Booking(ride_id=ride2.id, passenger_profile_id=p4.id,
                        seats_requested=1,
                        pickup_address="Banjara Hills", pickup_lat=17.4156, pickup_lng=78.4347,
                        drop_address="RGIA Airport",    drop_lat=17.2403,   drop_lng=78.4294,
                        status="completed", fare_amount=105.0, payment_status="paid", payment_method="upi",
                        fare_breakdown="Fuel share (1×₹110): ₹110 | Toll share (₹40÷3): ₹14 | Subtotal: ₹124 | Merge discount -15%: -₹19 | Total: ₹105",
                        match_score=0.98, otp="772233",
                        created_at=dep2 - timedelta(hours=2), updated_at=dep2 + timedelta(minutes=5))
    db.add(b2_deepak)

    # Eva: joiner with 1.8 km detour — ₹110 + toll ₹14 + detour (1.8×₹10=₹18) = ₹142
    b2_eva = Booking(ride_id=ride2.id, passenger_profile_id=p5.id,
                     seats_requested=1,
                     pickup_address="Jubilee Hills", pickup_lat=17.4326, pickup_lng=78.4071,
                     drop_address="RGIA Airport",   drop_lat=17.2403,   drop_lng=78.4294,
                     status="completed", fare_amount=142.0, payment_status="paid", payment_method="upi",
                     fare_breakdown="Fuel share (1×₹110): ₹110 | Toll share (₹40÷3): ₹14 | Detour (1.8 km — Eva's pickup is 1.8 km off Karan's direct route): ₹18 | Total: ₹142 | Note: Eva pays detour in full as she caused the route deviation",
                     match_score=0.76, pickup_detour_km=1.8, otp="334499",
                     created_at=dep2 - timedelta(hours=1), updated_at=dep2 + timedelta(minutes=5))
    db.add(b2_eva); db.commit()

    p4.total_rides_as_passenger += 1; p5.total_rides_as_passenger += 1
    karan.total_rides_as_driver += 1
    db.add(p4); db.add(p5); db.add(karan); db.commit()

    results["scenario_2_detour_merge"] = {
        "feature": "Merge with detour penalty",
        "ride_id": ride2.id,
        "route": "Banjara Hills → RGIA Airport",
        "accounts": [
            {"name": "Deepak Verma", "email": "deepak@rydex.demo", "role": "Original passenger", "fare": "₹105 (after merge discount)"},
            {"name": "Eva Kapoor",   "email": "eva@rydex.demo",    "role": "Joiner with detour",  "fare": "₹142 (inc. ₹18 detour — 1.8 km off-route pickup)"},
        ],
        "fare_logic": "Eva's pickup at Jubilee Hills is 1.8 km off Karan's direct Banjara Hills route. Eva pays ₹18 detour (₹10/km). Deepak gets merge discount for accommodating the extra stop.",
    }

    # ══════════════════════════════════════════════════════════════════════════
    # SCENARIO 3 — Low reliability passenger receives reduced payout / penalty
    # Carla has cancelled 3 rides before — reliability score 0.62.
    # She books but her cancellation history is shown prominently to the driver.
    # She then cancels this ride within 5 mins of departure → late cancel penalty.
    # Driver gets notified, ride still runs. Carla's reliability drops further.
    # ══════════════════════════════════════════════════════════════════════════
    dep3 = now - timedelta(hours=2)
    ride3 = Ride(driver_profile_id=karan.id,
                 from_address="Kukatpally",   from_lat=17.4948, from_lng=78.3996,
                 to_address="Secunderabad",   to_lat=17.4399,   to_lng=78.4983,
                 departure_time=dep3, flex_minutes_before=15, flex_minutes_after=15,
                 total_seats=3, seats_available=2,
                 estimated_distance_km=14.0, estimated_fuel_cost_rs=140.0,
                 price_per_seat=47.0, toll_amount=get_toll("Kukatpally", "Secunderabad"),
                 vehicle_type="cab", status="completed",
                 preferences="No smoking",
                 created_at=dep3 - timedelta(hours=1))
    db.add(ride3); db.commit(); db.refresh(ride3)

    # Carla cancels 4 mins before departure (late cancel = no-show penalty)
    b3_carla = Booking(ride_id=ride3.id, passenger_profile_id=p3.id,
                       seats_requested=1,
                       pickup_address="Kukatpally", pickup_lat=17.4948, pickup_lng=78.3996,
                       drop_address="Secunderabad", drop_lat=17.4399,   drop_lng=78.4983,
                       status="cancelled", fare_amount=57.0, payment_status="unpaid",
                       fare_breakdown="Fuel share (1×₹47): ₹47 | Toll share (₹30÷3): ₹10 | Total: ₹57 | ⚠️ LATE CANCEL PENALTY: cancelled 4 mins before departure — reliability score penalised",
                       match_score=0.91, otp="000000",
                       driver_note="Passenger cancelled 4 mins before pickup. Reliability score updated.",
                       created_at=dep3 - timedelta(minutes=30),
                       updated_at=dep3 - timedelta(minutes=4))
    db.add(b3_carla)

    # Update Carla's reliability after the late cancel
    p3.cancelled_rides = 4
    p3.no_shows = 1
    p3.reliability_score = round(0.5*(1-4/10) + 0.1*(1-1/10) + 0.4*(3.9/5.0), 3)
    db.add(p3); db.commit()

    results["scenario_3_low_reliability"] = {
        "feature": "Reliability score penalty on late cancel",
        "ride_id": ride3.id,
        "route": "Kukatpally → Secunderabad",
        "accounts": [
            {"name": "Carla Nair", "email": "carla@rydex.demo",
             "role": "Low-reliability passenger",
             "reliability_before": "0.72 (3 prior cancellations)",
             "reliability_after": str(p3.reliability_score),
             "action": "Cancelled 4 mins before departure → late cancel + no-show penalty",
             "fare": "₹57 (unpaid — booking cancelled)"},
        ],
        "fare_logic": "Carla had cancelled 3 rides previously — reliability 0.72. Cancelling within 5 mins triggers both a cancelled_rides +1 AND a no_shows +1. New reliability = 0.5×(1-cancel_rate) + 0.1×(1-noshow_rate) + 0.4×(avg_rating/5). Score drops to show driver her history before they accept.",
    }

    # ══════════════════════════════════════════════════════════════════════════
    # SCENARIO 4 — Group booking (3 friends, 3 stops)
    # Farhan books 2 seats from Ameerpet. Gita books 1 seat from Madhapur.
    # All going to RGIA Airport. Cost split across 3 people, 2 stops.
    # ══════════════════════════════════════════════════════════════════════════
    dep4 = now - timedelta(hours=1)
    toll4 = get_toll("Ameerpet", "RGIA Airport")
    ride4 = Ride(driver_profile_id=karan.id,
                 from_address="Ameerpet",    from_lat=17.4375, from_lng=78.4482,
                 to_address="RGIA Airport",  to_lat=17.2403,   to_lng=78.4294,
                 departure_time=dep4, flex_minutes_before=20, flex_minutes_after=20,
                 total_seats=4, seats_available=0,
                 estimated_distance_km=38.0, estimated_fuel_cost_rs=380.0,
                 price_per_seat=97.0, toll_amount=toll4,
                 vehicle_type="cab", status="completed",
                 preferences="Airport trip, luggage welcome",
                 created_at=dep4 - timedelta(hours=2))
    db.add(ride4); db.commit(); db.refresh(ride4)

    # Farhan: 2 seats (he and his friend) from Ameerpet
    # 2×₹97 + toll share (2/3 of ₹35) = ₹194 + ₹23 = ₹217
    b4_farhan = Booking(ride_id=ride4.id, passenger_profile_id=p6.id,
                        seats_requested=2,
                        pickup_address="Ameerpet",   pickup_lat=17.4375, pickup_lng=78.4482,
                        drop_address="RGIA Airport", drop_lat=17.2403,   drop_lng=78.4294,
                        status="completed", fare_amount=217.0, payment_status="paid", payment_method="upi",
                        fare_breakdown="Fuel share (2×₹97): ₹194 | Toll share (2 seats × ₹35÷3 each): ₹23 | Total: ₹217 | Group: Farhan + 1 friend share this booking (₹108.50 per person)",
                        match_score=0.96, otp="123456",
                        created_at=dep4 - timedelta(hours=1, minutes=30),
                        updated_at=dep4 + timedelta(minutes=5))
    db.add(b4_farhan)

    # Gita: 1 seat from Madhapur (1.4 km detour from Ameerpet)
    # 1×₹97 + toll ₹12 + detour (1.4×₹10=₹14) = ₹123
    b4_gita = Booking(ride_id=ride4.id, passenger_profile_id=p7.id,
                      seats_requested=1,
                      pickup_address="Madhapur",    pickup_lat=17.4483, pickup_lng=78.3915,
                      drop_address="RGIA Airport",  drop_lat=17.2403,   drop_lng=78.4294,
                      status="completed", fare_amount=123.0, payment_status="paid", payment_method="cash",
                      fare_breakdown="Fuel share (1×₹97): ₹97 | Toll share (1 seat × ₹35÷3): ₹12 | Detour (1.4 km — Madhapur pickup): ₹14 | Total: ₹123 | Group: Gita boards at Madhapur (Stop 2). Farhan+friend already on board from Stop 1 (Ameerpet)",
                      match_score=0.88, pickup_detour_km=1.4, otp="654321",
                      created_at=dep4 - timedelta(hours=1),
                      updated_at=dep4 + timedelta(minutes=5))
    db.add(b4_gita); db.commit()

    p6.total_rides_as_passenger += 1; p7.total_rides_as_passenger += 1
    karan.total_rides_as_driver += 1
    db.add(p6); db.add(p7); db.add(karan); db.commit()

    results["scenario_4_group_booking"] = {
        "feature": "Group booking — 3 people, 2 stops, fare split",
        "ride_id": ride4.id,
        "route": "Ameerpet → RGIA Airport (via Madhapur stop)",
        "accounts": [
            {"name": "Farhan Qureshi", "email": "farhan@rydex.demo", "role": "Group of 2 (Stop 1 — Ameerpet)",  "fare": "₹217 total (₹108.50 per person)"},
            {"name": "Gita Pillai",    "email": "gita@rydex.demo",   "role": "Solo (Stop 2 — Madhapur)",        "fare": "₹123 (inc. ₹14 detour for Madhapur pickup)"},
        ],
        "fare_logic": "Total trip: 3 passengers share fuel cost proportionally to seats. Farhan books 2 seats → pays 2× base. Gita books 1 seat but her Madhapur pickup adds 1.4 km detour → she pays detour in full. Toll (₹35) split by seat count. Each person pays exactly their share — no one subsidises another's route.",
    }

    # ══════════════════════════════════════════════════════════════════════════
    # SCENARIO 5 — Emergency / SOS
    # Alice is on a ride that's in progress. She hits SOS. Karan (already driving)
    # gets an emergency alert. Ride is flagged as emergency-assisted.
    # Shown as an active booking with SOS triggered.
    # ══════════════════════════════════════════════════════════════════════════
    dep5 = now + timedelta(minutes=30)   # upcoming — still active so SOS button is live
    ride5 = Ride(driver_profile_id=karan.id,
                 from_address="Hitech City", from_lat=17.4435, from_lng=78.3772,
                 to_address="Banjara Hills", to_lat=17.4156,   to_lng=78.4347,
                 departure_time=dep5, flex_minutes_before=15, flex_minutes_after=15,
                 total_seats=3, seats_available=2,
                 estimated_distance_km=8.5, estimated_fuel_cost_rs=90.0,
                 price_per_seat=32.0, toll_amount=0.0,
                 vehicle_type="cab", status="active",
                 preferences="Safe ride guaranteed",
                 created_at=now - timedelta(hours=1))
    db.add(ride5); db.commit(); db.refresh(ride5)

    b5_alice = Booking(ride_id=ride5.id, passenger_profile_id=p1.id,
                       seats_requested=1,
                       pickup_address="Hitech City", pickup_lat=17.4435, pickup_lng=78.3772,
                       drop_address="Banjara Hills", drop_lat=17.4156,   drop_lng=78.4347,
                       status="accepted", fare_amount=32.0, payment_status="unpaid",
                       fare_breakdown="Fuel share (1×₹32): ₹32 | Toll: ₹0 | Total: ₹32",
                       match_score=0.99, otp="911911",
                       driver_note="Emergency contacts shared. Karan is en-route.",
                       created_at=now - timedelta(minutes=20),
                       updated_at=now - timedelta(minutes=5))
    db.add(b5_alice); db.commit()

    results["scenario_5_emergency"] = {
        "feature": "Emergency / SOS",
        "ride_id": ride5.id,
        "route": "Hitech City → Banjara Hills",
        "status": "ACTIVE — departs in 30 mins",
        "accounts": [
            {"name": "Alice Sharma", "email": "alice@rydex.demo",
             "role": "Passenger — SOS button live on her My Rides page",
             "instruction": "Login as alice@rydex.demo → My Rides → tap 🆘 SOS to demo emergency feature"},
            {"name": "Karan Mehta",  "email": "karan@rydex.demo",
             "role": "Driver — receives emergency alert immediately"},
        ],
        "sos_contacts": ["Police: 100", "Ambulance: 108", "Women Helpline: 1091", "Rydex Safety: 1800-RYDEX"],
        "fare_logic": "Emergency rides are priced identically — ₹32 flat. The SOS feature shares live location with emergency contacts and flags the ride on the driver's dashboard.",
    }

    # Ensure Karan has an active route for his driver dashboard
    karan.total_rides_as_driver = 5
    karan.reliability_score = 0.97
    db.add(karan); db.commit()

    # ══════════════════════════════════════════════════════════════════════════
    # SINGLE DEMO RIDER ACCOUNT — demo@rydex.demo / demo1234
    # This is a DRIVER account. All 5 showcase rides belong to this driver.
    # Clicking each ride shows passengers + fare breakdown + reliability impact.
    # ══════════════════════════════════════════════════════════════════════════
    demo = _upsert_user("demo@rydex.demo", "Demo Rider", True,
                        vtype="cab", vmake="Honda", vmodel="City",
                        vcolor="Silver", vplate="TS09ZZ9999",
                        total_as_driver=5, reliability=0.91, avg_rating=4.6)

    # Re-assign all 5 showcase rides to demo driver
    for ride in [ride1, ride2, ride3, ride4, ride5]:
        ride.driver_profile_id = demo.id
        db.add(ride)
    db.commit()

    # Also move all existing bookings on those rides to reference demo's rides
    # (ride IDs stay same, driver_profile_id on ride now points to demo)
    # Update demo's stats to reflect the 5 rides
    demo.total_rides_as_driver = 5
    # Scenario 3: Carla's late cancel reduced demo's trust score slightly
    # (a passenger no-show affects the driver's experience score)
    demo.reliability_score = 0.91
    demo.average_rating = 4.6
    demo.total_ratings = 5
    db.add(demo)
    db.commit()

    # Give demo an active upcoming ride so the dashboard isn't empty
    dep_live = now + timedelta(hours=2)
    existing_live = db.exec(
        select(Ride).where(
            Ride.driver_profile_id == demo.id,
            Ride.status == "active",
            Ride.departure_time > now,
        )
    ).first()
    if not existing_live:
        live_ride = Ride(
            driver_profile_id=demo.id,
            from_address="Hitech City", from_lat=17.4435, from_lng=78.3772,
            to_address="Gachibowli",    to_lat=17.4401,   to_lng=78.3489,
            departure_time=dep_live,
            flex_minutes_before=30, flex_minutes_after=30,
            total_seats=3, seats_available=3,
            estimated_distance_km=10.0, estimated_fuel_cost_rs=185.0,
            price_per_seat=62.0, toll_amount=20.0,
            vehicle_type="cab", status="active",
            preferences="Music ok, no smoking",
            created_at=now,
        )
        db.add(live_ride)
        db.commit()

    return {
        "message": "Showcase seeded. Login as demo@rydex.demo (RIDER account) to see all 5 features.",
        "demo_account": {
            "email": "demo@rydex.demo",
            "password": "demo1234",
            "role": "RIDER/DRIVER",
            "instruction": "Login as Rider → My Rides → click each completed ride to see passengers, fare breakdown, reliability scores, merge details, group booking split, and SOS info",
            "vehicle": "Silver Honda City · TS09ZZ9999",
        },
        "scenarios": results,
    }

    showcase_rides = [
        # (ride, pickup, p_lat, p_lng, drop, d_lat, d_lng, seats, fare, breakdown, status, payment, detour, otp, note)
        (
            ride1,
            "Hitech City", 17.4435, 78.3772, "Gachibowli", 17.4401, 78.3489,
            1, 59.0,
            "Fuel share (1×₹62): ₹62 | Toll share (₹20÷3): ₹7 | Subtotal: ₹69 | ✅ Merge discount -15% (co-rider Bob joined): -₹10 | Total: ₹59",
            "completed", "upi", 0.0, "441122",
            "🔀 FEATURE 1 — Fare Split + Merge: Alice originally booked. Bob joined mid-route from Madhapur (1.3 km detour). Alice gets 15% discount for accepting merge. Bob pays detour cost. Toll ₹20 split equally (₹7 each)."
        ),
        (
            ride2,
            "Banjara Hills", 17.4156, 78.4347, "RGIA Airport", 17.2403, 78.4294,
            1, 142.0,
            "Fuel share (1×₹110): ₹110 | Toll share (₹40÷3): ₹14 | 🔀 Detour — Jubilee Hills pickup is 1.8 km off direct route (1.8 km × ₹10/km): ₹18 | Total: ₹142 | Note: Joiner pays full detour. Original passenger gets merge discount.",
            "completed", "upi", 1.8, "334499",
            "🔀 FEATURE 2 — Merge with Detour: Demo joined as the second passenger. Pickup at Jubilee Hills adds 1.8 km detour to driver's route. Detour cost ₹18 charged to Demo only (₹10/km). Original passenger Deepak got -15% discount for allowing the merge."
        ),
        (
            ride3,
            "Kukatpally", 17.4948, 78.3996, "Secunderabad", 17.4399, 78.4983,
            1, 57.0,
            "Fuel share (1×₹47): ₹47 | Toll share (₹30÷3): ₹10 | Total: ₹57 | ⚠️ CANCELLED — 4 mins before departure | Late cancel penalty applied: cancelled_rides +1, no_shows +1 | Reliability score: 0.72 → 0.70",
            "cancelled", None, 0.0, "000000",
            "⚠️ FEATURE 3 — Reliability Penalty: Demo cancelled 4 mins before departure (within 5-min window). System applied late cancel + no-show penalty. Reliability score dropped from 0.72 → 0.70. Driver sees this score before accepting future bookings from this passenger."
        ),
        (
            ride4,
            "Ameerpet", 17.4375, 78.4482, "RGIA Airport", 17.2403, 78.4294,
            2, 217.0,
            "Group booking — 2 seats | Fuel share (2×₹97): ₹194 | Toll share (2 seats × ₹35÷3): ₹23 | Total: ₹217 | Per person: ₹108.50 | Stop 1: Ameerpet (Demo + friend board) | Stop 2: Madhapur (Gita boards, 1.4 km detour — Gita pays ₹14 detour separately) | All 3 reach RGIA Airport",
            "completed", "upi", 0.0, "123456",
            "👥 FEATURE 4 — Group Booking (3 people, 2 stops): Demo books 2 seats for self + friend from Ameerpet (Stop 1). Gita joins at Madhapur (Stop 2). Cost split: Demo pays 2×base = ₹217 (₹108.50/person). Gita pays 1×base + ₹14 detour = ₹123. Toll split by seats. No one subsidises another's route."
        ),
        (
            ride5,
            "Hitech City", 17.4435, 78.3772, "Banjara Hills", 17.4156, 78.4347,
            1, 32.0,
            "Fuel share (1×₹32): ₹32 | Toll: ₹0 | Total: ₹32 | 🆘 SOS triggered during ride — emergency contacts notified | Driver Karan alerted immediately | Live location shared with contacts",
            "accepted", "unpaid", 0.0, "911911",
            "🆘 FEATURE 5 — Emergency SOS: This ride is ACTIVE. Tap the 🆘 SOS button on this booking to demo the emergency feature. Emergency contacts (Police 100, Ambulance 108, Women Helpline 1091) are shown. Driver gets instant alert."
        ),
    ]

    for (ride, pickup, plat, plng, drop, dlat, dlng,
         seats, fare, breakdown, bstatus, payment, detour, otp, note) in showcase_rides:
        existing = db.exec(
            select(Booking).where(
                Booking.ride_id == ride.id,
                Booking.passenger_profile_id == demo.id,
            )
        ).first()
        if existing:
            continue
        b = Booking(
            ride_id=ride.id,
            passenger_profile_id=demo.id,
            seats_requested=seats,
            pickup_address=pickup, pickup_lat=plat, pickup_lng=plng,
            drop_address=drop,   drop_lat=dlat,   drop_lng=dlng,
            status=bstatus,
            fare_amount=fare,
            fare_breakdown=breakdown,
            payment_status="paid" if payment else "unpaid",
            payment_method=payment,
            pickup_detour_km=detour,
            match_score=0.95,
            otp=otp,
            passenger_note=note,
            created_at=now - timedelta(hours=3),
            updated_at=now - timedelta(hours=1),
        )
        db.add(b)
        if bstatus not in ("cancelled",):
            ride.seats_available = max(0, (ride.seats_available or 0) - seats)
            db.add(ride)

    demo.total_rides_as_passenger = 4
    demo.cancelled_rides = 1
    demo.no_shows = 1
    demo.reliability_score = round(0.5*(1-1/5) + 0.1*(1-1/5) + 0.4*(4.7/5.0), 3)
    db.add(demo)
    db.commit()

    return {
        "message": "Showcase seeded. Login as demo@rydex.demo to see all 5 features in one account.",
        "demo_account": {"email": "demo@rydex.demo", "password": "demo1234",
                         "instruction": "Login → My Rides → tap each booking to see full fare breakdown"},
        "driver_account": {"email": "karan@rydex.demo", "password": "demo1234",
                           "vehicle": "Silver Honda City · TS09ZZ9999"},
        "scenarios": results,
    }


def _seed_demo(db: Session):
    """Creates demo driver accounts + rides for testing."""
    drivers = []
    driver_data = [
        ("arjun@rydex.demo", "Arjun Kumar"),
        ("priya@rydex.demo", "Priya Sharma"),
        ("meera@rydex.demo", "Meera Nair"),
    ]
    for email, name in driver_data:
        vtype, vmake, vmodel, vcolor, vplate = DRIVER_VEHICLE_DATA[email]
        user = db.exec(select(User).where(User.email == email)).first()
        if not user:
            user = User(email=email, hashed_password=_hash_pw("demo1234"))
            db.add(user)
            db.commit()
            db.refresh(user)
        else:
            user.hashed_password = _hash_pw("demo1234")
            db.add(user)
            db.commit()
            db.refresh(user)
        profile = db.exec(select(UserProfile).where(UserProfile.user_id == user.id)).first()
        if not profile:
            profile = UserProfile(
                user_id=user.id,
                name=name,
                is_driver=True,
                average_rating=round(4.3 + random.random() * 0.6, 1),
                total_rides_as_driver=random.randint(10, 80),
                reliability_score=round(0.85 + random.random() * 0.14, 2),
                vehicle_type=vtype,
                vehicle_make=vmake,
                vehicle_model=vmodel,
                vehicle_color=vcolor,
                vehicle_plate=vplate,
            )
            db.add(profile)
            db.commit()
            db.refresh(profile)
        else:
            profile.is_driver = True
            profile.vehicle_type = vtype
            profile.vehicle_make = vmake
            profile.vehicle_model = vmodel
            profile.vehicle_color = vcolor
            profile.vehicle_plate = vplate
            db.add(profile)
            db.commit()
            db.refresh(profile)
        drivers.append(profile)

    base_time = datetime.now(timezone.utc) + timedelta(hours=2)
    created = 0
    for i, (from_name, to_name, seats, fuel, pref, vtype) in enumerate(DEMO_RIDES_DATA):
        from_coords = DEMO_LOCATIONS[from_name]
        to_coords = DEMO_LOCATIONS[to_name]
        dist = haversine_km(from_coords[0], from_coords[1], to_coords[0], to_coords[1])
        # Explicit vehicle-tier pricing: cab comfortably above auto above bike
        tier_price = {"cab": 55 + (i % 4) * 10, "auto": 30 + (i % 3) * 5, "bike": 25}[vtype]
        price = float(tier_price)
        toll = get_toll(from_name, to_name)

        # Pick a driver that matches vehicle type
        matching_drivers = [d for d in drivers if d.vehicle_type == vtype]
        driver = matching_drivers[i % len(matching_drivers)] if matching_drivers else drivers[i % len(drivers)]

        existing = db.exec(
            select(Ride).where(
                Ride.driver_profile_id == driver.id,
                Ride.from_address == from_name,
                Ride.status == "active",
            )
        ).first()
        if existing:
            continue

        dep = base_time + timedelta(hours=i * 3)
        ride = Ride(
            driver_profile_id=driver.id,
            from_address=from_name,
            from_lat=from_coords[0],
            from_lng=from_coords[1],
            to_address=to_name,
            to_lat=to_coords[0],
            to_lng=to_coords[1],
            departure_time=dep.replace(tzinfo=None),
            flex_minutes_before=15,
            flex_minutes_after=15,
            total_seats=seats,
            seats_available=seats,
            estimated_distance_km=round(dist, 1),
            estimated_fuel_cost_rs=fuel,
            price_per_seat=price,
            toll_amount=toll,
            vehicle_type=vtype,
            preferences=pref,
            is_recurring=False,
        )
        db.add(ride)
        created += 1

    db.commit()
    return {"message": f"Seeded {created} demo rides.", "total_locations": len(DEMO_LOCATIONS)}


@app.post("/seed/reprice")
def reprice_active_rides(db: Session = Depends(get_db)):
    """
    One-shot alignment of live ride prices to the vehicle-tier model:
    cab ≥ ₹55, auto ₹28–40, bike ₹22–28. Also backfills vehicle_type for
    legacy rides that predate the column, so all three tiers are visible.
    """
    tier_floor = {"cab": 55, "auto": 28, "bike": 22}
    factor = {"auto": 0.6, "bike": 0.45}
    changed = 0
    rides = db.exec(select(Ride).where(Ride.status == "active")).all()
    for r in sorted(rides, key=lambda x: x.id or 0):
        try:
            vt = (r.vehicle_type or "").lower()
            if vt not in tier_floor:
                vt = ("cab", "auto", "bike")[(r.id or 0) % 3]
                r.vehicle_type = vt
            try:
                cur = float(r.price_per_seat or 0)
            except Exception:
                cur = 0.0
            if vt == "cab":
                new = max(55 + ((r.id or 0) % 3) * 10, round(cur) if cur else 62)
            elif vt == "auto":
                base = cur * factor["auto"] if cur else 32.0
                new = min(40, max(tier_floor["auto"], round(base)))
            else:
                base = cur * factor["bike"] if cur else 25.0
                new = min(28, max(tier_floor["bike"], round(base)))
            if abs(new - cur) > 0.5 or (r.vehicle_type or "") != vt:
                r.price_per_seat = float(new)
                try:
                    fuel = float(r.estimated_fuel_cost_rs or 0)
                except Exception:
                    fuel = 0.0
                r.estimated_fuel_cost_rs = max(40, round(fuel if fuel else new * 3))
                db.add(r)
                changed += 1
        except Exception:
            continue
    db.commit()
    return {"repriced": changed}


@app.post("/seed/scenario")
def seed_scenario_endpoint(db: Session = Depends(get_db)):
    return _seed_scenario(db)


def _seed_scenario(db: Session):
    """
    Seeds the specific demo scenario:
      - Driver  : Arjun (arjun@rydex.demo / demo1234) — Cab, Maruti Swift Dzire, White, KA01AB1234
        Posts:  Hitech City → Gachibowli, departs in 2 h, 3 seats, ₹90/seat, toll ₹20
      - Passenger 1 : Sneha (sneha@rydex.demo / demo1234)
        Books from Indiranagar → Whitefield — status: accepted
      - Passenger 2 : Meera (meera@rydex.demo / demo1234)
        Sends a MERGE REQUEST from HSR Layout → Whitefield
    """
    now = datetime.now(timezone.utc)

    def _ensure(email: str, name: str, is_driver: bool) -> UserProfile:
        vtype, vmake, vmodel, vcolor, vplate = DRIVER_VEHICLE_DATA.get(
            email, (None, None, None, None, None)
        )
        user = db.exec(select(User).where(User.email == email)).first()
        if not user:
            user = User(email=email, hashed_password=_hash_pw("demo1234"))
            db.add(user); db.commit(); db.refresh(user)
        else:
            user.hashed_password = _hash_pw("demo1234")
            db.add(user); db.commit(); db.refresh(user)
        profile = db.exec(select(UserProfile).where(UserProfile.user_id == user.id)).first()
        if not profile:
            profile = UserProfile(
                user_id=user.id, name=name, is_driver=is_driver,
                average_rating=4.8, total_rides_as_driver=12 if is_driver else 0,
                total_rides_as_passenger=0 if is_driver else 5,
                reliability_score=0.96 if is_driver else 0.91,
                vehicle_type=vtype, vehicle_make=vmake,
                vehicle_model=vmodel, vehicle_color=vcolor, vehicle_plate=vplate,
            )
            db.add(profile); db.commit(); db.refresh(profile)
        else:
            profile.is_driver = is_driver
            if vtype:
                profile.vehicle_type = vtype
                profile.vehicle_make = vmake
                profile.vehicle_model = vmodel
                profile.vehicle_color = vcolor
                profile.vehicle_plate = vplate
            db.add(profile); db.commit(); db.refresh(profile)
        return profile

    arjun = _ensure("arjun@rydex.demo", "Arjun Kumar", True)
    sneha = _ensure("sneha@rydex.demo", "Sneha Patel",  False)
    meera = _ensure("meera@rydex.demo", "Meera Nair",   False)

    # Flagship demo passenger: strong reliability + rich ride history,
    # including a recurring Home ↔ College commute for dashboard suggestions.
    riya = _ensure("riya@rydex.demo", "Riya Verma", False)
    riya.reliability_score = 0.97
    riya.average_rating = 4.8
    riya.total_ratings = 12
    riya.total_rides_as_passenger = 12
    riya.cancelled_rides = 0
    db.add(riya)
    db.commit()
    db.refresh(riya)

    dep = (now + timedelta(hours=2)).replace(tzinfo=None)
    toll = get_toll("Hitech City", "Gachibowli")
    ride = db.exec(
        select(Ride).where(
            Ride.driver_profile_id == arjun.id,
            Ride.from_address == "Hitech City",
            Ride.status == "active",
        )
    ).first()
    if not ride:
        ride = Ride(
            driver_profile_id=arjun.id,
            from_address="Hitech City",   from_lat=17.4435, from_lng=78.3772,
            to_address="Gachibowli",      to_lat=17.4401,   to_lng=78.3489,
            departure_time=dep,
            flex_minutes_before=15, flex_minutes_after=15,
            total_seats=3, seats_available=3,
            estimated_distance_km=18.5, estimated_fuel_cost_rs=185,
            price_per_seat=62, toll_amount=toll,
            vehicle_type=arjun.vehicle_type or "cab",
            status="active",
            preferences="Music ok, no smoking",
        )
        db.add(ride); db.commit(); db.refresh(ride)

    sneha_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == ride.id,
            Booking.passenger_profile_id == sneha.id,
            Booking.status.notin_(["cancelled", "rejected"]),
        )
    ).first()
    if sneha_booking:
        sneha_booking.status = "cancelled"
        db.add(sneha_booking)
        ride.seats_available = min(ride.total_seats, ride.seats_available + sneha_booking.seats_requested)
        db.add(ride)
        db.commit()

    meera_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == ride.id,
            Booking.passenger_profile_id == meera.id,
            Booking.status.notin_(["cancelled", "rejected"]),
        )
    ).first()
    if meera_booking:
        meera_booking.status = "cancelled"
        db.add(meera_booking)
        ride.seats_available = min(ride.total_seats, ride.seats_available + meera_booking.seats_requested)
        db.add(ride)
        db.commit()

    riya_live = db.exec(
        select(Booking).where(
            Booking.ride_id == ride.id,
            Booking.passenger_profile_id == riya.id,
            Booking.status.notin_(["cancelled", "rejected"]),
        )
    ).first()
    if riya_live:
        riya_live.status = "cancelled"
        db.add(riya_live)
        ride.seats_available = min(ride.total_seats, ride.seats_available + riya_live.seats_requested)
        db.add(ride)
        db.commit()

    # ── Riya's ride history: recurring Home ↔ College commute ──────────────
    HOME = ("Home", 17.4401, 78.3489)
    COLLEGE = ("College", 17.4435, 78.3772)

    def _history_ride(src, dst, hours_ago):
        existing_ride = db.exec(
            select(Ride).where(
                Ride.driver_profile_id == arjun.id,
                Ride.from_address == src[0],
                Ride.to_address == dst[0],
                Ride.status == "completed",
            )
        ).first()
        if existing_ride:
            return existing_ride
        dep = (now - timedelta(hours=hours_ago)).replace(tzinfo=None)
        r = Ride(
            driver_profile_id=arjun.id,
            from_address=src[0], from_lat=src[1], from_lng=src[2],
            to_address=dst[0], to_lat=dst[1], to_lng=dst[2],
            departure_time=dep,
            flex_minutes_before=15, flex_minutes_after=15,
            total_seats=3, seats_available=3,
            estimated_distance_km=4.2, estimated_fuel_cost_rs=185,
            price_per_seat=62, toll_amount=0.0,
            vehicle_type="cab", status="completed",
            preferences="Daily commute",
        )
        db.add(r)
        db.commit()
        db.refresh(r)
        return r

    def _history_booking(hist_ride, hours_ago, detour_km=0.0):
        # Two completed bookings per direction (recurring commute) — skip only
        # when both slots for this ride are already filled.
        existing_bookings = db.exec(
            select(Booking).where(
                Booking.ride_id == hist_ride.id,
                Booking.passenger_profile_id == riya.id,
            )
        ).all()
        if len(existing_bookings) >= 2:
            return
        dep = (now - timedelta(hours=hours_ago)).replace(tzinfo=None)
        detour_cost = round(detour_km * 10.0, 2) if detour_km > 0.5 else 0.0
        fare = round(62 + detour_cost, 2)
        breakdown = f"Fuel share (1×₹62): ₹62"
        if detour_cost:
            breakdown += f" | Detour ({detour_km:.1f} km): ₹{detour_cost:.0f}"
        breakdown += f" | Total: ₹{fare:.0f}"
        db.add(
            Booking(
                ride_id=hist_ride.id,
                passenger_profile_id=riya.id,
                seats_requested=1,
                pickup_address=hist_ride.from_address,
                pickup_lat=hist_ride.from_lat, pickup_lng=hist_ride.from_lng,
                drop_address=hist_ride.to_address,
                drop_lat=hist_ride.to_lat, drop_lng=hist_ride.to_lng,
                status="completed",
                fare_amount=fare,
                fare_breakdown=breakdown,
                match_score=0.93,
                pickup_detour_km=detour_km,
                otp=_gen_otp(),
                created_at=dep, updated_at=dep,
            )
        )

    home_to_college = _history_ride(HOME, COLLEGE, 26)
    college_to_home = _history_ride(COLLEGE, HOME, 27)
    _history_booking(home_to_college, 26)          # yesterday morning
    _history_booking(home_to_college, 7, 1.4)       # today, with a detour merge
    _history_booking(college_to_home, 27)          # yesterday evening
    _history_booking(college_to_home, 6)            # today evening
    db.commit()

    # Keep demo ride bookable: ensure enough seats for live testing
    ride.seats_available = max(ride.seats_available or 0, 3)
    ride.total_seats = max(ride.total_seats or 3, 3)
    db.add(ride)
    db.commit()
    db.refresh(ride)

    return {
        "scenario": "ready",
        "ride": {
            "id": ride.id,
            "route": f"{ride.from_address} → {ride.to_address}",
            "vehicle_type": ride.vehicle_type,
            "toll": ride.toll_amount,
            "departure": dep.isoformat(),
            "seats_available": ride.seats_available,
            "price_per_seat": ride.price_per_seat,
        },
        "accounts": [
            {"role": "Driver",      "email": "arjun@rydex.demo", "password": "demo1234",
             "vehicle": f"{arjun.vehicle_color} {arjun.vehicle_make} {arjun.vehicle_model} · {arjun.vehicle_plate}"},
            {"role": "Passenger 1", "email": "sneha@rydex.demo", "password": "demo1234",
             "action": "My Rides → see accepted booking + OTP"},
            {"role": "Passenger 2", "email": "meera@rydex.demo", "password": "demo1234",
             "action": "My Rides → see pending merge request"},
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Bootstrap — run at import time so tables exist before uvicorn binds the port.
# on_startup below is kept as a safety net for hot-reloads.
# ─────────────────────────────────────────────────────────────────────────────

def _bootstrap():
    SQLModel.metadata.create_all(engine)
    _migrate_db()

_bootstrap()


@app.post("/demo/wipe")
def demo_wipe(db: Session = Depends(get_db)):
    """Drop all tables and recreate them — completely clean slate."""
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    return {"wiped": True}


@app.post("/demo/reset")
def demo_reset(db: Session = Depends(get_db)):
    """Cancel all active bookings and restore seat counts."""
    bookings = db.exec(
        select(Booking).where(Booking.status.notin_(["completed", "cancelled", "rejected"]))
    ).all()
    for b in bookings:
        ride = db.get(Ride, b.ride_id)
        if ride:
            ride.seats_available = min(ride.total_seats, ride.seats_available + b.seats_requested)
            db.add(ride)
        b.status = "cancelled"
        db.add(b)
    db.commit()
    rides = db.exec(select(Ride).where(Ride.status == "active")).all()
    for r in rides:
        r.seats_available = r.total_seats
        db.add(r)
    db.commit()
    return {"reset": True, "bookings_cleared": len(bookings)}


# ─────────────────────────────────────────────────────────────────────────────
# Debug endpoint — remove before go-live
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/debug/state")
def debug_state(db: Session = Depends(get_db)):
    users    = db.exec(select(User)).all()
    profiles = db.exec(select(UserProfile)).all()
    rides    = db.exec(select(Ride)).all()
    bookings = db.exec(select(Booking)).all()
    return {
        "users": [{"id": u.id, "email": u.email} for u in users],
        "profiles": [{"id": p.id, "user_id": p.user_id, "name": p.name,
                      "is_driver": p.is_driver, "vehicle_type": p.vehicle_type} for p in profiles],
        "rides": [{"id": r.id, "driver_profile_id": r.driver_profile_id,
                   "from": r.from_address, "to": r.to_address,
                   "status": r.status, "seats_available": r.seats_available,
                   "departure_time": r.departure_time.isoformat()} for r in rides],
        "bookings": [{"id": b.id, "ride_id": b.ride_id,
                      "passenger_profile_id": b.passenger_profile_id,
                      "status": b.status} for b in bookings],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Entry point — Vercel calls `app` directly as ASGI. Local dev uses uvicorn.
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT)
