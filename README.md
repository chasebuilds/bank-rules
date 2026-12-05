# bank-rules

A bank feed rule engine for bookkeepers. Point it at bank exports (CSV, OFX or QFX) and a
TOML rules file. It categorizes each line, splits shared bills to the cent, checks the rules
for conflicts and for rules that can never fire, and shows exactly what a rules change
would move before you make it.

Portfolio project by chasebuilds. **It is not accounting advice**, and it is not affiliated
with QuickBooks, Xero, or any bank. Every merchant, client and account number in the
examples and screenshots is made up.

Runs on Python 3.11 or newer with the standard library only (`tomllib`, `csv`,
`xml.etree`). Money is `Decimal` throughout, never float.

![Overview](docs/overview.png)

| Rule lint | Dry-run diff |
|---|---|
| ![Rule lint](docs/rule-lint.png) | ![Diff](docs/diff.png) |
| **Suggested rules** | **Dark theme** |
| ![Suggest](docs/suggest.png) | ![Dark](docs/overview-dark.png) |

The full interactive report is [docs/example-report.html](docs/example-report.html): one
self-contained file with no external requests, a light/dark toggle, and reduced motion
when the system asks for it.

## Install and run

```
pip install -e ".[dev]"
bank-rules demo --out demo
```

`demo` writes a synthetic quarter for a made-up design studio (a checking CSV and a card
QFX), two versions of a rules file, and every output. It prints:

```
demo data: 159 transactions (69 checking CSV, 90 card QFX), 22 rules
coverage: 123/159 lines (77.4%), 107,834.01 of 145,648.90 (74.0%), 7 flagged
lint: 2 conflict(s), 4 shadowed, 1 dead, 1 unsatisfiable
diff v1 -> v2: 34 lines change outcome, 0 attribution-only
```

The same files are in [examples/](examples/). Then, on your own data:

```
bank-rules apply   --rules rules.toml checking.csv card.qfx --out out
bank-rules lint    --rules rules.toml checking.csv card.qfx
bank-rules diff    --old rules.toml --new rules-v2.toml checking.csv card.qfx --html diff.html
bank-rules coverage --rules rules.toml checking.csv --min 90
bank-rules suggest --rules rules.toml checking.csv --toml >> rules.toml
```

| Command | What it does | Exit code |
|---|---|---|
| `apply` | Categorize; write `categorized.csv`, `journal.csv`, `result.json`, `report.md`, `report.html`; append to `audit.jsonl` | 0, or 2 on bad input |
| `lint` | Conflicts, shadowed, dead and unsatisfiable rules; works without transactions (structural checks only) | 1 if any error (`--fail-on warning` or `never` to change) |
| `diff` | Run old and new rules over the same lines; list changed lines and the $ moved per account and category | 1 with `--exit-code` when anything changes |
| `coverage` | Share of lines and dollars categorized, per account | 1 when below `--min` |
| `suggest` | Top uncategorized payees, each with a starter rule | 0 |
| `demo` | Synthetic data plus every output | 0 |

## Rules file

```toml
[settings]
uncategorized_account = "Uncategorized"
transfer_account = "Transfers in transit"
default_priority = 100

[aliases]                       # cleaned payee -> the name rules should see
"PXLFORGE" = "PIXELFORGE SOFTWARE"

[csv]                           # optional; see "Input" below
date = "Posted Date"
date_format = "%m/%d/%Y"

[[rules]]
id = "coffee"
priority = 70                   # higher runs first; ties run in file order
when = { all = [ { payee_contains = "BREWHAUS" }, { sign = "debit" } ] }
then = { category = "6410 Meals: Coffee", class = "Admin" }

[[rules]]
id = "utilities-shared"
priority = 80
when = { payee_contains = "LUMEN ELECTRIC" }
then = { split = [
  { category = "6300 Utilities", percent = 70, class = "Studio" },
  { category = "6300 Utilities", percent = 30, class = "Print room" },
] }
```

