"""Writers: categorized CSV, journal-entry CSV, JSON, Markdown and the JSONL audit log."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .analysis import Coverage, LintReport, Suggestion
from .diff import DiffReport
from .engine import Result, audit_records
from .money import fmt, q2
from .normalize import display_name
from .rules import Ruleset

CATEGORIZED_COLUMNS = ["txn_id", "date", "account", "amount", "description", "payee", "category",
                       "splits", "class", "location", "tags", "transfer", "review", "review_reason",
                       "rule_id", "rule_version"]
JOURNAL_COLUMNS = ["entry_id", "date", "line", "gl_account", "debit", "credit", "class", "location",
                   "memo", "txn_id", "rule_id", "rule_version"]


def _csv(rows: list[list], header: list[str]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def categorized_csv(results: list[Result]) -> str:
    rows = []
    for r in results:
        t = r.txn
        splits = "|".join(f"{a.category}={a.amount}" for a in r.allocations) if len(r.allocations) > 1 else ""
        rows.append([t.txn_id, t.date.isoformat(), t.account, str(q2(t.amount)), t.description,
                     display_name(r.display_payee), r.category if r.categorized else "", splits,
                     r.cls, r.location, ";".join(r.tags), "yes" if r.transfer else "",
                     "yes" if r.review else "", r.review_reason,
                     r.rule.id if r.rule else "", r.rule.version if r.rule else ""])
    return _csv(rows, CATEGORIZED_COLUMNS)


def journal_lines(results: list[Result]) -> list[list]:
    """Double-entry lines. Money out: debit the category lines, credit the bank account.
    Money in: debit the bank account, credit the category lines. Every entry balances."""
    rows: list[list] = []
    for n, r in enumerate(results, 1):
        t = r.txn
        entry = f"JE-{n:05d}"
        amount = q2(t.amount)
        rid = r.rule.id if r.rule else ""
        rver = r.rule.version if r.rule else ""
        memo = display_name(r.display_payee)
        out = amount < 0
        bank = [entry, t.date.isoformat(), 1, t.account,
                "" if out else str(abs(amount)), str(abs(amount)) if out else "", "", "", memo,
                t.txn_id, rid, rver]
        rows.append(bank)
        for i, a in enumerate(r.allocations, 2):
            val = str(abs(a.amount))
            rows.append([entry, t.date.isoformat(), i, a.category, val if out else "", "" if out else val,
                         a.cls, a.location, a.memo or memo, t.txn_id, rid, rver])
    return rows


def journal_csv(results: list[Result]) -> str:
    return _csv(journal_lines(results), JOURNAL_COLUMNS)


def result_dict(r: Result) -> dict:
    t = r.txn
    return {"txn_id": t.txn_id, "date": t.date.isoformat(), "account": t.account,
            "amount": str(q2(t.amount)), "description": t.description, "memo": t.memo,
            "reference": t.reference, "payee": r.payee, "display_payee": display_name(r.display_payee),
            "categorized": r.categorized, "category": r.category if r.categorized else "",
            "allocations": [{"category": a.category, "amount": str(a.amount), "class": a.cls,
                             "location": a.location} for a in r.allocations],
            "class": r.cls, "location": r.location, "tags": list(r.tags), "transfer": r.transfer,
            "review": r.review, "review_reason": r.review_reason,
            "rule_id": r.rule.id if r.rule else None, "rule_version": r.rule.version if r.rule else None,
            "matched_rules": list(r.matched)}


def report_json(ruleset: Ruleset, results: list[Result], cov: Coverage, lint: LintReport | None = None,
                suggestions: list[Suggestion] | None = None, diff: DiffReport | None = None) -> str:
    data = {"ruleset_version": ruleset.version, "rules_file": ruleset.source,
            "coverage": cov.as_dict(), "transactions": [result_dict(r) for r in results]}
    if lint is not None:
        data["lint"] = [f.as_dict() for f in lint.findings]
    if suggestions is not None:
        data["suggestions"] = [s.as_dict() for s in suggestions]
    if diff is not None:
        data["diff"] = diff.as_dict()
    return json.dumps(data, indent=2, default=str)


def write_audit(path: str | Path, ruleset: Ruleset, results: list[Result],
                applied_at: datetime | None = None, append: bool = True) -> int:
    recs = audit_records(ruleset, results, applied_at)
    with open(path, "a" if append else "w", encoding="utf-8", newline="\n") as fh:
        for rec in recs:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return len(recs)


# ---------------------------------------------------------------- Markdown

def _md_table(header: list[str], rows: list[list]) -> str:
    def cell(v: object) -> str:
        return str(v).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def lint_markdown(lint: LintReport) -> str:
    if not lint.findings:
        return "No conflicts, shadowed or dead rules found.\n"
    rows = [[f.severity, f.kind, ", ".join(f.rules), f.basis, f.message] for f in lint.findings]
    return _md_table(["Severity", "Kind", "Rules", "Basis", "Detail"], rows) + "\n"


def coverage_markdown(cov: Coverage) -> str:
    out = [f"- Transactions categorized: **{cov.categorized} of {cov.count} ({cov.pct_count:.1f}%)**",
           f"- Dollars categorized: **{fmt(cov.categorized_amount)} of {fmt(cov.total)} ({cov.pct_amount:.1f}%)**",
           f"- Flagged for review: {cov.review}; transfers: {cov.transfers}", ""]
    rows = [[acct, f"{a['categorized']}/{a['transactions']}", f"{a['pct_transactions']:.1f}%",
             fmt(Decimal(a["categorized_abs"])), fmt(Decimal(a["total_abs"])), f"{a['pct_amount']:.1f}%"]
            for acct, a in cov.by_account.items()]
    out.append(_md_table(["Account", "Txns", "Txn %", "$ categorized", "$ total", "$ %"], rows))
    return "\n".join(out) + "\n"


def diff_markdown(d: DiffReport, limit: int = 50) -> str:
    out = [f"Old rules `{d.old_version}`, new rules `{d.new_version}`. "
           f"{len(d.changes)} of {d.total} transactions change outcome; "
           f"{d.rule_only} keep the same outcome under a different rule or rule version.", ""]
    if d.added_rules or d.removed_rules or d.modified_rules:
        out.append(f"Rules added: {', '.join(d.added_rules) or 'none'}. Removed: "
                   f"{', '.join(d.removed_rules) or 'none'}. Changed: {', '.join(d.modified_rules) or 'none'}.")
        out.append("")
    for acct, a in d.by_account.items():
        out.append(f"### {acct}: {a['changed']} changed, {fmt(a['moved_abs'])} moved")
        out.append("")
        out.append(_md_table(["Category", "Net change"],
                             [[k, fmt(v)] for k, v in a["category_delta"].items()]))
        out.append("")
    if d.changes:
        rows = [[c.txn.date.isoformat(), c.txn.account, display_name(c.new.payee), fmt(q2(c.txn.amount)),
                 c.old.category if c.old.categorized else "(uncategorized)",
                 c.new.category if c.new.categorized else "(uncategorized)",
                 c.old.rule.id if c.old.rule else "", c.new.rule.id if c.new.rule else ""]
                for c in d.changes[:limit]]
        out.append(_md_table(["Date", "Account", "Payee", "Amount", "Old", "New", "Old rule", "New rule"], rows))
        if len(d.changes) > limit:
            out.append(f"\n{len(d.changes) - limit} more changes not shown.")
    return "\n".join(out) + "\n"


def suggestions_markdown(sugs: list[Suggestion]) -> str:
    if not sugs:
        return "Everything is categorized.\n"
    out = []
    for s in sugs:
        out.append(f"### {display_name(s.payee)}: {s.count} txns, {fmt(s.total)}")
        out.append(f"Example: `{s.example}`. Suggested category: {s.category} ({s.reason}).\n")
        out.append("```toml\n" + s.toml + "```\n")
    return "\n".join(out)


def report_markdown(ruleset: Ruleset, cov: Coverage, lint: LintReport | None = None,
                    suggestions: list[Suggestion] | None = None, diff: DiffReport | None = None,
                    title: str = "bank-rules report") -> str:
    parts = [f"# {title}", "",
             f"Rules file: `{ruleset.source or '(inline)'}`, ruleset version `{ruleset.version}`, "
             f"{len(ruleset.active())} active rules.", "", "## Coverage", "", coverage_markdown(cov)]
    if lint is not None:
        parts += ["## Rule lint", "", lint_markdown(lint)]
    if suggestions is not None:
        parts += ["## Top uncategorized payees", "", suggestions_markdown(suggestions)]
    if diff is not None:
        parts += ["## Rule change diff", "", diff_markdown(diff)]
    parts.append("Generated by bank-rules. Portfolio project, not accounting advice.")
    return "\n".join(parts) + "\n"
