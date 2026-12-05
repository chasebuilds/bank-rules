"""Dry-run diff: run old and new rules over the same transactions and compare."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .engine import Result, apply
from .models import Transaction
from .money import q2
from .normalize import display_name
from .rules import Ruleset


@dataclass(frozen=True)
class Change:
    old: Result
    new: Result

    @property
    def txn(self) -> Transaction:
        return self.old.txn

    def as_dict(self) -> dict:
        def side(r: Result) -> dict:
            return {"category": r.category, "categorized": r.categorized,
                    "rule_id": r.rule.id if r.rule else None,
                    "rule_version": r.rule.version if r.rule else None,
                    "allocations": [[a.category, str(a.amount)] for a in r.allocations]}
        t = self.txn
        return {"txn_id": t.txn_id, "date": t.date.isoformat(), "account": t.account,
                "amount": str(q2(t.amount)), "payee": display_name(self.new.payee), "old": side(self.old),
                "new": side(self.new)}


@dataclass
class DiffReport:
    old_version: str
    new_version: str
    total: int
    changes: list[Change]
    rule_only: int  # same books outcome, different rule or rule version
    by_account: dict[str, dict] = field(default_factory=dict)
    added_rules: list[str] = field(default_factory=list)
    removed_rules: list[str] = field(default_factory=list)
    modified_rules: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"old_version": self.old_version, "new_version": self.new_version,
                "transactions": self.total, "changed": len(self.changes),
                "attribution_only": self.rule_only, "added_rules": self.added_rules,
                "removed_rules": self.removed_rules, "modified_rules": self.modified_rules,
                "by_account": {acct: {"changed": v["changed"], "moved_abs": str(v["moved_abs"]),
                                      "category_delta": {k: str(d) for k, d in v["category_delta"].items()}}
                               for acct, v in self.by_account.items()},
                "changes": [c.as_dict() for c in self.changes]}


def diff_rules(old: Ruleset, new: Ruleset, txns: list[Transaction]) -> DiffReport:
    old_res, new_res = apply(old, txns), apply(new, txns)
    changes: list[Change] = []
    rule_only = 0
    accts: dict[str, dict] = {}
    for o, n in zip(old_res, new_res, strict=True):
        if o.signature() == n.signature():
            ov = o.rule.version if o.rule else None
            nv = n.rule.version if n.rule else None
            if (o.rule and o.rule.id) != (n.rule and n.rule.id) or ov != nv:
                rule_only += 1
            continue
        changes.append(Change(o, n))
        a = accts.setdefault(o.txn.account, {"changed": 0, "moved_abs": Decimal("0.00"),
                                             "category_delta": defaultdict(lambda: Decimal("0.00"))})
        a["changed"] += 1
        a["moved_abs"] += abs(q2(o.txn.amount))
        for alloc in o.allocations:
            a["category_delta"][alloc.category] -= alloc.amount
        for alloc in n.allocations:
            a["category_delta"][alloc.category] += alloc.amount
    for a in accts.values():
        a["category_delta"] = dict(sorted(((k, v) for k, v in a["category_delta"].items() if v),
                                          key=lambda kv: (-abs(kv[1]), kv[0])))
    old_ids = {r.id: r.version for r in old.rules}
    new_ids = {r.id: r.version for r in new.rules}
    return DiffReport(
        old.version, new.version, len(txns), changes, rule_only, dict(sorted(accts.items())),
        sorted(set(new_ids) - set(old_ids)), sorted(set(old_ids) - set(new_ids)),
        sorted(k for k in set(old_ids) & set(new_ids) if old_ids[k] != new_ids[k]),
    )
