"""Split allocation in whole cents. The lines always add up to the original amount exactly."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal

from .money import cents_to_decimal, q2


@dataclass(frozen=True)
class SplitLine:
    category: str
    percent: Decimal | None = None
    amount: Decimal | None = None
    remainder: bool = False
    cls: str = ""
    location: str = ""
    memo: str = ""


@dataclass(frozen=True)
class Allocation:
    category: str
    amount: Decimal
    cls: str = ""
    location: str = ""
    memo: str = ""


class SplitError(ValueError):
    pass


def allocate(total: Decimal, lines: tuple[SplitLine, ...] | list[SplitLine]) -> list[Allocation]:
    """Allocate ``total`` across split lines.

    Fixed amounts come off first. With a remainder line, each percent line takes the floor
    of its percent of the whole amount and the remainder line takes what is left. Without a
    remainder line, the percents (which must sum to 100) share what is left after fixed
    amounts, using largest remainders; ties go to the earlier line. Signs follow ``total``.
    """
    cents = int(q2(total) * 100)
    sign = -1 if cents < 0 else 1
    whole = abs(cents)
    shares = [0] * len(lines)
    fixed = 0
    for i, line in enumerate(lines):
        if line.amount is not None:
            shares[i] = int(q2(line.amount) * 100)
            fixed += shares[i]
    if fixed > whole:
        raise SplitError(f"fixed split amounts {cents_to_decimal(fixed)} exceed {cents_to_decimal(whole)}")
    pct = [i for i, line in enumerate(lines) if line.percent is not None]
    rem = next((i for i, line in enumerate(lines) if line.remainder), None)
    if rem is not None:
        for i in pct:
            shares[i] = int((Decimal(whole) * lines[i].percent / 100).to_integral_value(ROUND_FLOOR))
        used = sum(shares)
        if used > whole:
            raise SplitError("split lines exceed the transaction amount")
        shares[rem] = whole - used
    elif pct:
        if sum(lines[i].percent for i in pct) != 100:
            raise SplitError("percent lines must sum to 100 when there is no remainder line")
        base = whole - fixed
        exact = [Decimal(base) * lines[i].percent / 100 for i in pct]
        floors = [int(e.to_integral_value(ROUND_FLOOR)) for e in exact]
        left = base - sum(floors)
        order = sorted(range(len(pct)), key=lambda k: (-(exact[k] - floors[k]), k))
        for k in order[:left]:
            floors[k] += 1
        for k, i in enumerate(pct):
            shares[i] = floors[k]
    elif fixed != whole:
        raise SplitError("fixed split amounts do not add up to the transaction and there is no remainder line")
    assert sum(shares) == whole, (shares, whole)
    return [Allocation(line.category, cents_to_decimal(sign * shares[i]), line.cls, line.location, line.memo)
            for i, line in enumerate(lines)]
