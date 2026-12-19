# Rydex — Smart Carpooling for Bangalore

> **Live demo:** https://web-production-b4c7dc34.up.railway.app
>
> Demo credentials — `arjun@rydex.demo` (driver) · `sneha@rydex.demo` (passenger) · `meera@rydex.demo` (merge rider) · password `demo1234`

---

## Problem Statement

Daily commuters in Bangalore spend 2–3 hours stuck in traffic, paying full fuel costs alone. Existing carpooling options rely on WhatsApp groups and Instagram DMs — no matching engine, no fare calculator, no reliability guarantees. Drivers and passengers waste time coordinating manually, cancel without consequences, and have no way to build trust with repeat partners.

**Rydex solves this in one app:**

- Automated matching based on route overlap, timing, and vehicle type
- Transparent fare splitting covering fuel, tolls, and detours
- Reliability scoring that makes no-shows accountable
- Real-time request flow from passenger booking to driver acceptance — no manual coordination

---

## Features

### Core Ride Flow

| Feature | Details |
|---|---|
| Auth | Email + password login and registration, JWT tokens, 24-hour sessions |
| Offer a Ride | Driver posts route, departure time, seat count, fuel cost, flexibility window |
| Find a Ride | Uber-style full-screen map — pick From / To, see Auto / Cab / Bike options with live fares |
| Smart Matching | Haversine-based scoring: pickup proximity (40%), drop proximity (30%), direction alignment (20%), time match (10%) |
| Vehicle Types | Auto / Cab / Bike — passengers filter by type, only matching drivers receive requests |
| Booking Request | Passenger taps a vehicle option → booking sent to driver instantly |
| Driver Accept/Reject | Driver sees live request, accepts or declines with optional note |
| OTP Verification | 6-digit OTP shown to passenger at pickup, verified by driver before ride starts |
| Ride Completion | Driver marks complete → both sides can rate each other |
| Merge Requests | Passenger can request to join an existing booking; original passenger approves and gets a 15% fare discount |

### Fare & Payments

| Feature | Details |
|---|---|
| Fuel Share | Base fare = total fuel cost ÷ seats, proportional per passenger |
| Toll Splitting | Fixed toll list for 16 Bangalore route pairs, split equally across seats |
| Detour Pricing | Person whose pickup causes a detour pays the full detour cost (₹10/km), others unchanged |
| Fare Breakdown | Line-by-line: Fuel share + Toll + Detour = Total — shown before confirming |
| UPI Payment | Pay Now button generates a UPI deep link (opens GPay / PhonePe with amount pre-filled) |
| Cash Option | Alternative cash-on-delivery payment selection |

### Reliability & Trust

| Feature | Details |
|---|---|
| Reliability Score | Calculated from cancel rate, no-show rate, and average rating (weighted) |
| Ratings | 1–5 stars after every completed ride, both directions |
| Cancellation Penalty | Cancel within 5 minutes of departure → reliability score drops harder |
| No-show Handling | Accepted bookings with no OTP after 10 minutes auto-cancel; passenger reliability drops |
| Backup Matching | When a driver cancels an accepted booking, the system auto-searches for the next best available driver and books them |
| Connecting Banner | Persistent "Looking for a driver…" state when no driver is available for the selected type |
| SOS Panel | Emergency contacts (Police, Ambulance, Women Helpline) accessible during any ride |

### Real-time

| Feature | Details |
|---|---|
| Driver Request Feed | 3-second polling — new booking appears on driver's screen the moment passenger confirms |
| Auto-navigate | Driver automatically redirected to My Rides when a new request arrives, regardless of which page they're on |
| Passenger Status | 3-second polling notifies passenger immediately when driver accepts or declines |
| Live Dot | Pulsing indicator on the Driver tab shows the feed is active |

### Map (Leaflet + OpenStreetMap + OSRM)