The first matching rule wins. A rule with no `when` matches everything (useful as a
low-priority catch-all that flags for review).

### Conditions

Write a condition as `{ <field>_<op> = value }`, or explicitly as
`{ field = "amount", op = "between", min = -50, max = 0 }`. Combine them with
`{ all = [...] }`, `{ any = [...] }` and `{ not = {...} }`, nested as deep as you like. A
table with several keys means all of them.

| Field | Ops | Notes |
|---|---|---|
| `payee` | `contains`, `equals`, `starts_with`, `ends_with`, `regex`, `in`, `is` | The cleaned payee (see below), after aliases |
| `description`, `memo`, `reference`, `account` | same | Case-insensitive, whitespace collapsed |
| `amount` | `equals`, `gt`, `gte`, `lt`, `lte`, `between`, `in` | Signed: money out is negative |
| `abs_amount` | same | Size regardless of direction |
| `sign` | `= "debit"` or `"credit"` | Shorthand for `amount < 0` / `amount > 0` |
| `date` | `on`, `before`, `after`, `from`, `to`, `between` | ISO dates or TOML dates |
| `day_of_month` | `equals`, `between`, `in` | 1 to 31 |

`is` is the normalized payee match: both sides go through the payee cleaner, so
`description_is = "Brewhaus Coffee #9 Peoria IL"` matches `SQ *BREWHAUS COFFEE #0412
SPRINGFIELD IL`. `between` is inclusive. `regex` is a case-insensitive search.

### Actions

| Key | Effect |
|---|---|
| `category` | GL account for the whole line |
| `class`, `location`, `tags` | Tracking tags, carried to every output |
| `split` | List of lines, each with `category` and exactly one of `percent`, `amount` or `remainder = true`; optional `class`, `location`, `memo` |
| `rename` | Display name for the payee in outputs |
| `transfer = true` | Books the line to `transfer_account` (or the settings default) instead of an expense or income account |
| `review = true`, `review_reason` | Flag the line; a reason alone also sets the flag |

A rule that only flags, renames or tags does not count as categorizing the line.

### Splits, to the cent

All split math is in whole cents and the lines always add up to the original amount.

- Fixed `amount` lines come off first (`1.005` is rejected; amounts must be whole cents).
- **With a remainder line:** each percent line takes the floor of its percent of the whole
  amount, and the remainder line takes what is left.
- **Without a remainder line:** percents must sum to exactly 100. They share what is left
  after fixed amounts by the largest-remainder method; leftover cents go to the lines with
  the largest fractional parts, and ties go to the earlier line. So $0.01 split 50/50 is
  $0.01 and $0.00, every time.
- Signs follow the transaction. If fixed amounts exceed the line, the line is left
  uncategorized and flagged for review with the reason.

The test suite checks this on 2,000 random amounts and split shapes.

## Payee cleanup

`normalize_payee` turns descriptor noise into one key per merchant:

| Raw | Cleaned |
|---|---|
| `SQ *BREWHAUS COFFEE #0412 SPRINGFIELD IL` | `BREWHAUS COFFEE` |
| `DEBIT CARD PURCHASE XXXX7310 HOLLOWAY HARDWARE 0193 RIVERTON OR` | `HOLLOWAY HARDWARE` |
| `PURCHASE AUTHORIZED ON 07/14 ACME TOOLS SAN DIEGO CA` | `ACME TOOLS` |
| `CHECKCARD 0714 BLUE MOON CAFE NEW YORK NY 10001` | `BLUE MOON CAFE` |
| `CLOUDNINE HOSTING 888-555-0147 CA` | `CLOUDNINE HOSTING` |
| `PXLFORGE*SUBSCRIPTION 8H2KQ` | `PXLFORGE` |

