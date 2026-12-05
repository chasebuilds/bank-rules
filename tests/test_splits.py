import random
from decimal import Decimal

import pytest

from bank_rules.splits import SplitError, SplitLine, allocate


def pct(cat, p):
    return SplitLine(cat, percent=Decimal(str(p)))


def amt(cat, a):
    return SplitLine(cat, amount=Decimal(str(a)))


def rem(cat):
    return SplitLine(cat, remainder=True)


def test_thirds_round_deterministically():
    lines = [pct("A", "33.3333333333"), pct("B", "33.3333333333"), pct("C", "33.3333333334")]
    got = [a.amount for a in allocate(Decimal("100.00"), lines)]
    assert sum(got) == Decimal("100.00")
    assert got == [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")]


def test_tie_goes_to_earlier_line():
    got = [a.amount for a in allocate(Decimal("0.01"), [pct("A", 50), pct("B", 50)])]
    assert got == [Decimal("0.01"), Decimal("0.00")]


def test_negative_amounts_keep_sign():
    got = allocate(Decimal("-233.05"), [pct("Studio", 70), pct("Print", 30)])
    assert [a.amount for a in got] == [Decimal("-163.14"), Decimal("-69.91")]


def test_fixed_then_remainder():
    got = allocate(Decimal("-845.17"), [amt("Interest", "112.50"), rem("Principal")])
    assert [a.amount for a in got] == [Decimal("-112.50"), Decimal("-732.67")]


def test_fixed_exceeding_total_raises():
    with pytest.raises(SplitError):
        allocate(Decimal("10.00"), [amt("A", "12.00"), rem("B")])


def test_percent_without_remainder_must_be_100():
    with pytest.raises(SplitError):
        allocate(Decimal("10.00"), [pct("A", 50), pct("B", 40)])


def test_fixed_only_must_match_exactly():
    assert [a.amount for a in allocate(Decimal("9.00"), [amt("A", 4), amt("B", 5)])] == [Decimal("4.00"),
                                                                                        Decimal("5.00")]
    with pytest.raises(SplitError):
        allocate(Decimal("9.01"), [amt("A", 4), amt("B", 5)])


def test_zero_amount():
    assert all(a.amount == 0 for a in allocate(Decimal("0"), [pct("A", 60), pct("B", 40)]))


@pytest.mark.parametrize("seed", range(8))
def test_property_random_splits_sum_exactly(seed):
    rng = random.Random(seed)
    for _ in range(250):
        total = Decimal(rng.randint(-10_000_000, 10_000_000)) / 100
        n = rng.randint(2, 6)
        kind = rng.choice(["pct100", "pct_rem", "fixed_rem", "mixed"])
        if kind == "pct100":
            cuts = sorted(rng.sample(range(1, 10_000), n - 1))
            parts = [b - a for a, b in zip([0, *cuts], [*cuts, 10_000], strict=True)]
            lines = [pct(f"C{i}", Decimal(p) / 100) for i, p in enumerate(parts)]
        else:
            lines = []
            budget = abs(total)
            for i in range(n - 1):
                if kind != "fixed_rem" and rng.random() < 0.6:
                    lines.append(pct(f"C{i}", Decimal(rng.randint(1, 3000)) / 100))
                else:
                    a = (budget * Decimal(rng.random()) / n).quantize(Decimal("0.01"))
                    if a <= 0:
                        a = Decimal("0.01")
                    lines.append(amt(f"C{i}", a))
            lines.insert(rng.randrange(len(lines) + 1), rem("R"))
        try:
            got = allocate(total, lines)
        except SplitError:
            continue  # fixed parts larger than the amount; correctly refused
        assert sum(a.amount for a in got) == total
        assert all(a.amount == a.amount.quantize(Decimal("0.01")) for a in got)
        assert all(a.amount == 0 or (a.amount < 0) == (total < 0) for a in got)
        assert allocate(total, lines) == got  # deterministic
