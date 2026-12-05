"""Payee cleanup for bank feed descriptions.

Bank and card descriptors carry noise around the merchant name: POS and ACH prefixes,
masked card numbers, processor codes (``SQ *``, ``TST*``), store numbers, phone numbers
and a city/state tail. ``normalize_payee`` strips that noise so one merchant groups under
one key. It is a heuristic and errs on the side of keeping words.
"""

from __future__ import annotations

import re

US_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ "
    "NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC PR".split()
)
# State codes that are also ordinary words at the end of a merchant name ("LUMEN ELECTRIC CO").
AMBIGUOUS_STATES = frozenset({"CO", "IN", "OR", "ME", "DE", "LA", "PA", "MA", "OK", "HI", "OH", "ID"})
# First words of two-word city names, dropped together with the city.
CITY_PREFIXES = frozenset(
    "SAN SANTA LOS LAS NEW FORT FT SAINT ST EL PALM SALT PORT NORTH SOUTH EAST WEST LAKE GRAND "
    "BATON CEDAR COLORADO FALLS".split()
)

_PREFIXES = [
    r"PURCHASE AUTHORIZED ON \d{1,2}/\d{1,2}",
    r"PURCHASE AUTHORIZED ON",
    r"POS PURCHASE",
    r"POS DEBIT",
    r"POS WITHDRAWAL",
    r"POS REFUND",
    r"POS",
    r"DEBIT CARD PURCHASE",
    r"DEBIT CARD",
    r"DEBIT PURCHASE",
    r"CHECK ?CARD PURCHASE",
    r"CHECK ?CARD",
    r"CARD PURCHASE",
    r"VISA DDA PUR",
    r"DBT CRD \d*",
    r"RECURRING PAYMENT",
    r"RECURRING",
    r"PREAUTHORIZED DEBIT",
    r"ACH DEBIT",
    r"ACH CREDIT",
    r"ACH",
    r"ELECTRONIC PAYMENT",
    r"ONLINE PAYMENT",
    r"PURCHASE",
]
_PREFIX_RE = re.compile(r"^(?:" + "|".join(_PREFIXES) + r")\b[\s:-]*")
_PROCESSOR_RE = re.compile(r"^(?:SQ|TST|SP|PP|PAYPAL|IC|DD|EB|GOOGLE|APL)\s?\*\s*")
_CARD_MASK_RE = re.compile(
    r"(?<![A-Z0-9])(?:X{2,}|\*{2,}|#{2,}|\u2022+)[\s-]?\d{2,6}(?![A-Z0-9])"
    r"|\bCARD\s*(?:ENDING(?:\s+IN)?|NO\.?|#)?\s*\d{4}\b"
    r"|\bX\d{4}\b"
)
_PHONE_RE = re.compile(r"(?:\(\d{3}\)\s?|\b\d{3}[-.\s])\d{3}[-.]\d{4}\b")
_DATE_RE = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")
_STORE_RE = re.compile(r"^(?:#\s?\d+|#|STORE|STR|NO\.?|\d{3,}|[A-Z]?\d{3,}[A-Z]?)$")
_ZIP_RE = re.compile(r"\s\d{5}(?:-\d{4})?$")
_STAR_CODE_RE = re.compile(r"^[A-Z0-9 ]*\d[A-Z0-9 ]*$")


def _strip_prefixes(s: str) -> str:
    while True:
        new = _PROCESSOR_RE.sub("", _PREFIX_RE.sub("", s)).strip()
        if new == s:
            return s
        s = new


def normalize_payee(text: str) -> str:
    """Return an upper-case merchant key, for example 'BREWHAUS COFFEE'."""
    raw = (text or "").upper().replace("\t", " ")
    s = raw
    # Fixed-width card descriptors pad name, city and state with runs of spaces.
    segments = [seg.strip() for seg in re.split(r"\s{2,}", raw.strip()) if seg.strip()]
    if len(segments) > 1 and _looks_like_location(segments[1:]) and _strip_prefixes(segments[0]):
        s = segments[0]
    s = _CARD_MASK_RE.sub(" ", s)
    had_phone = bool(_PHONE_RE.search(s))
    s = _PHONE_RE.sub(" ", s)
    s = _DATE_RE.sub(" ", s)
    s = _strip_prefixes(" ".join(s.split()))
    first, _, rest = s.partition(" ")
    if first.isdigit() and 3 <= len(first) <= 6 and rest:  # MMDD or terminal id left after a prefix
        s = _strip_prefixes(rest)
    if "*" in s:
        head, _, tail = s.partition("*")
        tail = tail.strip()
        s = head.strip() if head.strip() and (not tail or _STAR_CODE_RE.match(tail)) else s.replace("*", " ")
        s = _strip_prefixes(" ".join(s.split()))
    tokens = s.split()
    if len(tokens) >= 3 and tokens[-2] in US_STATES and _ZIP_RE.search(" " + tokens[-1]):
        tokens = tokens[:-1]  # "... NEW YORK NY 10001": the ZIP is not a store number
    cut = next((i for i, tok in enumerate(tokens) if i >= 1 and _STORE_RE.match(tok)), None)
    if cut is not None:
        tokens = tokens[:cut]
    else:
        if len(tokens) >= 2 and tokens[-1] in US_STATES and tokens[-1] not in AMBIGUOUS_STATES:
            tokens = tokens[:-1]
            if not had_phone and len(tokens) >= 2:
                tokens = tokens[:-1]
                if len(tokens) >= 2 and tokens[-1] in CITY_PREFIXES:
                    tokens = tokens[:-1]
    result = " ".join(tokens).strip(" -,.:;#/")
    return result or " ".join(raw.split())


def _looks_like_location(segments: list[str]) -> bool:
    """A padded tail like 'SPRINGFIELD  IL': a few plain words ending in a state, maybe a ZIP."""
    tail = " ".join(segments).split()
    if tail and _ZIP_RE.search(" " + tail[-1]):
        tail = tail[:-1]
    return 0 < len(tail) <= 4 and tail[-1] in US_STATES and all(t.isalpha() for t in tail)


def display_name(key: str) -> str:
    """Title-case a normalized key for reports: 'BREWHAUS COFFEE' -> 'Brewhaus Coffee'."""
    return " ".join(w if any(c.isdigit() for c in w) else w.capitalize() for w in key.split())
