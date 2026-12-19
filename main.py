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
    status: str = "active"  # active | cancelled | completed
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
    status: str = "pending"  # pending | accepted | rejected | completed | cancelled | merge_request
    fare_amount: float
    fare_breakdown: Optional[str] = None
    payment_status: str = "unpaid"
    driver_note: Optional[str] = None
    passenger_note: Optional[str] = None
    match_score: float = 0.0
    otp: Optional[str] = None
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
        "score_breakdown": (
            f"Pickup proximity ({pickup_km:.1f} km): {pickup_score:.2f} | "
            f"Drop proximity ({drop_km:.1f} km): {drop_score:.2f} | "
            f"Direction alignment: {direction_score:.2f} | "
            f"Time match: {time_score:.2f} | "
            f"Total: {total:.2f}"
        ),
    }


def _calc_fare(ride: Ride, seats: int, detour_km: float) -> tuple[float, str]:
    base = ride.price_per_seat * seats
    detour_surcharge = round(detour_km * 10, 0) if detour_km > 0.5 else 0.0
    total = base + detour_surcharge
    breakdown = (
        f"Base ({seats}x ₹{ride.price_per_seat:.0f}): ₹{base:.0f} | "
        f"Detour surcharge: ₹{detour_surcharge:.0f} | "
        f"Total: ₹{total:.0f} | "
        f"Driver fuel share: ₹{ride.estimated_fuel_cost_rs:.0f} over {ride.estimated_distance_km:.0f} km"
    )
    return total, breakdown


def _gen_otp() -> str:
    return "".join(random.choices(string.digits, k=6))


def _update_reliability(profile: UserProfile) -> float:
    total = profile.total_rides_as_driver + profile.total_rides_as_passenger
    if total == 0:
        return 1.0
    cancel_rate = profile.cancelled_rides / max(1, total)
    score = 0.6 * (1 - cancel_rate) + 0.4 * (profile.average_rating / 5.0)
    return round(max(0.0, min(1.0, score)), 3)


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
        "driver_note": b.driver_note,
        "passenger_note": b.passenger_note,
        "match_score": b.match_score,
        "otp": b.otp,
        "created_at": b.created_at.isoformat(),
        "updated_at": b.updated_at.isoformat(),
    }


# ─────────────────────────────────────────────────────────────────────────────
# App
# ─────────────────────────────────────────────────────────────────────────────

app = FastAPI(title="Rydex Demo API", version="1.0.0")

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


