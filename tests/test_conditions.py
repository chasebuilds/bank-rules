from datetime import date

import pytest

from bank_rules.conditions import RuleError, describe, evaluate, implies, parse_condition, satisfiable
from bank_rules.engine import context, payee_key
from bank_rules.rules import Ruleset

from .conftest import make_txn

EMPTY = Ruleset([])


def matches(spec, txn) -> bool:
    return evaluate(parse_condition(spec), context(txn, payee_key(txn, EMPTY)))


COFFEE = make_txn("SQ *BREWHAUS COFFEE #0412 SPRINGFIELD IL", "-4.50", date(2026, 7, 15), "Card",
                  memo="team order", reference="REF-77")


@pytest.mark.parametrize(("spec", "want"), [
    ({"payee_contains": "brewhaus"}, True),
    ({"payee_contains": "STAPLEX"}, False),
    ({"payee_equals": "BREWHAUS COFFEE"}, True),
    ({"payee_equals": "BREWHAUS"}, False),
    ({"payee_starts_with": "BREW"}, True),
    ({"payee_ends_with": "COFFEE"}, True),
    ({"payee_regex": r"^brew\w+ coffee$"}, True),
    ({"payee_in": ["X", "BREWHAUS COFFEE"]}, True),
    ({"description_contains": "#0412"}, True),
    ({"description_is": "Brewhaus Coffee #9 Peoria IL"}, True),
    ({"payee_is": "SQ *BREWHAUS COFFEE #0001 RIVERTON KS"}, True),
    ({"memo_contains": "TEAM"}, True),
    ({"reference_equals": "ref-77"}, True),
    ({"account_equals": "card"}, True),
    ({"account_equals": "Checking"}, False),
    ({"sign": "debit"}, True),
    ({"sign": "credit"}, False),
    ({"amount_between": [-5, -4]}, True),
    ({"amount_between": [-4.49, 0]}, False),
    ({"amount_lt": -4.49}, True),
    ({"amount_lt": -4.50}, False),
    ({"amount_lte": -4.50}, True),
    ({"amount_gt": -4.51}, True),
    ({"amount_gte": -4.50}, True),
    ({"amount_equals": -4.5}, True),
    ({"abs_amount_between": [4, 5]}, True),
    ({"date_between": ["2026-07-01", "2026-07-31"]}, True),
    ({"date_before": "2026-07-15"}, False),
    ({"date_after": "2026-07-14"}, True),
    ({"date_on": date(2026, 7, 15)}, True),
    ({"day_of_month_between": [10, 20]}, True),
    ({"day_of_month_in": [1, 15]}, True),
    ({"day_of_month": 16}, False),
    ({"field": "amount", "op": "between", "min": -10, "max": 0}, True),
])
def test_each_condition(spec, want):
    assert matches(spec, COFFEE) is want


def test_groups_and_not():
    assert matches({"all": [{"sign": "debit"}, {"payee_contains": "BREW"}]}, COFFEE)
    assert not matches({"all": [{"sign": "debit"}, {"payee_contains": "STAPLEX"}]}, COFFEE)
    assert matches({"any": [{"payee_contains": "STAPLEX"}, {"payee_contains": "BREW"}]}, COFFEE)
    assert matches({"not": {"payee_contains": "STAPLEX"}}, COFFEE)
    assert matches({"all": [{"any": [{"memo_contains": "nope"}, {"amount_lt": 0}]}, {"not": {"sign": "credit"}}]},
                   COFFEE)
    assert matches(None, COFFEE)  # no condition: always


def test_multi_key_table_means_all():
    assert matches({"payee_contains": "BREW", "sign": "debit"}, COFFEE)
    assert not matches({"payee_contains": "BREW", "sign": "credit"}, COFFEE)


