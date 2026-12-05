"""Read bank exports: CSV with a configurable column mapping, and OFX/QFX."""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .models import Transaction
from .money import parse_amount
from .ofx import decode, looks_like_ofx, parse_ofx

HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("date", "posted date", "posting date", "transaction date", "trans date", "post date",
             "booking date"),
    "amount": ("amount", "transaction amount", "amt", "amount (usd)"),
    "debit": ("debit", "debits", "withdrawal", "withdrawals", "debit amount", "money out", "paid out"),
    "credit": ("credit", "credits", "deposit", "deposits", "credit amount", "money in", "paid in"),
    "description": ("description", "transaction description", "details", "narrative",
                    "original description", "bank description"),
    "payee": ("payee", "merchant", "merchant name", "name"),
    "memo": ("memo", "notes", "note", "extended description"),
    "reference": ("reference", "ref", "check number", "check #", "check no", "cheque number",
                  "reference number", "check"),
    "account": ("account", "account name"),
    "id": ("id", "transaction id", "fitid", "txn id"),
}
MAPPING_KEYS = set(HEADER_ALIASES) | {"date_format", "negate", "decimal_comma", "delimiter",
                                      "account_name", "skip_rows", "encoding"}
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%d-%b-%Y", "%b %d, %Y", "%Y%m%d")


class IngestError(ValueError):
    pass


@dataclass
class CsvMapping:
    columns: dict[str, str] = field(default_factory=dict)
    date_format: str | None = None
    negate: bool = False
    decimal_comma: bool = False
    delimiter: str | None = None
    account_name: str = ""
    skip_rows: int = 0
    encoding: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CsvMapping:
        data = dict(data or {})
        unknown = set(data) - MAPPING_KEYS
        if unknown:
            raise IngestError(f"unknown CSV mapping keys {sorted(unknown)}")
        return cls(
            columns={k: str(v) for k, v in data.items() if k in HEADER_ALIASES},
            date_format=data.get("date_format"), negate=bool(data.get("negate", False)),
            decimal_comma=bool(data.get("decimal_comma", False)), delimiter=data.get("delimiter"),
            account_name=str(data.get("account_name", "")), skip_rows=int(data.get("skip_rows", 0)),
            encoding=data.get("encoding"),
        )


def parse_date(value: str, fmt: str | None = None) -> date:
    v = value.strip()
    formats = (fmt,) if fmt else DATE_FORMATS
    for f in formats:
        try:
            return datetime.strptime(v, f).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognized date {value!r}" + ("" if fmt else " (set date_format)"))


def _resolve(headers: list[str], mapping: CsvMapping) -> dict[str, str]:
    lookup = {h.strip().lower(): h for h in headers}
    resolved: dict[str, str] = {}
    for key, aliases in HEADER_ALIASES.items():
        if key in mapping.columns:
            want = mapping.columns[key].strip().lower()
            if want not in lookup:
                raise IngestError(f"mapped column '{mapping.columns[key]}' for {key} is not in the header {headers}")
            resolved[key] = lookup[want]
            continue
        hit = next((lookup[a] for a in aliases if a in lookup), None)
        if hit and hit not in resolved.values():
            resolved[key] = hit
    if "date" not in resolved:
        raise IngestError(f"no date column found in {headers}; map it with [csv] date = \"...\"")
    if "amount" not in resolved and not ({"debit", "credit"} & set(resolved)):
        raise IngestError(f"no amount (or debit/credit) column found in {headers}")
    if "description" not in resolved and "payee" not in resolved:
        raise IngestError(f"no description column found in {headers}")
    return resolved


def read_csv_text(text: str, mapping: CsvMapping | None = None, source: str = "csv",
                  account: str = "") -> tuple[list[Transaction], list[str]]:
    mapping = mapping or CsvMapping()
    lines = text.splitlines()[mapping.skip_rows:]
    body = "\n".join(lines)
    delimiter = mapping.delimiter
    if not delimiter:
        try:
            delimiter = csv.Sniffer().sniff(body[:4096], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    reader = csv.DictReader(io.StringIO(body), delimiter=delimiter)
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        raise IngestError(f"{source}: empty CSV")
    cols = _resolve(headers, mapping)
    acct_default = account or mapping.account_name or Path(source).stem
    txns: list[Transaction] = []
    warnings: list[str] = []
    seen: dict[str, int] = {}
    for lineno, row in enumerate(reader, start=2 + mapping.skip_rows):
        def get(key: str, _row: dict = row) -> str:
            col = cols.get(key)
            return (_row.get(col) or "").strip() if col else ""

        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue
        try:
            when = parse_date(get("date"), mapping.date_format)
            if "amount" in cols and get("amount"):
                amount = parse_amount(get("amount"), mapping.decimal_comma)
            else:
                debit = get("debit")
                credit = get("credit")
                if not debit and not credit:
                    raise ValueError("no amount")
                amount = (abs(parse_amount(credit, mapping.decimal_comma)) if credit else 0) - \
                    (abs(parse_amount(debit, mapping.decimal_comma)) if debit else 0)
            if mapping.negate:
                amount = -amount
        except ValueError as exc:
            warnings.append(f"{source}:{lineno}: skipped row: {exc}")
            continue
        desc = get("description") or get("payee")
        acct = account or get("account") or acct_default
        tid = get("id")
        if not tid:
            base = f"{acct}|{when}|{amount}|{desc}|{get('reference')}"
            tid = "csv-" + hashlib.sha1(base.encode()).hexdigest()[:10]
        n = seen.get(tid, 0)
        seen[tid] = n + 1
        if n:
            tid = f"{tid}-{n}"
        txns.append(Transaction(tid, when, amount, desc, acct, get("memo"), get("reference"),
                                get("payee"), source))
    return txns, warnings


def load_file(path: str | Path, mapping: CsvMapping | None = None,
              account: str = "") -> tuple[list[Transaction], list[str]]:
    p = Path(path)
    data = p.read_bytes()
    text = data.decode(mapping.encoding) if mapping and mapping.encoding else decode(data)
    if p.suffix.lower() in (".ofx", ".qfx", ".qbo") or looks_like_ofx(text):
        return parse_ofx(text, p.name, account)
    return read_csv_text(text, mapping, p.name, account)


def load_transactions(paths: list[str | Path], mapping: CsvMapping | None = None,
                      account: str = "") -> tuple[list[Transaction], list[str]]:
    txns: list[Transaction] = []
    warnings: list[str] = []
    for path in paths:
        t, w = load_file(path, mapping, account)
        txns.extend(t)
        warnings.extend(w)
    txns.sort(key=lambda t: (t.date, t.account, t.txn_id))
    return txns, warnings
