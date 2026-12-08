## Current Defects and QA Findings

## Fantasy Intelligence 2.0 Defect Priority

Prioritize defects that prevent a manager from making a supported weekly or season decision: broken core pages, missing persisted history, ownership or identity errors, misleading authority, stale evidence, recovery failures, and confusing action-first presentation. Defer enterprise or process-only defects unless they affect data truth, safety, recovery, or manager value.

## Evidence-first defect rule

When authority is blocked, defect acceptance must distinguish unsafe authority from lost usefulness. Preserve fail-closed behavior for rank, score, confidence, recommendation, probability, authority, and freshness claims, while exposing supported preliminary evidence with its evidence level, sample, freshness, limitations, and recommendation impact. “Unavailable” is correct only when no meaningful supported evidence exists.

Navigation simplification and legacy-page disposition are planned work only. They do not close, downgrade, or otherwise change any existing defect status.

### Status rules
- **REPORTED:** observed during hands-on QA but not yet reproduced in a controlled test.
- **REPRODUCED:** confirmed on the active route with evidence.
- **IN PROGRESS:** implementation work has started.
- **VALIDATED:** focused tests and required active-route verification passed.
- **CLOSED:** repair is committed and continuity validation passed.
- **NOT REPRODUCIBLE:** investigated but not confirmed, with evidence recorded.

### P0: Trust and invalid-decision risk

#### UXQA-001: Rostered players appear in waiver recommendations
- Status: CLOSED
- Page: Waiver and FAAB Center
- Risk: Invalid add advice and loss of trust.
- Required proof: Current league ownership map from Sleeper, service test, route test, and rendered-page verification.
- Acceptance: Every recommended player is absent from every active league roster; unverified ownership blocks the list.
- Validation evidence (UX.3): Stable Sleeper player IDs control candidate publication and roster exclusion. Current Sleeper roster retrieval is FRESH under `integrity.roster.v1`, coverage is COMPLETE at 10/10 rosters, and availability is explicitly derived from current league rosters and the supported player pool. The focused UX.3 suite passed 78 tests. Active `/waivers` and `/gm` rendered supported states with published stable IDs, visible ownership source/freshness, visible derived-availability source, and collapsed identity diagnostics. Published IDs had an empty intersection with active-roster IDs.
- Failure behavior: Missing or stale retrieval time, unavailable player universe, incomplete or contradictory roster coverage, unresolved/ambiguous identity, unsupported candidate identity, and rostered IDs fail closed. Unsupported optional candidate fields remain explicitly unavailable rather than invented.
- Closure requirement: a reviewed commit boundary and canonical/continuity validation.
- Closure evidence (2026-11-20): the repair boundary is committed in `79be2ff` (`feat(waivers): add roster-safe decisions and league FAAB evidence`) after exact-path staged review (17 files, byte-identical to the validated working files; `git diff --cached --check` clean). On that commit, `/waivers` builds candidates from Sleeper's current player catalog minus every player on any league roster, including reserve and taxi (`waiver.candidate_universe.v1`), and `/gm` keeps the unchanged UX.3 pool. Service tests (`tests/test_waiver_candidate_universe.py::test_players_on_any_league_roster_including_reserve_and_taxi_are_excluded`, `::test_unavailable_incomplete_or_stale_ownership_blocks_publication`, and `::test_duplicate_roster_or_ownership_data_fails_closed`) and route tests (`tests/test_waiver_availability.py::test_w2_player_rostered_anywhere_in_the_league_is_never_published`, `::test_waiver_route_ownership_blocked_publishes_no_candidates_or_comparisons`, and `::test_waiver_route_verdict_is_blocked_when_ownership_cannot_be_verified`) passed within the 464-test focused set. Live read-only rendering of committed `79be2ff` against the current Sleeper ownership map (10 rosters; 141 rostered IDs, including reserve and taxi): `/waivers` returned HTTP 200 with 761 published candidates and none rostered, and `/gm` returned HTTP 200 with 20 published and 5 shown candidates and none rostered. Canonical and bundle validation passed at `79be2ff` before the documentation commit (`tools/validate_notebook_bundle.py` PASS; `tools/validate_canonical_sync.py` PASS with branch, HEAD, and Next milestone synchronized and sensitive patterns absent); the following continuity run records its own result.