@pytest.mark.parametrize("spec", [
    {"payee_like": "x"},
    {"colour_equals": "x"},
    {"payee_regex": "(unclosed"},
    {"amount_between": [1]},
    {"amount_contains": "1"},
    {"sign": "sideways"},
    {"day_of_month": 32},
    {"date_after": "July 4"},
    {"payee_in": []},
    {"payee_contains": ""},
    {"any": {"payee_contains": "x"}},
    {"field": "payee", "op": "contains", "value": "x", "extra": 1},
])
def test_bad_conditions(spec):
    with pytest.raises(RuleError):
        parse_condition(spec)


def p(spec):
    return parse_condition(spec)


@pytest.mark.parametrize(("a", "b"), [
    ({"payee_contains": "STAPLEX OFFICE"}, {"payee_contains": "STAPLEX"}),
    ({"payee_equals": "QUICKFUEL"}, {"payee_contains": "FUEL"}),
    ({"payee_starts_with": "QUICKFUEL"}, {"payee_contains": "FUEL"}),
    ({"payee_in": ["A CO", "B CO"]}, {"payee_ends_with": "CO"}),
    ({"all": [{"payee_contains": "STAPLEX OFFICE"}, {"amount_lte": -500}]}, {"payee_contains": "STAPLEX"}),
    ({"amount_between": [-50, -10]}, {"sign": "debit"}),
    ({"all": [{"amount_gte": -50}, {"amount_lte": -10}]}, {"amount_between": [-100, 0]}),
    ({"day_of_month_between": [2, 3]}, {"day_of_month_in": [1, 2, 3, 4]}),
    ({"day_of_month_in": [5, 6]}, {"day_of_month_between": [1, 10]}),
    ({"payee_contains": "BREW"}, {"any": [{"payee_contains": "BREW"}, {"payee_contains": "CAFE"}]}),
    ({"any": [{"payee_equals": "A"}, {"payee_equals": "B"}]}, {"payee_in": ["A", "B", "C"]}),
    ({"payee_contains": "X"}, {}),
])
def test_implies_true(a, b):
    assert implies(p(a), p(b))


@pytest.mark.parametrize(("a", "b"), [
    ({"payee_contains": "STAPLEX"}, {"payee_contains": "STAPLEX OFFICE"}),
    ({"payee_contains": "FUEL"}, {"payee_equals": "QUICKFUEL"}),
    ({"amount_between": [-50, 10]}, {"sign": "debit"}),
    ({"payee_contains": "A"}, {"description_contains": "A"}),
    ({"payee_regex": "A.*"}, {"payee_contains": "A"}),
    ({"any": [{"payee_contains": "A"}, {"payee_contains": "B"}]}, {"payee_contains": "A"}),
    ({}, {"payee_contains": "A"}),
])
def test_implies_false(a, b):
    assert not implies(p(a), p(b))


@pytest.mark.parametrize(("spec", "want"), [
    ({"all": [{"sign": "credit"}, {"amount_lt": -100}]}, False),
    ({"amount_between": [10, 5]}, False),
    ({"all": [{"payee_equals": "A"}, {"payee_equals": "B"}]}, False),
    ({"all": [{"payee_equals": "ACME"}, {"payee_contains": "ZED"}]}, False),
    ({"all": [{"day_of_month_in": [1, 2]}, {"day_of_month_between": [10, 20]}]}, False),
    ({"amount_equals": 1.005}, False),
    ({"any": [{"amount_between": [10, 5]}, {"payee_contains": "A"}]}, True),
    ({"all": [{"payee_equals": "ACME"}, {"payee_contains": "CM"}]}, True),
    ({"all": [{"sign": "debit"}, {"amount_gte": -100}]}, True),
])
def test_satisfiable(spec, want):
    assert satisfiable(p(spec)) is want


def test_describe_reads_plainly():
    text = describe(p({"all": [{"payee_contains": "brew"}, {"any": [{"sign": "debit"}, {"memo_contains": "x"}]}]}))
    assert text == "payee contains BREW AND (sign is debit OR memo contains X)"
    assert describe(p(None)) == "always"
