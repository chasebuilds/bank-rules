"""Rules file (TOML) loading and validation.

Layout::

    [settings]
    uncategorized_account = "Uncategorized"
    default_priority = 100

    [aliases]                      # normalized payee -> canonical payee
    "PXLFORGE" = "PIXELFORGE SOFTWARE"

    [csv]                          # optional column mapping for CSV input
    date = "Posted Date"

    [[rules]]
    id = "coffee"
    priority = 70                  # higher runs first; ties run in file order
    when = { all = [ { payee_contains = "BREWHAUS" }, { sign = "debit" } ] }
    then = { category = "6410 Meals: Coffee", class = "Admin" }

The rule version is a short SHA-256 of the rule's id, priority, enabled flag, ``when`` and
``then``. Renaming a rule's ``name`` or ``notes`` does not change its version.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from .conditions import Node, RuleError, describe, parse_condition
from .money import to_decimal
from .normalize import normalize_payee
from .splits import SplitLine

ACTION_KEYS = {"category", "class", "location", "tags", "rename", "transfer", "transfer_account",
               "review", "review_reason", "split"}
RULE_KEYS = {"id", "name", "notes", "priority", "enabled", "when", "then"}
SETTING_KEYS = {"uncategorized_account", "transfer_account", "default_priority"}


@dataclass(frozen=True)
class Actions:
    category: str = ""
    cls: str = ""
    location: str = ""
    tags: tuple[str, ...] = ()
    rename: str = ""
    transfer: bool = False
    transfer_account: str = ""
    review: bool = False
    review_reason: str = ""
    splits: tuple[SplitLine, ...] = ()

    def signature(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, default=str)

    @property
    def categorizes(self) -> bool:
        return bool(self.category or self.splits or self.transfer)

    def summary(self) -> str:
        parts = []
        if self.splits:
            parts.append("split " + " / ".join(
                f"{s.category} {_split_share(s)}" for s in self.splits))
        elif self.transfer:
            parts.append(f"transfer to {self.transfer_account or self.category or 'transfer clearing'}")
        elif self.category:
            parts.append(f"category {self.category}")
        if self.cls:
            parts.append(f"class {self.cls}")
        if self.location:
            parts.append(f"location {self.location}")
        if self.tags:
            parts.append("tags " + ",".join(self.tags))
        if self.rename:
            parts.append(f"rename to {self.rename}")
        if self.review:
            parts.append("flag for review")
        return "; ".join(parts)


def _split_share(s: SplitLine) -> str:
    if s.remainder:
        return "remainder"
    if s.percent is not None:
        return f"{s.percent}%"
    return f"{s.amount}"


@dataclass(frozen=True)
class Rule:
    id: str
    priority: int
    index: int
    when: Node
    then: Actions
    version: str
    name: str = ""
    enabled: bool = True

    @property
    def condition_text(self) -> str:
        return describe(self.when)


@dataclass
class Ruleset:
    rules: list[Rule]
    uncategorized_account: str = "Uncategorized"
    transfer_account: str = "Transfers in transit"
    aliases: dict[str, str] = field(default_factory=dict)
    csv: dict[str, Any] = field(default_factory=dict)
    source: str = ""

    def active(self) -> list[Rule]:
        """Enabled rules in evaluation order: higher priority first, then file order."""
        return sorted((r for r in self.rules if r.enabled), key=lambda r: (-r.priority, r.index))

    def get(self, rule_id: str) -> Rule:
        return next(r for r in self.rules if r.id == rule_id)

    @property
    def version(self) -> str:
        blob = json.dumps({
            "rules": [r.version for r in self.rules],
            "settings": [self.uncategorized_account, self.transfer_account],
            "aliases": sorted(self.aliases.items()),
        })
        return hashlib.sha256(blob.encode()).hexdigest()[:12]


def _canonical(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _canonical(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_canonical(v) for v in value]
    if isinstance(value, float | int) and not isinstance(value, bool):
        return str(to_decimal(value).normalize())
    if isinstance(value, date):
        return value.isoformat()
    return value


def rule_version(raw: dict[str, Any], priority: int) -> str:
    semantic = {"id": raw.get("id"), "priority": priority, "enabled": raw.get("enabled", True),
                "when": raw.get("when"), "then": raw.get("then")}
    blob = json.dumps(_canonical(semantic), sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def parse_actions(spec: Any) -> Actions:
    if not isinstance(spec, dict) or not spec:
        raise RuleError("'then' must be a non-empty table of actions")
    unknown = set(spec) - ACTION_KEYS
    if unknown:
        raise RuleError(f"unknown actions {sorted(unknown)} (use {', '.join(sorted(ACTION_KEYS))})")

    def text(key: str) -> str:
        val = spec.get(key, "")
        if not isinstance(val, str):
            raise RuleError(f"'{key}' must be a string")
        return val.strip()

    tags = spec.get("tags", [])
    if isinstance(tags, str):
        tags = [tags]
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise RuleError("'tags' must be a list of strings")
    for flag in ("transfer", "review"):
        if not isinstance(spec.get(flag, False), bool):
            raise RuleError(f"'{flag}' must be true or false")
    splits = _parse_splits(spec["split"]) if "split" in spec else ()
    actions = Actions(
        category=text("category"), cls=text("class"), location=text("location"), tags=tuple(tags),
        rename=text("rename"), transfer=spec.get("transfer", False),
        transfer_account=text("transfer_account"), review=spec.get("review", False),
        review_reason=text("review_reason"), splits=splits,
    )
    if actions.splits and actions.category:
        raise RuleError("use either 'category' or 'split', not both")
    if actions.splits and actions.transfer:
        raise RuleError("a transfer cannot be split")
    if actions.review_reason and not actions.review:
        actions = replace(actions, review=True)
    return actions


def _parse_splits(spec: Any) -> tuple[SplitLine, ...]:
    if not isinstance(spec, list) or len(spec) < 2:
        raise RuleError("'split' needs a list of at least two lines")
    lines = []
    for n, item in enumerate(spec, 1):
        if not isinstance(item, dict):
            raise RuleError(f"split line {n} must be a table")
        unknown = set(item) - {"category", "percent", "amount", "remainder", "class", "location", "memo"}
        if unknown:
            raise RuleError(f"split line {n}: unknown keys {sorted(unknown)}")
        cat = item.get("category")
        if not isinstance(cat, str) or not cat.strip():
            raise RuleError(f"split line {n} needs a category")
        kinds = [k for k in ("percent", "amount") if k in item] + (["remainder"] if item.get("remainder") else [])
        if len(kinds) != 1:
            raise RuleError(f"split line {n} needs exactly one of percent, amount or remainder = true")
        pct = amt = None
        try:
            if "percent" in item:
                pct = to_decimal(item["percent"])
                if not 0 < pct <= 100:
                    raise RuleError(f"split line {n}: percent must be above 0 and at most 100")
            if "amount" in item:
                amt = to_decimal(item["amount"])
                if amt <= 0 or amt != amt.quantize(Decimal("0.01")):
                    raise RuleError(f"split line {n}: amount must be positive whole cents")
        except ValueError as exc:
            if isinstance(exc, RuleError):
                raise
            raise RuleError(f"split line {n}: {exc}") from None
        lines.append(SplitLine(cat.strip(), pct, amt, bool(item.get("remainder")),
                               str(item.get("class", "")), str(item.get("location", "")),
                               str(item.get("memo", ""))))
    rems = sum(1 for s in lines if s.remainder)
    pct_total = sum((s.percent for s in lines if s.percent is not None), Decimal(0))
    if rems > 1:
        raise RuleError("only one split line can be the remainder")
    if rems == 0:
        if not any(s.percent is not None for s in lines):
            raise RuleError("fixed-amount splits need a remainder line")
        if pct_total != 100:
            raise RuleError(f"split percents add up to {pct_total}, not 100, and there is no remainder line")
    elif pct_total > 100:
        raise RuleError(f"split percents add up to {pct_total}, more than 100")
    return tuple(lines)


def parse_rules(data: dict[str, Any], source: str = "") -> Ruleset:
    errors: list[str] = []
    unknown_top = set(data) - {"settings", "aliases", "csv", "rules", "rule", "version", "title"}
    if unknown_top:
        errors.append(f"unknown top-level keys {sorted(unknown_top)}")
    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        settings = {}
        errors.append("[settings] must be a table")
    for key in set(settings) - SETTING_KEYS:
        errors.append(f"unknown setting '{key}'")
    default_priority = settings.get("default_priority", 100)
    raw_rules = data.get("rules", []) + data.get("rule", [])
    rules: list[Rule] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_rules):
        rid = str(raw.get("id", "")).strip() if isinstance(raw, dict) else ""
        where = f"rule {rid or '#' + str(index + 1)}"
        try:
            if not isinstance(raw, dict):
                raise RuleError("must be a table")
            if not rid:
                raise RuleError("needs an 'id'")
            if rid in seen:
                raise RuleError("duplicate id")
            seen.add(rid)
            unknown = set(raw) - RULE_KEYS
            if unknown:
                raise RuleError(f"unknown keys {sorted(unknown)}")
            priority = raw.get("priority", default_priority)
            if isinstance(priority, bool) or not isinstance(priority, int):
                raise RuleError("priority must be an integer")
            enabled = raw.get("enabled", True)
            if not isinstance(enabled, bool):
                raise RuleError("enabled must be true or false")
            rules.append(Rule(rid, priority, index, parse_condition(raw.get("when")),
                              parse_actions(raw.get("then")), rule_version(raw, priority),
                              str(raw.get("name", "")), enabled))
        except RuleError as exc:
            errors.append(f"{where}: {exc}")
    aliases_raw = data.get("aliases", {})
    if not isinstance(aliases_raw, dict) or not all(isinstance(v, str) for v in aliases_raw.values()):
        errors.append("[aliases] must map payee text to payee text")
        aliases_raw = {}
    if errors:
        raise RuleError("; ".join(errors))
    aliases = {normalize_payee(k): " ".join(v.upper().split()) for k, v in aliases_raw.items()}
    return Ruleset(rules, str(settings.get("uncategorized_account", "Uncategorized")),
                   str(settings.get("transfer_account", "Transfers in transit")), aliases,
                   dict(data.get("csv", {})), source)


def load_rules(path: str | Path) -> Ruleset:
    p = Path(path)
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise RuleError(f"{p}: not valid TOML: {exc}") from None
    return parse_rules(data, str(p))


def loads_rules(text: str) -> Ruleset:
    try:
        return parse_rules(tomllib.loads(text))
    except tomllib.TOMLDecodeError as exc:
        raise RuleError(f"not valid TOML: {exc}") from None