| Feature | Details |
|---|---|
| Full-screen Map | Find a Ride is an edge-to-edge map with a floating input panel on top |
| Suggestion Sheet | Tap either input bar → sheet slides up with 10 frequent Bangalore locations |
| Select on Map | Drop a pin anywhere on the map; Nominatim reverse geocodes it to a real address |
| Route Drawing | OSRM driving route drawn as a blue polyline between pickup and drop |
| Ride Detail Map | 220px map in every ride modal: pickup pin, drop pin, full driving route |
| Fallback | If OSRM is unreachable, falls back to a dashed straight line between the two pins |

### Driver Onboarding

New drivers are blocked from their dashboard until they complete a one-time vehicle setup screen: vehicle type (Auto / Cab / Bike), make, model, color, and plate number. This data is attached to every ride they post and shown to passengers on their confirmed booking.

---

## Uber-style Search Flow

```
1. Open Find a Ride  →  full-screen Bangalore map
2. Tap "Where from?" →  suggestion sheet slides up
                         ├── 🗺️  Select on map (drop a pin)
                         └── Frequent locations list
3. Tap a location    →  blue pin drops, map pans
4. Tap "Where to?"   →  same sheet for destination
5. Both set          →  OSRM route draws on map
                         Vehicle options appear as cards:
                         ┌─────────────────────────────┐
                         │ 🛺 Auto  · ₹52 · 4 min away │
                         │ 🚗 Cab   · ₹89 · 2 min away │
                         │ 🏍️ Bike  · ₹38 · 6 min away │
                         └─────────────────────────────┘
6. Tap a vehicle     →  booking confirmation screen:
                         driver name, rating, vehicle details,
                         fare breakdown, Pay Now / Cash
7. Confirm           →  request sent to driver (live, 3s poll)
8. Driver accepts    →  passenger sees OTP + vehicle details
```

---

## Tech Stack

### Backend

| Component | Technology |
|---|---|
| Language | Python 3.12 |
| Framework | FastAPI 0.111 |
| ORM | SQLModel 0.0.18 (wraps SQLAlchemy + Pydantic) |
| Auth | JWT via `python-jose`, passwords hashed with `passlib` (sha256_crypt) |
| Database | SQLite (file-based, persisted on Railway volume) |
| Database migrations | Custom `_migrate_db()` — adds new columns to existing tables without dropping data |
| Server | Uvicorn (ASGI) |
| Deployment | Railway (single service, auto-deploy on git push) |

### Frontend

| Component | Technology |
|---|---|
| Framework | Vanilla JS — single `index.html`, no build step |
| Maps | Leaflet 1.9.4 |
| Tiles | OpenStreetMap (free, no API key) |
| Routing | OSRM public API (free, no API key) |
| Geocoding | Nominatim (OSM reverse geocode, free, no API key) |
| Real-time | `setInterval` polling every 3 seconds |
| Styling | Custom CSS — CSS variables, grid, flexbox |

### Infrastructure

| Component | Details |
|---|---|
| Hosting | Railway (auto-deploy from GitHub) |
| Repository | GitHub |
| Environment | `DATABASE_URL`, `SECRET_KEY`, `PORT` via Railway env vars |
| Zero dependencies | No Redis, no WebSocket server, no external APIs requiring keys |

---

## Implementation Details

### Matching Algorithm

Every ride search runs `_score_ride()` against all active rides:

```
match_score = 0.4 × pickup_proximity
            + 0.3 × drop_proximity
            + 0.2 × direction_alignment
            + 0.1 × time_proximity
```

- **Pickup proximity** — Haversine distance from passenger's pickup to driver's route start, normalised over 5 km
- **Drop proximity** — Same for the destination
- **Direction alignment** — Cosine similarity between the two route vectors (prevents matching rides going opposite ways)
- **Time proximity** — How close departure times are, normalised over 2 hours

Results are sorted by score descending. The top match is presented to the passenger — the score is never shown.

### Fare Calculation

