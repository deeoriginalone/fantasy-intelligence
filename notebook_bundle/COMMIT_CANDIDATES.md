# Commit Candidates

- Generated UTC: `2026-12-26T07:45:32.434584+00:00`
- Branch: `test-weekly-evidence-trust`
- HEAD: `582ef4f06674c5b8b97df9eb1b8e5b7672a6bc21`

## Safety

- Suggestions only.
- No `git add` commands were generated.
- No files were staged.
- No commit was created.
- Review every exact path before using Git.

## Candidate 1: Continuity Pipeline

- Verdict: `POTENTIAL CANDIDATE`
- File count: `2`
- Notes: Review the continuity tools together. Generated notebook_bundle outputs are not included.

### Files

- `.continuity/last_bundle_manifest.json`
- `scripts/end_of_day.sh`

## Candidate 2: Canonical Documentation

- Verdict: `CORRECTIONS REQUIRED BEFORE COMMIT`
- File count: `4`
- Notes: Canonical sync validation currently determines whether branch and HEAD are synchronized.

### Files

- `DEVELOPMENT_ROADMAP.md`
- `PROJECT_STATE.md`
- `PROJECT_STATUS.md`
- `docs/NEXT_SESSION_HANDOFF.md`

## Candidate 3: General Documentation

- Verdict: `REVIEW AND PARTITION`
- File count: `14`
- Notes: Group runbooks and specifications by feature or workflow.

### Files

- `docs/PULL_SLEEPER_WAIVER_WIRE_WEEKS_1_3_PROMPT.md`
- `qa-work/champ-w17/analyst/BRIEF.md`
- `qa-work/champ-w17/analyst/REVIEW.md`
- `qa-work/champ-w17/engine/DESIGN.md`
- `qa-work/champ-w17/engine/REVIEW.md`
- `qa-work/champ-w17/guardian/REVIEW.md`
- `qa-work/champ-w17/integrity/AVAILABILITY.md`
- `qa-work/champ-w17/integrity/REVIEW.md`
- `qa-work/champ-w17/qa/R1/QA_R1_NOTES.md`
- `qa-work/champ-w17/qa/R2/QA_R2_NOTES.md`
- `qa-work/waivers-final/analyst/ANALYST_FINAL_REVIEW.md`
- `qa-work/waivers-final/engine/NOTES.md`
- `qa-work/waivers-final/integrity/INTEGRITY_REPORT.md`
- `qa-work/waivers-final/ux/REPORT.md`

## Candidate 4: Production Source

- Verdict: `HUMAN REVIEW REQUIRED`
- File count: `113`
- Notes: Pair only with directly related tests after reviewing intent.

### Files

