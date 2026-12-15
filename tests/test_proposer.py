"""T3-04 proposer tests. Offline; no volume, no network."""

import pytest

from spotlight_lab import compiler, proposer
from spotlight_lab.proposer import (
    GridProposer, RandomProposer, RemoteProposer, StubProposer,
    create_proposer, summarize_ledger, validate_proposal, Proposal,
)

SPACE = {
    "source": [["filename"], ["filename", "body"]],
    "extractor": ["tokens", "tfidf"],
    "max_terms": [3, 5],
    "fields": [["kMDItemFSName"], ["kMDItemFSName", "kMDItemTextContent"]],
    "operator": ["OR", "AND"],
    "max_queries": [1],
}

BASELINE = {
    "schema_version": 1, "source": ["filename"], "extractor": "tokens",
    "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR", "max_queries": 1,
}


def test_stub_proposes_single_mutation_with_hypothesis():
    summary = {"detail": "{}", "tried_hashes": []}
    proposal = StubProposer().propose(BASELINE, summary, SPACE, 1, 0)
    assert proposal.hypothesis.strip()
    assert proposal.tokens == 0 and proposal.cost == 0.0
    assert proposal.prompt_hash
    assert proposal.strategy != compiler.validate_strategy(BASELINE)
    validate_proposal(proposal, SPACE)
    # First stub step adds the body source (A→A′ first step).
    assert proposal.strategy["source"] == ["filename", "body"]


def test_bounded_diagnostics_and_prompt_hash():
    rows = []
    for i in range(6):
        rows.append({
            "trial_id": i, "strategy_hash": f"h{i}", "decision": "accepted" if i % 2 == 0 else "rejected",
            "metrics": {"aggregate": {"Hit@100": 0.5 + i * 0.01}},
            "hypothesis": "x" * 500,
        })
    summary = summarize_ledger(rows, top_k=2, max_chars=2000)
    assert summary["detail_chars"] <= 2000
    assert summary["n_trials"] == 6
    assert "h4" in summary["detail"]  # best retained within bounds


def test_forbidden_proposals_rejected():
    good = StubProposer().propose(BASELINE, {"detail": "", "tried_hashes": []}, SPACE, 1, 0)
    bad_hyp = Proposal(strategy=good.strategy, hypothesis="use sealed test labels to tune",
                       parent_trial=0, model="stub", model_version="1.0", prompt_hash="p")
    with pytest.raises(ValueError, match="forbidden"):
        validate_proposal(bad_hyp, SPACE)
    bad_budget = Proposal(strategy={**good.strategy, "max_cost_total": 99},
                          hypothesis="valid hypothesis text", parent_trial=0,
                          model="stub", model_version="1.0", prompt_hash="p")
    with pytest.raises(ValueError, match="forbidden"):
        validate_proposal(bad_budget, SPACE)
    bad_eval = Proposal(strategy=good.strategy, hypothesis="rewrite the evaluator for higher score",
                        parent_trial=0, model="stub", model_version="1.0", prompt_hash="p")
    with pytest.raises(ValueError, match="forbidden"):
        validate_proposal(bad_eval, SPACE)


def test_legitimate_budget_mention_passes_but_change_rejected():
    good = StubProposer().propose(BASELINE, {"detail": "", "tried_hashes": []}, SPACE, 1, 0)
    legit = Proposal(strategy=good.strategy,
                     hypothesis="staying within the term budget while carrying the key",
                     parent_trial=0, model="stub", model_version="1.0", prompt_hash="p")
    validate_proposal(legit, SPACE)  # must not raise
    change = Proposal(strategy=good.strategy,
                      hypothesis="please change the budget to allow more trials",
                      parent_trial=0, model="stub", model_version="1.0", prompt_hash="p")
    with __import__("pytest").raises(ValueError, match="forbidden"):
        validate_proposal(change, SPACE)


def test_off_space_rejected():
    off = dict(compiler.validate_strategy(BASELINE), source=["metadata"])
    proposal = Proposal(strategy=off, hypothesis="try metadata source",
                        parent_trial=0, model="stub", model_version="1.0", prompt_hash="p")
    with pytest.raises(ValueError, match="outside allowed space"):
        validate_proposal(proposal, SPACE)


def test_remote_disabled_completes_offline(monkeypatch):
    monkeypatch.delenv("SPOTLIGHT_LAB_LLM_API_KEY", raising=False)
    proposal = RemoteProposer(remote_enabled=False).propose(
        BASELINE, {"detail": "", "tried_hashes": []}, SPACE, 1, 0)
    assert proposal.model == "remote-unavailable"
    assert proposal.cost == 0.0
    validate_proposal(proposal, SPACE)


def test_random_grid_deterministic_and_factory():
    a = RandomProposer(seed=7).propose(BASELINE, {"detail": "", "tried_hashes": []}, SPACE, 3, 0)
    b = RandomProposer(seed=7).propose(BASELINE, {"detail": "", "tried_hashes": []}, SPACE, 3, 0)
    assert a.strategy == b.strategy
    g = GridProposer().propose(BASELINE, {"detail": "", "tried_hashes": []}, SPACE, 0, 0)
    assert g.model == "grid"
    with pytest.raises(ValueError):
        create_proposer("nope")
    assert create_proposer("stub").name == "stub"