It strips masked card numbers (`XXXX1234`, `****1234`, `CARD 1234`), POS/ACH/debit-card
prefixes, processor prefixes (`SQ *`, `TST*`, `PP*`), dates, phone numbers, store numbers
(anything after `#123` or a run of 3+ digits is dropped as location) and a trailing
city/state. When a phone number stands where the city would be, only the state is dropped.
State codes that double as words (`CO`, `IN`, `OR`, `ME` and a few more) are only treated as
a state after a store number or in a space-padded fixed-width descriptor, so
`LUMEN ELECTRIC CO` keeps its `CO`. Use `[aliases]` for anything the cleaner gets wrong.

## Rule lint

| Finding | Severity | Meaning |
|---|---|---|
| `conflict` | error | Two rules at the same priority, with different actions, can match the same line. File order picks the winner, which a reorder silently breaks. |
| `unsatisfiable` | error | The rule's conditions contradict each other, so it can never match (for example `sign = "credit"` and `amount_lt = -100`). |
| `shadowed` | warning | The rule matches lines but never fires, because an earlier rule always wins. |
| `dead` | info | The rule matched none of the sample lines. |

Each finding says how it was established:

- **structural:** proved from the rule text, true for any data. A rule is structurally
  shadowed when its condition implies an earlier rule's condition: `payee contains
  "STAPLEX OFFICE"` implies `payee contains "STAPLEX"`, `payee equals "QUICKFUEL"` implies
  `payee contains "FUEL"`, `amount between -50 and -10` implies `sign = "debit"`. Amounts
  are reasoned about as whole cents, dates as day numbers, so ranges are exact.
- **sample:** observed on the transactions you passed. A rule is shadowed on the sample
  when every line it matches went to earlier rules; a conflict is seen on the sample when a
  line matched both rules.

The demo rules have one of each planted on purpose (see the comments in
[examples/rules.toml](examples/rules.toml)); `rules-v2.toml` fixes them, and
`bank-rules lint --rules examples/rules-v2.toml examples/checking.csv examples/card.qfx`
reports no errors.

## Dry-run diff

`bank-rules diff --old A.toml --new B.toml <files>` runs both rule sets over the same lines
and lists every line whose books outcome changes (category, split amounts, class, location
or transfer), with old and new rule ids. Per account it shows how many lines moved, the
dollars moved, and the net change per category in feed sign (money out is negative, so an
expense category that gains lines shows a larger negative number). Per account the
category changes sum to zero: the diff only moves money between categories. Lines that
keep the same outcome under a different rule or rule version are counted separately as
attribution-only.

## Audit trail

Every categorization records the rule id and the rule version: the first 12 hex digits of
a SHA-256 over the rule's id, priority, enabled flag, `when` and `then`. Renaming a rule or
editing its notes does not change the version; changing what it does, does. `apply`
appends one JSON line per transaction to `audit.jsonl` with the rule id and version, the
ruleset version, other rules that also matched, the allocations, flags, and a UTC
timestamp.

## Input

**CSV.** Headers are detected from common names (`Date`, `Posted Date`, `Amount`,
`Debit`/`Credit`, `Description`, `Payee`, `Memo`, `Check Number`, `Account`, ...). Override
any of them in a `[csv]` table in the rules file or in a separate file passed with
`--mapping`:

```toml
[csv]
date = "Buchung"
description = "Text"
amount = "Betrag"
date_format = "%d.%m.%Y"
decimal_comma = true
delimiter = ";"
negate = false          # true for card exports that show charges as positive
account_name = "Operating Checking"
skip_rows = 0
```

Amounts accept `$1,234.56`, `(12.00)`, `12.00-`, `12.00 DR`/`CR`. Rows that cannot be read
are skipped with a warning that names the file and line. Without an id column, each line
gets a stable id from a hash of its account, date, amount, description and reference.

**OFX / QFX.** OFX 1.x SGML (unclosed leaf tags, `OFXHEADER:100` header, `&amp;`
entities) and OFX 2.x XML. XML is parsed with `xml.etree`; if that fails, a tolerant tag
reader takes over and says so in a warning. `NAME` is the payee, `MEMO` the memo,
`CHECKNUM` or `REFNUM` the reference, `FITID` the id. Accounts are labelled by type and the
last four digits (`Credit card x4821`), so full account numbers never reach the outputs.

## Outputs

| File | Contents |
|---|---|
| `categorized.csv` | One row per line: payee, category or `SPLIT` with the split detail, tags, flags, rule id and version |
| `journal.csv` | Double-entry lines per transaction: the bank account on one side, the category or split lines on the other; every entry balances |
| `result.json` | Everything, machine-readable |
| `report.md` | Coverage, lint, suggestions (and the diff from `demo`) |
| `report.html` | The glass report: overview, rule lint, searchable transactions, suggestions, diff |
| `audit.jsonl` | Append-only audit trail |

## Evaluation / limits

What was checked, and how:

- 219 tests: every condition and action, priority and tie order, conflict and shadowing
  true positives and non-conflicts, unsatisfiable rules, split sums on 2,000 random
  cases, 20+ payee cleanup cases, CSV and OFX parsing (SGML, XML, broken XML), the diff,
  every CLI command, journal balance, HTML self-containment, and a repo scan for stray em
  dashes. Run on Python 3.14 (Windows) and 3.11 (Linux).
- The demo rules plant 6 mistakes (2 conflicts, 2 shadowed rules, 1 dead, 1 unsatisfiable).
  Lint reports 8 findings: all 6, plus the shadowing each conflict causes on its losing
  rule. None of the other 14 rules is flagged. This is a check on a file written to contain
  those mistakes, not a measured precision on real rule sets.

What it does not do:

- **Structural reasoning is conservative.** It proves implication between single rules
  (substring containment, equal values, numeric ranges). It does not prove that a rule is
  covered by the union of several earlier rules, does not reason about regexes beyond
  identical patterns, and does not connect `description` with the `payee` cleaned from
  it. Those cases show up only through the sample checks, which depend on the data you
  pass.
- **Sample findings are only as good as the sample.** A rule that is dead on one month may
  fire the next.
- **The payee cleaner is a heuristic** tuned on common US card and ACH descriptor shapes.
  It will mangle some names (a two-digit store number followed by an ambiguous state such
  as `OR` is kept, a city of three words loses only part of its name). Aliases are the
  escape hatch.
- **Suggestions are starting points.** The category guess comes from words shared with
  already-categorized payees, then a small keyword list; it is wrong often enough that
  unknown cases are marked `TODO` with `review = true`.
- First match wins; there is no rule chaining (a rename rule cannot also let a later rule
  categorize the line).
- No importer for QuickBooks or Xero rule exports, no multi-currency, no posting to any
  ledger. The journal CSV is a file for a person to review and import.
- `date_format` must be set for day-first dates; auto-detection assumes month-first for
  `01/02/2026`.

## Development

```
pip install -e ".[dev]"
ruff check .
pytest -q
python scripts/screenshots.py      # needs Microsoft Edge; re-renders docs/*.png
```

CI runs ruff and pytest on Ubuntu and Windows with Python 3.11 and 3.14.

## Name and sources

The PyPI JSON API returned 404 for `bank-rules` when checked on 2026-12-05
(https://pypi.org/pypi/bank-rules/json), so the distribution name is `bank-rules`. Nothing
is published there yet.

## Related projects

- [receipt-cat](https://github.com/chasebuilds/receipt-cat): bank and card transaction categorizer without an LLM
- [ledger-recon](https://github.com/chasebuilds/ledger-recon): bank statement vs ledger reconciliation
- [nacha-lint](https://github.com/chasebuilds/nacha-lint): ACH file validator

## License

MIT, see [LICENSE](LICENSE).