- `qa-work/champ-w17/analyst/pull_sleeper.py`
- `qa-work/champ-w17/analyst/q.py`
- `qa-work/champ-w17/analyst/team_live.html`
- `qa-work/champ-w17/analyst/waivers_live.html`
- `qa-work/champ-w17/analyst/waivers_v2.html`
- `qa-work/champ-w17/engine/probe_qb2.py`
- `qa-work/champ-w17/engine/probe_review.py`
- `qa-work/champ-w17/engine/waivers_live.html`
- `qa-work/champ-w17/guardian/cmp/conftest.py`
- `qa-work/champ-w17/guardian/cmp/head_wrd.py`
- `qa-work/champ-w17/guardian/cmp/test_head_roster_copy.py`
- `qa-work/champ-w17/guardian/cmp_pp/conftest.py`
- `qa-work/champ-w17/guardian/cmp_pp/head_pp.py`
- `qa-work/champ-w17/guardian/cmp_pp/test_head_pp_copy.py`
- `qa-work/champ-w17/guardian/diff_paths.py`
- `qa-work/champ-w17/guardian/probe_edge.py`
- `qa-work/champ-w17/guardian/probe_r2.py`
- `qa-work/champ-w17/integrity/q.py`
- `qa-work/champ-w17/integrity/waivers_live.html`
- `qa-work/champ-w17/qa/R1/live_waivers.html`
- `qa-work/champ-w17/qa/R1/live_waivers_lac.html`
- `qa-work/champ-w17/qa/R1/test_champ_qa_r1.py`
- `qa-work/champ-w17/qa/R2/live_waivers.html`
- `qa-work/champ-w17/qa/R2/live_waivers_lac.html`
- `qa-work/champ-w17/qa/R2/test_champ_qa_r2.py`
- `qa-work/champ-w17/qa/R3/live_waivers.html`
- `qa-work/champ-w17/qa/R3/live_waivers_lac.html`
- `qa-work/champ-w17/qa/R3/test_champ_qa_r3.py`
- `qa-work/champ-w17/qa/live_waivers.html`
- `qa-work/champ-w17/qa/live_waivers_lac.html`
- `qa-work/champ-w17/qa/test_champ_qa.py`
- `qa-work/champ-w17/ux/probe.py`
- `qa-work/champ-w17/ux/probe2.py`
- `qa-work/champ-w17/ux/waivers.html`
- `qa-work/def_live_consistency.py`
- `qa-work/dp-cache-qa/mode_wrapper.py`
- `qa-work/dp-cache-qa/probe_cache.py`
- `qa-work/dp-cache-qa/probe_fix2.py`
- `qa-work/dp-cache-qa/probe_live_meta.py`
- `qa-work/dp-cache-qa/qa_guard_plugin.py`
- `qa-work/dp-cache-qa/qa_guard_plugin2.py`
- `qa-work/dp-cache-qa/render_pages.py`
- `qa-work/dp-cache-qa/render_role_macro.py`
- `qa-work/dp-cache-qa/test_w5_flake_diag.py`
- `qa-work/dp-cache/waivers.html`
- `qa-work/live_smoke_def.py`
- `qa-work/phase2-qa/live_position_consistency.py`
- `qa-work/phase2-qa/test_probe_phase2.py`
- `qa-work/phase2/capture_plugin.py`
- `qa-work/phase2/probe_def_out.py`
- `qa-work/phase2/probe_dp_ids.py`
- `qa-work/phase2/probe_live_state.py`
- `qa-work/phase2/probe_matchup.py`
- `qa-work/phase2/probe_opp.py`
- `qa-work/phase2/probe_pos.py`
- `qa-work/phase2/probe_proj.py`
- `qa-work/phase2/probe_stable.py`
- `qa-work/phase2/probe_summary.py`
- `qa-work/phase2/probe_timing.py`
- `qa-work/phase2/probe_xwalk.py`
- `qa-work/phase2/probe_xwalk2.py`
- `qa-work/probe_def_integration.py`
- `qa-work/probe_def_rec.py`
- `qa-work/probe_def_round2.py`
- `qa-work/probe_def_round3.py`
- `qa-work/team_live.html`
- `qa-work/waivers-audit/ux/waivers.html`
- `qa-work/waivers-audit/waivers_live.html`
- `qa-work/waivers-final/analyst/team_live.html`
- `qa-work/waivers-final/analyst/waivers_live.html`
- `qa-work/waivers-final/director/waivers.html`
- `qa-work/waivers-final/director/waivers_after_fix.html`
- `qa-work/waivers-final/director/waivers_final.html`
- `qa-work/waivers-final/engine/probe_restrictions.py`
- `qa-work/waivers-final/engine/waivers_live.html`
- `qa-work/waivers-final/integrity/waivers_live.html`
- `qa-work/waivers-final/qa/live_html_check.py`
- `qa-work/waivers-final/qa/live_text_probe.py`
- `qa-work/waivers-final/qa/test_waivers_final_qa.py`
- `qa-work/waivers-final/qa/test_waivers_final_recheck.py`
- `qa-work/waivers-final/qa/test_waivers_revalidation.py`
- `qa-work/waivers-final/qa/waivers_live.html`
- `qa-work/waivers-final/qa/waivers_live_final.html`
- `qa-work/waivers-final/qa/waivers_live_final_sel_CLE.html`
- `qa-work/waivers-final/qa/waivers_live_rc.html`
- `qa-work/waivers-final/qa/waivers_live_rc_sel_LAC.html`
- `qa-work/waivers-final/qa/waivers_live_rerun.html`
- `qa-work/waivers-final/qa/waivers_live_reval.html`
- `qa-work/waivers-final/qa/waivers_live_reval2.html`
- `qa-work/waivers-final/qa/waivers_live_reval2_sel_CIN_drop.html`
- `qa-work/waivers-final/qa/waivers_live_sel_2216.html`
- `qa-work/waivers-final/qa/waivers_live_sel_6770.html`
- `qa-work/waivers-final/qa/waivers_live_sel_CLE.html`
- `qa-work/waivers-final/qa/waivers_live_sel_LAC.html`
- `qa-work/waivers-final/qa/waivers_live_sel_NO.html`
- `qa-work/waivers-final/ux/waivers_live.html`
- `qa-work/waivers-w1-qa/probe_low_cost.py`
- `qa-work/waivers-w1-qa/probe_low_cost_v2.py`
- `qa-work/waivers-w1-qa/waivers_live.html`
- `qa-work/waivers-w1-qa/waivers_live2.html`
- `qa-work/waivers-w1/probe_route_lean.py`
- `qa-work/waivers-w1/team_final.html`
- `qa-work/waivers-w1/team_fix.html`
- `qa-work/waivers-w1/team_fix2.html`
- `qa-work/waivers-w1/team_live.html`
- `qa-work/waivers-w1/waivers_final.html`
- `qa-work/waivers-w1/waivers_final_lac.html`
- `qa-work/waivers-w1/waivers_fix.html`
- `qa-work/waivers-w1/waivers_fix2.html`
- `qa-work/waivers-w1/waivers_fix3.html`
- `qa-work/waivers-w1/waivers_live.html`
- `qa-work/waivers-w1/waivers_r2.html`
- `qa-work/waivers-w1/waivers_r2_lac.html`