#### UXQA-002: Data freshness is unclear or stale across core pages
- Status: VALIDATED
- Pages: All six season-management pages
- Risk: Lineup, waiver, trade, and injury decisions may use outdated facts.
- Required proof: Field-to-source inventory, retrieved-at timestamp, age, freshness state, stale threshold, and failure behavior.
- Acceptance: Every decision-critical field is current, explicitly aging, stale, unavailable, or blocked.
- Additional My Team finding: The page must show health source, age or last-verified time, freshness, and the recommendation impact of stale or unavailable evidence.
- Current Trade Center boundary: UX.4.1 through UX.4.12 validate shared freshness, source, timestamp, completeness, lineage, impact, and fail-closed publication through focused writer, enrichment, template, controlled-browser, and live all-partner dropdown evidence. The timestamp schema is applied and authoritative imports populated supported retrieval times. READY, READY-empty, DEGRADED, BLOCKED, unsupported partner fit, and identity ambiguity are distinct. Trade recommendations remain read-only; feasibility, acceptance, negotiation, and rest-of-season impact remain explicitly unavailable when unsupported.
- Schedule evidence (2026-11-16; committed in `695ff74` and `a306f3a`): NFL schedule and kickoff evidence now has an approved threshold (`schedule.evidence.v1` = 86400 seconds) and an automated nflverse source refreshed by a six-hour user systemd timer. The latest run published 272 games and 32 byes with distinct `source_recorded_at` and `retrieved_at`, FRESH and COMPLETE. Stale, missing, or contradictory schedule evidence makes affected players LOCK_UNVERIFIED on `/team`. This strengthens the evidence; it does not by itself satisfy CLOSED for this multi-page defect, so the status is unchanged.

#### UXQA-003: Ownership, eligibility, health, matchup, and lineage contain unknown or stale states
- Status: VALIDATED
- Pages: My Team, Weekly Lineup Intelligence, Waiver and FAAB Center, Weekly Command Center
- Risk: Recommendations may appear authoritative without required evidence.
- Additional My Team finding: Unknown health and missing matchup evidence are visible, but their manager-facing effect must be consistently targeted to each affected recommendation.
- Required repair: Reduce confidence, use MONITOR, make the affected component unavailable, or block the exact recommendation according to the evidence contract. Unknown health may not be displayed as healthy.
- Required proof: Health and matchup service tests, route-payload tests, defensive template tests, and rendered `/team` verification.
- Acceptance: Unknown evidence reduces confidence or blocks the affected recommendation, with a manager-facing explanation.
- Lock evidence (2026-11-16; committed in `a306f3a`): unverifiable kickoff state is LOCK_UNVERIFIED with a manager-facing reason and INSUFFICIENT_EVIDENCE decision confidence, and no START/SIT change involving that player is recommended. Locked starters stay pinned and locked bench players cannot enter. Focused lock tests and a live `/team` render (Week 10 complete, 14 LOCKED from the automated schedule) passed on the working tree. The status is unchanged; this lock repair alone does not satisfy CLOSED for the broader defect.

### P1: Recommendation correctness and completeness

#### UXQA-004: Team needs are incomplete or inconsistent
- Status: VALIDATED
- Pages: My Team, Waiver and FAAB Center, Trade Target Center, Weekly Command Center
- Required positions: QB, RB, WR, TE, FLEX, K, DEF
- Strategy: Active Full-PPR league settings
- Additional My Team finding: The rendered summary can identify a position as an add-depth priority while the detailed positional table presents the same position as unqualified COVERED.
- Required repair: Use one shared result and distinguish minimum starter coverage, desired depth, strategic weakness, injury-driven need, bye-week risk, FLEX competition, and unavailable analysis when supported.
- Required proof: Service consistency tests, route-payload tests, cross-page contract tests, and rendered `/team` verification.
- Acceptance: One shared Team Needs result is used across all relevant pages, explains need drivers, and cannot produce contradictory summary and detail states.