# ─────────────────────────────────────────────────────────────────────────────
# Frontend
# ─────────────────────────────────────────────────────────────────────────────


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def serve_frontend():
    html_path = os.path.join(os.path.dirname(__file__), "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return f.read()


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


@app.post("/auth/login", response_model=TokenResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.exec(select(User).where(User.email == req.email)).first()
    if not user or not _verify_pw(req.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    profile = db.exec(select(UserProfile).where(UserProfile.user_id == user.id)).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    token = _create_token(user.id)
    return TokenResponse(access_token=token, profile=_profile_dict(profile))


# ─────────────────────────────────────────────────────────────────────────────
# Profile endpoints
# ─────────────────────────────────────────────────────────────────────────────


@app.get("/profile/me")
def get_my_profile(profile: UserProfile = Depends(get_profile)):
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
    db.add(profile)
    db.commit()
    db.refresh(profile)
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
    window_start = req.departure_time - timedelta(minutes=req.flex_minutes_before + 120)
    window_end = req.departure_time + timedelta(minutes=req.flex_minutes_after + 120)

    rides = db.exec(
        select(Ride).where(
            Ride.status == "active",
            Ride.seats_available >= req.seats_needed,
        )
    ).all()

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
        select(Ride).where(
            Ride.status == "active",
            Ride.departure_time >= now,
            Ride.departure_time <= week,
        ).limit(limit)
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

    fare, breakdown = _calc_fare(ride, req.seats_requested, req.pickup_detour_km)
    status_val = "merge_request" if req.is_merge_request else "pending"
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
        result.append({"booking": _booking_dict(b), "ride": _ride_dict(ride) if ride else None})
    return result


@app.get("/bookings/driver")
def get_bookings_for_my_rides(
    profile: UserProfile = Depends(get_profile), db: Session = Depends(get_db)
):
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

    if req.action == "rejected":
        ride.seats_available += booking.seats_requested
        db.add(ride)

    booking.status = req.action
    booking.driver_note = req.driver_note
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return _booking_dict(booking)


@app.post("/bookings/{booking_id}/cancel")
def cancel_booking(
    booking_id: int,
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

    if booking.status not in ("rejected", "completed"):
        ride = db.get(Ride, booking.ride_id)
        if ride:
            ride.seats_available += booking.seats_requested
            db.add(ride)

    booking.status = "cancelled"
    booking.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(booking)

    profile.cancelled_rides += 1
    profile.reliability_score = _update_reliability(profile)
    db.add(profile)
    db.commit()
    db.refresh(booking)
    return _booking_dict(booking)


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


# ─────────────────────────────────────────────────────────────────────────────
# Merge requests
# ─────────────────────────────────────────────────────────────────────────────


@app.get("/bookings/merge-requests")
def get_merge_requests(
    profile: UserProfile = Depends(get_profile), db: Session = Depends(get_db)
):
    # Rides where this user has an accepted booking
    my_accepted = db.exec(
        select(Booking).where(
            Booking.passenger_profile_id == profile.id,
            Booking.status == "accepted",
        )
    ).all()
    if not my_accepted:
        return []

    ride_ids = [b.ride_id for b in my_accepted]
    merge_reqs = db.exec(
        select(Booking).where(
            Booking.ride_id.in_(ride_ids),
            Booking.status == "merge_request",
            Booking.passenger_profile_id != profile.id,
        )
    ).all()

    result = []
    for b in merge_reqs:
        pax = db.get(UserProfile, b.passenger_profile_id)
        ride = db.get(Ride, b.ride_id)
        result.append({
            "booking": _booking_dict(b),
            "requester_profile": _profile_dict(pax) if pax else None,
            "ride": _ride_dict(ride) if ride else None,
        })
    return result


@app.post("/bookings/{booking_id}/merge-accept")
def accept_merge_request(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    merge_booking = db.get(Booking, booking_id)
    if not merge_booking or merge_booking.status != "merge_request":
        raise HTTPException(status_code=404, detail="Merge request not found")

    my_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == merge_booking.ride_id,
            Booking.passenger_profile_id == profile.id,
            Booking.status == "accepted",
        )
    ).first()
    if not my_booking:
        raise HTTPException(status_code=403, detail="You don't have an accepted booking on this ride")

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    merge_booking.status = "accepted"
    merge_booking.updated_at = now
    db.add(merge_booking)

    # Give the original passenger a ride-share discount
    discount = merge_booking.fare_amount * 0.15
    my_booking.fare_amount = round(my_booking.fare_amount - discount, 2)
    my_booking.fare_breakdown = (
        (my_booking.fare_breakdown or "") +
        f" | Ride-share discount (new co-rider joined): -₹{discount:.0f} | Revised: ₹{my_booking.fare_amount:.0f}"
    )
    my_booking.updated_at = now
    db.add(my_booking)

    db.commit()
    db.refresh(merge_booking)
    db.refresh(my_booking)
    return {"merged_booking": _booking_dict(merge_booking), "your_booking": _booking_dict(my_booking)}


@app.post("/bookings/{booking_id}/merge-reject")
def reject_merge_request(
    booking_id: int,
    profile: UserProfile = Depends(get_profile),
    db: Session = Depends(get_db),
):
    merge_booking = db.get(Booking, booking_id)
    if not merge_booking or merge_booking.status != "merge_request":
        raise HTTPException(status_code=404, detail="Merge request not found")

    my_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == merge_booking.ride_id,
            Booking.passenger_profile_id == profile.id,
            Booking.status == "accepted",
        )
    ).first()
    if not my_booking:
        raise HTTPException(status_code=403, detail="You don't have an accepted booking on this ride")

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
    if not booking or booking.status != "completed":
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
    "HSR Layout":       (12.9116, 77.6473),
    "Koramangala":      (12.9352, 77.6245),
    "Indiranagar":      (12.9784, 77.6408),
    "Jayanagar":        (12.9250, 77.5938),
    "Whitefield":       (12.9698, 77.7500),
    "Electronic City":  (12.8458, 77.6603),
    "MG Road":          (12.9757, 77.6011),
    "Manyata Tech Park":(13.0475, 77.6218),
    "Bangalore City":   (12.9716, 77.5946),
}