## Candidate 5: Audit Evidence

- Verdict: `SEPARATE EVIDENCE REVIEW`
- File count: `1`
- Notes: Keep generated evidence separate from production implementation.

### Files

- `audit/f3_b31/postgres_parity/verification_blocked.json`

## Candidate 6: Recovery and Automation Utilities

- Verdict: `DURABLE OR TEMPORARY REVIEW`
- File count: `1`
- Notes: Separate durable tools from one-time repair and discovery scripts.

### Files

- `scripts/update_canonical_head.py`

## Excluded From Automatic Commit Candidates

### Sensitive or Never Commit

- None

### Deleted Files Requiring Manual Review

- None

### Unknown or Human Review Required

- `??` `artifacts/json/VALIDATION_REPORT.json`
- `??` `artifacts/rehearsal/rehearsal_sleeper_json.json`
- `??` `artifacts/ux3_transaction_payload_capture_20260913.json`
- `??` `collect_batch_b_evidence.sh`
- `??` `data/sleeper_waiver_wire_2026_wk1_wk2_stats_wk3_projections.json`
- `??` `qa-work/champ-w17/analyst/raw/league.json`
- `??` `qa-work/champ-w17/analyst/raw/matchups16.json`
- `??` `qa-work/champ-w17/analyst/raw/meta.json`
- `??` `qa-work/champ-w17/analyst/raw/players.json`
- `??` `qa-work/champ-w17/analyst/raw/proj16.json`
- `??` `qa-work/champ-w17/analyst/raw/proj17.json`
- `??` `qa-work/champ-w17/analyst/raw/rosters.json`
- `??` `qa-work/champ-w17/analyst/raw/state.json`
- `??` `qa-work/champ-w17/analyst/raw/tx1.json`
- `??` `qa-work/champ-w17/analyst/raw/tx10.json`
- `??` `qa-work/champ-w17/analyst/raw/tx11.json`
- `??` `qa-work/champ-w17/analyst/raw/tx12.json`
- `??` `qa-work/champ-w17/analyst/raw/tx13.json`
- `??` `qa-work/champ-w17/analyst/raw/tx14.json`
- `??` `qa-work/champ-w17/analyst/raw/tx15.json`
- `??` `qa-work/champ-w17/analyst/raw/tx16.json`
- `??` `qa-work/champ-w17/analyst/raw/tx17.json`
- `??` `qa-work/champ-w17/analyst/raw/tx2.json`
- `??` `qa-work/champ-w17/analyst/raw/tx3.json`
- `??` `qa-work/champ-w17/analyst/raw/tx4.json`
- `??` `qa-work/champ-w17/analyst/raw/tx5.json`
- `??` `qa-work/champ-w17/analyst/raw/tx6.json`
- `??` `qa-work/champ-w17/analyst/raw/tx7.json`
- `??` `qa-work/champ-w17/analyst/raw/tx8.json`
- `??` `qa-work/champ-w17/analyst/raw/tx9.json`
- `??` `qa-work/champ-w17/analyst/raw/users.json`
- `??` `qa-work/champ-w17/analyst/raw/winners_bracket.json`
- `??` `qa-work/champ-w17/analyst/team_live.txt`
- `??` `qa-work/champ-w17/analyst/waivers_live.txt`
- `??` `qa-work/champ-w17/analyst/waivers_v2.txt`
- `??` `qa-work/champ-w17/guardian/cmp/diff_log.jsonl`
- `??` `qa-work/champ-w17/guardian/cmp_pp/diff_log.jsonl`
- `??` `qa-work/champ-w17/integrity/league.json`
- `??` `qa-work/champ-w17/integrity/matchups_w16.json`
- `??` `qa-work/champ-w17/integrity/players_nfl.json`
- `??` `qa-work/champ-w17/integrity/review/fetch_time.txt`
- `??` `qa-work/champ-w17/integrity/review/league_L_matchups_16.json`
- `??` `qa-work/champ-w17/integrity/review/league_L_rosters.json`
- `??` `qa-work/champ-w17/integrity/review/league_L_users.json`
- `??` `qa-work/champ-w17/integrity/review/league_L_winners_bracket.json`
- `??` `qa-work/champ-w17/integrity/review/players_nfl.json`
- `??` `qa-work/champ-w17/integrity/review/state_nfl.json`
- `??` `qa-work/champ-w17/integrity/rosters.json`
- `??` `qa-work/champ-w17/integrity/sleeper_fetch_time.txt`
- `??` `qa-work/champ-w17/integrity/state_nfl.json`
- `??` `qa-work/champ-w17/integrity/tx_w1.json`
- `??` `qa-work/champ-w17/integrity/tx_w10.json`
- `??` `qa-work/champ-w17/integrity/tx_w11.json`
- `??` `qa-work/champ-w17/integrity/tx_w12.json`
- `??` `qa-work/champ-w17/integrity/tx_w13.json`
- `??` `qa-work/champ-w17/integrity/tx_w14.json`
- `??` `qa-work/champ-w17/integrity/tx_w15.json`
- `??` `qa-work/champ-w17/integrity/tx_w16.json`
- `??` `qa-work/champ-w17/integrity/tx_w17.json`
- `??` `qa-work/champ-w17/integrity/tx_w2.json`
- `??` `qa-work/champ-w17/integrity/tx_w3.json`
- `??` `qa-work/champ-w17/integrity/tx_w4.json`
- `??` `qa-work/champ-w17/integrity/tx_w5.json`
- `??` `qa-work/champ-w17/integrity/tx_w6.json`
- `??` `qa-work/champ-w17/integrity/tx_w7.json`
- `??` `qa-work/champ-w17/integrity/tx_w8.json`
- `??` `qa-work/champ-w17/integrity/tx_w9.json`
- `??` `qa-work/champ-w17/integrity/users.json`
- `??` `qa-work/champ-w17/integrity/winners_bracket.json`
- `??` `qa-work/champ-w17/ux/desktop_first.png`
- `??` `qa-work/champ-w17/ux/desktop_full.png`
- `??` `qa-work/champ-w17/ux/desktop_plan_rows.png`
- `??` `qa-work/champ-w17/ux/desktop_semifinal_view.png`
- `??` `qa-work/champ-w17/ux/mobile_first.png`
- `??` `qa-work/champ-w17/ux/mobile_full.png`
- `??` `qa-work/champ-w17/ux/mobile_plan_rows.png`
- `??` `qa-work/champ-w17/ux/mobile_semifinal_view.png`
- `??` `qa-work/phase2/q.sh`
- `??` `qa-work/waivers-audit/waivers_live.txt`
- `??` `qa-work/waivers-final/integrity/available_check.json`
- `??` `qa-work/waivers-final/integrity/sleeper_fetch_time.txt`
- `??` `qa-work/waivers-final/integrity/sleeper_league.json`
- `??` `qa-work/waivers-final/integrity/sleeper_players_nfl.json`
- `??` `qa-work/waivers-final/integrity/sleeper_rosters.json`
- `??` `qa-work/waivers-final/integrity/sleeper_state_nfl.json`
- `??` `qa-work/waivers-final/integrity/sleeper_transactions_w15.json`
- `??` `qa-work/waivers-final/integrity/sleeper_transactions_w16.json`
- `??` `qa-work/waivers-final/integrity/sleeper_users.json`
- `??` `qa-work/waivers-final/integrity/waivers_live.txt`
- `??` `qa-work/waivers-final/ux/desktop_first_screen.png`
- `??` `qa-work/waivers-final/ux/desktop_full.png`
- `??` `qa-work/waivers-final/ux/desktop_waiver_plan.png`
- `??` `qa-work/waivers-final/ux/mobile_first_screen.png`
- `??` `qa-work/waivers-final/ux/mobile_full.png`
- `??` `qa-work/waivers-final/ux/mobile_market_table_open.png`
- `??` `qa-work/waivers-final/ux/mobile_waiver_plan.png`

