"""Apply a ruleset to transactions. First matching rule (by priority, then file order) wins."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from .conditions import canon, evaluate
from .models import Transaction
from .money import q2
from .normalize import normalize_payee
from .rules import Rule, Ruleset
from .splits import Allocation, SplitError, allocate


@dataclass(frozen=True)
class Result:
    txn: Transaction
    payee: str
    display_payee: str
    rule: Rule | None
    matched: tuple[str, ...]
    allocations: tuple[Allocation, ...]
    categorized: bool
    cls: str = ""
    location: str = ""
    tags: tuple[str, ...] = ()
    transfer: bool = False
    review: bool = False
    review_reason: str = ""

    @property
    def category(self) -> str:
        if len(self.allocations) > 1:
            return "SPLIT"
        return self.allocations[0].category if self.allocations else ""

    def signature(self) -> tuple:
        """What the books see: allocations plus transfer/review flags."""
        return (tuple((a.category, a.amount, a.cls, a.location) for a in self.allocations),
                self.transfer, self.cls, self.location)


def payee_key(txn: Transaction, ruleset: Ruleset) -> str:
    key = normalize_payee(txn.payee_raw or txn.description)
    return ruleset.aliases.get(key, key)


def context(txn: Transaction, payee: str) -> dict[str, Any]:
    cents = int(q2(txn.amount) * 100)
    ctx: dict[str, Any] = {
        "amount": cents, "abs_amount": abs(cents), "date": txn.date.toordinal(),
        "day_of_month": txn.date.day, "payee": canon(payee), "payee:raw": payee,
    }
    for name in ("description", "memo", "reference", "account"):
        raw = getattr(txn, name) or ""
        ctx[name] = canon(raw)
        ctx[name + ":raw"] = raw
    return ctx


def matching_rules(ruleset: Ruleset, txn: Transaction, payee: str | None = None) -> list[Rule]:
    ctx = context(txn, payee if payee is not None else payee_key(txn, ruleset))
    return [r for r in ruleset.active() if evaluate(r.when, ctx)]


def categorize(ruleset: Ruleset, txn: Transaction, active: list[Rule] | None = None) -> Result:
    payee = payee_key(txn, ruleset)
    ctx = context(txn, payee)
    rules = active if active is not None else ruleset.active()
    matched = [r for r in rules if evaluate(r.when, ctx)]
    amount = q2(txn.amount)
    uncategorized = (Allocation(ruleset.uncategorized_account, amount),)
    if not matched:
        return Result(txn, payee, payee, None, (), uncategorized, False)
    rule = matched[0]
    act = rule.then
    review, reason = act.review, act.review_reason
    allocations: tuple[Allocation, ...] = uncategorized
    categorized = False
    if act.splits:
        try:
            allocations = tuple(allocate(amount, act.splits))
            categorized = True
        except SplitError as exc:
            review, reason = True, f"split failed: {exc}"
    elif act.transfer:
        allocations = (Allocation(act.transfer_account or act.category or ruleset.transfer_account,
                                  amount, act.cls, act.location),)
        categorized = True
    elif act.category:
        allocations = (Allocation(act.category, amount, act.cls, act.location),)
        categorized = True
    return Result(txn, payee, act.rename or payee, rule, tuple(r.id for r in matched), allocations,
                  categorized, act.cls, act.location, act.tags, act.transfer, review,
                  reason or ("flagged by rule" if review else ""))


def apply(ruleset: Ruleset, txns: list[Transaction]) -> list[Result]:
    active = ruleset.active()
    return [categorize(ruleset, t, active) for t in txns]


def audit_records(ruleset: Ruleset, results: list[Result], applied_at: datetime | None = None) -> list[dict]:
    stamp = (applied_at or datetime.now(UTC)).isoformat(timespec="seconds")
    out = []
    for r in results:
        out.append({
            "txn_id": r.txn.txn_id,
            "date": r.txn.date.isoformat(),
            "account": r.txn.account,
            "amount": str(q2(r.txn.amount)),
            "payee": r.payee,
            "rule_id": r.rule.id if r.rule else None,
            "rule_version": r.rule.version if r.rule else None,
            "ruleset_version": ruleset.version,
            "rules_file": ruleset.source,
            "also_matched": list(r.matched[1:]),
            "categorized": r.categorized,
            "allocations": [{"category": a.category, "amount": str(a.amount), "class": a.cls,
                             "location": a.location} for a in r.allocations],
            "transfer": r.transfer,
            "review": r.review,
            "review_reason": r.review_reason,
            "applied_at": stamp,
        })
    return out


def total_abs(results: list[Result]) -> Decimal:
    return sum((abs(q2(r.txn.amount)) for r in results), Decimal("0.00"))
