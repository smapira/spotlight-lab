"""Strategy-to-query compiler (T1+T3-01, architecture D4/D12).

Structured strategy JSON is the only path to Spotlight expressions: the
agent (or probe definitions) may not concatenate shell strings. The
compiler enforces a versioned schema, an allow-list of attributes,
validated boolean shape (balanced parens, no empty clauses), budget
limits, and literal escaping so special characters pass through
correctly.

Schema v1 (frozen, see ``configs/strategy-schema-v1.json``):

- required: ``schema_version`` (==1), ``source`` (non-empty list of
  ``filename/body/metadata/dir``), ``extractor`` (``tokens/tfidf``),
  ``max_terms`` (1..32), ``fields`` (non-empty allow-listed attributes),
  ``operator`` (``AND/OR``), ``max_queries`` (1..8).
- optional: ``match`` (``exact/substring/prefix/suffix/raw``,
  default ``substring``), ``modifiers`` (``""/c/d/cd``,
  default ``cd``). Strategies without them migrate to defaults, so
  pre-extension v1 strategies re-run unchanged (T3-01 migration test).
- ignored: ``_``-prefixed keys (e.g. ``_note`` comments).
- rejected: any other unknown key, unknown attribute, out-of-syntax
  shape, budget excess, or unescaped raw injection — always before
  execution. The agent never shells out directly; only compiler output
  reaches the adapter.

The allow-list is provisional (archive documentation based) until the
T1-02 attribute probe confirms availability on the real machine; see
``documents/plans/implementation-plan.md`` T1-02. T3-01 formalizes the
validation without changing the T1 golden outputs (defaults preserve
them).

Standard library only.
"""

from __future__ import annotations

import hashlib
import json

SCHEMA_VERSION = 1
CURRENT_SCHEMA_VERSION = 1
MIN_SUPPORTED_SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = (1,)

# Provisional allow-list. Final confirmation comes from the T1-02 probe
# on the real machine; unknown/typo attributes are rejected here.
ALLOWED_ATTRIBUTES = (
    "kMDItemFSName",
    "kMDItemDisplayName",
    "kMDItemTextContent",
    "kMDItemTitle",
    "kMDItemKeywords",
    "kMDItemKind",
    "kMDItemContentType",
    "kMDItemContentTypeTree",
)

ALLOWED_MODIFIERS = ("", "c", "d", "cd")
ALLOWED_OPERATORS = ("AND", "OR")
ALLOWED_EXTRACTORS = ("tokens", "tfidf")
ALLOWED_SOURCES = ("filename", "body", "metadata", "dir")
ALLOWED_MATCHES = ("exact", "substring", "prefix", "suffix", "raw")

DEFAULT_MATCH = "substring"
DEFAULT_MODIFIERS = "cd"

REQUIRED_STRATEGY_KEYS = (
    "schema_version",
    "source",
    "extractor",
    "max_terms",
    "fields",
    "operator",
    "max_queries",
)
OPTIONAL_STRATEGY_KEYS = ("match", "modifiers")

MAX_TERMS_LIMIT = 32
MAX_QUERIES_LIMIT = 8


def describe_schema() -> dict:
    """Return the frozen v1 strategy schema description (JSON-serializable)."""
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "supported_versions": list(SUPPORTED_SCHEMA_VERSIONS),
        "required": {
            "schema_version": {"type": "int", "allowed": list(SUPPORTED_SCHEMA_VERSIONS)},
            "source": {"type": "list[str]", "min_items": 1, "allowed": list(ALLOWED_SOURCES)},
            "extractor": {"type": "str", "allowed": list(ALLOWED_EXTRACTORS)},
            "max_terms": {"type": "int", "minimum": 1, "maximum": MAX_TERMS_LIMIT},
            "fields": {"type": "list[str]", "min_items": 1, "allowed": list(ALLOWED_ATTRIBUTES)},
            "operator": {"type": "str", "allowed": list(ALLOWED_OPERATORS)},
            "max_queries": {"type": "int", "minimum": 1, "maximum": MAX_QUERIES_LIMIT},
        },
        "optional": {
            "match": {"type": "str", "allowed": list(ALLOWED_MATCHES), "default": DEFAULT_MATCH},
            "modifiers": {"type": "str", "allowed": list(ALLOWED_MODIFIERS), "default": DEFAULT_MODIFIERS},
        },
        "ignored": {"pattern": "^_.*", "note": "underscore-prefixed keys (e.g. _note) are comments"},
        "budgets": {
            "note": "campaign budgets (max_queries_per_topic etc.) are enforced via validate_strategy(..., budgets=...); strategy values above them are rejected as budget-exceeded before execution",
        },
    }