### Generated Outputs

- ` M` `notebook_bundle.tar.gz`
- ` M` `notebook_bundle/BUNDLE_MANIFEST.json`
- ` M` `notebook_bundle/BUNDLE_VALIDATION.json`
- ` M` `notebook_bundle/BUNDLE_VALIDATION.md`
- ` M` `notebook_bundle/CANONICAL_SYNC_VALIDATION.json`
- ` M` `notebook_bundle/CANONICAL_SYNC_VALIDATION.md`
- ` M` `notebook_bundle/CHANGE_REPORT.json`
- ` M` `notebook_bundle/CHANGE_REPORT.md`
- ` M` `notebook_bundle/DEVELOPMENT_ROADMAP.md`
- ` M` `notebook_bundle/IMPLEMENTATION_INVENTORY.md`
- ` M` `notebook_bundle/NEXT_SESSION_HANDOFF.md`
- ` M` `notebook_bundle/PARITY_STATUS.md`
- ` M` `notebook_bundle/PREVIOUS_BUNDLE_MANIFEST.json`
- ` M` `notebook_bundle/PROJECT_STATE.md`
- ` M` `notebook_bundle/PROJECT_STATUS.md`
- ` M` `notebook_bundle/REPOSITORY_CHECKPOINT.md`
- ` M` `notebook_bundle/TEST_INVENTORY.md`

### Temporary Patches

- `??` `restore-needs.patch`
- `??` `ux2_team_needs_summary.patch`

### Backups and Archives

- None