DEMO_RIDES_DATA = [
    ("HSR Layout", "Manyata Tech Park", 3, 200, "No smoking"),
    ("Koramangala", "Whitefield", 2, 180, "Music ok"),
    ("Indiranagar", "Electronic City", 4, 250, "AC car"),
    ("Jayanagar", "MG Road", 2, 100, None),
    ("HSR Layout", "Electronic City", 3, 220, "Women only"),
    ("Manyata Tech Park", "Koramangala", 4, 160, "Luggage ok"),
    ("Whitefield", "Bangalore City", 2, 300, "Early morning ride"),
    ("Electronic City", "Indiranagar", 3, 240, "No pets"),
]


@app.post("/seed/demo")
def seed_demo(db: Session = Depends(get_db)):
    """Creates demo driver accounts + rides for testing."""
    # Create a system driver if not exists
    drivers = []
    driver_data = [
        ("arjun@rydex.demo", "Arjun Kumar"),
        ("priya@rydex.demo", "Priya Sharma"),
        ("meera@rydex.demo", "Meera Nair"),
    ]
    for email, name in driver_data:
        user = db.exec(select(User).where(User.email == email)).first()
        if not user:
            user = User(email=email, hashed_password=_hash_pw("demo1234"))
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
            )
            db.add(profile)
            db.commit()
            db.refresh(profile)
        else:
            profile.is_driver = True
            db.add(profile)
            db.commit()
            db.refresh(profile)
        drivers.append(profile)

    base_time = datetime.now(timezone.utc) + timedelta(hours=2)
    created = 0
    for i, (from_name, to_name, seats, fuel, pref) in enumerate(DEMO_RIDES_DATA):
        from_coords = DEMO_LOCATIONS[from_name]
        to_coords = DEMO_LOCATIONS[to_name]
        dist = haversine_km(from_coords[0], from_coords[1], to_coords[0], to_coords[1])
        price = round(fuel / seats, 0)
        driver = drivers[i % len(drivers)]

        # Check if already seeded (avoid duplicates)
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
            preferences=pref,
            is_recurring=False,
        )
        db.add(ride)
        created += 1

    db.commit()
    return {"message": f"Seeded {created} demo rides.", "total_locations": len(DEMO_LOCATIONS)}


