"""Money helpers. Amounts are Decimal everywhere, never float."""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")


def q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def to_decimal(value: object) -> Decimal:
    """Convert a TOML/CSV value to Decimal. Floats go through repr so 0.1 stays 0.1."""
    if isinstance(value, bool):
        raise ValueError(f"not an amount: {value!r}")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    return parse_amount(str(value))


def parse_amount(text: str, decimal_comma: bool = False) -> Decimal:
    """Parse bank-export amounts: '$1,234.56', '(12.00)', '12.00-', '12.00 DR', '-$5'."""
    s = text.strip()
    if not s:
        raise ValueError("empty amount")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    upper = s.upper()
    if upper.endswith("CR"):
        s = s[:-2].strip()
    elif upper.endswith("DR"):
        neg, s = not neg, s[:-2].strip()
    if s.endswith("-"):
        neg, s = not neg, s[:-1].strip()
    if s.startswith("-"):
        neg, s = not neg, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    for sym in ("$", "\u00a3", "\u20ac", " ", "\u00a0"):
        s = s.replace(sym, "")
    s = s.replace(".", "").replace(",", ".") if decimal_comma else s.replace(",", "")
    if s.startswith("-"):
        neg, s = not neg, s[1:]
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(f"not an amount: {text!r}") from None
    if not value.is_finite():
        raise ValueError(f"not an amount: {text!r}")
    return -value if neg else value


def floor_cents(value: Decimal) -> int:
    return int((value * 100).to_integral_value(rounding=ROUND_FLOOR))


def ceil_cents(value: Decimal) -> int:
    return int((value * 100).to_integral_value(rounding=ROUND_CEILING))


def cents_to_decimal(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(CENT)


def fmt(value: Decimal) -> str:
    return f"{value:,.2f}"
