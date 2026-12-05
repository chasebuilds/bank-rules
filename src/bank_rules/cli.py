"""Command line: apply, lint, diff, coverage, suggest, demo."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

from . import __version__
from .analysis import coverage, lint, suggest
from .conditions import RuleError
from .demo import demo_rules_text, generate
from .diff import diff_rules
from .engine import apply
from .html_report import build_data, render_html
from .ingest import CsvMapping, IngestError, load_transactions
from .money import fmt
from .outputs import (
    categorized_csv,
    coverage_markdown,
    diff_markdown,
    journal_csv,
    lint_markdown,
    report_json,
    report_markdown,
    suggestions_markdown,
    write_audit,
)
from .rules import Ruleset, load_rules

FORMATS = ("csv", "journal", "json", "md", "html")


def _mapping(ruleset: Ruleset, path: str | None) -> CsvMapping:
    data = dict(ruleset.csv)
    if path:
        loaded = tomllib.loads(Path(path).read_text(encoding="utf-8-sig"))
        data.update(loaded.get("csv", loaded))
    return CsvMapping.from_dict(data)


def _load(args: argparse.Namespace, ruleset: Ruleset):
    if not args.inputs:
        return []
    txns, warnings = load_transactions(args.inputs, _mapping(ruleset, args.mapping), args.account or "")
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    return txns


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def cmd_apply(args: argparse.Namespace) -> int:
    rs = load_rules(args.rules)
    txns = _load(args, rs)
    if not txns:
        print("no transactions loaded", file=sys.stderr)
        return 2
    results = apply(rs, txns)
    cov = coverage(results)
    rep = lint(rs, txns, results)
    sugs = suggest(results, args.top)
    out = Path(args.out)
    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    bad = set(formats) - set(FORMATS)
    if bad:
        print(f"unknown format(s): {', '.join(sorted(bad))}", file=sys.stderr)
        return 2
    written = []
    if "csv" in formats:
        _write(out / "categorized.csv", categorized_csv(results))
        written.append("categorized.csv")
    if "journal" in formats:
        _write(out / "journal.csv", journal_csv(results))
        written.append("journal.csv")
    if "json" in formats:
        _write(out / "result.json", report_json(rs, results, cov, rep, sugs))
        written.append("result.json")
    if "md" in formats:
        _write(out / "report.md", report_markdown(rs, cov, rep, sugs, title=args.title))
        written.append("report.md")
    if "html" in formats:
        _write(out / "report.html", render_html(build_data(rs, results, cov, rep, sugs, title=args.title)))
        written.append("report.html")
    if not args.no_audit:
        audit = Path(args.audit) if args.audit else out / "audit.jsonl"
        audit.parent.mkdir(parents=True, exist_ok=True)
        n = write_audit(audit, rs, results)
        written.append(f"{audit.name} (+{n} records)")
    print(f"{cov.categorized}/{cov.count} lines categorized ({cov.pct_count:.1f}%), "
          f"{fmt(cov.categorized_amount)} of {fmt(cov.total)} ({cov.pct_amount:.1f}%); "
          f"{cov.review} flagged for review; {rep.errors} lint error(s), {rep.warnings} warning(s)")
    print(f"wrote to {out}: {', '.join(written)}")
    return 0


def cmd_lint(args: argparse.Namespace) -> int:
    rs = load_rules(args.rules)
    txns = _load(args, rs)
    rep = lint(rs, txns)
    if args.json:
        print(json.dumps([f.as_dict() for f in rep.findings], indent=2))
    else:
        print(lint_markdown(rep), end="")
        print(f"\n{rep.errors} error(s), {rep.warnings} warning(s), "
              f"{len(rep.findings) - rep.errors - rep.warnings} info; {len(rs.active())} rules, "
              f"{len(txns)} sample transactions")
    if args.fail_on == "never":
        return 0
    if rep.errors or (args.fail_on == "warning" and rep.warnings):
        return 1
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    old, new = load_rules(args.old), load_rules(args.new)
    txns = _load(args, new)
    if not txns:
        print("no transactions loaded", file=sys.stderr)
        return 2
    d = diff_rules(old, new, txns)
    if args.json:
        print(json.dumps(d.as_dict(), indent=2))
    else:
        print(diff_markdown(d, args.limit), end="")
    if args.md:
        _write(Path(args.md), diff_markdown(d, 10_000))
    if args.html:
        results = apply(new, txns)
        data = build_data(new, results, coverage(results), lint(new, txns, results), suggest(results),
                          d, title="Rule change dry run")
        _write(Path(args.html), render_html(data))
    return 1 if args.exit_code and d.changes else 0


def cmd_coverage(args: argparse.Namespace) -> int:
    rs = load_rules(args.rules)
    txns = _load(args, rs)
    cov = coverage(apply(rs, txns))
    if args.json:
        print(json.dumps(cov.as_dict(), indent=2))
    else:
        print(coverage_markdown(cov), end="")
    if args.min is not None and cov.pct_count < args.min:
        print(f"coverage {cov.pct_count:.1f}% is below --min {args.min}%", file=sys.stderr)
        return 1
    return 0


def cmd_suggest(args: argparse.Namespace) -> int:
    rs = load_rules(args.rules)
    sugs = suggest(apply(rs, _load(args, rs)), args.top)
    if args.json:
        print(json.dumps([s.as_dict() for s in sugs], indent=2))
    elif args.toml:
        print("\n".join(s.toml for s in sugs), end="")
    else:
        print(suggestions_markdown(sugs), end="")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    out = Path(args.out)
    checking, card = generate(args.seed)
    _write(out / "checking.csv", checking)
    (out / "card.qfx").write_bytes(card.encode("ascii"))
    _write(out / "rules.toml", demo_rules_text(1))
    _write(out / "rules-v2.toml", demo_rules_text(2))
    rs, rs2 = load_rules(out / "rules.toml"), load_rules(out / "rules-v2.toml")
    txns, warnings = load_transactions([out / "checking.csv", out / "card.qfx"], CsvMapping.from_dict(rs.csv))
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    results = apply(rs, txns)
    cov = coverage(results)
    rep = lint(rs, txns, results)
    sugs = suggest(results)
    d = diff_rules(rs, rs2, txns)
    _write(out / "categorized.csv", categorized_csv(results))
    _write(out / "journal.csv", journal_csv(results))
    _write(out / "result.json", report_json(rs, results, cov, rep, sugs, d))
    _write(out / "report.md", report_markdown(rs, cov, rep, sugs, d, title="bank-rules demo"))
    note = ("Synthetic demo data from `bank-rules demo`: a made-up design studio's checking CSV and "
            "card QFX for July to September 2026. Every merchant is invented.")
    _write(out / "report.html", render_html(build_data(rs, results, cov, rep, sugs, d,
                                                       title="Bank feed rules: demo quarter",
                                                       source_note=note)))
    (out / "audit.jsonl").unlink(missing_ok=True)
    write_audit(out / "audit.jsonl", rs, results)
    kinds = {k: len(rep.by_kind(k)) for k in ("conflict", "shadowed", "dead", "unsatisfiable")}
    print(f"demo data: {len(txns)} transactions ({sum(1 for t in txns if t.source == 'checking.csv')} checking CSV, "
          f"{sum(1 for t in txns if t.source == 'card.qfx')} card QFX), {len(rs.active())} rules")
    print(f"coverage: {cov.categorized}/{cov.count} lines ({cov.pct_count:.1f}%), "
          f"{fmt(cov.categorized_amount)} of {fmt(cov.total)} ({cov.pct_amount:.1f}%), {cov.review} flagged")
    print(f"lint: {kinds['conflict']} conflict(s), {kinds['shadowed']} shadowed, {kinds['dead']} dead, "
          f"{kinds['unsatisfiable']} unsatisfiable")
    for f in rep.findings:
        print(f"  [{f.severity}] {f.kind} ({f.basis}): {', '.join(f.rules)}")
    print(f"diff v1 -> v2: {len(d.changes)} lines change outcome, {d.rule_only} attribution-only")
    print(f"top uncategorized: {', '.join(f'{s.payee} ({s.count})' for s in sugs[:5])}")
    print(f"wrote {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bank-rules", description="Bank feed rule engine for bookkeepers.")
    p.add_argument("--version", action="version", version=f"bank-rules {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def inputs(sp: argparse.ArgumentParser, required: bool = True) -> None:
        sp.add_argument("inputs", nargs="+" if required else "*", help="CSV, OFX or QFX files")
        sp.add_argument("--mapping", help="TOML file with CSV column mapping ([csv] table or top-level keys)")
        sp.add_argument("--account", help="account name for every input line (overrides the file)")

    a = sub.add_parser("apply", help="categorize transactions and write outputs")
    a.add_argument("--rules", required=True)
    inputs(a)
    a.add_argument("--out", default="bank-rules-out", help="output folder")
    a.add_argument("--formats", default=",".join(FORMATS), help=f"comma list of {', '.join(FORMATS)}")
    a.add_argument("--audit", help="audit JSONL path (appended); default OUT/audit.jsonl")
    a.add_argument("--no-audit", action="store_true")
    a.add_argument("--top", type=int, default=10, help="suggestions to include")
    a.add_argument("--title", default="Bank feed categorization")
    a.set_defaults(func=cmd_apply)

    li = sub.add_parser("lint", help="find conflicts, shadowed and dead rules")
    li.add_argument("--rules", required=True)
    inputs(li, required=False)
    li.add_argument("--json", action="store_true")
    li.add_argument("--fail-on", choices=("error", "warning", "never"), default="error")
    li.set_defaults(func=cmd_lint)

    d = sub.add_parser("diff", help="dry run: what changes between two rules files")
    d.add_argument("--old", required=True)
    d.add_argument("--new", required=True)
    inputs(d)
    d.add_argument("--json", action="store_true")
    d.add_argument("--md", help="also write the full diff as Markdown")
    d.add_argument("--html", help="also write an HTML report with the diff view")
    d.add_argument("--limit", type=int, default=50, help="changed lines to print")
    d.add_argument("--exit-code", action="store_true", help="exit 1 when anything changes")
    d.set_defaults(func=cmd_diff)

    c = sub.add_parser("coverage", help="share of lines and dollars categorized")
    c.add_argument("--rules", required=True)
    inputs(c)
    c.add_argument("--json", action="store_true")
    c.add_argument("--min", type=float, help="exit 1 when line coverage is below this percent")
    c.set_defaults(func=cmd_coverage)

    s = sub.add_parser("suggest", help="top uncategorized payees with starter rules")
    s.add_argument("--rules", required=True)
    inputs(s)
    s.add_argument("--top", type=int, default=10)
    s.add_argument("--json", action="store_true")
    s.add_argument("--toml", action="store_true", help="print only the rule snippets")
    s.set_defaults(func=cmd_suggest)

    dm = sub.add_parser("demo", help="write synthetic data and run everything on it")
    dm.add_argument("--out", default="bank-rules-demo")
    dm.add_argument("--seed", type=int, default=7)
    dm.set_defaults(func=cmd_demo)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (RuleError, IngestError, tomllib.TOMLDecodeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