class CompileError(ValueError):
    """Raised when a strategy or expression is rejected before execution."""


def escape_literal(value: str) -> str:
    """Escape a literal for use inside a double-quoted Spotlight string."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _require_attribute(field: str) -> str:
    if field not in ALLOWED_ATTRIBUTES:
        raise CompileError(
            f"未知または未許可の属性は拒否します: {field!r} "
            f"(allow-list: {', '.join(ALLOWED_ATTRIBUTES)})"
        )
    return field


def predicate(
    field: str,
    value: str,
    *,
    match: str = "substring",
    modifiers: str = "cd",
) -> str:
    """Build one ``<attr> == "<pattern>"[modifiers]`` predicate.

    ``match`` is one of ``exact`` / ``substring`` / ``prefix`` / ``suffix`` /
    ``raw``. ``raw`` passes through caller-supplied wildcards (``*``/``?``)
    after validating that at least one non-wildcard character is present;
    the other modes reject ``*``/``?``/quotes confusion by escaping the
    value and adding the wildcards themselves.
    """
    _require_attribute(field)
    if modifiers not in ALLOWED_MODIFIERS:
        raise CompileError(f"未知の修飾子は拒否します: {modifiers!r}")
    if not value:
        raise CompileError("空の検索値は拒否します (空節の禁止)。")
    suffix = modifiers
    if match == "raw":
        if not any(ch not in "*?" for ch in value):
            raise CompileError("wildcard のみの raw 値は拒否します (空節相当)。")
        if '"' in value or "\\" in value:
            raise CompileError("raw 値に引用符・バックスラッシュは使えません。")
        pattern = value
    elif match in ("exact", "substring", "prefix", "suffix"):
        escaped = escape_literal(value)
        if match == "exact":
            pattern = escaped
        elif match == "substring":
            pattern = f"*{escaped}*"
        elif match == "prefix":
            pattern = f"{escaped}*"
        else:
            pattern = f"*{escaped}"
    else:
        raise CompileError(f"未知の match 指定は拒否します: {match!r}")
    return f'{field} == "{pattern}"{suffix}'


def _join(op: str, clauses: list[str]) -> str:
    token = "||" if op == "OR" else "&&"
    if len(clauses) == 1:
        return clauses[0]
    return "(" + f" {token} ".join(clauses) + ")"


def boolean(op: str, clauses: list[str]) -> str:
    """Combine validated predicate/group strings with AND/OR.

    Raw strings are re-validated for balance and emptiness so naive
    concatenation can never smuggle an empty clause or broken parens.
    """
    if op not in ALLOWED_OPERATORS:
        raise CompileError(f"未知の演算子は拒否します: {op!r}")
    if not clauses:
        raise CompileError("空の節リストは拒否します。")
    cleaned = []
    for clause in clauses:
        if not clause or not clause.strip():
            raise CompileError("空節は拒否します。")
        validate_expression(clause)
        cleaned.append(clause.strip())
    return _join(op, cleaned)


def validate_expression(expr: str) -> str:
    """Reject unbalanced parens/quotes and empty groups before execution."""
    if not expr or not expr.strip():
        raise CompileError("空の式は拒否します。")
    text = expr.strip()
    depth = 0
    in_quote = False
    escaped = False
    for ch in text:
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = False
            continue
        if ch == '"':
            in_quote = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise CompileError(f"括弧不整合のため拒否します: {expr!r}")
    if in_quote:
        raise CompileError(f"引用符不整合のため拒否します: {expr!r}")
    if depth != 0:
        raise CompileError(f"括弧不整合のため拒否します: {expr!r}")
    compact = "".join(text.split())
    if "()" in compact:
        raise CompileError(f"空の括弧節のため拒否します: {expr!r}")
    return text


def compile_group(node: dict) -> str:
    """Compile a nested boolean tree.

    ``{"op": "AND"|"OR", "clauses": [predicate-dict | group-dict]}``
    where a predicate-dict is ``{"field": ..., "value": ...}`` with
    optional ``match``/``modifiers`` keys.
    """
    if not isinstance(node, dict) or "op" not in node or "clauses" not in node:
        raise CompileError("group は {'op', 'clauses'} の dict である必要があります。")
    op = node["op"]
    clauses = node["clauses"]
    if not isinstance(clauses, list) or not clauses:
        raise CompileError("空節は拒否します。")
    compiled = []
    for clause in clauses:
        if not isinstance(clause, dict):
            raise CompileError(f"節は dict である必要があります: {clause!r}")
        if "op" in clause:
            compiled.append(compile_group(clause))
        elif "field" in clause and "value" in clause:
            compiled.append(
                predicate(
                    clause["field"],
                    clause["value"],
                    match=clause.get("match", "substring"),
                    modifiers=clause.get("modifiers", "cd"),
                )
            )
        else:
            raise CompileError(f"不正な節のため拒否します: {clause!r}")
    return boolean(op, compiled)


def _dedup_preserve_order(values: list) -> list:
    seen: set = set()
    out: list = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def migrate_strategy(strategy: dict) -> dict:
    """Migrate any supported schema version to the current normalized form.

    v1 strategies without the optional ``match``/``modifiers`` keys migrate
    to defaults, so pre-extension v1 strategies (e.g.
    ``strategies/baseline-a.json``) re-run unchanged. Unknown future
    versions and missing versions are rejected with a migration message
    (never silently reinterpreted).
    """
    if not isinstance(strategy, dict):
        raise CompileError("strategy は JSON object である必要があります。")
    version = strategy.get("schema_version")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise CompileError(
            f"schema_version {version!r} は未対応です "
            f"(対応: {list(SUPPORTED_SCHEMA_VERSIONS)}; "
            f"current={CURRENT_SCHEMA_VERSION})。"
            "旧版は migrate_strategy 経路でのみ再実行できます。"
        )
    return validate_strategy(strategy)


def check_budgets(normalized: dict, budgets: dict | None) -> None:
    """Reject a normalized strategy that exceeds campaign budgets.

    ``budgets`` may carry ``max_queries_per_topic`` (per-topic query
    budget from the frozen campaign manifest). Excess is a pre-execution
    ``budget-exceeded`` rejection whose reason survives into the ledger.
    """
    if not budgets:
        return
    limit = budgets.get("max_queries_per_topic")
    if limit is not None and normalized["max_queries"] > int(limit):
        raise CompileError(
            f"budget-exceeded: max_queries {normalized['max_queries']}>" 
            f"{int(limit)} (campaign max_queries_per_topic)"
        )
    term_limit = budgets.get("max_terms")
    if term_limit is not None and normalized["max_terms"] > int(term_limit):
        raise CompileError(
            f"budget-exceeded: max_terms {normalized['max_terms']}>" 
            f"{int(term_limit)}"
        )


def validate_strategy(strategy: dict, budgets: dict | None = None) -> dict:
    """Validate a strategy JSON object; return its normalized form.

    Normalization strips ``_``-prefixed comment keys, dedups ``source`` /
    ``fields`` preserving first occurrence, and fills optional ``match`` /
    ``modifiers`` defaults. Unknown non-``_`` keys, unknown attributes,
    out-of-range budgets, and wrong types are rejected. When ``budgets``
    is given, campaign budget excess is also rejected here (pre-execution).
    """
    if not isinstance(strategy, dict):
        raise CompileError("strategy は JSON object である必要があります。")
    if strategy.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        raise CompileError(
            f"schema_version は {list(SUPPORTED_SCHEMA_VERSIONS)} のみ対応します: "
            f"{strategy.get('schema_version')!r}"
        )
    known = set(REQUIRED_STRATEGY_KEYS) | set(OPTIONAL_STRATEGY_KEYS)
    for key in strategy:
        if key not in known and not key.startswith("_"):
            raise CompileError(
                f"未知の strategy キーは拒否します: {key!r} "
                "(unknown keys are rejected; use _-prefixed comments)"
            )
    for key in REQUIRED_STRATEGY_KEYS:
        if key not in strategy:
            raise CompileError(f"必須フィールドがありません: {key}")
    source = strategy.get("source")
    if (not isinstance(source, list) or not source
            or any(not isinstance(s, str) for s in source)
            or any(s not in ALLOWED_SOURCES for s in source)):
        raise CompileError(f"source が不正です: {source!r}")
    source_norm = _dedup_preserve_order(list(source))
    if strategy.get("extractor") not in ALLOWED_EXTRACTORS:
        raise CompileError(f"extractor が不正です: {strategy.get('extractor')!r}")
    max_terms = strategy.get("max_terms")
    if (not isinstance(max_terms, int) or isinstance(max_terms, bool)
            or not 1 <= max_terms <= MAX_TERMS_LIMIT):
        raise CompileError(
            f"max_terms が範囲外です: {max_terms!r} "
            f"(1..{MAX_TERMS_LIMIT})"
        )
    fields = strategy.get("fields")
    if (not isinstance(fields, list) or not fields
            or any(not isinstance(name, str) for name in fields)):
        raise CompileError("fields は 1 件以上の属性が必要です。")
    for name in fields:
        _require_attribute(name)
    fields_norm = _dedup_preserve_order(list(fields))
    if strategy.get("operator") not in ALLOWED_OPERATORS:
        raise CompileError(f"operator が不正です: {strategy.get('operator')!r}")
    max_queries = strategy.get("max_queries")
    if (not isinstance(max_queries, int) or isinstance(max_queries, bool)
            or not 1 <= max_queries <= MAX_QUERIES_LIMIT):
        raise CompileError(
            f"max_queries が範囲外です: {max_queries!r} "
            f"(1..{MAX_QUERIES_LIMIT})"
        )
    match = strategy.get("match", DEFAULT_MATCH)
    if match not in ALLOWED_MATCHES:
        raise CompileError(f"match が不正です: {match!r}")
    modifiers = strategy.get("modifiers", DEFAULT_MODIFIERS)
    if modifiers not in ALLOWED_MODIFIERS:
        raise CompileError(f"modifiers が不正です: {modifiers!r}")
    normalized = {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "source": source_norm,
        "extractor": strategy["extractor"],
        "max_terms": max_terms,
        "fields": fields_norm,
        "operator": strategy["operator"],
        "max_queries": max_queries,
        "match": match,
        "modifiers": modifiers,
    }
    check_budgets(normalized, budgets)
    return normalized


def compile_strategy(strategy: dict, terms: list[str], budgets: dict | None = None) -> list[str]:
    """Compile a validated strategy + extracted terms to query strings.

    Strategy-level ``match``/``modifiers`` (defaults ``substring``/``cd``)
    apply to every predicate, so pre-extension strategies compile to the
    same golden outputs as T1. ``budgets`` enforces campaign budget excess
    before any adapter call.
    """
    normalized = validate_strategy(strategy, budgets)
    cleaned = [t for t in (t.strip() if isinstance(t, str) else "" for t in terms) if t]
    if not cleaned:
        raise CompileError("検索語が空のため拒否します。")
    use = cleaned[: normalized["max_terms"]]
    term_clauses = []
    for term in use:
        per_field = [
            predicate(f, term, match=normalized["match"],
                      modifiers=normalized["modifiers"])
            for f in normalized["fields"]
        ]
        term_clauses.append(boolean("OR", per_field) if len(per_field) > 1 else per_field[0])
    query = boolean(normalized["operator"], term_clauses)
    return [query][: normalized["max_queries"]]


def strategy_hash(strategy: dict) -> str:
    """Stable hash of the normalized strategy (ledger dedup key)."""
    normalized = validate_strategy(strategy)
    canonical = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
