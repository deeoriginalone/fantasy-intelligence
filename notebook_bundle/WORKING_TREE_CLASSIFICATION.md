# Working Tree Classification

- Generated UTC: `2026-12-26T07:45:32.434584+00:00`
- Branch: `test-weekly-evidence-trust`
- HEAD: `582ef4f06674c5b8b97df9eb1b8e5b7672a6bc21`
- Total changed paths: `251`

## Safety

- Classification only.
- No files were staged.
- No files were deleted or restored.
- No files were moved.
- No commit was created.
- Category assignments are heuristic and require human review.

## Category Counts

- Continuity System: `2`
- Canonical Documentation: `4`
- Documentation: `14`
- Production Source: `113`
- Draft Intelligence: `0`
- Recovery and Automation Utilities: `1`
- Tests: `0`
- Templates: `0`
- Database Changes: `1`
- Audit Evidence: `1`
- Discovery Artifacts: `0`
- Temporary Patches and Before-State Files: `2`
- Generated Outputs: `17`
- Backups and Archives: `0`
- Sensitive or Never Commit: `0`
- Deleted Files Requiring Manual Review: `0`
- Unknown or Human Review Required: `96`

## Git Status Counts

- `untracked`: `227`
- `worktree:M`: `24`

## Continuity System

Guidance: Potential standalone continuity-system commit after focused validation.

- ` M` `.continuity/last_bundle_manifest.json`
  - Status: `worktree:M`
  - Reason: Exact continuity pipeline path.
- ` M` `scripts/end_of_day.sh`
  - Status: `worktree:M`
  - Reason: Exact continuity pipeline path.

## Canonical Documentation

Guidance: Keep separate from implementation unless intentionally synchronized.

- ` M` `DEVELOPMENT_ROADMAP.md`
  - Status: `worktree:M`
  - Reason: Canonical project-memory document.
- ` M` `PROJECT_STATE.md`
  - Status: `worktree:M`
  - Reason: Canonical project-memory document.
- ` M` `PROJECT_STATUS.md`
  - Status: `worktree:M`
  - Reason: Canonical project-memory document.
- ` M` `docs/NEXT_SESSION_HANDOFF.md`
  - Status: `worktree:M`
  - Reason: Canonical project-memory document.

## Documentation

Guidance: Group by the feature, runbook, or workflow being documented.

- `??` `docs/PULL_SLEEPER_WAIVER_WIRE_WEEKS_1_3_PROMPT.md`
  - Status: `untracked`
  - Reason: Documentation path.
- `??` `qa-work/champ-w17/analyst/BRIEF.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/analyst/REVIEW.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/engine/DESIGN.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/engine/REVIEW.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/guardian/REVIEW.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/integrity/AVAILABILITY.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/integrity/REVIEW.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/qa/R1/QA_R1_NOTES.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/champ-w17/qa/R2/QA_R2_NOTES.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/waivers-final/analyst/ANALYST_FINAL_REVIEW.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/waivers-final/engine/NOTES.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/waivers-final/integrity/INTEGRITY_REPORT.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.
- `??` `qa-work/waivers-final/ux/REPORT.md`
  - Status: `untracked`
  - Reason: Documentation file outside the docs directory.

## Production Source

Guidance: Review ownership and behavior. Pair with directly related tests.

- `??` `qa-work/champ-w17/analyst/pull_sleeper.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/analyst/q.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/analyst/team_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/analyst/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/analyst/waivers_v2.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/engine/probe_qb2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/engine/probe_review.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/engine/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/cmp/conftest.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/cmp/head_wrd.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/cmp/test_head_roster_copy.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/cmp_pp/conftest.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/cmp_pp/head_pp.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/cmp_pp/test_head_pp_copy.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/diff_paths.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/probe_edge.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/guardian/probe_r2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/integrity/q.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/integrity/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R1/live_waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R1/live_waivers_lac.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R1/test_champ_qa_r1.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R2/live_waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R2/live_waivers_lac.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R2/test_champ_qa_r2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R3/live_waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R3/live_waivers_lac.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/R3/test_champ_qa_r3.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/live_waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/live_waivers_lac.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/qa/test_champ_qa.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/ux/probe.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/ux/probe2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/champ-w17/ux/waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/def_live_consistency.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/mode_wrapper.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/probe_cache.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/probe_fix2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/probe_live_meta.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/qa_guard_plugin.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/qa_guard_plugin2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/render_pages.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/render_role_macro.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache-qa/test_w5_flake_diag.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/dp-cache/waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/live_smoke_def.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2-qa/live_position_consistency.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2-qa/test_probe_phase2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/capture_plugin.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_def_out.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_dp_ids.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_live_state.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_matchup.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_opp.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_pos.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_proj.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_stable.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_summary.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_timing.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_xwalk.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/phase2/probe_xwalk2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/probe_def_integration.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/probe_def_rec.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/probe_def_round2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/probe_def_round3.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/team_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-audit/ux/waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-audit/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/analyst/team_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/analyst/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/director/waivers.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/director/waivers_after_fix.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/director/waivers_final.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/engine/probe_restrictions.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/engine/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/integrity/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/live_html_check.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/live_text_probe.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/test_waivers_final_qa.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/test_waivers_final_recheck.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/test_waivers_revalidation.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_final.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_final_sel_CLE.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_rc.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_rc_sel_LAC.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_rerun.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_reval.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_reval2.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_reval2_sel_CIN_drop.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_sel_2216.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_sel_6770.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_sel_CLE.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_sel_LAC.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/qa/waivers_live_sel_NO.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-final/ux/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1-qa/probe_low_cost.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1-qa/probe_low_cost_v2.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1-qa/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1-qa/waivers_live2.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/probe_route_lean.py`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/team_final.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/team_fix.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/team_fix2.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/team_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_final.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_final_lac.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_fix.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_fix2.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_fix3.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_live.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_r2.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.
- `??` `qa-work/waivers-w1/waivers_r2_lac.html`
  - Status: `untracked`
  - Reason: Source-code extension outside a recognized package.

## Draft Intelligence

Guidance: Review as draft-domain implementation. Pair with relevant draft tests.

- None

## Recovery and Automation Utilities

Guidance: Determine whether each file is durable tooling or temporary recovery work.

- ` M` `scripts/update_canonical_head.py`
  - Status: `worktree:M`
  - Reason: Root-level apply, fix, reconciliation, update, inspection, or collection utility.

## Tests

Guidance: Pair only with the production change directly validated by the test.

- None

## Templates

Guidance: Pair only with its related route or presentation-layer change.

- None

## Database Changes

Guidance: Review schema and migration safety separately before committing.

- `??` `scripts/rollback_013_nflverse_defense_matchups.sql`
  - Status: `untracked`
  - Reason: Database schema, SQL, or migration path.

## Audit Evidence

Guidance: Keep separate from implementation. Review whether the evidence is durable.

- `??` `audit/f3_b31/postgres_parity/verification_blocked.json`
  - Status: `untracked`
  - Reason: Audit, report, verification, or rehearsal evidence.

## Discovery Artifacts

Guidance: Evidence-only by default. Human review required before committing.

- None

## Temporary Patches and Before-State Files

Guidance: Do not broadly commit. Preserve only when intentionally required.

- `??` `restore-needs.patch`
  - Status: `untracked`
  - Reason: Patch or recovery patch artifact.
- `??` `ux2_team_needs_summary.patch`
  - Status: `untracked`
  - Reason: Patch or recovery patch artifact.

## Generated Outputs

Guidance: Generated content. Usually ignore or archive outside source control.

- ` M` `notebook_bundle.tar.gz`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/BUNDLE_MANIFEST.json`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/BUNDLE_VALIDATION.json`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/BUNDLE_VALIDATION.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/CANONICAL_SYNC_VALIDATION.json`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/CANONICAL_SYNC_VALIDATION.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/CHANGE_REPORT.json`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/CHANGE_REPORT.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/DEVELOPMENT_ROADMAP.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/IMPLEMENTATION_INVENTORY.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/NEXT_SESSION_HANDOFF.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/PARITY_STATUS.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/PREVIOUS_BUNDLE_MANIFEST.json`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/PROJECT_STATE.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/PROJECT_STATUS.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/REPOSITORY_CHECKPOINT.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.
- ` M` `notebook_bundle/TEST_INVENTORY.md`
  - Status: `worktree:M`
  - Reason: Generated notebook continuity output.

