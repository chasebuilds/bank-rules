from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class Transaction:
    """One bank feed line. Negative amount = money out of the account."""

    txn_id: str
    date: date
    amount: Decimal
    description: str
    account: str = ""
    memo: str = ""
    reference: str = ""
    payee_raw: str = ""
    source: str = ""
