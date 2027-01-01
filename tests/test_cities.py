"""The LLM must not swap a typed city for a similar-sounding one (Jodhpur -> Jaipur)."""
from datetime import date

import pytest

from app.airports import AIRPORTS, city_index, fold
from app.extraction import Extractor, combine
from app.extraction.cities import _similar
from app.models import FlightQuery

TODAY = date(2027, 1, 1)


def _combine(message, **llm):
    return combine(FlightQuery(**llm), message, TODAY)


def test_reported_message_goes_to_jodhpur():
    class Gemini:  # answers as the live bot's Gemini did
        def extract(self, message, today, awaiting=None):
            return FlightQuery(origin="DXB", destination="JAI", depart_date=date(2027, 1, 8), max_price=700,
                               currency="AED")
    ex = Extractor("none")
    ex.llm = Gemini()
    query, _ = ex.extract("dubai to jodhpur next week under 700 aed", TODAY)
    assert ex.last_used == "llm"
    assert (query.origin, query.destination, query.max_price) == ("DXB", "JDH", 700)


@pytest.mark.parametrize("message, llm, expected", [
    ("dubai to jaodhpur", ("DXB", "JAI"), ("DXB", "JDH")),          # misspelt, still clearly Jodhpur
    ("jodhpur to dubai tomorrow", ("JAI", "DXB"), ("JDH", "DXB")),
    ("i want to go jodhpur from dubai", ("DXB", "JAI"), ("DXB", "JDH")),
    ("jodhpur", (None, "JAI"), (None, "JDH")),                      # answer to "where to?"
    ("jaipur to jodhpur", ("JAI", "JAI"), ("JAI", "JDH")),          # the same city twice
    ("Dubai to JDH", ("DXB", "JAI"), ("DXB", "JDH")),
    ("dubai to nagpur", ("DXB", "KNU"), ("DXB", "NAG")),
    ("dubai to dhaka", ("DXB", "DEL"), ("DXB", "DAC")),             # well-known city in another country
])
def test_typed_city_wins(message, llm, expected):
    q = _combine(message, origin=llm[0], destination=llm[1])
    assert (q.origin, q.destination) == expected


@pytest.mark.parametrize("message, code", [
    ("dubai to jaipr", "JAI"), ("dubai to bombey", "BOM"), ("dubai to hydrabad", "HYD"), ("dubai to vizag", "VTZ"),
    ("dubai to jordan", "AMM"), ("dubai to kerala", "COK"), ("dubai to the pink city", "JAI"),
    ("dubai to noida", "DEL"), ("dubai to navi mumbai", "BOM"), ("dubai to london gatwick", "LGW"),
    ("nice flight from dubai to goa", "GOI"),
])
def test_right_llm_answers_are_kept(message, code):
    q = _combine(message, origin="DXB", destination=code)
    assert (q.origin, q.destination) == ("DXB", code)


def test_no_similar_city_pair_is_swapped():
    """Every pair of look-alike city names in India, the Gulf and Pakistan, with the LLM picking the wrong one."""
    cities = {n: c for n, c in city_index().items()
              if AIRPORTS[c]["country"] in ("IN", "AE", "SA", "OM", "PK") and n == fold(AIRPORTS[c]["city"])}
    pairs = [(a, b) for a in cities for b in cities
             if a != b and a not in b and b not in a and AIRPORTS[cities[a]]["country"] == AIRPORTS[cities[b]]["country"]
             and _similar(a, b) >= 0.6]
    assert ("jodhpur", "jaipur") in pairs
    swapped = [(a, b) for a, b in pairs
               if _combine(f"london to {a} tomorrow", origin="LHR", destination=cities[b]).destination != cities[a]]
    assert swapped == []


def test_city_names_shown_correctly():
    assert AIRPORTS["NAG"]["city"] == "Nagpur" and AIRPORTS["VTZ"]["city"] == "Visakhapatnam"
