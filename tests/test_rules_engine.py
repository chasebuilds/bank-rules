import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from bank_rules.conditions import RuleError
from bank_rules.engine import apply, audit_records, categorize
from bank_rules.rules import loads_rules

from .conftest import make_txn, rules

COFFEE = make_txn()


def one(body: str, txn=COFFEE, header: str = ""):
    rs = rules(body, header)
    return rs, categorize(rs, txn)


def test_category_class_location_tags():
    _, r = one('''[[rules]]
id = "c"
when = { payee_contains = "BREWHAUS" }
then = { category = "6410 Coffee", class = "Admin", location = "Riverton", tags = ["meals", "small"] }''')
    assert r.categorized and r.category == "6410 Coffee"
    assert (r.cls, r.location, r.tags) == ("Admin", "Riverton", ("meals", "small"))
    assert r.allocations[0].amount == Decimal("-4.50")
    assert r.rule.id == "c"


def test_rename_payee():
    _, r = one('''[[rules]]
id = "c"
when = { payee_contains = "BREWHAUS" }
then = { category = "x", rename = "Brewhaus (team coffee)" }''')
    assert r.display_payee == "Brewhaus (team coffee)"
    assert r.payee == "BREWHAUS COFFEE"


def test_transfer_uses_transfer_account_then_default():
    _, r = one('''[[rules]]
id = "t"
when = { payee_contains = "BREWHAUS" }
then = { transfer = true, transfer_account = "1020 Savings" }''')
    assert r.transfer and r.categorized and r.category == "1020 Savings"
    _, r2 = one('''[[rules]]
id = "t"
when = { payee_contains = "BREWHAUS" }
then = { transfer = true }''', header='[settings]\ntransfer_account = "Clearing"\n')
    assert r2.category == "Clearing"


def test_review_flag_only_does_not_categorize():
    _, r = one('''[[rules]]
id = "r"
when = { sign = "debit" }
then = { review = true, review_reason = "Who is this?" }''')
    assert r.review and r.review_reason == "Who is this?"
    assert not r.categorized and r.category == "Uncategorized"


def test_review_reason_implies_review():
    rs = rules('''[[rules]]
id = "r"
then = { category = "x", review_reason = "check receipt" }''')
    assert rs.rules[0].then.review


def test_split_percent_and_remainder():
    _, r = one('''[[rules]]
id = "s"
when = { payee_contains = "BREWHAUS" }
then = { split = [ { category = "A", percent = 33.3333 }, { category = "B", amount = 1.00 }, { category = "C", remainder = true } ] }''')
    assert [a.category for a in r.allocations] == ["A", "B", "C"]
    assert sum(a.amount for a in r.allocations) == Decimal("-4.50")
    assert r.allocations[1].amount == Decimal("-1.00")
    assert r.category == "SPLIT"


def test_split_that_cannot_fit_is_flagged_not_categorized():
    _, r = one('''[[rules]]
id = "s"
when = { payee_contains = "BREWHAUS" }
then = { split = [ { category = "A", amount = 10.00 }, { category = "B", remainder = true } ] }''')
    assert not r.categorized and r.review
    assert "split failed" in r.review_reason


def test_priority_higher_runs_first_and_ties_go_to_file_order():
    rs = rules('''[[rules]]
id = "low"
priority = 10
then = { category = "LOW" }

[[rules]]
id = "first-tie"
priority = 50
when = { sign = "debit" }
then = { category = "FIRST" }

[[rules]]
id = "high"
priority = 90
when = { payee_contains = "STAPLEX" }
then = { category = "HIGH" }

[[rules]]
id = "second-tie"
priority = 50
when = { sign = "debit" }
then = { category = "SECOND" }''')
    assert [r.id for r in rs.active()] == ["high", "first-tie", "second-tie", "low"]
    r = categorize(rs, COFFEE)
    assert r.category == "FIRST"
    assert r.matched == ("first-tie", "second-tie", "low")
    assert categorize(rs, make_txn("STAPLEX OFFICE #9 RIVERTON OR", "-20")).category == "HIGH"


def test_disabled_rule_is_skipped():
    rs = rules('''[[rules]]
id = "off"
enabled = false
then = { category = "OFF" }''')
    assert rs.active() == []
    assert not categorize(rs, COFFEE).categorized


def test_aliases_map_payee_before_matching():
    rs = rules('''[aliases]
"PXLFORGE" = "PixelForge Software"

[[rules]]
id = "sw"
when = { payee_equals = "PIXELFORGE SOFTWARE" }
then = { category = "6600 Software" }''')
    r = categorize(rs, make_txn("PXLFORGE*SUBSCRIPTION 8H2KQ", "-49.00"))
    assert r.payee == "PIXELFORGE SOFTWARE" and r.category == "6600 Software"


