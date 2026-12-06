"""Fixed demo exchange rates (AED base). Good enough for filtering; not for payment."""
RATES_TO_AED = {"AED": 1.0, "INR": 0.043, "USD": 3.6725, "QAR": 1.0088, "SAR": 0.979, "GBP": 4.65}


def to_aed(amount: float, currency: str | None) -> float:
    return amount * RATES_TO_AED.get((currency or "AED").upper(), 1.0)


def from_aed(amount: float, currency: str | None) -> float:
    return amount / RATES_TO_AED.get((currency or "AED").upper(), 1.0)
