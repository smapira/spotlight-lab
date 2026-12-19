# AGENTS.md

Repository-wide instructions for AI agents working in `spotlight-lab`.

## Prime directive

Continue until the requested work is implemented and verified, or a genuine
external blocker, material user decision, or safety boundary prevents progress.
Finding the next step is not a reason to stop: perform the next safe, relevant
step without waiting for the user to say “continue” or “proceed.”

## Autonomous execution loop

For each task, repeat this loop until its acceptance criteria are met:

```text
Inspect the request, repository state, instructions, implementation, and tests
  ↓
Understand the behavior and identify the smallest coherent change
  ↓
Implement the change
  ↓
Verify with the relevant project checks
  ↓
Review the diff and check for regressions or unintended files
  ↓
Complete?
 ├─ No → diagnose the remaining issue, fix it, and run the loop again
 └─ Yes → report the outcome and evidence
```

Keep the original objective in view while investigating failures or adjacent
issues. Fix ordinary implementation and test failures rather than stopping to
report them. Do not silently reduce the requested scope; if the full scope is
blocked, explain the measured constraint and continue looking for a
semantics-preserving way to complete it.

## Repository guidance

- Read `program.md` and the relevant frozen config/manifest before changing
  research or optimization behavior.
- Before Robust04 data, Spotlight, or benchmark work, read
  `.agents/skills/robust04-campaign/SKILL.md` and follow its data-handling,
  evaluation, privacy, and stop conditions.
- Inspect the applicable implementation and tests before editing. Prefer
  existing abstractions and minimal, reviewable changes.
- Keep the standard-library core dependency-free. Do not add dependencies or
  change `pyproject.toml` without explicit approval.
- Treat research data, labels, indexes, manifests, caches, and run artifacts
  according to the campaign skill. Never place private corpus content,
  identifiers, credentials, or raw retrieval output in the repository, logs,
  issues, or reports.
- Do not rerun or inspect a consumed held-out evaluation. Do not change frozen
  evaluation rules, corpus scope, budgets, or splits as a way to improve a
  score.
- Do not commit, push, publish, or make other externally visible changes unless
  explicitly requested.

## Verification and review

Choose checks that match the change. For Python changes, run targeted tests and
the relevant project suite, commonly:

```bash
uv run pytest -q
git diff --check
```

Before finishing, review the final diff for unrelated edits, generated or
temporary files, debug output, private data, and secrets. State which checks
actually ran and identify any remaining blocker or unverified behavior.

## Stop conditions

Stop only when the requested outcome is verified, an external resource or
required information is genuinely unavailable, a material decision cannot be
inferred safely, or the next action would be destructive or irreversible and
needs approval. When blocked, state precisely what is blocked and what evidence
supports that conclusion; do not present partial work as complete.
