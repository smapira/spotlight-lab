"""Minimal strategy-to-query compiler (T1, architecture D4).

Structured strategy JSON is the only path to Spotlight expressions: the
agent (or probe definitions) may not concatenate shell strings. The
compiler enforces an allow-list of attributes, validates boolean shape
(balanced parens, no empty clauses), and escapes literals so special
characters pass through correctly.

The allow-list below is provisional (archive documentation based) until
the T1-02 attribute probe confirms availability on the real machine;
see ``documents/plans/implementation-plan.md`` T1-02.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json

SCHEMA_VERSION = 1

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

MAX_TERMS_LIMIT = 32
MAX_QUERIES_LIMIT = 8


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


def validate_strategy(strategy: dict) -> dict:
    """Validate a strategy JSON object; return its normalized form."""
    if not isinstance(strategy, dict):
        raise CompileError("strategy は JSON object である必要があります。")
    if strategy.get("schema_version") != SCHEMA_VERSION:
        raise CompileError(
            f"schema_version は {SCHEMA_VERSION} のみ対応します: "
            f"{strategy.get('schema_version')!r}"
        )
    source = strategy.get("source")
    if not isinstance(source, list) or not source or any(
        s not in ALLOWED_SOURCES for s in source
    ):
        raise CompileError(f"source が不正です: {source!r}")
    if strategy.get("extractor") not in ALLOWED_EXTRACTORS:
        raise CompileError(f"extractor が不正です: {strategy.get('extractor')!r}")
    max_terms = strategy.get("max_terms")
    if not isinstance(max_terms, int) or not 1 <= max_terms <= MAX_TERMS_LIMIT:
        raise CompileError(f"max_terms が範囲外です: {max_terms!r}")
    fields = strategy.get("fields")
    if not isinstance(fields, list) or not fields:
        raise CompileError("fields は 1 件以上の属性が必要です。")
    for name in fields:
        _require_attribute(name)
    if strategy.get("operator") not in ALLOWED_OPERATORS:
        raise CompileError(f"operator が不正です: {strategy.get('operator')!r}")
    max_queries = strategy.get("max_queries")
    if not isinstance(max_queries, int) or not 1 <= max_queries <= MAX_QUERIES_LIMIT:
        raise CompileError(f"max_queries が範囲外です: {max_queries!r}")
    return {
        "schema_version": SCHEMA_VERSION,
        "source": list(source),
        "extractor": strategy["extractor"],
        "max_terms": max_terms,
        "fields": list(fields),
        "operator": strategy["operator"],
        "max_queries": max_queries,
    }


def compile_strategy(strategy: dict, terms: list[str]) -> list[str]:
    """Compile a validated strategy + extracted terms to query strings."""
    normalized = validate_strategy(strategy)
    cleaned = [t for t in (t.strip() if isinstance(t, str) else "" for t in terms) if t]
    if not cleaned:
        raise CompileError("検索語が空のため拒否します。")
    use = cleaned[: normalized["max_terms"]]
    term_clauses = []
    for term in use:
        per_field = [predicate(f, term) for f in normalized["fields"]]
        term_clauses.append(boolean("OR", per_field) if len(per_field) > 1 else per_field[0])
    query = boolean(normalized["operator"], term_clauses)
    return [query][: normalized["max_queries"]]


def strategy_hash(strategy: dict) -> str:
    """Stable hash of the normalized strategy (ledger dedup key)."""
    normalized = validate_strategy(strategy)
    canonical = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
