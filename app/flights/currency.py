"""Fixed demo exchange rates (AED base). Good enough for filtering; not for payment."""
RATES_TO_AED = {"AED": 1.0, "INR": 0.043, "USD": 3.6725, "QAR": 1.0088, "SAR": 0.979, "GBP": 4.65,
                "EUR": 4.2, "OMR": 9.54, "KWD": 11.95, "BHD": 9.74, "PKR": 0.013}


def supported(currency: str | None) -> bool:
    return (currency or "AED").upper() in RATES_TO_AED


def to_aed(amount: float, currency: str | None) -> float:
    return amount * RATES_TO_AED.get((currency or "AED").upper(), 1.0)


def from_aed(amount: float, currency: str | None) -> float:
    return amount / RATES_TO_AED.get((currency or "AED").upper(), 1.0)
