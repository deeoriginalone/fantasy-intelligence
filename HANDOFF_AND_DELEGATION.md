# Handoff and delegation contract

## Two modes
- **Handoff buttons:** VS Code custom-agent `handoffs` can offer a next-agent action when supported; `send: false` means the user initiates it. These do not create guaranteed automatic workflows.
- **Delegation/subagents:** If the `agent` tool is available, Development Director may delegate bounded investigations to specialists. Agent must confirm support before promising parallel or unattended execution.

## Required handoff payload
- Task ID, manager decision/user outcome, acceptance criteria, scope and exclusions.
- Branch, HEAD, `git status --short`, exact touched paths, no assumptions about clean tree.
- Relevant evidence and decisions, test IDs/commands/results, failures not run.
- Data provenance and freshness for fantasy recommendations, league/season/player identity.
- Risk tier A/B/C, protected actions requiring approval, rollback, next owner and stop condition.

## Default route
Director -> Implementer -> QA -> Repository Guardian -> Documentation Auditor -> Release Manager -> Director. Insert PostgreSQL, Security, Data Integrity, Sleeper, Survivor, CI, Browser QA or DevOps only when relevant. QA may send failures back to Implementer; Director owns triage and prevents infinite loops.

## Failure behavior
If handoff target missing or UI handoff unsupported: manually select named agent and paste payload. If delegation unsupported: execute sequentially. Do not silently substitute a role or report unperformed validation.
