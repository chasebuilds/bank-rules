from datetime import date
from decimal import Decimal

import pytest

from bank_rules.ingest import CsvMapping, IngestError, load_file, parse_date, read_csv_text
from bank_rules.ofx import looks_like_ofx, parse_ofx


def test_csv_autodetects_common_headers_and_debit_credit():
    text = ("Posted Date,Description,Debit,Credit,Check Number\n"
            "07/01/2026,ONLINE PAYMENT RENT,2400.00,,\n"
            "07/02/2026,ACH CREDIT CLIENT,,1500.25,\n"
            "07/03/2026,CHECK 1041,95.00,,1041\n")
    txns, warnings = read_csv_text(text, CsvMapping(date_format="%m/%d/%Y"), "chk.csv", "Checking")
    assert not warnings
    assert [t.amount for t in txns] == [Decimal("-2400.00"), Decimal("1500.25"), Decimal("-95.00")]
    assert txns[2].reference == "1041" and txns[0].account == "Checking"
    assert txns[0].date == date(2026, 7, 1)


def test_csv_explicit_mapping_negate_and_semicolons():
    text = "Buchung;Text;Betrag;Konto\n2026-07-04;KAFFEE HAUS;4,50;Karte\n"
    m = CsvMapping.from_dict({"date": "Buchung", "description": "Text", "amount": "Betrag", "account": "Konto",
                              "decimal_comma": True, "negate": True, "delimiter": ";"})
    (t,), _ = read_csv_text(text, m)
    assert t.amount == Decimal("-4.50") and t.account == "Karte" and t.description == "KAFFEE HAUS"


def test_csv_skip_rows_and_payee_column():
    text = "Bank export\nGenerated today\nDate,Payee,Amount,Memo\n2026-07-05,Acme,-10,office chairs\n"
    (t,), _ = read_csv_text(text, CsvMapping(skip_rows=2))
    assert t.payee_raw == "Acme" and t.description == "Acme" and t.memo == "office chairs"


def test_csv_bad_rows_become_warnings():
    text = "Date,Description,Amount\n2026-07-01,OK,-1\nnot a date,BAD,-2\n2026-07-03,NOAMT,\n\n"
    txns, warnings = read_csv_text(text, source="x.csv")
    assert len(txns) == 1 and len(warnings) == 2
    assert "x.csv:3" in warnings[0]


def test_csv_ids_are_stable_and_unique_for_duplicates():
    text = "Date,Description,Amount\n2026-07-01,SAME,-1\n2026-07-01,SAME,-1\n"
    a, _ = read_csv_text(text, account="A")
    b, _ = read_csv_text(text, account="A")
    assert [t.txn_id for t in a] == [t.txn_id for t in b]
    assert len({t.txn_id for t in a}) == 2


def test_csv_missing_columns():
    with pytest.raises(IngestError, match="no amount"):
        read_csv_text("Date,Description\n2026-07-01,X\n")
    with pytest.raises(IngestError, match="not in the header"):
        read_csv_text("Date,Description,Amount\n", CsvMapping.from_dict({"date": "Posted"}))
    with pytest.raises(IngestError, match="unknown CSV mapping"):
        CsvMapping.from_dict({"colour": "x"})


@pytest.mark.parametrize(("text", "fmt", "want"), [
    ("2026-07-04", None, date(2026, 7, 4)),
    ("07/04/2026", None, date(2026, 7, 4)),
    ("04/07/2026", "%d/%m/%Y", date(2026, 7, 4)),
    ("20260704", None, date(2026, 7, 4)),
])
def test_parse_date(text, fmt, want):
    assert parse_date(text, fmt) == want


SGML = """OFXHEADER:100
DATA:OFXSGML
VERSION:102

<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS></SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD
<BANKACCTFROM><BANKID>000000000<ACCTID>000012345678<ACCTTYPE>CHECKING</BANKACCTFROM>
<BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260702120000.000[-5:EST]<TRNAMT>-12.34<FITID>A1<NAME>JOE &amp; SONS<MEMO>POS 1234</STMTTRN>
<STMTTRN><TRNTYPE>CHECK<DTPOSTED>20260703<TRNAMT>-95,00<FITID>A2<CHECKNUM>1041<NAME>CHECK 1041
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260704<TRNAMT>100.00<FITID>A3<MEMO>DEPOSIT
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""


def test_ofx_sgml_tolerates_unclosed_tags_entities_and_comma_decimals():
    txns, warnings = parse_ofx(SGML, "bank.ofx")
    assert not warnings
    assert [t.amount for t in txns] == [Decimal("-12.34"), Decimal("-95.00"), Decimal("100.00")]
    assert txns[0].description == "JOE & SONS" and txns[0].memo == "POS 1234"
    assert txns[1].reference == "1041"
    assert txns[2].description == "DEPOSIT"  # MEMO used when NAME is missing
    assert {t.account for t in txns} == {"Checking x5678"}
    assert txns[0].date == date(2026, 7, 2)


XML = """<?xml version="1.0" encoding="UTF-8"?>
<?OFX OFXHEADER="200" VERSION="220" SECURITY="NONE" OLDFILEUID="NONE" NEWFILEUID="NONE"?>
<OFX><CREDITCARDMSGSRSV1><CCSTMTTRNRS><CCSTMTRS><CURDEF>USD</CURDEF>
<CCACCTFROM><ACCTID>000000004821</ACCTID></CCACCTFROM>
<BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20260710</DTPOSTED><TRNAMT>-49.00</TRNAMT><FITID>X1</FITID>
<PAYEE><NAME>PXLFORGE*SUBSCRIPTION</NAME></PAYEE></STMTTRN>
<STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>bad</DTPOSTED><TRNAMT>-1.00</TRNAMT><FITID>X2</FITID></STMTTRN>
</BANKTRANLIST></CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>
"""


def test_ofx_xml_variant():
    txns, warnings = parse_ofx(XML, "card.qfx")
    assert len(txns) == 1 and len(warnings) == 1
    assert txns[0].description == "PXLFORGE*SUBSCRIPTION" and txns[0].account == "Credit card x4821"


def test_ofx_malformed_xml_falls_back_to_tolerant_reader():
    broken = XML.replace("</CURDEF>", "")  # unclosed tag breaks XML parsing
    txns, warnings = parse_ofx(broken, "card.qfx")
    assert len(txns) == 1
    assert any("tolerant reader" in w for w in warnings)


def test_ofx_account_override_and_detection(tmp_path):
    p = tmp_path / "export.txt"
    p.write_text(SGML, encoding="ascii")
    assert looks_like_ofx(SGML) and not looks_like_ofx("Date,Amount\n")
    txns, _ = load_file(p, account="Main")
    assert len(txns) == 3 and {t.account for t in txns} == {"Main"}


def test_ofx_ids_are_stable():
    a, _ = parse_ofx(SGML)
    b, _ = parse_ofx(SGML)
    assert [t.txn_id for t in a] == [t.txn_id for t in b]
    assert len({t.txn_id for t in a}) == 3
