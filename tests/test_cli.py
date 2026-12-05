import json
import tomllib
from pathlib import Path

import pytest

from bank_rules.cli import main
from bank_rules.demo import demo_rules_text, generate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def demo_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo")
    assert main(["demo", "--out", str(out)]) == 0
    return out


def test_demo_writes_everything(demo_dir, capsys):
    for name in ("checking.csv", "card.qfx", "rules.toml", "rules-v2.toml", "categorized.csv", "journal.csv",
                 "result.json", "report.md", "report.html", "audit.jsonl"):
        assert (demo_dir / name).stat().st_size > 0, name


def inputs(d):
    return [str(d / "checking.csv"), str(d / "card.qfx")]


def test_apply_writes_outputs_and_appends_audit(demo_dir, tmp_path, capsys):
    out = tmp_path / "out"
    args = ["apply", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir), "--out", str(out)]
    assert main(args) == 0
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "lines categorized" in text
    n = len((out / "categorized.csv").read_text(encoding="utf-8").splitlines()) - 1
    assert len((out / "audit.jsonl").read_text(encoding="utf-8").splitlines()) == 2 * n


def test_apply_formats_subset(demo_dir, tmp_path):
    out = tmp_path / "o"
    assert main(["apply", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir), "--out", str(out),
                 "--formats", "json", "--no-audit"]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["result.json"]
    assert main(["apply", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir), "--out", str(out),
                 "--formats", "pdf"]) == 2


def test_lint_exit_codes(demo_dir, capsys):
    assert main(["lint", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir)]) == 1
    assert main(["lint", "--rules", str(demo_dir / "rules.toml"), "--fail-on", "never"]) == 0
    capsys.readouterr()
    assert main(["lint", "--rules", str(demo_dir / "rules-v2.toml"), *inputs(demo_dir), "--json"]) == 0
    findings = json.loads(capsys.readouterr().out)
    assert not [f for f in findings if f["severity"] == "error"]
    assert main(["lint", "--rules", str(demo_dir / "rules-v2.toml"), *inputs(demo_dir),
                 "--fail-on", "warning"]) in (0, 1)


def test_lint_without_transactions_is_structural_only(demo_dir, capsys):
    main(["lint", "--rules", str(demo_dir / "rules.toml"), "--json"])
    findings = json.loads(capsys.readouterr().out)
    assert {f["basis"] for f in findings} <= {"structural", "sample"}
    assert any(f["kind"] == "conflict" and f["basis"] == "structural" for f in findings)


def test_diff_command(demo_dir, tmp_path, capsys):
    html = tmp_path / "diff.html"
    md = tmp_path / "diff.md"
    args = ["diff", "--old", str(demo_dir / "rules.toml"), "--new", str(demo_dir / "rules-v2.toml"),
            *inputs(demo_dir), "--html", str(html), "--md", str(md)]
    assert main(args) == 0
    assert main([*args, "--exit-code"]) == 1
    assert html.exists() and md.read_text(encoding="utf-8").count("|") > 10
    assert main(["diff", "--old", str(demo_dir / "rules.toml"), "--new", str(demo_dir / "rules.toml"),
                 *inputs(demo_dir), "--exit-code"]) == 0


def test_coverage_min(demo_dir, capsys):
    assert main(["coverage", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir), "--min", "50"]) == 0
    assert main(["coverage", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir), "--min", "99"]) == 1
    capsys.readouterr()
    main(["coverage", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir), "--json"])
    assert json.loads(capsys.readouterr().out)["transactions"] > 100


def test_suggest_toml_is_loadable(demo_dir, capsys):
    assert main(["suggest", "--rules", str(demo_dir / "rules.toml"), *inputs(demo_dir), "--toml", "--top", "3"]) == 0
    data = tomllib.loads(capsys.readouterr().out)
    assert len(data["rules"]) == 3


def test_bad_rules_file_exits_2(tmp_path, capsys):
    bad = tmp_path / "bad.toml"
    bad.write_text('[[rules]]\nid = "x"\nthen = { nope = 1 }\n', encoding="utf-8")
    assert main(["lint", "--rules", str(bad)]) == 2
    assert "unknown actions" in capsys.readouterr().err


def test_mapping_file_overrides_rules_csv(tmp_path, capsys):
    (tmp_path / "r.toml").write_text('[[rules]]\nid = "a"\nwhen = { sign = "debit" }\nthen = { category = "X" }\n',
                                     encoding="utf-8")
    (tmp_path / "m.toml").write_text('[csv]\ndate = "When"\namount = "Value"\ndescription = "What"\n',
                                     encoding="utf-8")
    (tmp_path / "t.csv").write_text("When,What,Value\n2026-07-01,THING,-3\n", encoding="utf-8")
    assert main(["coverage", "--rules", str(tmp_path / "r.toml"), str(tmp_path / "t.csv"), "--mapping",
                 str(tmp_path / "m.toml"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["categorized"] == 1


def test_examples_folder_matches_generator():
    checking, card = generate(7)
    ex = ROOT / "examples"
    assert (ex / "checking.csv").read_text(encoding="utf-8") == checking
    assert (ex / "card.qfx").read_bytes() == card.encode("ascii")
    assert (ex / "rules.toml").read_text(encoding="utf-8") == demo_rules_text(1)
    assert (ex / "rules-v2.toml").read_text(encoding="utf-8") == demo_rules_text(2)


def test_version_flag(capsys):
    with pytest.raises(SystemExit):
        main(["--version"])
    assert "bank-rules" in capsys.readouterr().out