@app.post("/seed/scenario")
def seed_scenario(db: Session = Depends(get_db)):
    """
    Seeds the specific demo scenario:
      - Driver  : Arjun (arjun@rydex.demo / demo1234)
        Posts:  Koramangala → Whitefield, departs in 2 h, 3 seats, ₹90/seat
      - Passenger 1 : Sneha (sneha@rydex.demo / demo1234)
        Books from Indiranagar → Whitefield  (midway pickup, same destination)
        Status → accepted by driver
      - Passenger 2 : Meera (meera@rydex.demo / demo1234)
        Sends a MERGE REQUEST from HSR Layout → Whitefield
        (Sneha can accept / reject the merge from her app)

    Call this once before your demo. Everyone logs in on their own device.
    """
    now = datetime.now(timezone.utc)

    # ── Helper: get-or-create user+profile ──────────────────────────────────
    def _ensure(email: str, name: str, is_driver: bool) -> UserProfile:
        user = db.exec(select(User).where(User.email == email)).first()
        if not user:
            user = User(email=email, hashed_password=_hash_pw("demo1234"))
            db.add(user); db.commit(); db.refresh(user)
        profile = db.exec(select(UserProfile).where(UserProfile.user_id == user.id)).first()
        if not profile:
            profile = UserProfile(
                user_id=user.id, name=name, is_driver=is_driver,
                average_rating=4.8, total_rides_as_driver=12 if is_driver else 0,
                total_rides_as_passenger=0 if is_driver else 5,
                reliability_score=0.96 if is_driver else 0.91,
            )
            db.add(profile); db.commit(); db.refresh(profile)
        else:
            profile.is_driver = is_driver
            db.add(profile); db.commit(); db.refresh(profile)
        return profile

    arjun  = _ensure("arjun@rydex.demo",  "Arjun Kumar",  True)
    sneha  = _ensure("sneha@rydex.demo",  "Sneha Patel",  False)
    meera  = _ensure("meera@rydex.demo",  "Meera Nair",   False)

    # ── Ride: Koramangala → Whitefield ──────────────────────────────────────
    dep = (now + timedelta(hours=2)).replace(tzinfo=None)
    ride = db.exec(
        select(Ride).where(
            Ride.driver_profile_id == arjun.id,
            Ride.from_address == "Koramangala",
            Ride.status == "active",
        )
    ).first()
    if not ride:
        ride = Ride(
            driver_profile_id=arjun.id,
            from_address="Koramangala",   from_lat=12.9352, from_lng=77.6245,
            to_address="Whitefield",      to_lat=12.9698,   to_lng=77.7500,
            departure_time=dep,
            flex_minutes_before=15, flex_minutes_after=15,
            total_seats=3, seats_available=3,
            estimated_distance_km=18.5, estimated_fuel_cost_rs=185,
            price_per_seat=62, status="active",
            preferences="Music ok, no smoking",
        )
        db.add(ride); db.commit(); db.refresh(ride)

    # ── Sneha books from Indiranagar (midway) → Whitefield ──────────────────
    sneha_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == ride.id,
            Booking.passenger_profile_id == sneha.id,
            Booking.status.notin_(["cancelled", "rejected"]),
        )
    ).first()
    if not sneha_booking:
        otp_s = _gen_otp()
        sneha_booking = Booking(
            ride_id=ride.id,
            passenger_profile_id=sneha.id,
            seats_requested=1,
            pickup_address="Indiranagar",   pickup_lat=12.9784, pickup_lng=77.6408,
            drop_address="Whitefield",      drop_lat=12.9698,   drop_lng=77.7500,
            status="accepted",
            fare_amount=62.0,
            fare_breakdown="Base (1×₹62): ₹62 | Detour: ₹0 | Total: ₹62",
            match_score=0.87,
            otp=otp_s,
            created_at=now.replace(tzinfo=None),
            updated_at=now.replace(tzinfo=None),
        )
        db.add(sneha_booking)
        ride.seats_available = max(0, ride.seats_available - 1)
        db.add(ride)
        db.commit(); db.refresh(sneha_booking)

    # ── Meera sends merge request from HSR Layout → Whitefield ───────────────
    meera_booking = db.exec(
        select(Booking).where(
            Booking.ride_id == ride.id,
            Booking.passenger_profile_id == meera.id,
            Booking.status.notin_(["cancelled", "rejected"]),
        )
    ).first()
    if not meera_booking:
        otp_m = _gen_otp()
        meera_booking = Booking(
            ride_id=ride.id,
            passenger_profile_id=meera.id,
            seats_requested=1,
            pickup_address="HSR Layout",    pickup_lat=12.9116, pickup_lng=77.6473,
            drop_address="Whitefield",      drop_lat=12.9698,   drop_lng=77.7500,
            status="merge_request",
            fare_amount=75.0,
            fare_breakdown="Base (1×₹62): ₹62 | Detour (HSR detour 1.3 km): ₹13 | Total: ₹75",
            match_score=0.72,
            otp=otp_m,
            created_at=now.replace(tzinfo=None),
            updated_at=now.replace(tzinfo=None),
        )
        db.add(meera_booking)
        ride.seats_available = max(0, ride.seats_available - 1)
        db.add(ride)
        db.commit(); db.refresh(meera_booking)

    return {
        "scenario": "ready",
        "ride": {
            "id": ride.id,
            "route": f"{ride.from_address} → {ride.to_address}",
            "departure": dep.isoformat(),
            "seats_available": ride.seats_available,
            "price_per_seat": ride.price_per_seat,
        },
        "accounts": [
            {"role": "Driver",       "email": "arjun@rydex.demo",  "password": "demo1234", "name": "Arjun Kumar",  "action": "Open My Rides → see incoming requests"},
            {"role": "Passenger 1",  "email": "sneha@rydex.demo",  "password": "demo1234", "name": "Sneha Patel",  "action": "Open My Rides → see accepted booking + OTP + merge request from Meera"},
            {"role": "Passenger 2",  "email": "meera@rydex.demo",  "password": "demo1234", "name": "Meera Nair",   "action": "Open My Rides → see pending merge request"},
        ],
        "demo_flow": [
            "1. Arjun (driver) logs in → My Rides → sees Meera's merge request → can Accept/Reject",
            "2. Sneha logs in → My Rides → sees her accepted booking → taps OTP to show driver",
            "3. Sneha also sees Meera's merge request banner → Accept saves Sneha ₹9 (ride-share discount)",
            "4. Meera logs in → My Rides → see her merge_request status update live",
            "5. After ride: Arjun marks Sneha's booking Complete → both can rate each other",
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT)
