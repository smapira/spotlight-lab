"""Strategy-to-query compiler (T1+T3-01, architecture D4/D12).

Structured strategy JSON is the only path to Spotlight expressions: the
agent (or probe definitions) may not concatenate shell strings. The
compiler enforces a versioned schema, an allow-list of attributes,
validated boolean shape (balanced parens, no empty clauses), budget
limits, and literal escaping so special characters pass through
correctly.

Schema v1 (frozen, see ``configs/strategy-schema-v1.json`` + T4 addendum
``configs/strategy-schema-v1-t4-addendum.json``):

- required: ``schema_version`` (==1), ``source`` (non-empty list of
  ``filename/body/metadata/dir``), ``extractor`` (``tokens/tfidf``),
  ``max_terms`` (1..32), ``fields`` (non-empty allow-listed attributes),
  ``operator`` (``AND/OR``), ``max_queries`` (1..8).
- optional: ``match`` (``exact/substring/prefix/suffix/raw``,
  default ``substring``), ``modifiers`` (``""/c/d/cd``,
  default ``cd``), ``rewriter`` (``none/prf/q2d-distill/q2d-naive``,
  default ``none``), ``rewriter_params`` (per-rewriter dict, default ``{}``).
  Strategies without them migrate to defaults, so
  pre-extension v1 strategies re-run unchanged (T3-01 migration test +
  T4-01 hash-stability test).
- ignored: ``_``-prefixed keys (e.g. ``_note`` comments).
- rejected: any other unknown key, unknown attribute, out-of-syntax
  shape, budget excess, or unescaped raw injection — always before
  execution. The agent never shells out directly; only compiler output
  reaches the adapter.

Rewriters (T4-01, architecture D18/D19): ``none`` is the identity (single
round-trip, T1–T3 behavior byte-identical). ``prf`` adds a feedback round
over accessible documents (RM3-inspired term scoring, claimed as inspired
only — never as exact RM3 equivalence). ``q2d-distill`` / ``q2d-naive``
append pseudo-document-derived terms with / without term distillation.
Rewriting executes in the optimizer (see ``rewriters.py``); the compiler
only validates the ``rewriter``/``rewriter_params`` declaration and
compiles the final term list it is given.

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

# T4-01 rewriter declarations (architecture D18). ``none`` is the identity
# (T1–T3 single-round behavior). ``prf`` = PRF-inspired feedback expansion
# over accessible documents (RM3-inspired scoring only, never claimed as
# exact RM3 equivalence). ``q2d-distill`` / ``q2d-naive`` = query2doc-inspired
# pseudo-document expansion with / without term distillation.
ALLOWED_REWRITERS = ("none", "prf", "q2d-distill", "q2d-naive")
DEFAULT_REWRITER = "none"
# Per-rewriter validated params (architecture D18). ``feedback_docs`` bounds
# the initial-round accessible documents used for PRF scoring;
# ``expansion_terms`` bounds appended terms for prf and q2d-* alike.
REWRITER_PARAM_SPECS = {
    "none": {},
    "prf": {"feedback_docs": (1, 8, 3), "expansion_terms": (1, 8, 3)},
    "q2d-distill": {"expansion_terms": (1, 8, 3)},
    "q2d-naive": {"expansion_terms": (1, 8, 3)},
}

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
OPTIONAL_STRATEGY_KEYS = ("match", "modifiers", "rewriter", "rewriter_params")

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
            "rewriter": {"type": "str", "allowed": list(ALLOWED_REWRITERS), "default": DEFAULT_REWRITER},
            "rewriter_params": {"type": "dict", "default": {},
                                  "note": "per-rewriter keys validated by normalize_rewriter_params (see T4 addendum)"},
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


def normalize_rewriter_params(rewriter: str, params) -> dict:
    """Validate per-rewriter params; return the default-filled form.

    ``params`` must be a dict (default ``{}``). Unknown sub-keys, wrong
    types, and out-of-range values are rejected. ``rewriter == "none"``
    must carry no params (a non-empty dict would silently do nothing).
    Specs live in :data:`REWRITER_PARAM_SPECS` as
    ``{key: (minimum, maximum, default)}``.
    """
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise CompileError(
            f"rewriter_params は dict である必要があります: {params!r}"
        )
    if rewriter not in REWRITER_PARAM_SPECS:
        raise CompileError(f"rewriter が不正です: {rewriter!r}")
    spec = REWRITER_PARAM_SPECS[rewriter]
    for key in params:
        if key not in spec:
            raise CompileError(
                f"rewriter {rewriter!r} に未知の param は拒否します: {key!r} "
                f"(allowed: {sorted(spec) if spec else 'none'})")
    normalized: dict = {}
    for key, (minimum, maximum, default) in spec.items():
        value = params.get(key, default)
        if (not isinstance(value, int) or isinstance(value, bool)
                or not minimum <= value <= maximum):
            raise CompileError(
                f"rewriter_params[{key!r}] が範囲外です: {value!r} "
                f"({minimum}..{maximum})"
            )
        normalized[key] = value
    return normalized


def _is_default_rewriter(normalized: dict) -> bool:
    return (normalized.get("rewriter", DEFAULT_REWRITER) == DEFAULT_REWRITER
            and not normalized.get("rewriter_params"))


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
    rewriter = strategy.get("rewriter", DEFAULT_REWRITER)
    if rewriter not in ALLOWED_REWRITERS:
        raise CompileError(f"rewriter が不正です: {rewriter!r}")
    rewriter_params = normalize_rewriter_params(
        rewriter, strategy.get("rewriter_params", {}))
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
        "rewriter": rewriter,
        "rewriter_params": rewriter_params,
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
    """Stable hash of the normalized strategy (ledger dedup key).

    T4-01 stability rule: a default rewriter (``none`` with empty params)
    is the identity, so it is stripped from the hash input — pre-extension
    v1 strategies keep their T1–T3 hashes byte-identical, and an explicit
    ``rewriter: none`` hashes the same as an omitted one. Non-default
    rewriters are included, so distinct expansion behaviors never collide.
    """
    normalized = validate_strategy(strategy)
    if _is_default_rewriter(normalized):
        normalized = {k: v for k, v in normalized.items()
                      if k not in ("rewriter", "rewriter_params")}
    canonical = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
