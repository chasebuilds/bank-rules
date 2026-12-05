import csv
import io
import json
import re
from collections import defaultdict
from decimal import Decimal

import pytest

from bank_rules.analysis import coverage, lint, suggest
from bank_rules.demo import demo_rules_text, generate
from bank_rules.diff import diff_rules
from bank_rules.engine import apply
from bank_rules.html_report import build_data, render_html
from bank_rules.ingest import CsvMapping, read_csv_text
from bank_rules.ofx import parse_ofx
from bank_rules.outputs import (
    categorized_csv,
    journal_csv,
    report_json,
    report_markdown,
    write_audit,
)
from bank_rules.rules import loads_rules


@pytest.fixture(scope="module")
def demo():
    checking, card = generate(7)
    rs, rs2 = loads_rules(demo_rules_text(1)), loads_rules(demo_rules_text(2))
    a, _ = read_csv_text(checking, CsvMapping.from_dict(rs.csv), "checking.csv")
    b, _ = parse_ofx(card, "card.qfx")
    txns = sorted(a + b, key=lambda t: (t.date, t.account, t.txn_id))
    results = apply(rs, txns)
    return rs, rs2, txns, results


def test_demo_lint_finds_the_planted_mistakes(demo):
    rs, _, txns, results = demo
    rep = lint(rs, txns, results)
    found = {(f.kind, f.rules[0]) for f in rep.findings}
    assert ("conflict", "fuel-generic") in found
    assert ("conflict", "hardware") in found
    assert ("shadowed", "staplex-equipment") in found
    assert ("shadowed", "quickfuel") in found
    assert ("shadowed", "small-card-misc") in found
    assert ("dead", "fax-service") in found
    assert ("unsatisfiable", "refund-check") in found
    assert len(rep.findings) == 8


def test_journal_entries_balance(demo):
    _, _, _, results = demo
    rows = list(csv.DictReader(io.StringIO(journal_csv(results))))
    entries = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for row in rows:
        entries[row["entry_id"]][0] += Decimal(row["debit"] or 0)
        entries[row["entry_id"]][1] += Decimal(row["credit"] or 0)
    assert len(entries) == len(results)
    assert all(d == c and d > 0 for d, c in entries.values())


def test_categorized_csv_has_rule_and_version(demo):
    _, _, _, results = demo
    rows = list(csv.DictReader(io.StringIO(categorized_csv(results))))
    assert len(rows) == len(results)
    loan = next(r for r in rows if r["rule_id"] == "loan-payment")
    assert loan["category"] == "SPLIT" and "7100 Interest Expense=-112.50" in loan["splits"]
    assert all(r["rule_version"] for r in rows if r["rule_id"])


def test_all_splits_in_demo_sum_exactly(demo):
    _, _, _, results = demo
    for r in results:
        assert sum(a.amount for a in r.allocations) == r.txn.amount


def test_json_and_markdown(demo):
    rs, rs2, txns, results = demo
    cov = coverage(results)
    rep = lint(rs, txns, results)
    data = json.loads(report_json(rs, results, cov, rep, suggest(results), diff_rules(rs, rs2, txns)))
    assert data["coverage"]["transactions"] == len(txns)
    assert data["diff"]["changed"] > 0 and len(data["lint"]) == 8
    md = report_markdown(rs, cov, rep, suggest(results))
    assert "## Rule lint" in md and "fuel-generic" in md and "uncategorized payees" in md


def test_audit_log_appends_jsonl(demo, tmp_path):
    rs, _, _, results = demo
    path = tmp_path / "audit.jsonl"
    write_audit(path, rs, results[:5])
    write_audit(path, rs, results[:3])
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 8
    assert {"rule_id", "rule_version", "ruleset_version", "allocations"} <= set(json.loads(lines[0]))


def test_diff_reports_changes_and_impact(demo):
    rs, rs2, txns, _ = demo
    d = diff_rules(rs, rs2, txns)
    assert d.changes and d.total == len(txns)
    assert "fuel-generic" in d.removed_rules and "payroll" in d.added_rules
    assert "staplex-equipment" in d.modified_rules
    for acct, a in d.by_account.items():
        assert sum(a["category_delta"].values()) == 0, acct  # money moves, it is not created
    big = next(c for c in d.changes if c.txn.amount == Decimal("-1249.00"))
    assert big.old.category == "6100 Office Supplies" and big.new.category == "1500 Equipment"


def test_diff_identical_rules_is_empty(demo):
    rs, _, txns, _ = demo
    d = diff_rules(rs, loads_rules(demo_rules_text(1)), txns)
    assert not d.changes and d.rule_only == 0 and not d.modified_rules


def test_diff_attribution_only_change():
    a = loads_rules('[[rules]]\nid = "x"\nwhen = { sign = "debit" }\nthen = { category = "C" }')
    b = loads_rules('[[rules]]\nid = "y"\nwhen = { sign = "debit" }\nthen = { category = "C" }')
    txns, _ = read_csv_text("Date,Description,Amount\n2026-07-01,A,-1\n")
    d = diff_rules(a, b, txns)
    assert not d.changes and d.rule_only == 1


def test_html_is_self_contained_and_escapes_data(demo):
    rs, rs2, txns, results = demo
    html = render_html(build_data(rs, results, coverage(results), lint(rs, txns, results), suggest(results),
                                  diff_rules(rs, rs2, txns), title="T </script><b>x"))
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", html)
    assert "@import" not in html and "fonts.googleapis" not in html
    assert "</script><b>" not in html.split("const DATA = ", 1)[1].split(";\n", 1)[0]
    assert "prefers-reduced-motion" in html and 'data-theme="dark"' in html
    assert "/*__DATA__*/" not in html
