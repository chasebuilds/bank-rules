from decimal import Decimal

import pytest

from bank_rules.money import parse_amount, q2, to_decimal
from bank_rules.normalize import display_name, normalize_payee


@pytest.mark.parametrize(("text", "want"), [
    ("12.34", "12.34"),
    ("-12.34", "-12.34"),
    ("$1,234.56", "1234.56"),
    ("(45.00)", "-45.00"),
    ("45.00-", "-45.00"),
    ("45.00 DR", "-45.00"),
    ("45.00 CR", "45.00"),
    ("-$5", "-5"),
    ("$-5.10", "-5.10"),
    ("+7", "7"),
])
def test_parse_amount(text, want):
    assert parse_amount(text) == Decimal(want)


def test_parse_amount_decimal_comma():
    assert parse_amount("1.234,56", decimal_comma=True) == Decimal("1234.56")


@pytest.mark.parametrize("bad", ["", "abc", "1.2.3", "NaN", "Infinity"])
def test_parse_amount_rejects(bad):
    with pytest.raises(ValueError):
        parse_amount(bad)


def test_to_decimal_float_keeps_short_repr():
    assert to_decimal(0.1) == Decimal("0.1")
    assert q2(Decimal("2.675")) == Decimal("2.68")
    with pytest.raises(ValueError):
        to_decimal(True)


@pytest.mark.parametrize(("raw", "want"), [
    ("SQ *BREWHAUS COFFEE #0412 SPRINGFIELD IL", "BREWHAUS COFFEE"),
    ("BREWHAUS COFFEE      SPRINGFIELD  IL", "BREWHAUS COFFEE"),
    ("TST* GREENLEAF CATERING 8841 RIVERTON OR", "GREENLEAF CATERING"),
    ("DEBIT CARD PURCHASE XXXX7310 HOLLOWAY HARDWARE 0193 RIVERTON OR", "HOLLOWAY HARDWARE"),
    ("POS DEBIT ****1234 HAPPY PAWS #22 AUSTIN TX", "HAPPY PAWS"),
    ("PURCHASE AUTHORIZED ON 07/14 ACME TOOLS SAN DIEGO CA", "ACME TOOLS"),
    ("CHECKCARD 0714 BLUE MOON CAFE NEW YORK NY 10001", "BLUE MOON CAFE"),
    ("VISA DDA PUR 4410 FRESHWAY MARKET LAS VEGAS NV", "FRESHWAY MARKET"),
    ("CLOUDNINE HOSTING 888-555-0147 CA", "CLOUDNINE HOSTING"),
    ("RECURRING PAYMENT PP*TINYSTREAM 402-935-7733 CA", "TINYSTREAM"),
    ("PXLFORGE*SUBSCRIPTION 8H2KQ", "PXLFORGE"),
    ("ACH CREDIT BLUEJAY STUDIO 0007731", "BLUEJAY STUDIO"),
    ("DBT CRD 1234 07/02 GREEN BEAN CAFE  PORTLAND  OR", "GREEN BEAN CAFE"),
    ("PINECONE PRINT SHOP RIVERTON KS", "PINECONE PRINT SHOP"),
    ("CHECK 1043", "CHECK"),
    ("ONLINE TRANSFER TO SAVINGS XXXX9921", "ONLINE TRANSFER TO SAVINGS"),
])
def test_normalize_payee(raw, want):
    assert normalize_payee(raw) == want


@pytest.mark.parametrize("keep", ["LUMEN ELECTRIC CO", "7 ELEVEN", "PIER 39 CAFE", "MONTHLY SERVICE FEE"])
def test_normalize_keeps_names_that_look_like_noise(keep):
    assert normalize_payee(keep) == keep


def test_normalize_is_case_insensitive_and_idempotent():
    once = normalize_payee("sq *brewhaus coffee #0412 springfield il")
    assert once == "BREWHAUS COFFEE"
    assert normalize_payee(once) == once


def test_normalize_never_returns_empty():
    assert normalize_payee("POS PURCHASE") == "POS PURCHASE"
    assert normalize_payee("") == ""


def test_display_name():
    assert display_name("BREWHAUS COFFEE") == "Brewhaus Coffee"
    assert display_name("PIER 39 CAFE") == "Pier 39 Cafe"
