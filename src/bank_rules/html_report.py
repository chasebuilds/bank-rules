"""Self-contained HTML report (glass look, light and dark, no external requests)."""

from __future__ import annotations

import json
from collections import Counter
from importlib.resources import files

from .analysis import Coverage, LintReport, Suggestion
from .diff import DiffReport
from .engine import Result
from .money import q2
from .normalize import display_name
from .rules import Ruleset


def _rule_status(rule_id: str, lint: LintReport) -> str:
    kinds = {f.kind for f in lint.findings if f.rules and (f.rules[0] == rule_id or
                                                           (f.kind == "conflict" and rule_id in f.rules))}
    for k in ("unsatisfiable", "conflict", "shadowed", "dead"):
        if k in kinds:
            return k
    return "ok"


def build_data(ruleset: Ruleset, results: list[Result], cov: Coverage, lint: LintReport,
               suggestions: list[Suggestion], diff: DiffReport | None = None,
               title: str = "Bank feed categorization", source_note: str = "") -> dict:
    dates = sorted(r.txn.date for r in results)
    period = f"{dates[0].isoformat()} to {dates[-1].isoformat()}" if dates else "no transactions"
    cat_counts: Counter = Counter()
    for r in results:
        for a in r.allocations:
            cat_counts[a.category] += 1
    categories = [{"name": k, "amount": float(v), "count": cat_counts[k]}
                  for k, v in list(cov.by_category.items())[:14]]
    return {
        "title": title,
        "headline": f"{cov.pct_count:.1f}% of lines and {cov.pct_amount:.1f}% of dollars categorized",
        "chip": f"{len(results)} lines, {period}",
        "source_note": source_note
        or f"Rules file {ruleset.source or '(inline)'}; {len(results)} transactions; {period}.",
        "period": period,
        "ruleset_version": ruleset.version,
        "n_rules": len(ruleset.active()),
        "uncategorized": ruleset.uncategorized_account,
        "coverage": cov.as_dict(),
        "accounts": [{"name": k, **{kk: (float(vv) if kk.endswith("_abs") else vv) for kk, vv in v.items()}}
                     for k, v in cov.by_account.items()],
        "categories": categories,
        "findings": [f.as_dict() for f in lint.findings],
        "rules": [{"id": s.rule.id, "priority": s.rule.priority, "version": s.rule.version,
                   "when": s.rule.condition_text, "then": s.rule.then.summary(), "matched": s.matched,
                   "fired": s.fired, "fired_amount": float(s.fired_amount),
                   "status": _rule_status(s.rule.id, lint)} for s in lint.stats],
        "txns": [{"date": r.txn.date.isoformat(), "account": r.txn.account, "amount": float(q2(r.txn.amount)),
                  "payee": display_name(r.display_payee), "desc": r.txn.description,
                  "categorized": r.categorized, "category": r.category,
                  "split": [[a.category, float(a.amount)] for a in r.allocations],
                  "rule": r.rule.id if r.rule else None, "review": r.review,
                  "review_reason": r.review_reason, "transfer": r.transfer} for r in results],
        "suggestions": [{**s.as_dict(), "display": display_name(s.payee), "total": float(s.total)}
                        for s in suggestions],
        "diff": diff.as_dict() if diff else None,
    }


def render_html(data: dict) -> str:
    template = files("bank_rules").joinpath("templates/report.html").read_text(encoding="utf-8")
    blob = json.dumps(data, default=str).replace("</", "<\\/").replace("<!--", "<\\!--")
    return template.replace("/*__DATA__*/null", blob, 1)