def test_payee_raw_column_preferred_over_description():
    rs = rules('''[[rules]]
id = "x"
when = { payee_equals = "ACME" }
then = { category = "A" }''')
    assert categorize(rs, make_txn("ACH DEBIT 99812 REF 22", "-5", payee_raw="Acme")).category == "A"


def test_rule_version_changes_with_semantics_not_name():
    base = '''[[rules]]
id = "c"
name = "%s"
priority = %d
when = { payee_contains = "BREW" }
then = { category = "X" }'''
    v1 = rules(base % ("one", 50)).rules[0].version
    v2 = rules(base % ("renamed", 50)).rules[0].version
    v3 = rules(base % ("one", 51)).rules[0].version
    assert v1 == v2 != v3
    assert len(v1) == 12


def test_ruleset_version_changes_when_any_rule_changes():
    a = rules('[[rules]]\nid = "a"\nthen = { category = "X" }')
    b = rules('[[rules]]\nid = "a"\nthen = { category = "Y" }')
    assert a.version != b.version


@pytest.mark.parametrize(("body", "fragment"), [
    ('[[rules]]\nthen = { category = "X" }', "needs an 'id'"),
    ('[[rules]]\nid = "a"\nthen = { category = "X" }\n[[rules]]\nid = "a"\nthen = { category = "Y" }', "duplicate"),
    ('[[rules]]\nid = "a"', "non-empty table"),
    ('[[rules]]\nid = "a"\nthen = { colour = "X" }', "unknown actions"),
    ('[[rules]]\nid = "a"\npriority = "high"\nthen = { category = "X" }', "priority"),
    ('[[rules]]\nid = "a"\nthen = { category = "X", split = [ { category = "A", percent = 50 }, '
     '{ category = "B", percent = 50 } ] }', "either"),
    ('[[rules]]\nid = "a"\nthen = { split = [ { category = "A", percent = 50 }, { category = "B", percent = 40 } ] }',
     "not 100"),
    ('[[rules]]\nid = "a"\nthen = { split = [ { category = "A", amount = 5 }, { category = "B", amount = 4 } ] }',
     "remainder line"),
    ('[[rules]]\nid = "a"\nthen = { split = [ { category = "A", remainder = true }, '
     '{ category = "B", remainder = true } ] }', "only one"),
    ('[[rules]]\nid = "a"\nthen = { split = [ { category = "A", amount = 1.005 }, '
     '{ category = "B", remainder = true } ] }', "whole cents"),
    ('[[rules]]\nid = "a"\nthen = { split = [ { category = "A" }, { category = "B", remainder = true } ] }',
     "exactly one"),
    ('[[rules]]\nid = "a"\nthen = { transfer = true, split = [ { category = "A", percent = 50 }, '
     '{ category = "B", remainder = true } ] }', "cannot be split"),
    ('[[rules]]\nid = "a"\nwhen = { payee_wobble = "x" }\nthen = { category = "X" }', "not valid for text"),
    ('[[rules]]\nid = "a"\nwhen = { wobble = "x" }\nthen = { category = "X" }', "unknown condition"),
    ('[settings]\nflavour = 1', "unknown setting"),
    ('[[rules]]\nid = "a"\nthen = { category = "X" }\nextra = 1', "unknown keys"),
    ('[[rules]\n', "not valid TOML"),
])
def test_rule_validation_errors(body, fragment):
    with pytest.raises(RuleError, match=fragment):
        loads_rules(body)


def test_errors_are_collected_across_rules():
    with pytest.raises(RuleError) as exc:
        loads_rules('[[rules]]\nid = "a"\n\n[[rules]]\nid = "b"\nthen = { nope = 1 }')
    assert "rule a" in str(exc.value) and "rule b" in str(exc.value)


def test_audit_records_carry_rule_id_and_version():
    rs = rules('[[rules]]\nid = "c"\nwhen = { payee_contains = "BREW" }\nthen = { category = "X" }')
    other = make_txn("UNKNOWN MERCHANT", "-1.00")
    res = apply(rs, [COFFEE, other])
    recs = audit_records(rs, res, datetime(2026, 1, 2, tzinfo=UTC))
    assert recs[0]["rule_id"] == "c" and recs[0]["rule_version"] == rs.rules[0].version
    assert recs[0]["ruleset_version"] == rs.version
    assert recs[0]["applied_at"] == "2026-01-02T00:00:00+00:00"
    assert recs[1]["rule_id"] is None and recs[1]["categorized"] is False
    json.dumps(recs)
