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