#### UXQA-005: Lineup decisions use ambiguous language
- Status: VALIDATED
- Page: Weekly Lineup Intelligence (now `/team#lineup`; `/lineup` redirects there)
- Problem: HOLD does not clearly mean start, sit, flex, or monitor.
- Acceptance: Decisions use START, SIT, FLEX, or MONITOR with explicit criteria and confidence.
- Current evidence (2026-11-16; committed in `a306f3a`): `services/lineup_decision_intelligence.py` emits only START, FLEX, SIT, and MONITOR, each with a reason and categorical decision confidence. Controlled `/team` route tests assert START/SIT wording, rendered decision confidence, and no HOLD (`tests/test_ux5_lineup_route_contract.py`). Live `/team` on the current code rendered START/FLEX and no HOLD, but only in the week-complete state.
- Live pre-kickoff evidence (2026-11-19; committed code, HEAD `95acb9c` at render time): the live HTTPS `/team` was served by a process started at 08:07:02 UTC, after the last code change, with no tracked code differing from HEAD. At 13:38 UTC it returned HTTP 200 for Week 11 before kickoff (Pre-kickoff · 13 open · 1 bye). All 9 lineup slots showed START or FLEX with a status criterion and decision confidence (NOT APPLICABLE or INSUFFICIENT EVIDENCE), the 5 contested slots showed "Why this player" reasons with confidence reasons, and HOLD did not appear. `tests/test_ux5_lineup_route_contract.py` passed (23) on the same code.
- Independent re-verification (2026-11-19 18:08:01 UTC; HEAD `b8b8f6d`, committed 17:57:55 UTC): the serving process started at 17:03:45 UTC and no tracked code differs from HEAD. Live HTTPS `/team` returned HTTP 200 for Week 11 before kickoff (Pre-kickoff · 13 open · 1 bye; first kickoff 2026-11-20 01:15 UTC). All 9 lineup slots rendered START (8) or FLEX (1) decision chips, each with a status criterion ("No eligible alternative" or "No supported change") and decision confidence (NOT APPLICABLE or INSUFFICIENT EVIDENCE); the 5 contested slots showed "Why this player" reasons; HOLD appeared nowhere on the visible page. Bench SIT and MONITOR decisions exist in the decision contract (3 SIT and 1 MONITOR in each stored snapshot run) but are not rendered as chips, and no change pair (which renders SIT) was recommended this week.
- VALIDATED gate (satisfied 2026-11-19): a live pre-kickoff `/team` render showing START, SIT, FLEX, or MONITOR with criteria and confidence on the committed code.
- Closure requirement: VALIDATED is not CLOSED. Closure still requires a reviewed commit boundary and canonical/continuity validation.

#### UXQA-006: Scores and ranks are not interpretable
- Status: VALIDATED
- Metrics: Weekly Score, matchup rank, grade, baseline, roster fit, confidence, impact
- Additional My Team finding: Overall Grade and aggregate Weekly Starter Score remain prominent without the complete authoritative metric contract. Missing weekly evidence must not be visually indistinguishable from verified zero.
- Required repair: Remove unsupported metrics or provide definition, scale, inputs, directionality, freshness requirement, missing-data behavior, decision use, owner service or contract, and validation tests.
- Required proof: Metric-contract tests, route-payload tests, defensive template tests, and rendered `/team` verification.
- Acceptance: Each displayed metric has a definition, scale or unit, inputs, directionality, freshness requirement, missing-data behavior, decision use, owner, and validation tests. Unavailable values are distinct from verified zero.

