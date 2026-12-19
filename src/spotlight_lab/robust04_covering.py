"""Deterministic baseline-anchored covering design for Robust04 dev (issue #7).

The design advances issue #7 with an explicit, honest subset of the frozen
compiler-supported non-LLM strategy product (6,345,216,000 strategies). It is
not the full Cartesian product and never claims to be. Three ordered stages
are combined with canonical deduplication:

1. Anchors: the predeclared baseline strategy A and the historical dev best
   strategy (``c92eaa140905bc25``).
2. Single-factor (OAT) sweeps around both anchors over every compiler-supported
   non-LLM value: all 15 source subsets, both extractors, ``max_terms`` 1..32,
   all 255 nonempty field subsets, both operators, ``max_queries`` 1..8, all
   five match modes, all four modifiers, and all 81 local non-LLM rewriter
   arms/parameter combinations.
3. Complete pairwise coverage over all 36 dimension pairs. Every dimension
   uses its full compiler domain except ``fields``, whose declared pairwise
   domain is the eight single allowed attributes plus the current two-field
   combination (nine meaningful field choices). The remaining 246 field
   subsets participate in single-factor coverage but are not crossed pairwise.

The pairwise stage is deterministic: a full ``max_terms x rewriter`` grid
(32 x 81 = 2,592 rows) is filled for the other seven axes from SHA-256 of the
stable design identity plus cell coordinates, then deterministic greedy repair
rows close every remaining missing level pair. No private corpus, qrels,
labels, document IDs, terms, queries, or retrieval outputs are accessed here;
the module only manipulates public schema values and aggregate counts.

Higher-order (three-or-more-factor) interactions not represented by these
stages remain explicitly untested; see :func:`design_summary`.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from functools import lru_cache

from . import compiler

DESIGN_ID = "robust04-covering-dev-v1"
RAW_CARTESIAN_STRATEGIES = 6_345_216_000
CAMPAIGN_MAX_QUERIES_PER_TOPIC = 8
DEV_INPUTS = 80

BASELINE_STRATEGY_HASH = "1ac6283b1b5179b1"
PRIOR_DEV_BEST_STRATEGY_HASH = "c92eaa140905bc25"

# Exact expected result counts of the frozen design.
EXPECTED_STRATEGY_COUNT = 3_531
PAIRWISE_GRID_ROWS = 2_592
PAIRWISE_REPAIR_ROWS = 147
PAIRWISE_ROWS = 2_739
OAT_PER_ANCHOR = 396
ANCHOR_ROWS = 2

AXIS_NAMES = (
    "source", "extractor", "max_terms", "fields", "operator",
    "max_queries", "match", "modifiers", "rewriter",
)

# Historical observation from the stopped full-cartesian run (research report
# section 3.9): exact-query cache entries grew at ~36.3 rows/s in a 31-second
# interval. It is a reference for a conservative upper-bound estimate only.
PRIOR_OBSERVED_CACHE_ENTRIES_PER_S = 36.3

MEANINGFUL_FIELD_CHOICES = 9

BASELINE_ANCHOR = {
    "schema_version": 1,
    "source": ["filename"],
    "extractor": "tokens",
    "max_terms": 3,
    "fields": ["kMDItemFSName"],
    "operator": "OR",
    "max_queries": 1,
    "match": compiler.DEFAULT_MATCH,
    "modifiers": compiler.DEFAULT_MODIFIERS,
    "rewriter": "none",
    "rewriter_params": {},
}

PRIOR_DEV_BEST_ANCHOR = {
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


def _rewriter_domain() -> tuple[tuple[str, tuple[tuple[str, int], ...]], ...]:
    """Return all 81 local non-LLM rewriter arms in frozen campaign order."""
    arms: list[tuple[str, tuple[tuple[str, int], ...]]] = [("none", ())]
    arms.extend(
        ("prf", (("feedback_docs", feedback_docs),
                 ("expansion_terms", expansion_terms)))
        for feedback_docs, expansion_terms in itertools.product(range(1, 9), repeat=2)
    )
    for arm in ("q2d-distill", "q2d-naive"):
        arms.extend((arm, (("expansion_terms", amount),)) for amount in range(1, 9))
    return tuple(arms)


@lru_cache(maxsize=1)
def _full_domains() -> dict[str, tuple]:
    sources = tuple(
        tuple(values)
        for size in range(1, len(compiler.ALLOWED_SOURCES) + 1)
        for values in itertools.combinations(compiler.ALLOWED_SOURCES, size)
    )
    fields = tuple(
        tuple(values)
        for size in range(1, len(compiler.ALLOWED_ATTRIBUTES) + 1)
        for values in itertools.combinations(compiler.ALLOWED_ATTRIBUTES, size)
    )
    return {
        "source": sources,
        "extractor": tuple(compiler.ALLOWED_EXTRACTORS),
        "max_terms": tuple(range(1, compiler.MAX_TERMS_LIMIT + 1)),
        "fields": fields,
        "operator": tuple(compiler.ALLOWED_OPERATORS),
        "max_queries": tuple(range(1, compiler.MAX_QUERIES_LIMIT + 1)),
        "match": tuple(compiler.ALLOWED_MATCHES),
        "modifiers": tuple(compiler.ALLOWED_MODIFIERS),
        "rewriter": _rewriter_domain(),
    }


@lru_cache(maxsize=1)
def _meaningful_field_choices() -> tuple[tuple[str, ...], ...]:
    return tuple((field,) for field in compiler.ALLOWED_ATTRIBUTES) + (
        ("kMDItemFSName", "kMDItemTextContent"),
    )


@lru_cache(maxsize=1)
def _pairwise_domains() -> dict[str, tuple]:
    full = _full_domains()
    return {**full, "fields": _meaningful_field_choices()}


def _campaign_budgets() -> dict:
    return {"max_queries_per_topic": CAMPAIGN_MAX_QUERIES_PER_TOPIC}


def anchors() -> list[tuple[str, dict]]:
    """Return fresh copies of the two declared anchor strategies."""
    baseline = compiler.validate_strategy(dict(BASELINE_ANCHOR), budgets=_campaign_budgets())
    prior_best = compiler.validate_strategy(
        dict(PRIOR_DEV_BEST_ANCHOR), budgets=_campaign_budgets()
    )
    return [("baseline-anchor", baseline), ("prior-dev-best-anchor", prior_best)]


def _raw_from_axis_values(values: dict) -> dict:
    rewriter, params = values["rewriter"]
    return {
        "schema_version": 1,
        "source": list(values["source"]),
        "extractor": values["extractor"],
        "max_terms": values["max_terms"],
        "fields": list(values["fields"]),
        "operator": values["operator"],
        "max_queries": values["max_queries"],
        "match": values["match"],
        "modifiers": values["modifiers"],
        "rewriter": rewriter,
        "rewriter_params": dict(params),
    }


def _canonical(strategy: dict) -> str:
    return json.dumps(strategy, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _validate(raw: dict) -> dict:
    return compiler.validate_strategy(raw, budgets=_campaign_budgets())


def single_factor_matrix(anchor: dict) -> list[dict]:
    """One-factor-at-a-time sweep around ``anchor`` over full schema domains."""
    anchor_norm = _validate(dict(anchor))
    strategies = [anchor_norm]
    seen = {_canonical(anchor_norm)}
    domains = _full_domains()
    for name in AXIS_NAMES:
        for value in domains[name]:
            candidate = dict(anchor_norm)
            if name == "rewriter":
                candidate["rewriter"] = value[0]
                candidate["rewriter_params"] = dict(value[1])
            elif name in ("source", "fields"):
                candidate[name] = list(value)
            else:
                candidate[name] = value
            normalized = _validate(candidate)
            key = _canonical(normalized)
            if key not in seen:
                seen.add(key)
                strategies.append(normalized)
    return strategies


def _missing_pairs(rows: list[dict[str, int]], domains: dict[str, tuple]) -> dict:
    pairs = list(itertools.combinations(AXIS_NAMES, 2))
    missing: dict[tuple[str, str], set[tuple[int, int]]] = {}
    for left, right in pairs:
        seen = {(row[left], row[right]) for row in rows}
        required = {
            (x, y)
            for x in range(len(domains[left]))
            for y in range(len(domains[right]))
        }
        absent = required - seen
        if absent:
            missing[(left, right)] = absent
    return missing


def _score_repair_row(row: dict[str, int], missing: dict, pairs) -> int:
    return sum(
        (row[left], row[right]) in missing[(left, right)]
        for left, right in pairs
        if (left, right) in missing
    )


def _greedy_row_for_seed(
    seed: tuple[str, str, int, int],
    domains: dict[str, tuple],
    missing: dict,
) -> dict[str, int]:
    left_seed, right_seed, left_value, right_value = seed
    row = {name: 0 for name in AXIS_NAMES}
    row[left_seed] = left_value
    row[right_seed] = right_value
    assigned = {left_seed, right_seed}
    remaining = [name for name in AXIS_NAMES if name not in assigned]
    remaining.sort(key=lambda name: (-len(domains[name]), AXIS_NAMES.index(name)))
    for name in remaining:
        best_value = 0
        best_gain = -1
        for value in range(len(domains[name])):
            gain = 0
            for previous in assigned:
                if AXIS_NAMES.index(name) < AXIS_NAMES.index(previous):
                    pair = (name, previous)
                    candidate = (value, row[previous])
                else:
                    pair = (previous, name)
                    candidate = (row[previous], value)
                if pair in missing and candidate in missing[pair]:
                    gain += 1
            if gain > best_gain:
                best_gain = gain
                best_value = value
        row[name] = best_value
        assigned.add(name)
    return row


@lru_cache(maxsize=1)
def _pairwise_index_rows() -> tuple[dict[str, int], ...]:
    """Return deterministic grid + greedy repair rows as level indices."""
    domains = _pairwise_domains()
    grid_rows: list[dict[str, int]] = []
    for max_terms_index in range(len(domains["max_terms"])):
        for rewriter_index in range(len(domains["rewriter"])):
            row: dict[str, int] = {}
            for name in AXIS_NAMES:
                if name == "max_terms":
                    row[name] = max_terms_index
                elif name == "rewriter":
                    row[name] = rewriter_index
                else:
                    token = (
                        f"{DESIGN_ID}:pairwise:{name}:"
                        f"{max_terms_index}:{rewriter_index}"
                    ).encode("ascii")
                    digest = hashlib.sha256(token).digest()
                    row[name] = int.from_bytes(digest[:8], "big") % len(domains[name])
            grid_rows.append(row)

    pairs = list(itertools.combinations(AXIS_NAMES, 2))
    missing = _missing_pairs(grid_rows, domains)
    repair_rows: list[dict[str, int]] = []
    while missing:
        seeds: list[tuple[str, str, int, int]] = []
        for left, right in sorted(missing):
            for left_value, right_value in sorted(missing[(left, right)]):
                seeds.append((left, right, left_value, right_value))
                break
            if len(seeds) >= 12:
                break
        best_row: dict[str, int] | None = None
        best_score = -1
        for seed in seeds:
            candidate = _greedy_row_for_seed(seed, domains, missing)
            score = _score_repair_row(candidate, missing, pairs)
            if score > best_score:
                best_row = candidate
                best_score = score
        if best_row is None or best_score <= 0:
            raise AssertionError("pairwise repair row did not cover a missing pair")
        repair_rows.append(best_row)
        for left, right in pairs:
            pair = (left, right)
            if pair not in missing:
                continue
            chosen = (best_row[left], best_row[right])
            if chosen in missing[pair]:
                missing[pair].discard(chosen)
                if not missing[pair]:
                    del missing[pair]

    if len(grid_rows) != PAIRWISE_GRID_ROWS:
        raise AssertionError("pairwise grid row count changed")
    if len(repair_rows) != PAIRWISE_REPAIR_ROWS:
        raise AssertionError(
            f"pairwise repair row count changed: {len(repair_rows)} != "
            f"{PAIRWISE_REPAIR_ROWS}"
        )
    if len(grid_rows) + len(repair_rows) != PAIRWISE_ROWS:
        raise AssertionError("pairwise row count changed")
    return tuple(grid_rows + repair_rows)


def pairwise_matrix() -> list[dict]:
    """Return the deterministic complete-pairwise matrix over pairwise domains."""
    domains = _pairwise_domains()
    matrix: list[dict] = []
    for row in _pairwise_index_rows():
        values = {name: domains[name][index] for name, index in row.items()}
        matrix.append(_validate(_raw_from_axis_values(values)))
    return matrix


def pairwise_coverage() -> dict:
    """Compute exact pair-coverage counts and assert completeness."""
    domains = _pairwise_domains()
    rows = _pairwise_index_rows()
    pairs = list(itertools.combinations(AXIS_NAMES, 2))
    total_required = 0
    total_covered = 0
    coverage: dict[str, dict[str, int]] = {}
    missing = 0
    for left, right in pairs:
        seen = {(row[left], row[right]) for row in rows}
        required = len(domains[left]) * len(domains[right])
        total_required += required
        total_covered += len(seen)
        missing += required - len(seen)
        coverage[f"{left} x {right}"] = {
            "required": required,
            "covered": len(seen),
        }
    if missing:
        raise AssertionError(f"pairwise coverage has {missing} missing level pairs")
    return {
        "dimension_pairs": len(pairs),
        "declared_axis_sizes": {
            name: len(_pairwise_domains()[name]) for name in AXIS_NAMES
        },
        "grid_rows": PAIRWISE_GRID_ROWS,
        "repair_rows": PAIRWISE_REPAIR_ROWS,
        "rows": PAIRWISE_ROWS,
        "required_level_pairs": total_required,
        "covered_level_pairs": total_covered,
        "missing_level_pairs": missing,
        "pairs": coverage,
    }


def _deduplicated_items() -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()

    def add(raw: dict, stage: str) -> None:
        normalized = _validate(raw)
        key = _canonical(normalized)
        if key in seen:
            return
        seen.add(key)
        ordinal = len(items)
        items.append({
            "ordinal": ordinal,
            "strategy_id": f"s{ordinal:010d}",
            "strategy": normalized,
            "stage": stage,
        })

    for label, strategy in anchors():
        add(strategy, "anchor")
    for strategy in single_factor_matrix(BASELINE_ANCHOR):
        add(strategy, "oat-baseline")
    for strategy in single_factor_matrix(PRIOR_DEV_BEST_ANCHOR):
        add(strategy, "oat-prior-best")
    for row in pairwise_matrix():
        add(row, "pairwise")
    return items


@lru_cache(maxsize=1)
def _cached_items() -> tuple[dict, ...]:
    items = _deduplicated_items()
    if len(items) != EXPECTED_STRATEGY_COUNT:
        raise AssertionError(
            f"covering design count changed: {len(items)} != {EXPECTED_STRATEGY_COUNT}"
        )
    if len({item["strategy_id"] for item in items}) != len(items):
        raise AssertionError("strategy IDs are not unique")
    if len({_canonical(item["strategy"]) for item in items}) != len(items):
        raise AssertionError("covering design contains duplicate canonical strategies")
    return tuple(items)


def build_design() -> list[dict]:
    """Return fresh ordered design entries with stable IDs and stage labels."""
    return [
        {
            "ordinal": item["ordinal"],
            "strategy_id": item["strategy_id"],
            "strategy": dict(item["strategy"]),
            "stage": item["stage"],
        }
        for item in _cached_items()
    ]


def design_sequence_hashes() -> list[str]:
    return [compiler.strategy_hash(item["strategy"]) for item in _cached_items()]


def design_fingerprint() -> str:
    payload = {
        "campaign": DESIGN_ID,
        "ordered_strategy_hashes": design_sequence_hashes(),
        "stages": [item["stage"] for item in _cached_items()],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def design_summary() -> dict:
    """Return aggregate-only design scope, counts, residuals, and cost bounds."""
    items = _cached_items()
    stage_counts: dict[str, int] = {}
    for item in items:
        stage_counts[item["stage"]] = stage_counts.get(item["stage"], 0) + 1
    baseline_hash = compiler.strategy_hash(anchors()[0][1])
    prior_best_hash = compiler.strategy_hash(anchors()[1][1])
    if baseline_hash != BASELINE_STRATEGY_HASH or prior_best_hash != PRIOR_DEV_BEST_STRATEGY_HASH:
        raise AssertionError("anchor strategy hashes changed")

    full_domains = _full_domains()
    full_sizes = {name: len(full_domains[name]) for name in AXIS_NAMES}
    full_product = 1
    for size in full_sizes.values():
        full_product *= size
    if full_product != RAW_CARTESIAN_STRATEGIES:
        raise AssertionError("compiler domain product changed")

    none_count = sum(1 for item in items if item["strategy"]["rewriter"] == "none")
    q2d_count = sum(
        1 for item in items
        if item["strategy"]["rewriter"] in ("q2d-distill", "q2d-naive")
    )
    prf_count = sum(1 for item in items if item["strategy"]["rewriter"] == "prf")
    worst_case_query_calls = DEV_INPUTS * (none_count + q2d_count + 2 * prf_count)
    estimate_hours = worst_case_query_calls / PRIOR_OBSERVED_CACHE_ENTRIES_PER_S / 3600.0

    pairwise = pairwise_coverage()
    return {
        "design": DESIGN_ID,
        "campaign": DESIGN_ID,
        "scope_note": (
            "Declared anchor + full-domain single-factor + complete declared "
            "pairwise covering design; this is a declared subset, not the full "
            "compiler Cartesian product."
        ),
        "dev_only": True,
        "llm": False,
        "full_cartesian_product": {
            "strategies": RAW_CARTESIAN_STRATEGIES,
            "axis_sizes": full_sizes,
            "invalid_under_budget_8": 0,
            "frozen_axes": list(AXIS_NAMES),
        },
        "anchors": {
            "baseline": {
                "label": "baseline-a",
                "strategy_hash": baseline_hash,
                "strategy": anchors()[0][1],
            },
            "prior_dev_best": {
                "label": "historical-dev-best",
                "strategy_hash": prior_best_hash,
                "strategy": anchors()[1][1],
            },
        },
        "stages": {
            "order": [
                "anchor", "oat-baseline", "oat-prior-best", "pairwise",
            ],
            "counts": stage_counts,
            "anchor_rows": ANCHOR_ROWS,
            "oat_per_anchor_including_anchor": OAT_PER_ANCHOR,
        },
        "strategy_count": len(items),
        "single_factor_coverage": {
            "base_axes": ["source", "extractor", "max_terms", "fields",
                          "operator", "max_queries", "match", "modifiers",
                          "rewriter"],
            "full_domain_sizes": full_sizes,
            "full_field_subsets": full_sizes["fields"],
            "all_schema_values_present": True,
            "note": (
                "Every compiler-supported non-LLM value appears in at least one "
                "strategy via OAT around both anchors; OAT is one-factor-at-a-time, "
                "not a full cross-product."
            ),
        },
        "pairwise_coverage": {
            "declared_pairwise_axis_sizes": pairwise["declared_axis_sizes"],
            "declared_meaningful_field_choices": [
                list(choice) for choice in _meaningful_field_choices()
            ],
            "dimension_pairs": pairwise["dimension_pairs"],
            "grid_rows": pairwise["grid_rows"],
            "repair_rows": pairwise["repair_rows"],
            "rows": pairwise["rows"],
            "required_level_pairs": pairwise["required_level_pairs"],
            "covered_level_pairs": pairwise["covered_level_pairs"],
            "missing_level_pairs": pairwise["missing_level_pairs"],
            "all_dimension_pairs_covered": pairwise["missing_level_pairs"] == 0,
            "pairs": pairwise["pairs"],
        },
        "fixed_dimensions": {
            "query_mode": "single (compiler default for non-thinkqe rewriters)",
            "campaign_budget_max_queries_per_topic": CAMPAIGN_MAX_QUERIES_PER_TOPIC,
            "execution_controls": {
                "K": 100,
                "max_search_workers": 4,
                "max_search_paths": 101,
                "query_timeout_s": 30,
            },
        },
        "residual_untested": {
            "full_cartesian_strategies_not_executed": RAW_CARTESIAN_STRATEGIES - len(items),
            "non_pairwise_field_subsets": full_sizes["fields"] - MEANINGFUL_FIELD_CHOICES,
            "non_pairwise_field_note": (
                "The 246 field subsets outside the declared nine pairwise choices "
                "are covered only by OAT around the two anchors, not crossed with "
                "other dimensions."
            ),
            "higher_order_interactions": (
                "All three-or-more-factor combinations not present in the anchor, "
                "OAT, or repair/pairwise rows remain untested; pairwise coverage "
                "does not imply higher-order coverage."
            ),
            "query_mode_term_chunks": (
                "Compiler-supported non-LLM query_mode=term-chunks for rewriter=none "
                "is outside the frozen nine-axis product and is not included."
            ),
            "thinkqe_and_llm": (
                "rewriter=thinkqe, local/remote reasoning providers, and any LLM "
                "expansion are excluded; this is a non-LLM design."
            ),
            "spotlight_ranking_weights": (
                "Spotlight internal ranking weights are not exposed and cannot be "
                "enumerated through the adapter."
            ),
            "full_equivalence_class_space": (
                "The prior read-only analysis estimated 62,166,962 exact/upper-bound "
                "classes for the full product; even that remains infeasible on one "
                "host at the observed rate."
            ),
        },
        "equivalence_notes": [
            "max_queries 1..8 compile to one query for non-thinkqe single query_mode; all eight values still appear in the design and are cached by exact query bytes.",
            "match raw and exact emit identical predicate bytes for generated alphanumeric/CJK terms; both values still appear in the design.",
            "metadata and flat-relpath dir sources can contribute no terms, so some source subsets are exact aliases or compile errors on the frozen dev layout; they are retained, not silently omitted.",
            "TF-IDF ranks extracted terms only; no term/field/ranking weight is passed to Spotlight.",
        ],
        "resource_estimate": {
            "dev_inputs": DEV_INPUTS,
            "strategy_input_evaluations": len(items) * DEV_INPUTS,
            "rewriter_counts": {"none": none_count, "prf": prf_count, "q2d": q2d_count},
            "worst_case_query_calls_before_cache_reuse": worst_case_query_calls,
            "prior_observed_cache_entries_per_s": PRIOR_OBSERVED_CACHE_ENTRIES_PER_S,
            "query_only_upper_bound_hours_at_prior_rate": round(estimate_hours, 2),
            "note": (
                "Upper bound assumes every strategy/input search is a cache miss; "
                "exact-query cache reuse across max_queries/match/source aliases "
                "reduces actual unique Spotlight calls. Scoring overhead and "
                "PRF final-query duplication are not measured here."
            ),
        },
    }
