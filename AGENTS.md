# Fantasy Intelligence 2.0 | Shared Agent Operating Contract

Purpose: personal, league-specific, **read-only** fantasy-football decision support. Six core destinations: Command Center, My Team, Waivers, Trades, Survivor, NFL Intelligence. The repository, not historical notes, is the authority for implemented behavior.

## Mandatory startup
1. Run `git status --short --branch` and `git log -1 --oneline` in the actual repository. Never assume a checkpoint commit remains HEAD.
2. Read relevant canonical memory when present: `PROJECT_STATUS.md`, `PROJECT_STATE.md`, `DEVELOPMENT_ROADMAP.md`, `docs/NEXT_SESSION_HANDOFF.md`; then inspect actual source and tests. Treat missing files as missing, not proof of absence of functionality.
3. Read applicable `PRODUCT_VISION.md`, `PAGE_REQUIREMENTS.md`, `DATA_FRESHNESS_POLICY.md`, `METRIC_DEFINITIONS.md`, `CURRENT_DEFECTS.md` if present; reconcile documentation with code.
4. Declare task scope, assumptions, file boundaries, evidence and stop conditions before changing code.

## Non-negotiable safeguards
- Never fabricate code, tests, metrics, data freshness, player ownership, API responses, deployment status, or completed work.
- Never perform live fantasy lineup, waiver, drop, trade or Survivor transactions. Any external mutation requires explicit user approval and a separate tool/workflow.
- Preserve history, user data, integrations, backup artifacts and existing routes. Never run destructive database or Git commands without explicit approval.
- Recommendations must distinguish `ESTABLISHED`, `PRELIMINARY`, `INSUFFICIENT`, `CONTRADICTORY`; sources must expose `FRESH`, `AGING`, `STALE`, `UNAVAILABLE`, `BLOCKED` when applicable. Missing or conflicting evidence must not become an assertive action.
- A player's exact league roster ownership, protection status and identity must be checked before ADD/DROP guidance. Informational comparisons cannot contradict authoritative decisions or present unsupported FAAB.
- Class A: focused, reversible change -> relevant tests; Class B: cross-module contract change -> integration and targeted regression; Class C: canonical-memory/architecture/reconciliation -> broader verification and documented evidence. Do not run exhaustive audits for every tiny patch.
- Never use `git add .` or `git add -A`; stage exact reviewed paths. Do not push, merge, deploy, rewrite history or overwrite user files without explicit authorization.
- Secrets stay out of logs, commits and responses. Prefer safe dry-runs and local tests.

## Standard workflow and output
1. Discover actual behavior and existing tests. 2. State a testable acceptance contract and relevant agents. 3. Make smallest authorized change (if assigned). 4. Execute appropriate tests and report exact commands, outcomes and skipped checks. 5. Review regressions, failure states and rollback. 6. Update canonical memory only if verified milestone/defect/next step changed. 7. Handoff: branch/HEAD, changed paths, evidence, remaining defects, exact next action.

Agents are roles, not a mandate to spawn 18 parallel workers. Development Director delegates only necessary specialists; Feature Implementer is default single code owner; QA and Repository Guardian independently validate.

## Explicit work authorization and reporting
All agents may read relevant repository files, search, run non-destructive checks and write task reports when their actual tools permit. Scoped implementers may create/edit code, tests and supporting docs; deletions require exact-path preflight, impact review, backup where appropriate, and independent review. Do not modify unrelated dirty files. Documentation Auditor may update four canonical files when project-memory trigger conditions are verified, never from assumption. Every task records a report with scope, evidence, commands, observed results, changed files, risks and next owner. Review `PERMISSIONS_AND_CAPABILITIES.md` and `HANDOFF_AND_DELEGATION.md` before claiming autonomy. Git commits follow user policy; pushing, production deployments, destructive DB operations, history rewrites, secrets disclosure and fantasy transactions are not autonomously authorized.
