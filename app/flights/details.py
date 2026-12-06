"""What the bot tells you about one flight after you pick it.

Everything here comes from Google Flights data or from airlines' own pages.
Nothing is estimated: when a detail isn't available, the reply says where to
find it instead of guessing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.airports import AIRLINES, place_label
from app.flights.links import google_booking_url
from app.models import FlightResult

# Official fare-type / refund pages, checked by hand on 6 Dec 2026. These are
# each airline's general rules, not the rules of a particular ticket.
FARE_RULES = {
    "EK": "https://www.emirates.com/us/english/help/faq-topics/cancelling-or-changing-a-booking/",
    "FZ": "https://www.flydubai.com/en/flying-with-us/fare-types/",
    "EY": "https://www.etihad.com/en-us/help/faq/fares",
    "G9": "https://www.airarabia.com/en/plan/reservation/fare-types",
    "QR": "https://www.qatarairways.com/en/Privilege-Club/fare-conditions.html",
    "6E": "https://www.goindigo.in/information/fees-and-charges.html",
    "AI": "https://www.airindia.com/in/en/frequently-asked-questions/payment-refund-cancellations.html",
    "IX": "https://www.airindiaexpress.com/content/dam/airindiaexpress/documents/mandatory-disclosure/fees-and-charges.pdf",
}


@dataclass
class Seller:
    name: str
    price: float          # in the reply currency
    url: Optional[str] = None
    is_airline: bool = False


@dataclass
class BookingInfo:
    """From Google's booking page for one itinerary."""
    sellers: list[Seller] = field(default_factory=list)
    bags: Optional[str] = None            # e.g. "1 free carry-on · 1st checked bag for a fee"
    price_insight: Optional[str] = None   # e.g. "AED 1,846 is low, usually AED 1,900–3,600"
    page_url: Optional[str] = None        # the page listing every seller
    refund: Optional[str] = None          # e.g. "No refunds", when the seller states it
    sellers_seen: Optional[int] = None    # how many websites the lookup could see


def _hm(minutes: int) -> str:
    return f"{minutes // 60}h{minutes % 60:02d}"


def _later(when, start) -> str:
    days = (when.date() - start.date()).days
    return "" if days <= 0 else " (+1 day)" if days == 1 else f" (+{days} days)"


def _airline_codes(result: FlightResult) -> list[str]:
    codes = []
    for leg in result.flight.legs or []:
        code = leg.carrier or (leg.flight_number or "")[:2].upper()
        if code and code not in codes:
            codes.append(code)
    return codes or [result.flight.airline]


def format_details(result: FlightResult, booking: Optional[BookingInfo] = None) -> str:
    f = result.flight
    lines = [f"✈️ *{f.airline_name} {f.flight_number}*".rstrip("* ") + "*",
             f"{place_label(f.origin)} → {place_label(f.destination)}, {f.depart:%a %d %b}", ""]

    # Legs and layovers
    legs = f.legs or []
    if legs:
        layovers = dict(enumerate(m for _, m in f.layovers))
        for i, leg in enumerate(legs):
            extras = [x for x in (leg.aircraft, f"legroom {leg.legroom}" if leg.legroom else None) if x]
            plane = f" ({', '.join(extras)})" if extras else ""
            label = f"Leg {i + 1}: " if len(legs) > 1 else ""
            lines.append(f"{label}{leg.flight_number} {place_label(leg.origin)} {leg.depart:%H:%M}"
                         f"{_later(leg.depart, f.depart)} → {place_label(leg.destination)} {leg.arrive:%H:%M}"
                         f"{_later(leg.arrive, f.depart)}{plane}")
            if i in layovers:
                lines.append(f"   🛬 Layover {_hm(layovers[i])} in {place_label(leg.destination)}")
    if not legs:
        lines.append(f"{place_label(f.origin)} {f.depart:%H:%M} → {place_label(f.destination)} {f.arrive:%H:%M}"
                     f"{_later(f.arrive, f.depart)}")
        for code, minutes in f.layovers:
            lines.append(f"   🛬 Layover {_hm(minutes)} in {place_label(code)}")
    in_air = f.duration_minutes - sum(m for _, m in f.layovers)
    total = f"⏱ Total trip {_hm(f.duration_minutes)}"
    lines.append(total + (f" ({_hm(in_air)} in the air)" if f.layovers else ""))
    lines.append("")

    # Price, bags and sellers
    lines.append(f"💰 *{result.price:,.0f} {result.currency}* on Google Flights")
    if booking and booking.price_insight:
        lines.append(f"📊 {booking.price_insight}")
    if booking and booking.sellers:
        cheapest = min(booking.sellers, key=lambda s: s.price)
        n = booking.sellers_seen
        seen = (f" (of {n} site{'s' if n != 1 else ''} Google showed me)" if n else "")
        lines.append(f"🏷️ Cheapest website{seen}: *{cheapest.name}{' (the airline itself)' if cheapest.is_airline else ''}, "
                     f"{cheapest.price:,.0f} {result.currency}*"
                     + (f"\n   Book: {cheapest.url}" if cheapest.url else
                        "\n   Book it from the Google link below."))
    if booking and booking.bags:
        lines.append(f"🧳 Bags on the cheapest fare: {booking.bags}")
    if booking and booking.refund:
        lines.append(f"↩️ Cheapest fare: {booking.refund}")
    page = (booking.page_url if booking and booking.page_url else None) or google_booking_url(f, result.currency) \
        or result.booking_url
    lines.append(f"🔗 This flight on Google, with every website's price: {page}")
    lines.append("")

    # Official airline pages
    for code in _airline_codes(result):
        name = AIRLINES.get(code, {}).get("name") or code
        if code in f.baggage_urls:
            lines.append(f"🧳 {name} baggage rules & fees: {f.baggage_urls[code]}")
        if code in FARE_RULES:
            lines.append(f"📄 {name} fare & refund rules: {FARE_RULES[code]}")
        elif code not in f.baggage_urls:
            lines.append(f"📄 {name}: check the airline's website for baggage and refund rules.")
    lines.append("ℹ️ Whether your ticket is refundable depends on the fare you choose; "
                 "the booking site shows it before you pay.")
    return "\n".join(lines)
