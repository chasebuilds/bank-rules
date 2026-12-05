from bank_rules.analysis import coverage, lint, suggest
from bank_rules.engine import apply
from bank_rules.rules import loads_rules

from .conftest import make_txn

FUEL = make_txn("QUICKFUEL 00231 SPRINGFIELD IL", "-40.00", txn_id="fuel")
COFFEE = make_txn("SQ *BREWHAUS COFFEE #0412 SPRINGFIELD IL", "-4.50", txn_id="coffee")
BIG = make_txn("STAPLEX OFFICE #0098 RIVERTON OR", "-1249.00", txn_id="big")
SMALL = make_txn("STAPLEX OFFICE #0098 RIVERTON OR", "-20.00", txn_id="small")
SAMPLE = [FUEL, COFFEE, BIG, SMALL]


def rule(rid, when, then, priority=50):
    return f'[[rules]]\nid = "{rid}"\npriority = {priority}\nwhen = {when}\nthen = {then}\n'


def run(*parts, txns=SAMPLE):
    rs = loads_rules("\n".join(parts))
    return lint(rs, txns)


def kinds(rep):
    return sorted((f.kind, f.rules[:2], f.basis) for f in rep.findings)


def test_structural_and_sample_conflict():
    rep = run(rule("generic", '{ payee_contains = "FUEL" }', '{ category = "Vehicle" }'),
              rule("specific", '{ payee_equals = "QUICKFUEL" }', '{ category = "Fuel" }'))
    conflicts = rep.by_kind("conflict")
    assert len(conflicts) == 1
    assert conflicts[0].rules == ("generic", "specific")
    assert conflicts[0].basis == "sample+structural"
    assert conflicts[0].evidence == ("fuel",)


def test_structural_conflict_without_sample_evidence():
    rep = run(rule("generic", '{ payee_contains = "FUEL" }', '{ category = "Vehicle" }'),
              rule("specific", '{ payee_equals = "QUICKFUEL" }', '{ category = "Fuel" }'), txns=[COFFEE])
    (c,) = rep.by_kind("conflict")
    assert c.basis == "structural" and c.count == 0


def test_sample_only_conflict():
    rep = run(rule("staplex", '{ payee_contains = "STAPLEX" }', '{ category = "Office" }'),
              rule("big", '{ amount_lte = -500 }', '{ category = "Equipment" }'))
    (c,) = rep.by_kind("conflict")
    assert c.basis == "sample" and c.evidence == ("big",)


def test_no_conflict_when_actions_identical():
    rep = run(rule("a", '{ payee_contains = "FUEL" }', '{ category = "Vehicle" }'),
              rule("b", '{ payee_equals = "QUICKFUEL" }', '{ category = "Vehicle" }'))
    assert not rep.by_kind("conflict")
    (s,) = rep.by_kind("shadowed")
    assert "redundant" in s.message


def test_no_conflict_at_different_priorities():
    other_fuel = make_txn("FUELMART 12 RIVERTON OR", "-30.00", txn_id="fm")
    rep = run(rule("generic", '{ payee_contains = "FUEL" }', '{ category = "Vehicle" }', 40),
              rule("specific", '{ payee_equals = "QUICKFUEL" }', '{ category = "Fuel" }', 60),
              txns=[FUEL, other_fuel])
    assert not rep.findings


def test_no_conflict_for_disjoint_rules():
    rep = run(rule("fuel", '{ payee_contains = "FUEL" }', '{ category = "Vehicle" }'),
              rule("coffee", '{ payee_contains = "BREWHAUS" }', '{ category = "Meals" }'))
    assert not rep.findings


def test_no_structural_conflict_for_disjoint_amount_ranges():
    rep = run(rule("small", '{ all = [ { payee_contains = "STAPLEX" }, { amount_gt = -100 } ] }', '{ category = "S" }'),
              rule("large", '{ all = [ { payee_contains = "STAPLEX" }, { amount_lte = -100 } ] }', '{ category = "L" }'))
    assert not rep.by_kind("conflict")


def test_structural_shadowing_by_broader_contains():
    rep = run(rule("office", '{ payee_contains = "STAPLEX" }', '{ category = "Office" }', 60),
              rule("equipment", '{ all = [ { payee_contains = "STAPLEX OFFICE" }, { amount_lte = -500 } ] }',
                   '{ category = "Equipment" }', 50))
    (s,) = rep.by_kind("shadowed")
    assert s.rules == ("equipment", "office")
    assert s.basis == "sample+structural"


