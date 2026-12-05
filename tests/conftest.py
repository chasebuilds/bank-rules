from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from bank_rules.models import Transaction
from bank_rules.rules import loads_rules


def make_txn(desc: str = "SQ *BREWHAUS COFFEE #0412 SPRINGFIELD IL", amount: str = "-4.50",
             when: date = date(2026, 7, 15), account: str = "Card", memo: str = "", reference: str = "",
             txn_id: str | None = None, payee_raw: str = "") -> Transaction:
    return Transaction(txn_id or f"t-{desc[:6]}-{amount}-{when}", when, Decimal(amount), desc, account, memo,
                       reference, payee_raw)


def rules(body: str, header: str = ""):
    return loads_rules(header + "\n" + body)


@pytest.fixture
def txn():
    return make_txn
