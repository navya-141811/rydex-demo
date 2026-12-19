# Rydex Demo

A self-contained prototype of the **Rydex** ride-sharing platform.

**Stack:** Python 3.9+ · FastAPI · SQLite (in-memory) · single HTML/JS frontend

---

## Quick start

```bash
cd rydex_demo
pip install -r requirements.txt
python main.py
```

Then open **http://localhost:8000** in your browser.

---

## Features demonstrated

| Feature | Description |
|---------|-------------|
| Auth | Register / login (email + password, JWT) |
| Profile | Driver / passenger mode, reliability score |
| Offer a Ride | Post route, seats, departure, flexibility window, fuel cost |
| Find a Ride | Search by location + date, haversine-based matching & scoring |
| Booking | Request → Driver accept/reject → Complete → Cancel |
| Group Booking | Book multiple seats at once |
| Merge requests | Ride-sharing: existing passenger can accept a new co-rider |
| Ratings | 1-5 star rating after a completed ride |
| Reliability score | Calculated from completions, cancellations, ratings |
| OTP verification | Simulated OTP shown in-app |
| SOS panel | Emergency contacts visible during a ride |
| My Rides | Upcoming / past rides as driver and passenger |
| Demo seed | Load 8 demo rides (Bangalore) with one click |

---

## Notes

- SQLite is in-memory — data resets on restart. For persistence, change `DATABASE_URL` in `main.py`.
- No real email / SMS is sent. OTPs are displayed directly in the UI.
- Coordinates are Bangalore presets; a production build would use a geocoding API.
