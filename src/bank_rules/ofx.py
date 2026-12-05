"""Tolerant OFX/QFX reader (stdlib only).

Handles OFX 1.x SGML (unclosed leaf tags, ``OFXHEADER:100`` header) and OFX 2.x XML. XML is
parsed with ``xml.etree``; when that fails, or for SGML, a tag tokenizer walks the text.
Account numbers are reduced to the last four digits for labels.
"""

from __future__ import annotations

import hashlib
import html
import re
import xml.etree.ElementTree as ET
from datetime import date

from .models import Transaction
from .money import parse_amount

_TOKEN_RE = re.compile(r"<(/?)([A-Za-z0-9_.]+)(?:\s[^>]*)?>([^<]*)", re.S)
_STATEMENT_TAGS = {"STMTRS", "CCSTMTRS"}
_ACCT_KINDS = {"CHECKING": "Checking", "SAVINGS": "Savings", "MONEYMRKT": "Money market",
               "CREDITLINE": "Credit line", "CD": "CD"}


def decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def looks_like_ofx(text: str) -> bool:
    head = text.lstrip()[:2000].upper()
    return head.startswith("OFXHEADER") or "<OFX>" in head or "<?OFX" in head


def _ofx_date(value: str) -> date:
    digits = re.match(r"\s*(\d{8})", value)
    if not digits:
        raise ValueError(f"bad OFX date {value!r}")
    d = digits.group(1)
    return date(int(d[:4]), int(d[4:6]), int(d[6:8]))


def _amount(value: str):
    v = value.strip()
    if "," in v and "." not in v:
        v = v.replace(",", ".")
    return parse_amount(v)


def _label(acctid: str, kind: str) -> str:
    tail = re.sub(r"\D", "", acctid)[-4:] or acctid[-4:]
    return f"{kind} x{tail}" if tail else kind


class _Builder:
    def __init__(self, source: str, account_override: str):
        self.source = source
        self.override = account_override
        self.txns: list[Transaction] = []
        self.warnings: list[str] = []
        self.seen: dict[str, int] = {}

    def add(self, fields: dict[str, str], account: str) -> None:
        try:
            when = _ofx_date(fields.get("DTPOSTED") or fields.get("DTUSER") or "")
            amount = _amount(fields["TRNAMT"])
        except (KeyError, ValueError) as exc:
            self.warnings.append(f"{self.source}: skipped STMTTRN {fields.get('FITID', '?')}: {exc}")
            return
        name = fields.get("NAME", "").strip()
        memo = fields.get("MEMO", "").strip()
        acct = self.override or account
        fitid = fields.get("FITID", "").strip()
        if fitid:
            base = f"{acct}:{fitid}"
            tid = "ofx-" + hashlib.sha1(base.encode()).hexdigest()[:10]
        else:
            base = f"{acct}|{when}|{amount}|{name}|{memo}"
            tid = "ofx-" + hashlib.sha1(base.encode()).hexdigest()[:10]
        n = self.seen.get(tid, 0)
        self.seen[tid] = n + 1
        if n:
            tid = f"{tid}-{n}"
        self.txns.append(Transaction(
            txn_id=tid, date=when, amount=amount, description=name or memo, account=acct,
            memo=memo if name else "", reference=(fields.get("CHECKNUM") or fields.get("REFNUM") or "").strip(),
            payee_raw=name, source=self.source,
        ))


def parse_ofx(text: str, source: str = "ofx", account: str = "") -> tuple[list[Transaction], list[str]]:
    builder = _Builder(source, account)
    stripped = text.lstrip()
    if stripped.startswith("<?xml"):
        try:
            _parse_xml(stripped, builder)
            return builder.txns, builder.warnings
        except ET.ParseError as exc:
            builder.warnings.append(f"{source}: XML parse failed ({exc}); used the tolerant reader")
            builder.txns.clear()
    _parse_tokens(text, builder)
    return builder.txns, builder.warnings


def _parse_xml(text: str, b: _Builder) -> None:
    root = ET.fromstring(re.sub(r"<\?OFX[^>]*\?>", "", text))
    statements = [e for e in root.iter() if e.tag.upper() in _STATEMENT_TAGS] or [root]
    for st in statements:
        acctid = (st.findtext(".//ACCTID") or "").strip()
        kind = "Credit card" if st.tag.upper() == "CCSTMTRS" else \
            _ACCT_KINDS.get((st.findtext(".//ACCTTYPE") or "").strip().upper(), "Account")
        for trn in st.iter("STMTTRN"):
            fields: dict[str, str] = {}
            for el in trn.iter():
                if el is not trn and el.text and el.text.strip():
                    fields.setdefault(el.tag.upper(), el.text.strip())
            b.add(fields, _label(acctid, kind))


def _parse_tokens(text: str, b: _Builder) -> None:
    start = text.upper().find("<OFX")
    body = text[start:] if start >= 0 else text
    acctid, kind = "", "Account"
    current: dict[str, str] | None = None
    for closing, tag, value in _TOKEN_RE.findall(body):
        tag = tag.upper()
        value = html.unescape(value).strip()
        if closing:
            if tag in ("STMTTRN", "BANKTRANLIST") and current is not None:
                b.add(current, _label(acctid, kind))
                current = None
            continue
        if tag == "STMTTRN":
            if current is not None:  # previous STMTTRN never closed
                b.add(current, _label(acctid, kind))
            current = {}
        elif tag in _STATEMENT_TAGS:
            acctid, kind = "", "Credit card" if tag == "CCSTMTRS" else "Account"
        elif current is not None:
            if value:
                current.setdefault(tag, value)
        elif tag == "ACCTID" and value:
            acctid = value
        elif tag == "ACCTTYPE" and value:
            kind = _ACCT_KINDS.get(value.upper(), kind)
    if current is not None:
        b.add(current, _label(acctid, kind))