## Backups and Archives

Guidance: Do not broadly commit.

- None

## Sensitive or Never Commit

Guidance: Do not commit. Inspect for credentials, tokens, URLs, or private values.

- None

## Deleted Files Requiring Manual Review

Guidance: Never assume deletion is intended. Review each deletion manually.

- None

## Unknown or Human Review Required

Guidance: No conservative rule matched. Review manually.

- `??` `artifacts/json/VALIDATION_REPORT.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `artifacts/rehearsal/rehearsal_sleeper_json.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `artifacts/ux3_transaction_payload_capture_20260913.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `collect_batch_b_evidence.sh`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `data/sleeper_waiver_wire_2026_wk1_wk2_stats_wk3_projections.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/league.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/matchups16.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/meta.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/players.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/proj16.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/proj17.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/rosters.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/state.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx1.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx10.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx11.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx12.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx13.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx14.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx15.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx16.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx17.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx2.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx3.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx4.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx5.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx6.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx7.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx8.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/tx9.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/users.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/raw/winners_bracket.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/team_live.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/waivers_live.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/analyst/waivers_v2.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/guardian/cmp/diff_log.jsonl`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/guardian/cmp_pp/diff_log.jsonl`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/league.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/matchups_w16.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/players_nfl.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/review/fetch_time.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/review/league_L_matchups_16.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/review/league_L_rosters.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/review/league_L_users.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/review/league_L_winners_bracket.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/review/players_nfl.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/review/state_nfl.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/rosters.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/sleeper_fetch_time.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/state_nfl.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w1.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w10.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w11.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w12.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w13.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w14.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w15.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w16.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w17.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w2.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w3.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w4.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w5.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w6.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w7.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w8.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/tx_w9.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/users.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/integrity/winners_bracket.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/desktop_first.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/desktop_full.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/desktop_plan_rows.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/desktop_semifinal_view.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/mobile_first.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/mobile_full.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/mobile_plan_rows.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/champ-w17/ux/mobile_semifinal_view.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/phase2/q.sh`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-audit/waivers_live.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/available_check.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_fetch_time.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_league.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_players_nfl.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_rosters.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_state_nfl.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_transactions_w15.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_transactions_w16.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/sleeper_users.json`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/integrity/waivers_live.txt`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/ux/desktop_first_screen.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/ux/desktop_full.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/ux/desktop_waiver_plan.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/ux/mobile_first_screen.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/ux/mobile_full.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/ux/mobile_market_table_open.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.
- `??` `qa-work/waivers-final/ux/mobile_waiver_plan.png`
  - Status: `untracked`
  - Reason: No conservative classification rule matched.

## Recommended Review Order

1. Sensitive or Never Commit
2. Deleted Files Requiring Manual Review
3. Unknown or Human Review Required
4. Continuity System
5. Production Source, Draft Intelligence, Tests, and Templates
6. Documentation and Audit Evidence
7. Temporary Patches, Generated Outputs, Backups, and Archives

## Important

This report is not an automatic staging list.
Review exact paths before any Git operation.
