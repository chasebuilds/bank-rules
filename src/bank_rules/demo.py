"""Synthetic demo data: a made-up design studio's checking CSV and card QFX for one quarter.

Every merchant, client and account number here is invented. Card numbers appear only in
masked form, the way bank descriptors show them.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal
from importlib.resources import files

START = date(2026, 7, 1)
END = date(2026, 9, 30)


def demo_rules_text(version: int = 1) -> str:
    name = "demo_rules.toml" if version == 1 else "demo_rules_v2.toml"
    return files("bank_rules").joinpath("data", name).read_text(encoding="utf-8")


def _money(rng: random.Random, lo: float, hi: float) -> Decimal:
    return Decimal(rng.randint(int(lo * 100), int(hi * 100))) / 100


def _days():
    d = START
    while d <= END:
        yield d
        d += timedelta(days=1)


def _months():
    return [(2026, m) for m in (7, 8, 9)]


def _business(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def generate(seed: int = 7) -> tuple[str, str]:
    """Return (checking CSV text, card QFX text)."""
    rng = random.Random(seed)
    checking: list[tuple[date, str, Decimal, str]] = []  # date, description, signed amount, check no
    card: list[tuple[date, str, Decimal]] = []
    card_month_total: dict[int, Decimal] = {}
    check_no = 1041

    for y, m in _months():
        rent = "ONLINE PAYMENT HARBORVIEW PROPERTIES RENT"
        checking.append((_business(date(y, m, 1)), rent, Decimal("-2400.00"), ""))
        checking.append((_business(date(y, m, 15)), "ACH DEBIT CEDAR BANK LOAN PMT 0042", Decimal("-845.17"), ""))
        checking.append((_business(date(y, m, 10)), "HARBOR LIGHT INSURANCE PREM", Decimal("-389.00"), ""))
        checking.append((_business(date(y, m, 19)), "LUMEN ELECTRIC CO", -_money(rng, 180, 320), ""))
        checking.append((_business(date(y, m, 25)), "ONLINE TRANSFER TO SAVINGS XXXX9921", Decimal("-1000.00"), ""))
        checking.append((_business(date(y, m, 12)), "TRUEWAVE TELECOM 800-555-0199 KS", -_money(rng, 92, 98), ""))
        checking.append((date(y, m, 28), "MONTHLY SERVICE FEE", Decimal("-15.00"), ""))
        for _ in range(rng.randint(5, 7)):
            client = rng.choice(["ACH CREDIT BLUEJAY STUDIO 0007731", "ACH CREDIT ORCHARD LANE DESIGN 0003318"])
            checking.append((_business(date(y, m, rng.randint(2, 27))), client, _money(rng, 1500, 6500), ""))
        if rng.random() < 0.8:
            checking.append((_business(date(y, m, rng.randint(3, 26))), "MOBILE DEPOSIT", _money(rng, 250, 1800), ""))
        for _ in range(rng.randint(2, 3)):
            checking.append((_business(date(y, m, rng.randint(2, 27))), f"CHECK {check_no}", -_money(rng, 75, 600),
                             str(check_no)))
            check_no += 1
        holloway = [_money(rng, 20, 380) for _ in range(rng.randint(2, 3))] + [_money(rng, 520, 900)]
        for amt in holloway:
            checking.append((_business(date(y, m, rng.randint(2, 27))),
                             "DEBIT CARD PURCHASE XXXX7310 HOLLOWAY HARDWARE 0193 RIVERTON OR", -amt, ""))
    payday = date(2026, 7, 3)
    while payday <= END:
        checking.append((payday, "ACH DEBIT PAYDAY PAYROLL SVC", -_money(rng, 4100, 4400), ""))
        payday += timedelta(days=14)
    checking.append((date(2026, 8, 6), "OUTGOING WIRE FEE", Decimal("-25.00"), ""))

    for d in _days():
        weekday = d.weekday()
        if weekday < 5 and rng.random() < 0.55:
            amt = _money(rng, 14, 28) if rng.random() < 0.15 else _money(rng, 3.75, 11.95)
            desc = rng.choice(["SQ *BREWHAUS COFFEE #0412 SPRINGFIELD IL",
                               "BREWHAUS COFFEE      SPRINGFIELD  IL",
                               "SQ *BREWHAUS COFFEE #0415 RIVERTON KS"])
            card.append((d, desc, -amt))
        if weekday == 1:
            card.append((d, "QUICKFUEL 00231 SPRINGFIELD IL", -_money(rng, 35, 90)))
        if weekday == 3 and rng.random() < 0.5:
            card.append((d, "METROCAB 4471 SPRINGFIELD IL", -_money(rng, 12.5, 45)))
        if weekday < 5 and rng.random() < 0.06:
            card.append((d, "RIVERTON PARKING AUTH", -_money(rng, 14, 30)))
    for y, m in _months():
        for _ in range(2):
            card.append((date(y, m, rng.randint(1, 28)), "STAPLEX OFFICE #0098 RIVERTON OR", -_money(rng, 15, 180)))
        card.append((date(y, m, 6), "PXLFORGE*SUBSCRIPTION 8H2KQ", Decimal("-49.00")))
        card.append((date(y, m, 9), "CLOUDNINE HOSTING 888-555-0147 CA", Decimal("-120.00")))
        for _ in range(rng.randint(2, 3)):
            card.append((date(y, m, rng.randint(1, 28)), "TST* GREENLEAF CATERING 8841 RIVERTON OR",
                         -_money(rng, 120, 640)))
        for _ in range(2):
            card.append((date(y, m, rng.randint(1, 28)), "PINECONE PRINT SHOP RIVERTON KS", -_money(rng, 40, 260)))
    card.append((date(2026, 8, 18), "STAPLEX OFFICE #0098 RIVERTON OR", Decimal("-1249.00")))

    for d, _, amt in card:
        card_month_total[d.month] = card_month_total.get(d.month, Decimal(0)) + amt
    for month, total in sorted(card_month_total.items()):
        if month + 1 <= 9:
            pay_day = _business(date(2026, month + 1, 22))
            pay = -total
            card.append((pay_day, "PAYMENT THANK YOU", pay))
            checking.append((pay_day, "ONLINE PAYMENT TO BUSINESS CARD XXXX4821", -pay, ""))

    checking.sort(key=lambda r: (r[0], r[1]))
    card.sort(key=lambda r: (r[0], r[1]))
    return _checking_csv(checking), _card_qfx(card)


def _checking_csv(rows: list[tuple[date, str, Decimal, str]]) -> str:
    lines = ["Posted Date,Description,Debit,Credit,Check Number"]
    for d, desc, amt, chk in rows:
        debit = f"{-amt:.2f}" if amt < 0 else ""
        credit = f"{amt:.2f}" if amt > 0 else ""
        lines.append(f"{d:%m/%d/%Y},{desc},{debit},{credit},{chk}")
    return "\n".join(lines) + "\n"


def _card_qfx(rows: list[tuple[date, str, Decimal]]) -> str:
    head = [
        "OFXHEADER:100", "DATA:OFXSGML", "VERSION:102", "SECURITY:NONE", "ENCODING:USASCII",
        "CHARSET:1252", "COMPRESSION:NONE", "OLDFILEUID:NONE", "NEWFILEUID:NONE", "",
        "<OFX>", "<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS>",
        "<DTSERVER>20261001080000<LANGUAGE>ENG<INTU.BID>99999</SONRS></SIGNONMSGSRSV1>",
        "<CREDITCARDMSGSRSV1><CCSTMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>",
        "<CCSTMTRS><CURDEF>USD<CCACCTFROM><ACCTID>000000004821</CCACCTFROM>",
        f"<BANKTRANLIST><DTSTART>{START:%Y%m%d}<DTEND>{END:%Y%m%d}",
    ]
    body = []
    for n, (d, desc, amt) in enumerate(rows, 1):
        kind = "CREDIT" if amt > 0 else "DEBIT"
        body.append(f"<STMTTRN><TRNTYPE>{kind}<DTPOSTED>{d:%Y%m%d}120000.000[-5:EST]<TRNAMT>{amt:.2f}"
                    f"<FITID>2026{n:06d}<NAME>{desc.replace('&', '&amp;')}</STMTTRN>")
    tail = ["</BANKTRANLIST><LEDGERBAL><BALAMT>0.00<DTASOF>20260930</LEDGERBAL>",
            "</CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>"]
    return "\r\n".join(head + body + tail) + "\r\n"
