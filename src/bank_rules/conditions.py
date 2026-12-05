"""Rule conditions: parsing, evaluation, and the structural reasoning used by lint.

A condition tree is made of ``Atom`` (one field test), ``Group`` (all/any) and ``Not``.
Numeric tests are stored as closed integer intervals: amounts in cents, dates as
ordinals, day of month as 1..31. Because every transaction amount is a whole number of
cents, ``amount > 10`` is exactly ``cents >= 1001``, so interval reasoning is exact.

``implies(a, b)`` and ``satisfiable(node)`` are conservative: they return True only when
the answer is proved from the condition text. Lint uses them for structural shadowing,
structural conflicts and unsatisfiable (dead) rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from typing import Any

from .money import ceil_cents, floor_cents, to_decimal
from .normalize import normalize_payee

TEXT_FIELDS = ("description", "payee", "memo", "reference", "account")
NUM_FIELDS = ("amount", "abs_amount", "date", "day_of_month")
TEXT_OPS = ("contains", "equals", "starts_with", "ends_with", "regex", "in", "is")
# "is": normalized payee match; both sides go through normalize_payee. "payee_is" is an alias.
NUM_OPS = (
    "equals", "eq", "on", "gt", "after", "gte", "from", "lt", "before", "lte", "to", "between", "in",
)
SIGN_VALUES = {"debit": "debit", "out": "debit", "negative": "debit", "withdrawal": "debit",
               "credit": "credit", "in": "credit", "positive": "credit", "deposit": "credit"}
# Implicit bounds of each numeric field.
FIELD_BOUNDS: dict[str, tuple[int | None, int | None]] = {
    "amount": (None, None), "abs_amount": (0, None), "date": (None, None), "day_of_month": (1, 31),
}


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Atom:
    field: str
    op: str  # text op, or "range" / "in" for numeric fields
    value: Any = None
    lo: int | None = None
    hi: int | None = None
    label: str = field(default="", compare=False)


@dataclass(frozen=True)
class Group:
    mode: str  # "all" | "any"
    children: tuple = ()


@dataclass(frozen=True)
class Not:
    child: Any


Node = Atom | Group | Not
ALWAYS = Group("all", ())


def canon(text: str) -> str:
    return " ".join(str(text).upper().split())


@lru_cache(maxsize=512)
def _regex(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# ---------------------------------------------------------------- parsing

def parse_condition(spec: Any) -> Node:
    """Parse a ``when`` value. Accepts explicit ``{field, op, value}`` tables, the shorthand
    ``{payee_contains = "X"}``, ``{all = [...]}``, ``{any = [...]}``, ``{not = {...}}``,
    a list (all of), or nothing (always matches)."""
    if spec is None:
        return ALWAYS
    if isinstance(spec, list):
        return Group("all", tuple(parse_condition(s) for s in spec))
    if not isinstance(spec, dict):
        raise RuleError(f"condition must be a table, got {spec!r}")
    if "field" in spec:
        return _parse_explicit(spec)
    if not spec:
        return ALWAYS
    nodes: list[Node] = []
    for key, val in spec.items():
        if key in ("all", "any"):
            if not isinstance(val, list):
                raise RuleError(f"'{key}' needs a list of conditions")
            nodes.append(Group(key, tuple(parse_condition(c) for c in val)))
        elif key == "not":
            nodes.append(Not(parse_condition(val)))
        else:
            nodes.append(_parse_short(key, val))
    return nodes[0] if len(nodes) == 1 else Group("all", tuple(nodes))


def _parse_explicit(spec: dict) -> Atom:
    extra = set(spec) - {"field", "op", "value", "min", "max"}
    if extra:
        raise RuleError(f"unknown keys in condition: {sorted(extra)}")
    fld = str(spec["field"]).lower()
    default_op = "equals" if fld in TEXT_FIELDS or fld == "sign" else "between"
    return build_atom(fld, str(spec.get("op", default_op)).lower(), spec.get("value"),
                      spec.get("min"), spec.get("max"))


def _parse_short(key: str, val: Any) -> Atom:
    key = key.lower()
    if key == "sign" or key in TEXT_FIELDS:
        return build_atom(key, "equals", val, None, None)
    if key in NUM_FIELDS:
        return build_atom(key, "between" if isinstance(val, list) else "equals", val, None, None)
    for fld in sorted(TEXT_FIELDS + NUM_FIELDS + ("sign",), key=len, reverse=True):
        if key.startswith(fld + "_"):
            return build_atom(fld, key[len(fld) + 1:], val, None, None)
    raise RuleError(f"unknown condition key '{key}'")


def build_atom(fld: str, op: str, value: Any, lo: Any, hi: Any) -> Atom:
    if fld == "sign":
        if op not in ("equals", "eq") or str(value).lower() not in SIGN_VALUES:
            raise RuleError("sign condition takes value 'debit' or 'credit'")
        kind = SIGN_VALUES[str(value).lower()]
        label = f"sign is {kind}"
        return Atom("amount", "range", None, None, -1, label) if kind == "debit" else \
            Atom("amount", "range", None, 1, None, label)
    if fld in TEXT_FIELDS:
        return _text_atom(fld, op, value)
    if fld in NUM_FIELDS:
        return _num_atom(fld, op, value, lo, hi)
    raise RuleError(f"unknown field '{fld}'")


def _text_atom(fld: str, op: str, value: Any) -> Atom:
    op = "is" if op == "payee_is" else op
    if op not in TEXT_OPS:
        raise RuleError(f"op '{op}' is not valid for text field '{fld}' (use {', '.join(TEXT_OPS)})")
    if op == "in":
        if not isinstance(value, list) or not value:
            raise RuleError(f"'{fld} in' needs a non-empty list")
        vals = frozenset(canon(v) for v in value)
        return Atom(fld, "in", vals, label=f"{fld} in [{', '.join(sorted(vals))}]")
    if not isinstance(value, str) or not value.strip():
        raise RuleError(f"'{fld} {op}' needs a non-empty string")
    if op == "regex":
        try:
            re.compile(value)
        except re.error as exc:
            raise RuleError(f"bad regex {value!r}: {exc}") from None
        return Atom(fld, "regex", value, label=f"{fld} matches /{value}/")
    if op == "is":
        key = normalize_payee(value)
        target = fld if fld == "payee" else fld + "~norm"
        return Atom(target, "equals", key, label=f"{fld} is payee {key}")
    return Atom(fld, op, canon(value), label=f"{fld} {op.replace('_', ' ')} {canon(value)}")


def _num_value(fld: str, value: Any) -> Any:
    if fld == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value))
        except ValueError:
            raise RuleError(f"bad date {value!r} (use YYYY-MM-DD)") from None
    if fld == "day_of_month":
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 31:
            raise RuleError(f"day_of_month must be an integer 1..31, got {value!r}")
        return value
    try:
        return to_decimal(value)
    except ValueError as exc:
        raise RuleError(str(exc)) from None


def _lower(fld: str, v: Any, strict: bool) -> int:
    if fld in ("amount", "abs_amount"):
        return floor_cents(v) + 1 if strict else ceil_cents(v)
    n = v.toordinal() if fld == "date" else v
    return n + 1 if strict else n


def _upper(fld: str, v: Any, strict: bool) -> int:
    if fld in ("amount", "abs_amount"):
        return ceil_cents(v) - 1 if strict else floor_cents(v)
    n = v.toordinal() if fld == "date" else v
    return n - 1 if strict else n


def _num_atom(fld: str, op: str, value: Any, lo: Any, hi: Any) -> Atom:
    if op not in NUM_OPS:
        raise RuleError(f"op '{op}' is not valid for '{fld}' (use {', '.join(NUM_OPS)})")
    if op == "in":
        if not isinstance(value, list) or not value:
            raise RuleError(f"'{fld} in' needs a non-empty list")
        vals = [_num_value(fld, v) for v in value]
        pts = frozenset(_lower(fld, v, False) for v in vals if _lower(fld, v, False) == _upper(fld, v, False))
        return Atom(fld, "in", pts, label=f"{fld} in {[str(v) for v in vals]}")
    if op == "between":
        if isinstance(value, list):
            if len(value) != 2:
                raise RuleError(f"'{fld} between' needs [min, max]")
            lo, hi = value
        if lo is None and hi is None:
            raise RuleError(f"'{fld} between' needs min and/or max")
        lo_v = None if lo is None else _num_value(fld, lo)
        hi_v = None if hi is None else _num_value(fld, hi)
        return Atom(fld, "range", None,
                    None if lo_v is None else _lower(fld, lo_v, False),
                    None if hi_v is None else _upper(fld, hi_v, False),
                    f"{fld} between {lo_v if lo_v is not None else '-inf'} and "
                    f"{hi_v if hi_v is not None else 'inf'}")
    if value is None:
        raise RuleError(f"'{fld} {op}' needs a value")
    v = _num_value(fld, value)
    label = f"{fld} {op} {v}"
    if op in ("equals", "eq", "on"):
        return Atom(fld, "range", None, _lower(fld, v, False), _upper(fld, v, False), label)
    if op in ("gt", "after"):
        return Atom(fld, "range", None, _lower(fld, v, True), None, label)
    if op in ("gte", "from"):
        return Atom(fld, "range", None, _lower(fld, v, False), None, label)
    if op in ("lt", "before"):
        return Atom(fld, "range", None, None, _upper(fld, v, True), label)
    return Atom(fld, "range", None, None, _upper(fld, v, False), label)  # lte / to


# ---------------------------------------------------------------- evaluation

def text_match(atom: Atom, s: str) -> bool:
    op, v = atom.op, atom.value
    if op == "contains":
        return v in s
    if op == "equals":
        return s == v
    if op == "starts_with":
        return s.startswith(v)
    if op == "ends_with":
        return s.endswith(v)
    if op == "in":
        return s in v
    if op == "regex":
        return _regex(v).search(s) is not None
    raise RuleError(f"unknown text op {op}")


def num_match(atom: Atom, n: int) -> bool:
    if atom.op == "in":
        return n in atom.value
    return (atom.lo is None or n >= atom.lo) and (atom.hi is None or n <= atom.hi)


def evaluate(node: Node, ctx: dict[str, Any]) -> bool:
    if isinstance(node, Atom):
        f = node.field
        if f in FIELD_BOUNDS:
            return num_match(node, ctx[f])
        if f not in ctx:
            ctx[f] = normalize_payee(ctx[f.removesuffix("~norm") + ":raw"])
        if node.op == "regex":
            raw = ctx.get(f + ":raw", ctx[f])
            return text_match(node, raw) or text_match(node, ctx[f])
        return text_match(node, ctx[f])
    if isinstance(node, Group):
        if node.mode == "all":
            return all(evaluate(c, ctx) for c in node.children)
        return any(evaluate(c, ctx) for c in node.children)
    return not evaluate(node.child, ctx)


def describe(node: Node) -> str:
    if isinstance(node, Atom):
        return node.label or f"{node.field} {node.op} {node.value}"
    if isinstance(node, Not):
        return f"NOT ({describe(node.child)})"
    if not node.children:
        return "always"
    joiner = " AND " if node.mode == "all" else " OR "
    parts = [describe(c) if isinstance(c, Atom) or len(getattr(c, "children", (1,))) <= 1
             else f"({describe(c)})" for c in node.children]
    return joiner.join(parts)


# ---------------------------------------------------------------- structural reasoning

class _Summary:
    """What a conjunction of atoms pins down about each field."""

    def __init__(self, atoms: list[Atom]):
        self.ranges: dict[str, list[int | None]] = {}
        self.sets: dict[str, frozenset] = {}
        self.text: dict[str, list[Atom]] = {}
        self.equals: dict[str, frozenset] = {}
        for a in atoms:
            if a.field in FIELD_BOUNDS:
                if a.op == "in":
                    self.sets[a.field] = self.sets.get(a.field, a.value) & a.value
                else:
                    r = self.ranges.setdefault(a.field, list(FIELD_BOUNDS[a.field]))
                    if a.lo is not None:
                        r[0] = a.lo if r[0] is None else max(r[0], a.lo)
                    if a.hi is not None:
                        r[1] = a.hi if r[1] is None else min(r[1], a.hi)
            else:
                self.text.setdefault(a.field, []).append(a)
                if a.op in ("equals", "in"):
                    vals = frozenset({a.value}) if a.op == "equals" else a.value
                    self.equals[a.field] = self.equals.get(a.field, vals) & vals

    def _range(self, f: str) -> tuple[int | None, int | None]:
        lo, hi = self.ranges.get(f, FIELD_BOUNDS[f])
        return lo, hi

    def _points(self, f: str) -> frozenset | None:
        if f not in self.sets:
            return None
        lo, hi = self._range(f)
        return frozenset(n for n in self.sets[f] if (lo is None or n >= lo) and (hi is None or n <= hi))

    def _text_values(self, f: str) -> frozenset | None:
        if f not in self.equals:
            return None
        return frozenset(v for v in self.equals[f] if all(text_match(a, v) for a in self.text[f]))

    def consistent(self) -> bool:
        for f in set(self.ranges) | set(self.sets):
            pts = self._points(f)
            if pts is not None:
                if not pts:
                    return False
                continue
            lo, hi = self._range(f)
            if lo is not None and hi is not None and lo > hi:
                return False
        return all(self._text_values(f) != frozenset() for f in self.equals)

    def implies(self, b: Atom) -> bool:
        f = b.field
        if f in FIELD_BOUNDS:
            pts = self._points(f)
            if pts is not None:
                return all(num_match(b, n) for n in pts)
            lo, hi = self._range(f)
            if b.op == "in":
                return lo is not None and hi is not None and hi - lo <= 400 and \
                    all(n in b.value for n in range(lo, hi + 1))
            return (b.lo is None or (lo is not None and lo >= b.lo)) and \
                (b.hi is None or (hi is not None and hi <= b.hi))
        vals = self._text_values(f)
        if vals is not None:
            return all(text_match(b, v) for v in vals)
        for a in self.text.get(f, []):
            if a == b:
                return True
            if b.op == "contains" and a.op in ("contains", "starts_with", "ends_with") and b.value in a.value:
                return True
            if b.op == "starts_with" and a.op == "starts_with" and a.value.startswith(b.value):
                return True
            if b.op == "ends_with" and a.op == "ends_with" and a.value.endswith(b.value):
                return True
        return False


def _atoms(node: Group) -> list[Atom]:
    return [c for c in node.children if isinstance(c, Atom)]


def satisfiable(node: Node) -> bool:
    """False only when the condition provably matches no transaction."""
    if isinstance(node, Atom):
        return _Summary([node]).consistent()
    if isinstance(node, Not):
        return node.child != ALWAYS
    if node.mode == "any":
        return any(satisfiable(c) for c in node.children)
    return all(satisfiable(c) for c in node.children if not isinstance(c, Atom)) and \
        _Summary(_atoms(node)).consistent()


def implies(a: Node, b: Node) -> bool:
    """True when every transaction matching ``a`` provably matches ``b``."""
    if a == b:
        return True
    if isinstance(b, Group) and b.mode == "all":
        return all(implies(a, c) for c in b.children)
    if isinstance(a, Group) and a.mode == "any":
        return all(implies(c, b) for c in a.children)
    if isinstance(b, Group) and any(implies(a, c) for c in b.children):  # b is "any"
        return True
    if isinstance(a, Group):  # a is "all"
        if isinstance(b, Atom) and _Summary(_atoms(a)).implies(b):
            return True
        return any(implies(c, b) for c in a.children)
    if isinstance(a, Atom) and isinstance(b, Atom):
        return _Summary([a]).implies(b)
    return False
