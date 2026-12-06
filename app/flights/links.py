"""Deep links so the user can book on a real site. We never book anything."""
from __future__ import annotations

from datetime import date

from app.models import Cabin

_SEAT = {Cabin.economy: "economy", Cabin.premium_economy: "premium-economy",
         Cabin.business: "business", Cabin.first: "first"}


def google_flights_url(origin: str, destination: str, day: date, cabin: Cabin = Cabin.economy,
                       currency: str = "AED", max_stops: int | None = None) -> str:
    """Exact Google Flights search URL (protobuf `tfs` param) when fast-flights
    is installed; otherwise a plain-text search URL that Google also accepts."""
    try:
        from fast_flights import FlightQuery as GFQuery, Passengers, create_query

        q = create_query(
            flights=[GFQuery(date=day.isoformat(), from_airport=origin, to_airport=destination)],
            seat=_SEAT.get(cabin, "economy"), trip="one-way", passengers=Passengers(adults=1),
            language="en-US", currency=currency, max_stops=max_stops,
        )
        return q.url()
    except Exception:  # library missing or API changed: fall back to a text query
        text = f"one way flights from {origin} to {destination} on {day.isoformat()}"
        return "https://www.google.com/travel/flights?q=" + text.replace(" ", "+") + f"&curr={currency}"


def skyscanner_url(origin: str, destination: str, day: date) -> str:
    return (f"https://www.skyscanner.net/transport/flights/{origin.lower()}/{destination.lower()}/"
            f"{day.strftime('%y%m%d')}/")


# ---- Google Flights booking page for one exact itinerary --------------------
# The `tfs` parameter is a protobuf. The layout below was read from the URL
# Google itself opens when you click a flight (verified byte-for-byte against
# a real DEL-LHR-DUB British Airways example).

def _varint(n: int) -> bytes:
    if n < 0:
        n += 1 << 64
    out = b""
    while True:
        byte, n = n & 0x7F, n >> 7
        out += bytes([byte | (0x80 if n else 0)])
        if not n:
            return out


def _key(field: int, wire: int) -> bytes:
    return _varint(field << 3 | wire)


def _bytes(field: int, data) -> bytes:
    data = data.encode() if isinstance(data, str) else data
    return _key(field, 2) + _varint(len(data)) + data


def _int(field: int, n: int) -> bytes:
    return _key(field, 0) + _varint(n)


_SEAT_CODE = {Cabin.economy: 1, Cabin.premium_economy: 2, Cabin.business: 3, Cabin.first: 4}


def google_booking_url(flight, currency: str = "AED") -> str | None:
    """Link to Google's page for this exact itinerary, which lists every
    website selling it with its price. None if the legs aren't known."""
    import base64

    if not flight.legs or not all(l.carrier and l.number for l in flight.legs):
        return None
    legs = b"".join(_bytes(4, _bytes(1, l.origin) + _bytes(2, l.depart.date().isoformat()) +
                              _bytes(3, l.destination) + _bytes(5, l.carrier) + _bytes(6, l.number))
                    for l in flight.legs)
    trip = (_bytes(2, flight.depart.date().isoformat()) + legs +
            _bytes(13, _int(1, 1) + _bytes(2, flight.origin)) + _bytes(14, _int(1, 1) + _bytes(2, flight.destination)))
    msg = (_int(1, 28) + _int(2, 2) + _bytes(3, trip) + _int(8, 1) + _int(9, _SEAT_CODE.get(flight.cabin, 1)) +
           _int(14, 1) + _bytes(16, _int(1, -1)) + _int(19, 2))
    tfs = base64.urlsafe_b64encode(msg).decode().rstrip("=")
    return f"https://www.google.com/travel/flights/booking?tfs={tfs}&hl=en-US&curr={currency}"
