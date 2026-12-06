"""Core data models shared by extraction, search and dialog."""
from __future__ import annotations

from datetime import date, datetime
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

    REQUIRED: ClassVar[tuple[str, ...]] = ("origin", "destination", "depart_date")

    def missing(self) -> list[str]:
        return [f for f in self.REQUIRED if getattr(self, f) is None]

    def merged_with(self, update: "FlightQuery") -> "FlightQuery":
        """Return a copy where every non-null field of `update` wins."""
        data = self.model_dump()
        for key, value in update.model_dump().items():
            if value is not None:
                data[key] = value
        return FlightQuery(**data)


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
