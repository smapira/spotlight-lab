"""Small deterministic Robust04 smoke matrix (not the full-search target).

The design uses a one-factor-at-a-time sweep around the prior dev candidate,
then adds complete pairwise coverage for extractor × max_terms,
match × modifiers, and extractor × operator. It deliberately does not claim
coverage of the full Cartesian product.
"""

from __future__ import annotations

from itertools import combinations

from . import compiler

DESIGN_ID = "robust04-99-row-smoke-v1"

_USABLE_SOURCES = ("filename", "body", "dir")
_MAX_TERMS = tuple(range(1, compiler.MAX_TERMS_LIMIT + 1))
_FIELD_CHOICES = tuple(
    [[field] for field in compiler.ALLOWED_ATTRIBUTES]
    + [["kMDItemFSName", "kMDItemTextContent"]]
)

ANCHOR = {
    "schema_version": 1,
    "source": ["filename", "body"],
    "extractor": "tfidf",
    "max_terms": 3,
    "fields": ["kMDItemFSName", "kMDItemTextContent"],
    "operator": "OR",
    "max_queries": 1,
    "match": "substring",
    "modifiers": "cd",
    "rewriter": "none",
    "rewriter_params": {},
}


def full_cartesian_counts() -> dict:
    """Return parameter-space sizes without enumerating strategy records."""
    all_source_combinations = 2 ** len(compiler.ALLOWED_SOURCES) - 1
    all_field_combinations = 2 ** len(compiler.ALLOWED_ATTRIBUTES) - 1
    usable_source_combinations = 2 ** len(_USABLE_SOURCES) - 1
    meaningful_field_choices = len(_FIELD_CHOICES)
    return {
        "usable_design_product": (
            usable_source_combinations
            * len(compiler.ALLOWED_EXTRACTORS)
            * len(_MAX_TERMS)
            * meaningful_field_choices
            * len(compiler.ALLOWED_OPERATORS)
            * len(compiler.ALLOWED_MATCHES)
            * len(compiler.ALLOWED_MODIFIERS)
        ),
        "schema_values_product": (
            all_source_combinations
            * len(compiler.ALLOWED_EXTRACTORS)
            * len(_MAX_TERMS)
            * all_field_combinations
            * len(compiler.ALLOWED_OPERATORS)
            * len(compiler.ALLOWED_MATCHES)
            * len(compiler.ALLOWED_MODIFIERS)
        ),
        "usable_source_combinations": usable_source_combinations,
        "schema_source_combinations": all_source_combinations,
        "meaningful_field_choices": meaningful_field_choices,
        "schema_field_combinations": all_field_combinations,
    }


def build_search_matrix() -> list[dict]:
    """Build the fixed axial + selected-pairwise matrix in deterministic order."""
    source_choices = [
        list(combo)
        for size in range(1, len(_USABLE_SOURCES) + 1)
        for combo in combinations(_USABLE_SOURCES, size)
    ]
    dimensions = (
        ("source", source_choices),
        ("extractor", list(compiler.ALLOWED_EXTRACTORS)),
        ("max_terms", list(_MAX_TERMS)),
        ("fields", [list(fields) for fields in _FIELD_CHOICES]),
        ("operator", list(compiler.ALLOWED_OPERATORS)),
        ("match", list(compiler.ALLOWED_MATCHES)),
        ("modifiers", list(compiler.ALLOWED_MODIFIERS)),
    )
    matrix: list[dict] = []
    seen: set[str] = set()

    def add(**overrides):
        strategy = compiler.validate_strategy({**ANCHOR, **overrides})
        digest = compiler.strategy_hash(strategy)
        if digest not in seen:
            seen.add(digest)
            matrix.append(strategy)

    # One-factor-at-a-time coverage around the previous best strategy.
    for dimension, values in dimensions:
        for value in values:
            add(**{dimension: value})

    # Complete pairwise combinations for three prioritized interactions.
    for extractor in compiler.ALLOWED_EXTRACTORS:
        for max_terms in _MAX_TERMS:
            add(extractor=extractor, max_terms=max_terms)
    for match in compiler.ALLOWED_MATCHES:
        for modifiers in compiler.ALLOWED_MODIFIERS:
            add(match=match, modifiers=modifiers)
    for extractor in compiler.ALLOWED_EXTRACTORS:
        for operator in compiler.ALLOWED_OPERATORS:
            add(extractor=extractor, operator=operator)

    return matrix


def design_summary() -> dict:
    """Return aggregate-only coverage and residual-space metadata."""
    counts = full_cartesian_counts()
    return {
        "design": DESIGN_ID,
        "smoke_fixture_only": True,
        "completion_target": False,
        **counts,
        "matrix_candidates": len(build_search_matrix()),
        "axis_dimensions": [
            "source", "extractor", "max_terms", "fields",
            "operator", "match", "modifiers",
        ],
        "complete_pairwise_dimensions": [
            ["extractor", "max_terms"],
            ["match", "modifiers"],
            ["extractor", "operator"],
        ],
        "fixed_dimensions": {
            "max_queries": 1,
            "rewriter": "none",
            "rewriter_params": {},
        },
        "excluded_source_values": {
            "metadata": (
                "feature extraction currently emits no metadata terms; "
                "metadata-only strategies are inapplicable and combinations "
                "containing metadata are no-op aliases"
            ),
        },
        "residual": (
            "No pairwise coverage for source × field, source × extractor, "
            "source × operator, source × match/modifiers, or the remaining "
            "dimension pairs; non-selected pairs and higher-order interactions "
            "remain untested. The schema-wide Cartesian product additionally "
            "includes unsupported source/field combinations and fixed "
            "max_queries/rewriter dimensions."
        ),
    }