```
fare = (price_per_seat × seats)
     + (toll_amount ÷ total_seats × seats)
     + (detour_km × ₹10)   ← only if detour > 0.5 km
```

Toll amounts are stored on each ride from a fixed lookup table of 16 Bangalore route pairs.

### Reliability Score

```
reliability = 0.5 × (1 − cancel_rate)
            + 0.1 × (1 − noshow_rate)
            + 0.4 × (avg_rating ÷ 5)
```

Drops immediately on a late cancellation (within 5 minutes of departure) or a no-show. Recovers as the user completes more rides and receives good ratings.

### No-show Auto-cancel

`POST /jobs/check-noshows` checks for accepted bookings where:
- The ride's departure time was more than 10 minutes ago
- Payment status is still `unpaid` (OTP was never used)

Those bookings are marked `no_show`, payment is waived, and the passenger's `no_shows` counter increments, reducing their reliability score.

### Backup Matching

When a driver cancels an accepted booking (`POST /bookings/{id}/driver-cancel`):

1. Seats are returned to the original ride
2. `_auto_backup_match()` searches all other active rides within ±2 hours of the original departure
3. The best scoring alternative (minimum score 0.3) is auto-booked as a new `pending` booking
4. The new booking carries `is_backup = True` — shown as a "Backup ride" badge to the passenger

### SQLite Migration

SQLModel's `create_all` only creates new tables; it won't add columns to existing ones. `_migrate_db()` runs on startup and uses `PRAGMA table_info` to check which columns exist, adding only the missing ones via `ALTER TABLE`. This means Railway deployments never lose existing data.

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| POST | `/auth/register` | Create account |
| POST | `/auth/login` | Login, returns JWT |
| GET | `/profile/me` | Get own profile |
| PATCH | `/profile/me` | Update profile + vehicle details |
| POST | `/rides/offer` | Post a new ride |
| POST | `/rides/search` | Search rides (with vehicle_type filter) |
| GET | `/rides/upcoming` | Active rides in next 7 days |
| GET | `/rides/my-offered` | Driver's own rides |
| GET | `/rides/{id}` | Single ride + driver profile |
| POST | `/bookings/request` | Passenger books a ride |
| GET | `/bookings/my` | Passenger's bookings (includes driver profile) |
| GET | `/bookings/driver` | All bookings for driver's rides |
| GET | `/bookings/driver/pending` | Pending-only feed for 3s polling |
| POST | `/bookings/{id}/respond` | Driver accepts or rejects |
| POST | `/bookings/{id}/cancel` | Passenger cancels (5-min penalty logic) |
| POST | `/bookings/{id}/driver-cancel` | Driver cancels + triggers backup match |
| POST | `/bookings/{id}/complete` | Driver marks ride complete |
| POST | `/bookings/{id}/no-show` | Driver marks passenger no-show |
| POST | `/bookings/{id}/set-payment` | Set UPI or cash |
| GET | `/bookings/merge-requests` | Merge requests visible to passenger |
| POST | `/bookings/{id}/merge-accept` | Passenger accepts a merge rider |
| POST | `/bookings/{id}/merge-reject` | Passenger rejects a merge rider |
| POST | `/ratings` | Submit a rating |
| GET | `/ratings/for/{id}` | All ratings for a profile |
| GET | `/bookings/{id}/otp` | Get OTP for a booking |
| POST | `/jobs/check-noshows` | Auto-cancel stale accepted bookings |
| GET | `/sos/contacts` | Emergency contact list |
| POST | `/seed/scenario` | Seed the 3-user demo scenario |
| POST | `/seed/demo` | Seed 8 demo rides |

---

## Challenges & How They Were Solved

### 1. Full-screen map inside a sidebar layout

**Challenge:** The app uses a CSS grid with a 200px sidebar. Making the Find a Ride page go fully edge-to-edge (like Uber) while keeping the sidebar for all other pages required the page to break out of the grid's content column.