def test_structural_shadowing_seen_without_matching_sample():
    rep = run(rule("office", '{ payee_contains = "STAPLEX" }', '{ category = "Office" }', 60),
              rule("equipment", '{ payee_contains = "STAPLEX OFFICE" }', '{ category = "Equipment" }', 50),
              txns=[COFFEE])
    (s,) = rep.by_kind("shadowed")
    assert s.basis == "structural"
    assert [f.rules for f in rep.by_kind("dead")] == [("office",)]  # equipment is shadowed, not also dead


def test_sample_only_shadowing():
    rep = run(rule("coffee", '{ payee_contains = "BREWHAUS" }', '{ category = "Meals" }', 70),
              rule("tiny", '{ amount_between = [-10, -0.01] }', '{ category = "Misc" }', 20))
    (s,) = rep.by_kind("shadowed")
    assert s.rules == ("tiny", "coffee") and s.basis == "sample"


def test_narrow_rule_above_broad_rule_is_fine():
    rep = run(rule("equipment", '{ all = [ { payee_contains = "STAPLEX" }, { amount_lte = -500 } ] }',
                   '{ category = "Equipment" }', 70),
              rule("office", '{ payee_contains = "STAPLEX" }', '{ category = "Office" }', 60))
    assert not rep.findings


def test_dead_and_unsatisfiable():
    rep = run(rule("fax", '{ payee_contains = "FAXLINE" }', '{ category = "Phone" }'),
              rule("refund", '{ all = [ { sign = "credit" }, { amount_lt = -100 } ] }', '{ category = "R" }'))
    assert kinds(rep) == [("dead", ("fax",), "sample"), ("unsatisfiable", ("refund",), "structural")]
    assert rep.errors == 1


def test_stats_count_matches_and_fires():
    rs = loads_rules(rule("office", '{ payee_contains = "STAPLEX" }', '{ category = "Office" }'))
    rep = lint(rs, SAMPLE)
    (st,) = rep.stats
    assert (st.matched, st.fired) == (2, 2)
    assert str(st.fired_amount) == "1269.00"


def test_coverage_counts_lines_and_dollars():
    rs = loads_rules(rule("office", '{ payee_contains = "STAPLEX" }', '{ category = "Office" }')
                     + rule("flag", '{ payee_contains = "FUEL" }', '{ review = true }'))
    cov = coverage(apply(rs, SAMPLE))
    assert (cov.count, cov.categorized, cov.review) == (4, 2, 1)
    assert cov.pct_count == 50.0
    assert str(cov.total) == "1313.50" and str(cov.categorized_amount) == "1269.00"
    assert cov.by_account["Card"]["categorized"] == 2


def test_suggest_groups_by_payee_and_guesses_from_neighbours():
    rs = loads_rules(rule("coffee", '{ payee_contains = "BREWHAUS" }', '{ category = "6410 Coffee" }'))
    txns = [COFFEE, make_txn("TST* BREWHAUS BAKERY #12 RIVERTON OR", "-8.00", txn_id="b1"),
            make_txn("TST* BREWHAUS BAKERY #12 RIVERTON OR", "-9.00", txn_id="b2"),
            make_txn("MYSTERY VENDOR", "-3.00", txn_id="m")]
    rs2 = loads_rules(rule("coffee", '{ payee_equals = "BREWHAUS COFFEE" }', '{ category = "6410 Coffee" }'))
    sugs = suggest(apply(rs2, txns))
    assert [s.payee for s in sugs] == ["BREWHAUS BAKERY", "MYSTERY VENDOR"]
    assert sugs[0].count == 2 and sugs[0].category == "6410 Coffee" and sugs[0].sign == "debit"
    assert sugs[1].category == "TODO" and "review = true" in sugs[1].toml
    # the snippet is a valid rule that categorizes what it was built from
    merged = loads_rules(rule("coffee", '{ payee_equals = "BREWHAUS COFFEE" }', '{ category = "6410 Coffee" }')
                         + "\n" + sugs[0].toml)
    assert all(r.categorized for r in apply(merged, txns[:3]))
    assert rs.rules
