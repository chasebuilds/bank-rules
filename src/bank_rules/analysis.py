"""Rule lint (conflicts, shadowing, dead rules), coverage and rule suggestions."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .conditions import implies, satisfiable
from .engine import Result, apply
from .models import Transaction
from .money import q2
from .rules import Rule, Ruleset

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass(frozen=True)
class Finding:
    kind: str  # conflict | shadowed | dead | unsatisfiable
    severity: str  # error | warning | info
    rules: tuple[str, ...]
    basis: str  # sample | structural | sample+structural
    message: str
    evidence: tuple[str, ...] = ()
    count: int = 0

    def as_dict(self) -> dict:
        return {"kind": self.kind, "severity": self.severity, "rules": list(self.rules),
                "basis": self.basis, "message": self.message, "evidence": list(self.evidence),
                "count": self.count}


@dataclass
class RuleStats:
    rule: Rule
    matched: int = 0
    fired: int = 0
    fired_amount: Decimal = Decimal("0.00")


@dataclass
class LintReport:
    findings: list[Finding]
    stats: list[RuleStats]
    sample_size: int

    def by_kind(self, kind: str) -> list[Finding]:
        return [f for f in self.findings if f.kind == kind]

    @property
    def errors(self) -> int:
        return sum(1 for f in self.findings if f.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warning")


def _basis(sample: bool, structural: bool) -> str:
    return "sample+structural" if sample and structural else "sample" if sample else "structural"


def lint(ruleset: Ruleset, txns: list[Transaction], results: list[Result] | None = None) -> LintReport:
    """Find conflicts, shadowed rules and dead rules.

    Conflict: two rules at the same priority with different actions can match the same
    transaction (seen in the sample, or proved because one condition implies the other).
    Shadowed: a rule that matches transactions but never fires, because an earlier rule
    always wins. Proved structurally when its condition implies an earlier rule's
    condition; seen on the sample when every transaction it matches went to earlier rules.
    Dead: matches nothing in the sample; unsatisfiable: can never match anything.
    """
    results = results if results is not None else apply(ruleset, txns)
    order = ruleset.active()
    matches: dict[str, list[str]] = {r.id: [] for r in order}
    stats = {r.id: RuleStats(r) for r in order}
    claimed_by: dict[str, Counter] = defaultdict(Counter)
    for res in results:
        for rid in res.matched:
            matches[rid].append(res.txn.txn_id)
            stats[rid].matched += 1
        if res.rule:
            stats[res.rule.id].fired += 1
            stats[res.rule.id].fired_amount += abs(q2(res.txn.amount))
            for rid in res.matched[1:]:
                claimed_by[rid][res.rule.id] += 1
    sat = {r.id: satisfiable(r.when) for r in order}
    findings: list[Finding] = []

    for i, a in enumerate(order):
        for b in order[i + 1:]:
            if b.priority != a.priority or a.then.signature() == b.then.signature():
                continue
            if not (sat[a.id] and sat[b.id]):
                continue
            overlap = sorted(set(matches[a.id]) & set(matches[b.id]))
            structural = implies(a.when, b.when) or implies(b.when, a.when)
            if overlap or structural:
                msg = (f"'{a.id}' and '{b.id}' share priority {a.priority} but do different things "
                       f"({a.then.summary()} vs {b.then.summary()}); file order decides, '{a.id}' wins.")
                findings.append(Finding("conflict", "error", (a.id, b.id), _basis(bool(overlap), structural),
                                        msg, tuple(overlap[:5]), len(overlap)))

    for i, b in enumerate(order):
        if not sat[b.id]:
            findings.append(Finding("unsatisfiable", "error", (b.id,), "structural",
                                    f"'{b.id}' can never match: its conditions contradict each other "
                                    f"({b.condition_text})."))
            continue
        shadow = next((a for a in order[:i] if sat[a.id] and implies(b.when, a.when)), None)
        sample_shadow = bool(matches[b.id]) and stats[b.id].fired == 0
        if shadow or sample_shadow:
            if shadow:
                same = shadow.then.signature() == b.then.signature()
                msg = (f"'{b.id}' can never fire: every transaction it matches also matches "
                       f"'{shadow.id}' (priority {shadow.priority}), which runs first"
                       + (" and does the same thing, so it is redundant." if same else "."))
                culprits = (shadow.id,)
            else:
                top = claimed_by[b.id].most_common()
                culprits = tuple(rid for rid, _ in top)
                msg = (f"'{b.id}' matched {len(matches[b.id])} sample transaction(s) but fired on none; "
                       "they all went to " + ", ".join(f"'{rid}' ({n})" for rid, n in top) + ".")
            findings.append(Finding("shadowed", "warning", (b.id, *culprits),
                                    _basis(sample_shadow, bool(shadow)), msg,
                                    tuple(matches[b.id][:5]), len(matches[b.id])))
        elif not matches[b.id]:
            findings.append(Finding("dead", "info", (b.id,), "sample",
                                    f"'{b.id}' matched none of the {len(txns)} sample transactions."))
    findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.kind, f.rules))
    return LintReport(findings, [stats[r.id] for r in order], len(txns))


@dataclass
class Coverage:
    count: int
    categorized: int
    total: Decimal
    categorized_amount: Decimal
    review: int
    transfers: int
    by_account: dict[str, dict] = field(default_factory=dict)
    by_category: dict[str, Decimal] = field(default_factory=dict)

    @property
    def pct_count(self) -> float:
        return 100.0 * self.categorized / self.count if self.count else 0.0

    @property
    def pct_amount(self) -> float:
        return float(100 * self.categorized_amount / self.total) if self.total else 0.0

    def as_dict(self) -> dict:
        return {"transactions": self.count, "categorized": self.categorized,
                "pct_transactions": round(self.pct_count, 2), "total_abs": str(self.total),
                "categorized_abs": str(self.categorized_amount), "pct_amount": round(self.pct_amount, 2),
                "review": self.review, "transfers": self.transfers,
                "by_account": self.by_account,
                "by_category": {k: str(v) for k, v in self.by_category.items()}}


def coverage(results: list[Result]) -> Coverage:
    total = cat_amt = Decimal("0.00")
    cat = review = transfers = 0
    accts: dict[str, dict] = {}
    by_cat: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for r in results:
        amt = abs(q2(r.txn.amount))
        a = accts.setdefault(r.txn.account, {"transactions": 0, "categorized": 0, "total_abs": Decimal("0.00"),
                                             "categorized_abs": Decimal("0.00")})
        a["transactions"] += 1
        a["total_abs"] += amt
        total += amt
        review += r.review
        transfers += r.transfer
        if r.categorized:
            cat += 1
            cat_amt += amt
            a["categorized"] += 1
            a["categorized_abs"] += amt
        for alloc in r.allocations:
            by_cat[alloc.category] += alloc.amount
    for a in accts.values():
        a["pct_transactions"] = round(100 * a["categorized"] / a["transactions"], 2) if a["transactions"] else 0.0
        a["pct_amount"] = round(float(100 * a["categorized_abs"] / a["total_abs"]), 2) if a["total_abs"] else 0.0
        a["total_abs"] = str(a["total_abs"])
        a["categorized_abs"] = str(a["categorized_abs"])
    ordered = dict(sorted(by_cat.items(), key=lambda kv: (-abs(kv[1]), kv[0])))
    return Coverage(len(results), cat, total, cat_amt, review, transfers, dict(sorted(accts.items())), ordered)


# ---------------------------------------------------------------- suggestions

KEYWORD_HINTS = {
    "COFFEE": "Meals", "CAFE": "Meals", "CATERING": "Meals", "GRILL": "Meals", "PIZZA": "Meals",
    "FUEL": "Vehicle: Fuel", "GAS": "Vehicle: Fuel", "PARKING": "Travel: Parking", "CAB": "Travel",
    "TAXI": "Travel", "AIR": "Travel", "HOTEL": "Travel: Lodging", "TELECOM": "Telephone",
    "WIRELESS": "Telephone", "INTERNET": "Internet", "HOSTING": "Software and hosting",
    "SOFTWARE": "Software and hosting", "PRINT": "Printing", "INSURANCE": "Insurance",
    "ELECTRIC": "Utilities", "WATER": "Utilities", "HARDWARE": "Repairs and maintenance",
    "OFFICE": "Office supplies", "FEE": "Bank fees", "PAYROLL": "Payroll",
    "CHECK": "Ask client: paper check", "DEPOSIT": "Ask client: deposit",
}


@dataclass
class Suggestion:
    payee: str
    count: int
    total: Decimal
    accounts: list[str]
    sign: str
    min_amount: Decimal
    max_amount: Decimal
    example: str
    category: str
    reason: str
    toml: str

    def as_dict(self) -> dict:
        return {"payee": self.payee, "count": self.count, "total": str(self.total),
                "accounts": self.accounts, "sign": self.sign, "min_amount": str(self.min_amount),
                "max_amount": str(self.max_amount), "example": self.example,
                "suggested_category": self.category, "reason": self.reason, "toml": self.toml}


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^A-Z0-9]+", s.upper()) if len(t) > 2}


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "payee"


def _toml_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def suggest(results: list[Result], top: int = 10) -> list[Suggestion]:
    """Group uncategorized transactions by normalized payee and propose a rule for each group."""
    groups: dict[str, list[Result]] = defaultdict(list)
    known: dict[str, Counter] = defaultdict(Counter)
    for r in results:
        if r.categorized:
            if r.allocations and not r.transfer:
                for tok in _tokens(r.payee):
                    known[tok][r.allocations[0].category] += 1
        else:
            groups[r.payee].append(r)
    ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), -sum(abs(x.txn.amount) for x in kv[1]), kv[0]))
    out = []
    for payee, rows in ranked[:top]:
        amounts = [q2(x.txn.amount) for x in rows]
        sign = "debit" if all(a < 0 for a in amounts) else "credit" if all(a > 0 for a in amounts) else "mixed"
        votes: Counter = Counter()
        for tok in _tokens(payee):
            votes.update(known.get(tok, {}))
        if votes:
            category, n = votes.most_common(1)[0]
            reason = f"shares words with {n} categorized transaction(s) already in {category}"
        else:
            hint = next((v for k, v in KEYWORD_HINTS.items() if k in _tokens(payee) or k in payee.split()), None)
            category = hint or "TODO"
            reason = f"keyword hint for '{payee}'" if hint else "no similar categorized payee; pick a category"
        conds = [f"{{ payee_equals = {_toml_str(payee)} }}"]
        if sign != "mixed":
            conds.append(f'{{ sign = "{sign}" }}')
        then = f"category = {_toml_str(category)}"
        if category == "TODO" or category.startswith("Ask client"):
            then += ", review = true"
        when = "".join(f"  {c},\n" for c in conds)
        snippet = (f"[[rules]]\nid = {_toml_str('suggested-' + _slug(payee))}\npriority = 50\n"
                   f"when.all = [\n{when}]\nthen = {{ {then} }}\n")
        out.append(Suggestion(payee, len(rows), sum((abs(a) for a in amounts), Decimal("0.00")),
                              sorted({x.txn.account for x in rows}), sign, min(amounts), max(amounts),
                              rows[0].txn.description, category, reason, snippet))
    return out