**Solution:** A `.map-mode` class is toggled on `#page-search` that overrides padding, max-width, and height to `100vh`. The `main-content` column naturally stretches to fill the remaining grid width, so the map fills that column end-to-end without breaking the sidebar on other pages.

### 2. Real-time without WebSockets

**Challenge:** Railway's free tier doesn't support persistent WebSocket connections well, and setting up a WebSocket server adds infrastructure complexity.

**Solution:** 3-second `setInterval` polling on two separate intervals — one for the driver (checks `/bookings/driver/pending`) and one for the passenger (checks `/bookings/my`). The polling runs globally (not just on the My Rides tab), so a driver on the Home page still gets navigated to their new request automatically. Latency is at most 3 seconds, which is imperceptible in a demo context.

### 3. SQLite schema migrations without data loss

**Challenge:** Every time a new column was added (vehicle fields, toll amount, payment method), SQLModel's `create_all` would not add the column to the existing table — but dropping and recreating would lose all seeded data.

**Solution:** `_migrate_db()` runs on every startup. It reads `PRAGMA table_info(tablename)` to get existing columns, then runs `ALTER TABLE ... ADD COLUMN` only for columns that don't exist yet. This is idempotent and safe across deployments.

### 4. Fare accuracy across merge scenarios

**Challenge:** When a merge rider joins an existing booking, three fares need to update correctly: the merge rider's fare (includes their detour), the original passenger's fare (gets a 15% discount), and the per-seat price on the ride itself.

**Solution:** `_calc_fare()` takes `detour_km` as a parameter and always prices detour cost as the full burden of the person who caused it. The merge-accept endpoint runs the discount against the original passenger's stored `fare_amount`, appends to their `fare_breakdown` string, and persists both bookings atomically.

### 5. Nominatim rate limiting

**Challenge:** OpenStreetMap's Nominatim reverse geocode API rate-limits aggressive callers. Each "Select on map" tap triggers a geocode request.

**Solution:** Geocoding only fires once per pin drop, not on every map move. The pin is placed immediately with raw coordinates as a placeholder label; the geocoded name replaces it when the response arrives. If the request fails, the placeholder coordinates remain usable — the booking still goes through with lat/lng values regardless of display name.

### 6. Vehicle option fares fetched before the user picks

**Challenge:** Uber shows fares for all vehicle types simultaneously on a single screen. Fetching sequentially would mean a noticeable delay between selecting each type.

**Solution:** When both pickup and drop are set, `showVehicleOptions()` fires three `/rides/search` requests in parallel using `Promise.all`. All three resolve together, so all three fare cards appear at the same time. Even if no driver exists for a type, an estimated fare (distance × rate-per-km) is shown so the card is never blank.

---

## Local Setup

```bash
git clone https://github.com/navya-141811/rydex-demo.git
cd rydex-demo
pip install -r requirements.txt
python main.py
# Open http://localhost:8000
```

Seed the demo scenario before testing:

```bash
curl -X POST http://localhost:8000/seed/scenario
```

Then log in as:
- **Arjun** `arjun@rydex.demo` / `demo1234` — Driver (White Maruti Swift Dzire · KA01AB1234)
- **Sneha** `sneha@rydex.demo` / `demo1234` — Passenger with accepted booking
- **Meera** `meera@rydex.demo` / `demo1234` — Passenger with pending merge request

---

## Project Structure

```
rydex_demo/
├── main.py          # FastAPI backend — all models, endpoints, business logic
├── index.html       # Entire frontend — HTML + CSS + JS in one file
├── requirements.txt
├── railway.toml     # Railway deployment config
├── nixpacks.toml    # Build config
└── Procfile
```

---

## What's intentionally left out (prototype scope)

- Real SMS / push notifications (OTPs displayed in-app instead)
- Actual UPI payment processing (deep link opens the UPI app; no server-side settlement)
- Driver location tracking / live GPS
- Route recalculation mid-ride
- Admin dashboard

---

*Built for Bangalore. Rydex v2.0 — December 2026.*
