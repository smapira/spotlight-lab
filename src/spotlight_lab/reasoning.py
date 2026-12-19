"""ThinkQE-inspired two-phase reasoning layer: thinking -> expansion (T5).

The original ThinkQE paper separates an LLM thinking phase (analyse the
query and the feedback passages: concepts, ambiguities, alternative
interpretations, missed facets) from an expansion phase (turn that analysis
plus feedback evidence into novel expansion terms). This module keeps that
two-phase structure as a required part of the ``thinkqe`` rewriter:

- The **thinking phase** is driven by a :class:`ReasoningProvider`.
  ``stub`` is a deterministic, offline provider (labelled
  ``stub-reasoning``; never reported as real reasoning evidence);
  ``remote`` is an opt-in placeholder that raises
  :exc:`LLMUnavailableError` until an approved privacy-safe prompt
  transport exists, so a reasoning arm skips cleanly and is reported as
  unmeasured instead of fabricating evidence.
- The **expansion phase** (:func:`derive_expansion_terms`) combines the
  bounded structured analysis with the shared feedback-evidence scoring
  (``score_novel_terms``). Analysis text is only ever reduced to
  Spotlight-compatible tokens by the shared indexable filter and is then
  compiled through the compiler/escaping boundary; raw model text is never
  interpolated into a query or persisted.

Privacy: reasoning requests contain anonymous passage numbers and bounded
excerpts (no relpaths, document IDs, or raw retrieval results). Ledgers
record provider/model/version, prompt hash, token/cost accounting, and an
analysis digest + counts; they never record raw model output or document
bodies. A real model can drive the thinking phase by injecting a provider
exposing :meth:`ReasoningProvider.analyze`; the offline test provider in
``tests/test_thinkqe.py`` demonstrates that contract.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request

from . import features as features_mod
from . import rewriters as rewriters_mod
from .rewriters import LLMUnavailableError

PROMPT_TEMPLATE_ID = "spotlight-lab-thinkqe-reasoning-v1"
MAX_ANALYSIS_ITEMS = 6
MAX_ANALYSIS_ITEM_CHARS = 64
MAX_PROPOSED_TERMS = 12
MAX_EXCERPT_CHARS = 512
MAX_QUERY_TERMS = 32

ANALYSIS_FIELDS = (
    "concepts",
    "ambiguities",
    "alternative_interpretations",
    "missed_facets",
)

REASONING_ENV_KEY = "SPOTLIGHT_LAB_LLM_API_KEY"
LOCAL_REASONING_URL_ENV = "SPOTLIGHT_LAB_LOCAL_REASONING_URL"
LOCAL_REASONING_MODEL_ENV = "SPOTLIGHT_LAB_LOCAL_REASONING_MODEL"
LOCAL_REASONING_MODEL_VERSION_ENV = "SPOTLIGHT_LAB_LOCAL_REASONING_MODEL_VERSION"
LOCAL_REASONING_TIMEOUT_ENV = "SPOTLIGHT_LAB_LOCAL_REASONING_TIMEOUT_S"
DEFAULT_LOCAL_REASONING_URL = "http://127.0.0.1:8080/v1"
DEFAULT_LOCAL_REASONING_MODEL = "local-reasoning"
DEFAULT_LOCAL_REASONING_VERSION = "local-live"
DEFAULT_LOCAL_REASONING_TIMEOUT_S = 60.0
STUB_REASONING_MODEL = "stub-reasoning"
STUB_REASONING_VERSION = "1.0"
REMOTE_REASONING_MODEL = "remote-reasoning"
REMOTE_REASONING_VERSION = "0.1-unimplemented"


def _sha256_short(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _as_label(value, fallback: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()[:MAX_ANALYSIS_ITEM_CHARS]
    return str(fallback)[:MAX_ANALYSIS_ITEM_CHARS]


def _source_is_malformed(raw) -> bool:
    return isinstance(raw, dict) and raw.get("malformed") is True


def _sanitize_tokens(text) -> list[str]:
    """Reduce arbitrary text to shared-filter term tokens (no syntax)."""
    if not isinstance(text, str):
        return []
    return [tok for tok in features_mod._ordered_tokens(text)
            if features_mod._filter_token(tok)]


def _sanitize_list(items) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return []
    out: list[str] = []
    for item in items:
        tokens = _sanitize_tokens(str(item) if not isinstance(item, str) else item)
        if not tokens:
            continue
        text = " ".join(tokens)[:MAX_ANALYSIS_ITEM_CHARS]
        if text and text not in out:
            out.append(text)
        if len(out) >= MAX_ANALYSIS_ITEMS:
            break
    return out


def _sanitize_term_list(items) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return []
    out: list[str] = []
    for item in items:
        for tok in _sanitize_tokens(str(item) if not isinstance(item, str) else item):
            tok = tok[:MAX_ANALYSIS_ITEM_CHARS]
            if tok not in out:
                out.append(tok)
            if len(out) >= MAX_PROPOSED_TERMS:
                return out
    return out


def bounded_excerpt(body: str) -> str:
    """Bounded passage excerpt for the thinking phase (no IDs or paths)."""
    return (body or "")[:MAX_EXCERPT_CHARS]


def build_reasoning_request(*, round_index: int, query_terms: list[str],
                            feedback_excerpts: list[str],
                            max_terms: int) -> dict:
    """Build the bounded, ID-free thinking request for one round."""
    return {
        "phase": "thinking",
        "template": PROMPT_TEMPLATE_ID,
        "round": int(round_index),
        "query_terms": [str(t)[:MAX_ANALYSIS_ITEM_CHARS]
                        for t in list(query_terms or [])[:MAX_QUERY_TERMS]],
        "feedback": [
            {"passage": index + 1, "excerpt": bounded_excerpt(text)}
            for index, text in enumerate(feedback_excerpts or ())
        ],
        "controls": {
            "max_items": MAX_ANALYSIS_ITEMS,
            "max_item_chars": MAX_ANALYSIS_ITEM_CHARS,
            "max_proposed_terms": MAX_PROPOSED_TERMS,
            "max_terms": int(max_terms),
        },
    }


def request_digest(request: dict) -> str:
    """One-way digest of a bounded thinking request (safe for ledgers)."""
    return _sha256_short(request or {})


def prompt_hash_for(provider: str, model: str, model_version: str) -> str:
    """Stable prompt identity hash (template + provider/model, no content)."""
    return _sha256_short({
        "template": PROMPT_TEMPLATE_ID,
        "provider": provider,
        "model": model,
        "model_version": model_version,
        "bounds": {
            "items": MAX_ANALYSIS_ITEMS,
            "item_chars": MAX_ANALYSIS_ITEM_CHARS,
            "proposed_terms": MAX_PROPOSED_TERMS,
            "excerpt_chars": MAX_EXCERPT_CHARS,
        },
    })


def stub_analysis(request: dict) -> dict:
    """Deterministic local thinking analysis over bounded feedback excerpts.

    Documented heuristic (NOT a reasoning model):

    - ``concepts``: novel terms appearing in >= 2 feedback passages, ranked
      by document frequency then first-seen order;
    - ``ambiguities``: current query terms with zero feedback support;
    - ``alternative_interpretations``: one rarest novel term per passage;
    - ``missed_facets``: novel terms seen in exactly one passage;
    - ``proposed_terms``: bounded ordered union of the above.
    """
    query_terms = [t for t in (request.get("query_terms") or [])
                   if isinstance(t, str)]
    query_set = set(query_terms)
    passages: list[list[str]] = []
    for entry in request.get("feedback") or ():
        text = entry.get("excerpt", "") if isinstance(entry, dict) else ""
        passages.append(features_mod.indexable_terms(
            features_mod._ordered_tokens(text)))
    order: dict = {}
    df: dict = {}
    for tokens in passages:
        for tok in tokens:
            if tok not in order:
                order[tok] = len(order)
        for tok in set(tokens):
            df[tok] = df.get(tok, 0) + 1
    novel = [tok for tok in order if tok not in query_set]
    concepts = sorted(
        [tok for tok in novel if df.get(tok, 0) >= 2],
        key=lambda tok: (-df[tok], order[tok]),
    )[:MAX_ANALYSIS_ITEMS]
    missed = [tok for tok in novel if df.get(tok, 0) == 1][:MAX_ANALYSIS_ITEMS]
    alternatives: list[str] = []
    for tokens in passages:
        per_passage = [tok for tok in tokens
                       if tok not in query_set and tok not in alternatives]
        if not per_passage:
            continue
        rep = min(per_passage,
                  key=lambda tok: (df.get(tok, 0), per_passage.index(tok)))
        alternatives.append(rep)
        if len(alternatives) >= MAX_ANALYSIS_ITEMS:
            break
    feedback_vocab = set(order)
    ambiguities = [tok for tok in query_terms
                   if tok not in feedback_vocab][:MAX_ANALYSIS_ITEMS]
    proposed: list[str] = []
    for tok in concepts + missed + alternatives:
        if tok not in proposed:
            proposed.append(tok)
        if len(proposed) >= MAX_PROPOSED_TERMS:
            break
    return {
        "concepts": concepts,
        "ambiguities": ambiguities,
        "alternative_interpretations": alternatives,
        "missed_facets": missed,
        "proposed_terms": proposed,
    }


def normalize_analysis(raw, *, default_provider: str, default_model: str,
                       default_model_version: str,
                       default_real_reasoning: bool = False,
                       request_digest_value: str = "") -> dict:
    """Validate and bound a provider's structured thinking output.

    Any provider (stub, injected real model) returns a dict. Fields are
    reduced to shared-filter tokens and bounded counts/lengths; malformed
    output degrades to empty fields (never a crash). Metadata (provider,
    model, version, prompt hash, tokens, cost, real_reasoning flag) is kept
    for privacy-safe provenance.
    """
    malformed = not isinstance(raw, dict) or bool(_source_is_malformed(raw))
    source = raw if isinstance(raw, dict) else {}
    provider = _as_label(source.get("provider"), default_provider)
    model = _as_label(source.get("model"), default_model)
    model_version = _as_label(source.get("model_version"),
                              default_model_version)
    flag = source.get("real_reasoning")
    real_reasoning = flag if type(flag) is bool else bool(default_real_reasoning)
    tokens = source.get("tokens")
    tokens = tokens if type(tokens) is int and tokens >= 0 else 0
    cost = source.get("cost")
    try:
        cost = float(cost) if cost is not None else 0.0
    except (TypeError, ValueError):
        cost = 0.0
    if not math.isfinite(cost) or cost < 0:
        cost = 0.0
    prompt_hash = source.get("prompt_hash")
    if not isinstance(prompt_hash, str) or not prompt_hash:
        prompt_hash = prompt_hash_for(provider, model, model_version)
    fields = {name: _sanitize_list(source.get(name))
              for name in ANALYSIS_FIELDS}
    fields["proposed_terms"] = _sanitize_term_list(source.get("proposed_terms"))
    analysis = {
        "phase": "thinking",
        "provider": provider,
        "model": model,
        "model_version": model_version,
        "real_reasoning": real_reasoning,
        "prompt_hash": prompt_hash,
        "request_digest": request_digest_value,
        "tokens": tokens,
        "cost": cost,
        **fields,
        "analysis_digest": _sha256_short(fields),
        "counts": {**{name: len(fields[name]) for name in ANALYSIS_FIELDS},
                    "proposed_terms": len(fields["proposed_terms"])},
        "malformed": malformed,
    }
    return analysis


def empty_analysis(*, provider: str = "ablation",
                   model: str = "ablation",
                   model_version: str = "ablation") -> dict:
    """Empty structured analysis for the reasoning-off ablation arm."""
    return normalize_analysis(
        {}, default_provider=provider, default_model=model,
        default_model_version=model_version,
        default_real_reasoning=False)


def derive_expansion_terms(analysis: dict, *, current_terms: list[str],
                           feedback_bodies: list[str], idf: dict,
                           n_terms: int,
                           reasoning_enabled: bool = True) -> list[str]:
    """Expansion phase: analysis + feedback evidence -> novel terms.

    Evidence terms come from the shared :func:`score_novel_terms` scoring
    (``sum_d tf * idf``, excluding ``current_terms``). With reasoning
    enabled, analysis fields are consulted first (``proposed_terms``, then
    ``missed_facets``, ``concepts``, ``alternative_interpretations``); an
    analysis term is accepted only when it passes the shared indexable
    filter, is not already in the current query, and is grounded in the
    feedback evidence vocabulary. Remaining slots are filled with the
    evidence ranking. With reasoning disabled (ablation) evidence ranking
    alone is used. Bounded to ``n_terms`` and deterministic.
    """
    limit = max(0, int(n_terms))
    if limit == 0:
        return []
    evidence = rewriters_mod.score_novel_terms(
        current_terms, feedback_bodies, idf, max(limit * 2, limit))
    if not reasoning_enabled:
        return evidence[:limit]
    vocab: set = set()
    for body in feedback_bodies or ():
        for tok in features_mod._ordered_tokens(body):
            if features_mod._filter_token(tok):
                vocab.add(tok)
    excluded = set(current_terms or ())
    selected: list[str] = []

    def consider(tok: str) -> None:
        if tok in excluded or tok in selected or tok not in vocab:
            return
        selected.append(tok)

    for field in ("proposed_terms", "missed_facets", "concepts",
                  "alternative_interpretations"):
        for item in (analysis or {}).get(field) or ():
            for tok in _sanitize_tokens(str(item)):
                consider(tok)
                if len(selected) >= limit:
                    break
            if len(selected) >= limit:
                break
        if len(selected) >= limit:
            break
    for tok in evidence:
        consider(tok)
        if len(selected) >= limit:
            break
    return selected[:limit]


def provider_metadata(name: str) -> dict:
    """Static identity of a provider name (for skip provenance)."""
    if name == "stub":
        return {"provider": "stub", "model": STUB_REASONING_MODEL,
                "model_version": STUB_REASONING_VERSION,
                "real_reasoning": False}
    if name == "local":
        return {"provider": "local",
                "model": (os.environ.get(LOCAL_REASONING_MODEL_ENV)
                          or DEFAULT_LOCAL_REASONING_MODEL),
                "model_version": (os.environ.get(LOCAL_REASONING_MODEL_VERSION_ENV)
                                  or DEFAULT_LOCAL_REASONING_VERSION),
                "real_reasoning": True}
    if name == "remote":
        return {"provider": "remote", "model": REMOTE_REASONING_MODEL,
                "model_version": REMOTE_REASONING_VERSION,
                "real_reasoning": True}
    return {"provider": str(name), "model": str(name),
            "model_version": "unknown", "real_reasoning": False}


class ReasoningProvider:
    """Thinking-phase provider interface.

    A real reasoning model can drive the thinking phase by implementing
    :meth:`analyze` over the bounded request and returning a dict with the
    structured fields (``concepts``, ``ambiguities``,
    ``alternative_interpretations``, ``missed_facets``,
    ``proposed_terms``) plus optional metadata (``provider``, ``model``,
    ``model_version``, ``prompt_hash``, ``tokens``, ``cost``,
    ``real_reasoning``). The pipeline normalizes and bounds whatever is
    returned before any term reaches the compiler.
    """

    name = "base"
    model = "base"
    model_version = "0"
    real_reasoning = False

    def analyze(self, request: dict) -> dict:  # pragma: no cover - interface
        raise NotImplementedError


class StubReasoningProvider(ReasoningProvider):
    """Deterministic offline thinking provider (NOT real reasoning)."""

    name = "stub"
    model = STUB_REASONING_MODEL
    model_version = STUB_REASONING_VERSION
    real_reasoning = False

    def analyze(self, request: dict) -> dict:
        return normalize_analysis(
            stub_analysis(request),
            default_provider=self.name,
            default_model=self.model,
            default_model_version=self.model_version,
            default_real_reasoning=False,
            request_digest_value=request_digest(request),
        )


def build_local_reasoning_messages(request: dict) -> list[dict]:
    """Build the strict, bounded chat messages for a local model.

    Only the ID-free thinking request (query terms + anonymous bounded
    excerpts) is serialized; no relpaths, document IDs, or raw retrieval
    results are present. The prompt asks for a small strict JSON object so
    small local models do not truncate long arrays or emit bare term lists.
    """
    controls = (request or {}).get("controls") or {}
    item_limit = max(1, min(4, int(controls.get("max_items", 4) or 4)))
    system = (
        "You are the thinking phase of a search query expansion method. "
        "Analyze the current query terms and the anonymised feedback passages. "
        "Respond with ONE strict JSON object and nothing else. The object must "
        "have the keys: concepts, ambiguities, alternative_interpretations, "
        "missed_facets, proposed_terms. Each value must be a JSON array of "
        f"at most {item_limit} short strings (single lowercase tokens where "
        "possible; 1-2 words per item). proposed_terms must be single terms "
        "grounded in the passages and must not repeat the current query terms. "
        "Keep the entire JSON under 120 tokens. Do not add markdown, "
        "commentary, or explanations."
    )
    user = json.dumps(request or {}, ensure_ascii=False, sort_keys=True)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def local_response_format(request: dict) -> dict:
    """Grammar-constrained JSON response format for the local provider.

    The schema bounds every analysis array to at most ``item_limit`` items
    and requires exactly the five analysis keys, preventing small local
    models from emitting truncated prose or unbounded term lists.
    """
    controls = (request or {}).get("controls") or {}
    item_limit = max(1, min(4, int(controls.get("max_items", 4) or 4)))
    fields = (
        "concepts", "ambiguities", "alternative_interpretations",
        "missed_facets", "proposed_terms",
    )
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "reasoning_analysis",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    field: {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": item_limit,
                    }
                    for field in fields
                },
                "required": fields,
                "additionalProperties": False,
            },
        },
    }


def _extract_json_object(text) -> dict | None:
    """Extract a JSON object from model text; return None if malformed."""
    if not isinstance(text, str):
        return None
    value = text.strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, ValueError):
        pass
    start = value.find("{")
    end = value.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(value[start:end + 1])
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, ValueError):
        return None


def validate_local_reasoning_url(url: str) -> str:
    """Allow only loopback HTTP endpoints for the local reasoning transport.

    This is the privacy-safe transport guard: private corpus excerpts must
    never be sent to a remote host through the ``local`` provider. A
    non-loopback endpoint is rejected before any request is made. Use the
    explicitly gated ``remote`` provider only after separate approval.
    """
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme not in ("http", "https"):
        raise LLMUnavailableError(
            "local reasoning endpoint must use http/https on loopback")
    if parsed.username or parsed.password:
        raise LLMUnavailableError(
            "local reasoning endpoint must not carry credentials")
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise LLMUnavailableError(
            "local reasoning endpoint must be loopback (127.0.0.1/localhost/::1); "
            "non-local endpoints are refused for privacy")
    if not parsed.path or parsed.path == "/":
        raise LLMUnavailableError(
            "local reasoning endpoint must include an API base path (e.g. /v1)")
    return str(url).rstrip("/")


class LocalReasoningProvider(ReasoningProvider):
    """Loopback OpenAI-compatible reasoning provider (real model, local).

    Sends only the ID-free bounded thinking request to an OpenAI-compatible
    local server (for example ``llama-server --host 127.0.0.1 --port 8080``)
    via ``<base_url>/chat/completions``. The endpoint is validated as loopback
    before any request, so private excerpts never leave the host through this
    provider. Response content is parsed as JSON, sanitized by
    :func:`normalize_analysis`, and recorded with provider/model/prompt hash,
    token usage, and a zero cost (local inference).

    Configuration (read from the environment when not passed explicitly):
    ``SPOTLIGHT_LAB_LOCAL_REASONING_URL`` (default
    ``http://127.0.0.1:8080/v1``), ``SPOTLIGHT_LAB_LOCAL_REASONING_MODEL``,
    ``SPOTLIGHT_LAB_LOCAL_REASONING_MODEL_VERSION`` and
    ``SPOTLIGHT_LAB_LOCAL_REASONING_TIMEOUT_S``. No dependency is added:
    the transport is standard-library ``urllib.request``.
    """

    name = "local"
    model = DEFAULT_LOCAL_REASONING_MODEL
    model_version = DEFAULT_LOCAL_REASONING_VERSION
    real_reasoning = True

    def __init__(self, *, base_url=None, model=None, model_version=None,
                 timeout_s=None, urlopen=None):
        raw_url = base_url if base_url is not None else (
            os.environ.get(LOCAL_REASONING_URL_ENV)
            or DEFAULT_LOCAL_REASONING_URL)
        self.base_url = validate_local_reasoning_url(raw_url)
        self.model = (model or os.environ.get(LOCAL_REASONING_MODEL_ENV)
                      or DEFAULT_LOCAL_REASONING_MODEL)
        self.model_version = (
            model_version or os.environ.get(LOCAL_REASONING_MODEL_VERSION_ENV)
            or DEFAULT_LOCAL_REASONING_VERSION)
        if timeout_s is None:
            raw_timeout = os.environ.get(LOCAL_REASONING_TIMEOUT_ENV)
            try:
                timeout_s = (float(raw_timeout) if raw_timeout
                             else DEFAULT_LOCAL_REASONING_TIMEOUT_S)
            except ValueError:
                timeout_s = DEFAULT_LOCAL_REASONING_TIMEOUT_S
        self.timeout_s = float(timeout_s)
        self._urlopen = urlopen or urllib.request.urlopen

    def analyze(self, request: dict) -> dict:
        messages = build_local_reasoning_messages(request)
        response_format = local_response_format(request)
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": 512,
            "stream": False,
            "response_format": response_format,
        }
        http_request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._urlopen(http_request, timeout=self.timeout_s) as response:
                status = int(getattr(response, "status", 200))
                raw_bytes = response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            # Exception text is not persisted (it can contain endpoint details).
            raise LLMUnavailableError(
                f"local reasoning endpoint unavailable ({type(exc).__name__})"
            ) from None
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raw_bytes = str(raw_bytes).encode("utf-8")
        try:
            data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except (UnicodeError, ValueError):
            data = {}
        content = ""
        if status < 400 and isinstance(data, dict):
            choices = data.get("choices") or []
            if choices and isinstance(choices[0], dict):
                message = choices[0].get("message") or {}
                if isinstance(message, dict):
                    content = message.get("content") or ""
        parsed = _extract_json_object(content) if status < 400 else None
        if parsed is None and status < 400:
            # Some small models ignore the keyed-object instruction and return
            # a bare JSON array of proposed terms. Accept that shape as
            # proposed_terms rather than discarding the real model output.
            try:
                raw_value = json.loads(str(content or "").strip())
            except (TypeError, ValueError):
                raw_value = None
            if isinstance(raw_value, list):
                parsed = {"proposed_terms": raw_value}
        analysis_input = dict(parsed) if isinstance(parsed, dict) else {}
        usage = data.get("usage") if isinstance(data, dict) else {}
        usage = usage if isinstance(usage, dict) else {}
        tokens = usage.get("total_tokens")
        if type(tokens) is not int or tokens < 0:
            prompt_tokens = usage.get("prompt_tokens")
            completion_tokens = usage.get("completion_tokens")
            tokens = (prompt_tokens if type(prompt_tokens) is int else 0) + (
                completion_tokens if type(completion_tokens) is int else 0)
        model = (data.get("model") if isinstance(data, dict) else None) or self.model
        analysis_input.update({
            "provider": self.name,
            "model": model,
            "model_version": self.model_version,
            "real_reasoning": True,
            "prompt_hash": _sha256_short({
                "template": PROMPT_TEMPLATE_ID,
                "provider": self.name,
                "model": model,
                "model_version": self.model_version,
                "system_prompt": messages[0]["content"],
                "response_format": response_format,
            }),
            "tokens": tokens,
            "cost": 0.0,
            "malformed": parsed is None,
        })
        return normalize_analysis(
            analysis_input,
            default_provider=self.name,
            default_model=self.model,
            default_model_version=self.model_version,
            default_real_reasoning=True,
            request_digest_value=request_digest(request),
        )


class RemoteReasoningProvider(ReasoningProvider):
    """Opt-in remote reasoning placeholder; skips cleanly when unusable.

    Requires explicit ``--remote-enabled`` plus the API key environment
    variable, and in v1 there is still no approved privacy-safe prompt
    transport, so :meth:`analyze` raises :exc:`LLMUnavailableError`. The
    optimizer records a ``discarded`` / ``llm-unavailable-skip`` row and
    reports the reasoning arm as unmeasured. No corpus content, IDs, paths,
    or raw results are ever sent.
    """

    name = "remote"
    model = REMOTE_REASONING_MODEL
    model_version = REMOTE_REASONING_VERSION
    real_reasoning = True

    def __init__(self, *, remote_enabled: bool = False):
        self.remote_enabled = bool(remote_enabled)

    def _opted_in(self) -> bool:
        return self.remote_enabled and bool(os.environ.get(REASONING_ENV_KEY))

    def analyze(self, request: dict) -> dict:
        # NOTE: reason strings reach the ledger, whose privacy scan rejects
        # credential-key spellings - the env var name itself is never spelled
        # out here (the CLI --help names it for operators).
        if not self._opted_in():
            raise LLMUnavailableError(
                "remote reasoning not opted in (needs --remote-enabled plus "
                "the API key env var); reasoning arm skips unmeasured")
        raise LLMUnavailableError(
            "remote reasoning client not implemented in v1 (no approved "
            "privacy-safe prompt transport); real reasoning unmeasured")


def create_reasoning_provider(name: str, *, remote_enabled: bool = False):
    """Factory for thinking-phase providers (unknown names rejected)."""
    if name == "stub":
        return StubReasoningProvider()
    if name == "local":
        return LocalReasoningProvider()
    if name == "remote":
        return RemoteReasoningProvider(remote_enabled=remote_enabled)
    raise ValueError(f"unknown reasoning provider: {name!r} (stub/local/remote)")