#### UXQA-011: My Team lineup recommendations lack complete manager-facing explanation
- Status: VALIDATED
- Page: My Team
- Risk: A recommended starter may be presented without enough evidence to understand why the player was selected or how uncertainty affects the decision.
- Required repair: Each supported recommendation must include player, assigned slot, opponent, supported weekly value, matchup context, health, confidence, reason, and any targeted blocker. Health uncertainty must reduce confidence or trigger MONITOR when appropriate.
- Required proof: Recommendation-service tests, route-payload tests, defensive template tests, and rendered `/team` verification.
- Acceptance: Every supported My Team recommendation explains what to do, why, evidence confidence, and the exact impact of missing or degraded evidence.

#### UXQA-012: Waivers hid the weekly ranking rollover gap behind a generic INSUFFICIENT EVIDENCE
- Status: CLOSED (2026-12-08; committed in `4895022`)
- Page: Waiver and FAAB Center
- Reproduced (Week 14, 2026-12-08): Sleeper reported Week 14 while DynastyProcess's fresh 2026-12-08 03:20 UTC scrape still ranked only Week 13 games; 481 of 486 supported current-week rows were correctly rejected as another NFL week. The page showed only "No fresh current-week consensus ranks are available", the ranking summary said no rank "passed season and identity verification", and the timer reported the generic `CURRENT_WEEK_RANKS_UNAVAILABLE`, so a correct fail-closed state read like a broken pipeline. Week 13 showed the same gap (2026-12-01 05:41 to 2026-12-02 17:41 UTC), and the week's waiver run processed before the new rankings were published.
- Repair: the ranking evaluator reports `week_coverage` (diagnostic only); the shared decision, refresh command, and page name `CURRENT_WEEK_NOT_YET_PUBLISHED` (verdict headline WAITING FOR WEEK N RANKS; state, ranking rules, freshness limits, and authority unchanged); a read-only PLAYOFF PUSH section (`waiver.playoff_push.v1`) restates the decision with current-week and rest-of-season horizons kept apart.
- Remaining limitation: with this source, fresh current-week consensus is generally unavailable before the weekly FAAB waiver run; current-week moves (including any release of a starter) wait for it.
- Pre-waiver follow-up (2026-12-08; committed in `4895022`): the section is now the PRE-WAIVER ACTION CENTER (see PAGE_REQUIREMENTS). It shows the deadline as DEADLINE NOT VERIFIED — CHECK SLEEPER (Sleeper's API publishes none; stored transactions show 7 of the last 12 waiver runs processed Wednesday 12:11–12:12 AM Pacific, as history only), separates Week N from playoff options for RB and DEF with one action state each, and states NO SAFE DROP VERIFIED when the decision verifies no release. A fresh rest-of-season edge is at most a PRELIMINARY RECOMMENDATION while this week's ranks are missing. Defensive matchup statistics remain unsupported: the smallest verified source is nflverse `stats_team/stats_team_week_{season}.csv.gz` (52 KB, 32 teams through Week 13, `def_sacks`, `def_interceptions`, `fumble_recovery_opp`, `sacks_suffered`, `passing_interceptions`, `fumbles_lost_total`; no points allowed), not yet integrated.
- Defensive matchup follow-up (2026-12-08; committed in `4895022`): that source is now integrated as `waiver.defense_matchup_evidence.v1` (see DATA_FRESHNESS_POLICY and PAGE_REQUIREMENTS). The scheduled nflverse refresh publishes it to `instance/nflverse-team-defense.json`, and the Defense Options section compares the current defense with the top available alternative for Week N and each playoff week from observed, completed-game statistics only, naming a defense only when every observed indicator agrees. Live (Week 14): every week reads NO CLEAR WINNER for Cincinnati vs Pittsburgh. Remaining limitations: no points allowed, no projection, injuries are Sleeper's listing for screening only, and the statistics never change a decision. A pre-commit Guardian review (2026-12-08) found two medium defects, both fixed in this batch: (1) not-current evidence still marked a favored side on each indicator, and a partial read kept weeks beyond its verified boundary; (2) the defense options described releasing the starting defense when the decision's defense move released another player or used an open roster spot. Open, low severity (not fixed): a stored schedule that cannot be read is reported as "no week of this season is complete"; the not-stored fallback text names 2026 instead of the current season; a manual `refresh_opportunity_evidence.py --season` run for another year replaces the stored file until the next scheduled run restores the current season; and when the decision's move releases the starting defense, the collapsed roster-cost line under ADD A PLAYOFF DEFENSE still reads "Needs a roster spot: <defense> (protected until the Week N check)" although its summary correctly says the Priority Move covers it.
- Closure evidence (2026-12-08): the repair is committed in `4895022` (`feat(waivers): add pre-waiver action center and observed defense matchups`) after a pre-commit Guardian review and exact-path staged review (15 files; the uncommitted roster-decision test hunk excluded; `git diff --cached --check` clean). `tests/test_dynastyprocess_rankings.py::test_week_coverage_names_a_fresh_scrape_that_still_ranks_last_weeks_games`, `tests/test_dynastyprocess_rankings_refresh.py::test_last_weeks_release_never_ranks_the_new_week_until_the_new_weeks_release_is_acquired`, and `tests/test_waiver_roster_decision.py::test_the_weekly_rollover_gap_is_named_but_grants_no_current_week_authority` passed within the ten-file focused set (634 of 634 in a clean worktree of `4895022`). Live read-only rendering of committed code (2026-12-08 23:47 UTC; the running app's implementation files are identical to `4895022`): `/waivers` returned HTTP 200 with the verdict WAITING FOR WEEK 14 RANKS and the reason that Week 14 consensus ranks are not published yet. Canonical and bundle validation passed at `4895022` before the documentation commit (`tools/validate_notebook_bundle.py` PASS; `tools/validate_canonical_sync.py` PASS with branch, HEAD, and Next milestone synchronized). The rollover gap itself remains a source limitation (see Remaining limitation), and the low-severity Defensive matchup findings above stay open.

#### UXQA-013: Move Checker production check read like an executable claim for a player the decision keeps
- Status: CLOSED (2026-12-08; committed in `4895022`)
- Page: Waiver and FAAB Center (Waiver Move Checker)
- Reproduced (2026-12-08): Garrett Wilson's Move Checker read "ADD Devaughn Vele → DROP Garrett Wilson" with "FAAB: $1–$2 provisional · DEPTH_ADDITION" while the shared decision kept him (DROP STATUS NO SAME-POSITION UPGRADE, ROSTER SPOT KEEP). Recorded as the next milestone in `NEXT_SESSION_HANDOFF.md` since 2026-11-26.
- Repair: `production_check_release` (shared decision) authorizes the check's ADD → DROP wording only for the decision's own release of that player for that candidate (an executable Priority Move or a verified backup claim); otherwise the heading reads PRODUCTION EDGE OVER <player> · informational, the roster effect and suggested drop restate the decision, and the FAAB line reads "Not suggested by this informational check." The check's comparison, decisions, order, and the shared decision are unchanged.
- Closure evidence (2026-12-08): the repair is committed in `4895022` with the same review. `tests/test_waiver_roster_decision.py::test_the_production_check_may_show_a_release_only_for_the_decisions_own_add_and_drop` and `tests/test_waiver_availability.py::test_waiver_route_restates_the_shared_decision_on_a_production_check_add` passed within the same 634-test set. Live read-only rendering of committed code (2026-12-08 23:48 UTC): the Move Checker for Garrett Wilson read "PRODUCTION EDGE OVER Garrett Wilson · Devaughn Vele · observed production, informational", "No roster change from this informational check", "FAAB: Not suggested by this informational check.", and "Suggested drop: None from this informational check", and no ADD → DROP line naming him and no provisional FAAB band appeared on the page. Canonical and bundle validation passed at `4895022` before the documentation commit.

### P2: Visual clarity and page design

#### UXQA-007: Draft timestamp is shown as a raw value
- Status: REPORTED
- Page: Fantasy Intelligence Dashboard
- Acceptance: Month Day, Year, Time with an explicit Pacific Time zone label.

#### UXQA-008: Unsupported season and draft states are confusing
- Status: REPORTED
- Page: Fantasy Intelligence Dashboard
- Acceptance: Supported evidence is shown, or the field is hidden or fails closed with a useful explanation.

#### UXQA-009: Technical integrity and lineage panels do not explain fantasy impact
- Status: VALIDATED
- Pages: My Team, Weekly Lineup Intelligence, Waiver and FAAB Center, Weekly Command Center
- Additional My Team finding: Technical roster lineage is prominent and includes repeated unknown states without consistently making the fantasy impact primary.
- Required repair: Put action and impact first; collapse technical details by default; identify the exact affected recommendation; keep raw blocker codes secondary.
- Required proof: Template structure tests and rendered `/team` verification.
- Acceptance: Manager-facing impact is primary; technical details are collapsed and identify any blocked or degraded recommendation.

#### UXQA-010: Weekly Command Center is not action-first
- Status: REPORTED
- Page: Weekly Command Center
- Acceptance: Prioritized Start/Sit, Waiver/Drop, Trade Watch, Injury/Availability, Upcoming Risk, and Data Alerts sections.

### UX.2 validation matrix required for status changes

#### Metric authority
- Overall Grade is absent unless fully defined and validated.
- Aggregate Weekly Starter Score is absent unless fully defined and validated.
- Missing weekly evidence renders Unavailable, not numeric zero.
- Verified zero remains distinguishable from unavailable.
- Projection and evidence confidence render separately.
- Matchup Rank meaning, population, directionality, and unavailable behavior are explicit.

#### Team Needs
- QB, RB, WR, TE, FLEX, K, and DEF are represented for supported Full-PPR settings.
- Starter coverage and depth target are separate states.
- Summary and detail consume the same result and cannot contradict each other.
- League-settings or roster-truth failures make affected calculations unavailable.
- Need drivers are manager-facing and evidence-based.

#### Health and freshness
- Unknown health is not converted to healthy.
- Stale or unavailable health reduces confidence or blocks the affected recommendation.
- Health source, age, freshness, and last-verified information reach the template when available.
- Failed refreshes do not make stale cache appear current.
- Only affected recommendations are degraded.

#### Recommendation behavior
- Complete evidence produces a decision, confidence, and reason.
- Material health uncertainty produces MONITOR or reduced confidence.
- Missing required evidence blocks the affected recommendation.
- Route payloads carry supported player, slot, opponent, value, health, confidence, reason, and blockers.
- The recommended lineup respects active league slots.

### UX.2.1 hardening findings

- Compact recommendation, trust, risk, bench, Team Needs, and roster-outlook presentation is in progress for My Team.
- This hardening work supplements the validated UX.2 correctness boundary and does not reopen validated correctness defects.
- The All-Season Usability Gate passed with isolated fresh desktop and 390px browser captures for all required states; UX.2.1 remains separate from defect closure.

### UX.2.1C owner finding: health source freshness

- Root cause repaired: `/team` now wires the authoritative `injury_reports` source and latest `report_date` into Team Health instead of hard-coding unavailable freshness.
- Current repository data reports the latest injury report date as `2026-09-07`, so the page truthfully renders `STALE`; this is a source-freshness condition, not a UI placeholder.
- Owner acceptance remains pending.

#### Presentation and active-route proof
- The priority action appears before technical diagnostics.
- Technical lineage is collapsed by default.
- Manager-facing blocker impact is visible without opening raw lineage.
- `/team` renders supported, degraded, unavailable, and blocked states correctly.
- The final render contains no unexplained grade, undefined aggregate score, contradictory Team Needs message, or supported recommendation without confidence and reason.

### Closure evidence required

A defect may move to REPRODUCED only after controlled active-route evidence confirms it. A defect may move to IN PROGRESS only after implementation work starts. A defect may move to VALIDATED only when focused tests and required active-route verification pass. A defect may move to CLOSED only after the intended commit is reviewed and canonical and bundle validation pass.
