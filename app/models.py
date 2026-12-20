"""Core data models shared by extraction, search and dialog."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import Enum
from typing import ClassVar, Optional

from pydantic import BaseModel, Field


class TimeOfDay(str, Enum):
    morning = "morning"      # 05:00-11:59
    afternoon = "afternoon"  # 12:00-16:59
    evening = "evening"      # 17:00-20:59
    night = "night"          # 21:00-04:59


class Cabin(str, Enum):
    economy = "economy"
    premium_economy = "premium_economy"
    business = "business"
    first = "first"


class FlightQuery(BaseModel):
    """Structured requirements pulled out of a free-text message.

    Every field is optional so a partial message ("evening instead") can be
    merged into an existing query.
    """

    origin: Optional[str] = Field(None, description="IATA airport code, e.g. DXB")
    destination: Optional[str] = Field(None, description="IATA airport code, e.g. BOM")
    depart_date: Optional[date] = None
    max_price: Optional[float] = Field(None, description="Upper budget in `currency`")
    currency: Optional[str] = Field(None, description="AED, INR, USD, ...")
    time_of_day: Optional[TimeOfDay] = None
    max_stops: Optional[int] = Field(None, ge=0, le=2)
    airline: Optional[str] = Field(None, description="IATA airline code, e.g. EK")
    cabin: Optional[Cabin] = None
    checked_bags: Optional[int] = Field(None, ge=0, le=2, description="Checked bags to price in")
    # Flexible dates: search depart_date +/- flex_days, plus any alt_dates
    # ("12, 14 or 16 jan", "20-22 dec", "friday or saturday").
    flex_days: Optional[int] = Field(None, ge=1, le=3)
    alt_dates: Optional[list[date]] = None
    # A city the trip must connect in ("via Mumbai", "layover in Doha",
    # "Dubai to Mumbai to Jodhpur"). IATA code; matched by city, so any of
    # that city's airports counts.
    via: Optional[str] = Field(None, description="IATA code of the required layover city")
    # Airlines to leave out ("no indigo, air india", "not emirates"). IATA codes.
    exclude_airlines: Optional[list[str]] = Field(None, description="IATA codes of airlines to avoid")

    REQUIRED: ClassVar[tuple[str, ...]] = ("origin", "destination", "depart_date")
    MAX_DATES: ClassVar[int] = 7
    DATE_FIELDS: ClassVar[tuple[str, ...]] = ("depart_date", "flex_days", "alt_dates")

    def dates(self, today: Optional[date] = None) -> list[date]:
        """Every date to search, sorted, capped at MAX_DATES, none in the past."""
        if self.depart_date is None:
            return []
        flex = self.flex_days or 0
        found = {self.depart_date + timedelta(days=d) for d in range(-flex, flex + 1)}
        found.update(self.alt_dates or [])
        out = sorted(d for d in found if today is None or d >= today)
        if len(out) > self.MAX_DATES:  # keep the dates closest to the one asked for
            out = sorted(sorted(out, key=lambda d: abs((d - self.depart_date).days))[:self.MAX_DATES])
        return out

    def shift_dates(self, days: int) -> None:
        if self.depart_date:
            self.depart_date += timedelta(days=days)
        if self.alt_dates:
            self.alt_dates = [d + timedelta(days=days) for d in self.alt_dates]

    def missing(self) -> list[str]:
        return [f for f in self.REQUIRED if getattr(self, f) is None]

    def merged_with(self, update: "FlightQuery") -> "FlightQuery":
        """Return a copy where every non-null field of `update` wins."""
        data = self.model_dump()
        new = update.model_dump()
        if update.depart_date is not None:     # a new date replaces the old flexibility too
            for key in self.DATE_FIELDS:
                data[key] = new[key]
        for key, value in new.items():
            if value is not None and key != "exclude_airlines":
                data[key] = value
        # "no indigo" then "no air india too" leaves out both; naming an airline you want
        # ("emirates only") takes it off the list.
        excluded = set(self.exclude_airlines or ()) | set(update.exclude_airlines or ())
        if update.airline:
            excluded.discard(update.airline)
        if data["airline"] in excluded:
            data["airline"] = None
        data["exclude_airlines"] = sorted(excluded) or None
        return FlightQuery(**data)


class Leg(BaseModel):
    """One flight of an itinerary. Times are local to each airport."""
    flight_number: str = ""
    carrier: Optional[str] = None    # IATA airline code, e.g. "BA"
    number: Optional[str] = None     # flight number without the code, e.g. "136"
    origin: str
    destination: str
    depart: datetime
    arrive: datetime
    aircraft: Optional[str] = None
    legroom: Optional[str] = None


class Flight(BaseModel):
    """Times are local to each airport, as airlines and Google show them."""

    flight_id: str
    airline: str          # IATA code
    airline_name: str
    flight_number: str
    origin: str
    destination: str
    depart: datetime
    arrive: datetime
    stops: int
    via: Optional[str] = None
    cabin: Cabin = Cabin.economy
    price_aed: float
    seats_left: int = 9
    # True when price_aed already includes the requested checked bags.
    bags_included: bool = False
    legs: list[Leg] = Field(default_factory=list)
    # Airline code -> official baggage-policy page, as Google lists it.
    baggage_urls: dict[str, str] = Field(default_factory=dict)
    # Opaque Google token for this itinerary, needed to open its booking page.
    booking_token: Optional[str] = None
    # Layovers read from Google's text when the legs themselves aren't known.
    stated_layovers: list[tuple[str, int]] = Field(default_factory=list)

    @property
    def layovers(self) -> list[tuple[str, int]]:
        """(airport, minutes on the ground) for each connection, if legs are known."""
        from app.airports import to_utc
        if not self.legs:
            return list(self.stated_layovers)
        out = []
        for a, b in zip(self.legs, self.legs[1:]):
            gap = to_utc(b.depart, b.origin) - to_utc(a.arrive, a.destination)
            out.append((a.destination, int(gap.total_seconds() // 60)))
        return out

    @property
    def duration_minutes(self) -> int:
        from app.airports import to_utc
        delta = to_utc(self.arrive, self.destination) - to_utc(self.depart, self.origin)
        return int(delta.total_seconds() // 60)


class FlightResult(BaseModel):
    flight: Flight
    price: float              # in the user's currency
    currency: str
    booking_url: str
    score: float = 0.0
