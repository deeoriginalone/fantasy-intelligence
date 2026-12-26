# Metric Definitions and Display Contract

## Fantasy Intelligence 2.0 Metric Direction

Metrics exist only to improve a league-specific manager decision. Keep metric displays understandable, informational where authority is incomplete, and fail closed when inputs are missing or contradictory. No metric may imply ranking, confidence, probability, FAAB, or recommendation authority beyond its documented contract.

## Evidence-first architecture

The product follows `DATA -> EVIDENCE -> CONFIDENCE -> MODEL -> DECISION`. Fantasy Intelligence is a personal, single-manager, read-only decision-support application. Authority and usefulness are separate; authority completion alone is not a recommendation prerequisite.

Repository-wide recommendation states:
- **ESTABLISHED** -> **RECOMMENDATION** when the applicable supporting contract is complete.
- **PRELIMINARY** -> **RECOMMENDATION WITH DISCLOSURE** when useful, truthful inputs exist but authority is incomplete.
- **INSUFFICIENT** -> **NO RECOMMENDATION** when inputs cannot support a meaningful recommendation.
- **CONTRADICTORY** -> **BLOCKED** when supported facts conflict.

A `PRELIMINARY` recommendation requires verified identity and ownership, disclosed evidence level, freshness, and limitations, and a read-only presentation that cannot create an incorrect fantasy decision. Disclose confidence rationale when available; never fabricate confidence, freshness, probability, authority, identity, or evidence. `BLOCKED` is reserved for unresolved identity or ownership, contradictory or corrupted evidence, unsafe recommendation risk, or transaction-safety risk. Missing authority paperwork or a threshold sign-off alone is not a blocker when the underlying evidence may truthfully be used and the preliminary recommendation remains safe; prohibited or unpermitted use remains blocked. Use `INSUFFICIENT` when evidence is too weak or missing for a meaningful recommendation. Specific metric/page contracts may restrict an individual signal to context-only when that signal alone cannot safely support a recommendation.

## Rule

A metric must not be displayed as authoritative until its implementation documents the fields below and the related tests pass.

Required definition fields:

- Name
- Purpose
- Scale or unit
- Inputs
- Directionality
- Freshness requirement
- Missing-data behavior
- Decision use
- Owner service or contract
- Validation tests

Multi-source corroboration does not authorize a metric by itself. For every metric, document the source owner, permitted secondary sources, agreement rule, conflict behavior, identity join, freshness requirement, missing-data behavior, and recommendation effect. Source disagreement must remain visible and fail closed; values must not be averaged away. Yahoo-derived evidence is `UNKNOWN PENDING API VERIFICATION` and cannot change a metric, score, ranking, confidence, or recommendation until its consumer contract and tests authorize that effect.

## Weekly Score

- Status: Weekly Score v2 (`weekly-score.v2`) is PRELIMINARY / INFORMATIONAL_ONLY / SHADOW. It is defined and implemented as evidence only and is not authoritative.
- Purpose: Current-week projected fantasy output under the active Sleeper league scoring settings.
- Scale or unit: Fantasy points for the current NFL week (`fantasy_points`).
- Directionality: Higher projected fantasy points are better projected output.
- Inputs: Only the league-scored current-week provider projection from `build_player_projection`: the JerryGM `jgm_baseline` projected stat line rescored with the league's Sleeper scoring settings under `league-scored-projection.v1`, used as-is. It never divides a season projection by 17, never applies the matchup modifier or a second health multiplier, never converts ECR/rank to points, never averages sources, and never uses `players.projected_points`, historical data, or a stored snapshot as input.
- Identity: Exact Sleeper player ID through the existing JerryGM identity contract (team defenses by their documented `DST-<team>` GSIS ID); no name matching.
- Season/week: Must exactly match the verified current season and week of the lineup decision; a mismatch is BLOCKED.
- Timestamps: `source_generated_at` is the provider `generatedAt`; `retrieved_at` is the local retrieval time, kept separately.
- Freshness requirement: Age counts only under an explicitly supplied, verified JerryGM threshold. None is approved, so `freshness_state` is `UNAVAILABLE`, the threshold is `UNAPPROVED`, and the blocker `JERRYGM_FRESHNESS_THRESHOLD_UNVERIFIED` is exposed. No numeric threshold is set here.
- Exact versus partial scoring: An exact value exists only when league scoring is COMPLETE (normally QB/RB/WR/TE). When the stat line cannot reproduce a league rule exactly (commonly K and DEF), the state is DEGRADED, the value is null, and the existing range is shown (for example, 8.39–9.04 pts, partial scoring); a midpoint is never used as the score.
- Missing-data behavior: A missing, stale, blocked, or mismatched projection has a null value with state UNAVAILABLE, STALE, or BLOCKED and a manager-facing reason; it is never zero. A verified provider zero stays 0.0.
- Decision use: None. The score lives in its own `weekly_score_v2` field and never selects players, orders slots or the bench, changes decision confidence, ECR authority, kickoff locks, thresholds, or transactions. Before it could gain selection authority it needs an approved JerryGM freshness threshold, completed multi-week forward validation, and an explicit authority decision, including how partial K/DEF ranges would compete.
- Display: My Team shows it once per starting slot as "Weekly projection" (replacing the duplicate league-scored projection line) with "Preliminary" or "Partial scoring" and "informational only"; definition, coverage, freshness, and authority appear in collapsed diagnostics.
- Forward validation: Pre-kickoff snapshots (`lineup.forward_validation.snapshot.v2`) store the value or range, state, evidence level, recommendation impact, source, generated and retrieved times, season/week, scoring context and contract, completeness, freshness, blockers, and contract ID. The post-week review shows it beside final Sleeper points; because an exact v2 value is the league-scored projection, the existing projection difference is its difference. Ranges are never differenced, one week never rates projection quality, and snapshots captured before v2 show it as not captured.
- Legacy selection value (v1, `REPOSITORY_WEEKLY_SCORE`): season projection (`players.projected_points`) ÷ 17 × (1 + matchup modifier) × health multiplier, in weekly value points. It remains the only value lineup selection uses, and live My Team withholds it (`PROJECTION_AUTOMATED_SOURCE_UNAVAILABLE`) because it has no approved automated weekly input. Its unit differs from v2, so the two are never compared, differenced, or substituted.
- Owner service or contract: `services.lineup_projection.build_weekly_score_v2` and `weekly_score_v2_basis`, attached by `services.lineup_decision_intelligence` as `players[].weekly_score_v2` and `weekly_score_v2_basis`.
- Validation tests: `tests/test_lineup_projection_foundation.py` (exact value, no ÷ 17, no matchup or health adjustment, K/DEF ranges, missing and verified zero, freshness and authority), `tests/test_lineup_decision_intelligence.py` (selection and confidence invariance, ECR display-only, `/team` display), and `tests/test_lineup_forward_validation.py` (snapshot contract, older snapshots, ranges never differenced).

## Provider Full-PPR Projection (JerryGM)
- Status: PRELIMINARY, INFORMATIONAL_ONLY on changed `/team` slots. One live read-only response verified the endpoint and response shape; 13 of 14 current Sleeper roster IDs resolved uniquely. One was unmatched. The projection is shown as provider evidence only; it does not influence decisions or confidence.
- Purpose: Supply a provider-named per-game projection for explaining a changed-slot Start/Sit decision; it is not the repository Weekly Score.
- Scale or unit: `projectedPPG`, fantasy points per game, under the echoed `ppr`, `half`, or `standard` preset.
- Source: `GET https://api.jerrygm.com/api/ext/v1/projections` with `season`, `week`, `scoring`, explicit `ids`, and `idType=sleeper`; require response `source=jgm_baseline`, echoed season/week/scoring, `generatedAt`, non-degraded response, and exactly one row per requested Sleeper ID.
- Identity: Exact Sleeper ID only. No name matching. Missing IDs or duplicate returned mappings are unavailable/blocked.
- Freshness: Age from provider `generatedAt`, not local retrieval time. Current-use freshness is `UNAVAILABLE` unless a verified JerryGM-specific threshold ID and maximum age are explicitly supplied; no production threshold is approved in this batch. A failed refresh has no current projection and never refreshes an older timestamp.
- Completeness and conflicts: Require finite numeric `projectedPPG`, exact season/week/scoring, supported source, and source attribution. Missing, mismatched, degraded, ambiguous, nonnumeric, NaN, or infinite values are unavailable/blocked; preserve verified zero. No provider averaging or cross-week/scoring joins.
- Free use: The Free API plan documents 1,000 calls/month, up to 25 explicit player IDs/names per request, preset scoring only, and required attribution. Custom weights are not available on Free; the attribution returned by the API must accompany any displayed value. The live response advertised `Cache-Control: no-store, no-cache`, so the application does not cache it.
- Limitations: Yahoo API projections are not substituted; JerryGM's provider projection remains distinct from local `players.projected_points` and from Weekly Score (Weekly Score v2 uses the league-rescored stat line, not the preset `projectedPPG`). Preset points do not equal custom league scoring unless the preset exactly matches.
- Decision use: Informational explanation only. No effect on recommendation selection/order, confidence, lineup score, or transactions. The one unmatched roster ID remains unavailable; no name join is attempted.
- League-scored comparison (committed in `a306f3a`, 2026-11-16): the provider stat line is rescored locally with the league's Sleeper scoring settings (`services/league_scoring.py`, `league-scored-projection.v1`, unit fantasy points), which makes eligible FLEX positions comparable. Team defenses are requested by their documented `DST-<team>` GSIS ID. Stat-line components that cannot reproduce league scoring exactly (commonly K/DEF) keep scoring PARTIAL and are shown as a range; a missing projection is never zero. The comparison is PRELIMINARY and `INFORMATIONAL_ONLY`: the action threshold is UNAPPROVED, so a projected edge never selects players, raises decision confidence, or authorizes a lineup change. Weekly Score v2 exposes this exact value or range as a SHADOW current-week metric (see Weekly Score). Owner: `services/lineup_projection.py`; tests: `tests/test_lineup_projection_foundation.py`.
- Owner service or contract: `services.jerrygm_projections.JerryGMProjectionClient` and `build_projection_evidence`.
- Validation tests: `tests/test_jerrygm_projections.py` fixture tests for exact IDs, scoring/season/week, timestamps, explicit-threshold freshness, zero/missing/invalid values, degraded/ambiguous responses, request limits, and failed refresh; `tests/test_ux5_lineup_route_contract.py` covers Start/Sit attribution/freshness disclosure.

## Weekly Consensus Rank (Lineup Comparator)
- Status: CONTEXT ONLY on live `/team` (`owner_operations.py` passes `consensus_authority=False`; `consensus_basis.recommendation_impact` is `DISPLAY_ONLY`); never ESTABLISHED. The same-position comparator below is implemented only behind an explicit `consensus_authority=True` caller flag and is not enabled for live lineup decisions. Waiver ordering remains the separately documented use (Roster Fit).
- Purpose: Display this week's positional consensus as reference context; when explicitly enabled, order START/SIT choices between players at the same position when the repository Weekly Score selection value (legacy v1) is unavailable.
- Scale or unit: FantasyPros average expert rank within one position for the current NFL week (QB, PPR RB/WR/TE, K, and DST pages). Lower is better. It is not projected points, expected gain, or player value, and it is never converted to points; published rank-to-points fields are ignored.
- Inputs: The evaluated `this_week` horizon from `services/dynastyprocess_rankings.py`, keyed by exact Sleeper ID through its published crosswalk, exact team-defense IDs, or the owner-approved unique name/position/team rule, with season, week, PPR scoring, and source date.
- Freshness: Source date (day precision) within the 48-hour weekly limit, and season and week equal to the lineup's verified week. Ranks for games already started are withheld; ranking or started-game diagnostics never lock a player (kickoff locks come only from the automated nflverse schedule, `services/game_lock.py`). A failed refresh never makes old ranks current.
- Missing-data behavior: Missing, stale, undated, wrong-week, wrong-scoring, position-conflicting, or invalid ranks are unranked: never zero, never worse, never inferred. Unranked or different-position alternatives are not compared; the current starter is kept.
- Decision use: None on live `/team`. Only when `consensus_authority=True` is explicitly enabled does it become the second evidence tier after a supported weekly value: within one position, a better-ranked available bench player replaces a starter who has no weekly value. An open slot is filled only when every eligible option plays one position, all are ranked, and the best rank is unique. Cross-position FLEX choices, ties, and unranked comparisons stay unresolved. Decision confidence is at most PRELIMINARY, and DEGRADED for uncertain availability or uncompared alternatives.
- Conflicts: No averaging or weights. The JerryGM provider projection stays informational; its agreement or disagreement with the deciding evidence is displayed and never changes selection or confidence.
- Owner service or contract: `services.lineup_decision_intelligence.apply_consensus_ranks` and the `consensus_basis` contract field, consuming `services.dynastyprocess_rankings`.
- Validation tests: `tests/test_lineup_decision_intelligence.py`.
- Refresh resilience (batch C1): `services/dynastyprocess_rankings._fetch` retries transient failures (HTTP 429/5xx, connection errors, timeouts) up to 3 attempts with 1 s and 3 s backoff, never starting a retry beyond a 25 s overall deadline (`FETCH_RETRY_DEADLINE_SECONDS`; attempts ≥ 1); each request times out after 10 s (`FETCH_REQUEST_TIMEOUT_SECONDS`, capped at the time left in the deadline), so one full-length timeout can still be retried (R2); any other 4xx fails at once. A final failure records `refresh_error` as "Ranking refresh failed: <type> — <url without query> (HTTP <status> after <n> attempts)" plus `refresh_error_detail` {url, status, attempts}; other failures keep "Ranking refresh failed: <type>". Validation, checksums and caching are unchanged. Tests: `tests/test_dynastyprocess_rankings_refresh.py`.

## Matchup Rank
- Status: CONTRACT DEFINED; AUTHORITATIVE DISPLAY REQUIRES SUPPLIED POPULATION, DIRECTIONALITY, FRESHNESS, AND VALIDATION TESTS.
- Name: Matchup Rank.
- Purpose: Describe opponent difficulty for the player's fantasy position in the active scoring context.
- Scale or unit: Ordinal rank expressed as rank N of a documented comparison population. The population must identify the compared opponents, player position, and scoring context.
- Inputs: Supported opponent identity, player position, scoring context, matchup source, source timestamp, and source-provided rank or deterministic rank inputs.
- Directionality: The supplying contract must state whether a lower rank is easier or harder. The UI must display that direction. No default is assumed.
- Freshness requirement: Source, source timestamp or retrieved-at time, age, and freshness state are required.
- Missing-data behavior: If rank, population, directionality, source, or freshness evidence is absent or stale, display Matchup Rank as unavailable and disclose the gap. A recommendation using other supported inputs may remain PRELIMINARY if safe; use INSUFFICIENT or BLOCKED only when the remaining evidence cannot support a safe recommendation or a hard safety condition fails.
- Decision use: Provide context for START, SIT, FLEX, or MONITOR. Matchup Rank must not independently determine a decision.
- Owner service or contract: Matchup evidence supplied through the UX.2 Team Accuracy contract.
- Validation tests: Population and directionality contract tests, missing and stale evidence tests, template tests, route-payload tests, and active /team rendered-page verification.

## Matchup Signal

- Status: INFORMATIONAL ONLY until the Matchup Rank authority contract is complete.
- Purpose: Show supported directional matchup context without presenting it as an authoritative rank.
- Scale or unit: A disclosed signal such as “5th easiest defense,” tied to the supplied population, directionality, scoring context, and sample.
- Inputs: The supported matchup evidence used by Matchup Rank, including source, retrieval time, freshness, completed-game sample, and limitations.
- Evidence level: `PRELIMINARY` when current evidence is useful but the authority threshold or another rank contract field is incomplete; `ESTABLISHED` only when the governing contract permits authoritative use.
- Missing-data behavior: Show `INSUFFICIENT` or `UNAVAILABLE` when evidence cannot support a meaningful signal. Never substitute a neutral signal.
- Decision use: Matchup Signal is context only while preliminary and must not independently drive START, SIT, FLEX, MONITOR, or another recommendation. Other supported inputs may still support a separate PRELIMINARY recommendation with disclosure.
- Historical behavior: Historical evidence may inform stability, governance, baselines, and trends but may not become current-season Matchup Signal or Rank automatically.

## Roster Strength

- Preferred replacement for an unexplained overall grade.
- Components should be shown separately when supported: Starter Strength, Depth, Risk, and Playoff Readiness.
- An overall letter grade should be removed unless its formula and interpretation are documented and validated.

## Baseline

- Status: DEFINITION REQUIRED BEFORE DISPLAY
- Required meaning: The comparison population must be named, such as current starter, replacement-level player, waiver baseline, positional average, or projection baseline.
- Decision use: Show the expected advantage or disadvantage relative to the named comparison.

## Waiver Selected-Player Production Comparison

- Consumer: the selected roster player's same-position waiver cards.
- Basis: up to three latest overlapping season/week observations from the published production reader for both players, with `FULL_PPR` scoring and `FRESH` or `AGING` evidence.
- Calculation: each player's arithmetic mean over exactly those same observations; difference is candidate mean minus selected roster-player mean, in observed Full-PPR points per game.
- Verified zero is retained. Missing, non-finite, mismatched-format, or stale observations are not used; duplicate observations block the comparison. The matched seasons/weeks and sample count are displayed.
- Identity: owned roster reads reuse the same deterministically resolved Sleeper-to-GSIS identity mapping used for waiver discovery. No new name-based join is introduced.
- Authority: `PRELIMINARY`, `INFORMATIONAL_ONLY`. This is a historical comparison, not a forecast, waiver rank, confidence score, definitive ADD/DROP conclusion, or FAAB model. Candidate source order and transaction behavior remain unchanged.
- Recommendation blocker: the production reader permits informational use only. Definitive move advice still requires a separately validated valuation model and evidence contract; numeric bid guidance also requires supported valuation inputs and an actual remaining budget.

## Roster Fit

- Waiver ordering is based on fresh current-week FantasyPros PPR positional consensus ranks (ECR) delivered by DynastyProcess. Lower ECR ranks higher. It shows consensus rank, not projected points, expected gain, or player value.
- Stale ECR blocks ranking. A candidate with missing ECR remains unranked; one unranked candidate is not thereby worse than another. Historical production and usage never fill in for missing or stale ECR. They change the ordering only inside the PRELIMINARY near-tie candidate lean (`waiver.candidate_comparison.provisional.v1`, below); otherwise they are informational.
- Use the manager-facing waiver recommendation vocabulary defined in the Waiver and FAAB Center section of `PAGE_REQUIREMENTS.md` for best supported, comparable, slot-fill, blocked, and player-specific outcomes.
- Weekly review compares against an actual current starter; ROS review compares against the selected roster player. Automatic starter drops and external transactions are not supported.
- FAAB guardrails, where shown, are provisional and separate from player valuation; they are not winning bids. Winning-bid estimation and player-value-to-FAAB conversion are unavailable.
- The manager-facing meanings and evidence requirements for **BEST SUPPORTED OPTION**, **COMPARABLE OPTION**, **SLOT-FILL OPTION**, **BLOCKED OPTION**, and **PLAYER-SPECIFIC OUTCOME** are defined in the Waiver and FAAB Center section of `PAGE_REQUIREMENTS.md`.

- Purpose: Explain how an add or trade addresses this team's needs.
- Required inputs: Shared Full-PPR team need, active roster slots, starter quality, depth, injury, bye week, replacement value, and positional scarcity when available.
- Missing-data behavior: Must not claim strong fit if current roster or league settings are unverified.

## Waiver Rest-of-Season Value, Materiality, and Replacement Context

- Contracts: `waiver.ros_value.v1`, `waiver.ros_materiality.v1`, and `waiver.replacement_context.v1`, owned by `services/waiver_roster_decision.py`.
- Basis: fresh FantasyPros PPR rest-of-season positional consensus (ECR) with its published best and worst expert ranks, delivered by DynastyProcess under the seven-day source-age limit in `DATA_FRESHNESS_POLICY.md`. Ranks are ordinal and position-specific (lower is better); they are never converted to points or compared across positions.
- Player states: RANKED, UNRANKED, STALE, IDENTITY_UNRESOLVED, POSITION_CONFLICT, SCORING_UNSUPPORTED, SOURCE_UNAVAILABLE, or BLOCKED. Only RANKED players are compared, and an unranked player is not thereby worse.
- Materiality: CLEAR ROS EDGE only when the candidate's worst published expert rank is better than the roster player's best. Overlapping ranges are CLOSE ROS CALL; other outcomes are COMPARABLE ROS VALUE, ROSTER PLAYER AHEAD, MATERIALITY UNVERIFIED, NOT COMPARABLE, or NOT APPLICABLE. Only CLEAR ROS EDGE can support a release.
- Replacement context: per position, the number of healthy, addable available players whose fresh expert range reaches a player's range (best published rank at or ahead of that player's worst). STRONG: two or more; LIMITED: one; SCARCE (shown as NO COMPARABLE REPLACEMENT): none; UNVERIFIED when the evidence is missing.
- Decision use: a same-position release also requires an unprotected player whose game lock is open or a bye, and the post-move lineup check (every starting slot, including FLEX, still fillable this week and for the rest of the season). A release at a different position follows `waiver.cross_position_drop.v1` below. Replacement context is informational for a same-position release and is a required check for a cross-position one. None of these measures produce points, percentages, a value score, or a FAAB amount.

## Waiver Cross-Position Release, Drop Candidates, and Manager Plan

- Contracts: `waiver.cross_position_drop.v1`, `waiver.drop_candidates.v1`, and `waiver.manager_plan.v1`, owned by `services/waiver_roster_decision.py`; recommendation-only (`submits_transactions = False`).
- Cross-position release: evaluated only when no same-position release is verified and rest-of-season evidence is fresh. Candidate side: healthy, verified available, fresh rest-of-season rank, and one basis — REQUIRED_SLOT_FILL (a required slot is empty or its occupant cannot play), VERIFIED_NEED (his position is below its shared team-needs depth target after higher-priority moves), UNANIMOUS_STARTER_UPGRADE (every published current-week expert rank beats the starter he displaces), or CLEAR_ROS_EDGE; except for a slot fill he must also rank ahead of the player he displaces at his own position for the rest of the season, so a current-week edge alone never releases anyone. Released side: an unprotected, unlocked, active bench player with a fresh rest-of-season rank (unranked players are never released and never treated as worse), the weakest releasable player at his position, whose position stays at or above its depth target, with STRONG replacement context (two or more healthy, addable available players whose expert range reaches his), and the post-move lineup check. Between eligible positions the release with more available players clearly ahead, then more comparable players, is chosen; positional ranks are never compared across positions. A team-needs copy from the page that disagrees with the active roster is CONTRADICTORY and authorizes no cross-position release.
- Drop candidates: bench players ordered from most to least expendable by verified evidence, never a score: VERIFIED DROP (used by a priority move), RELEASABLE IF THE SPOT IS NEEDED (depth target kept, STRONG replacement, bare release keeps the lineup fillable), KEEP (protected, locked, not replaceable, below target, or needed for coverage), and NOT EVALUATED (no fresh rest-of-season rank). Entries are alternatives, not a cumulative plan.
- Player lookup DROP STATUS: the same-position release check (`waiver.ros_value.v1` drop status), shown beside the player's roster spot from the drop candidates as VERIFIED DROP (a priority move releases him), RELEASABLE FOR A SAME-POSITION UPGRADE, NO SAME-POSITION UPGRADE (a bench player kept only because no available player at his position is a clear rest-of-season upgrade: none ranks better, the only better ones are already recommended adds, or their expert ranges overlap his; listed in `no_same_position_upgrade`), PROTECTED (a protection rule — slot coverage, a Questionable or Doubtful starter's backup, a kicked-off game, a current starter, or IR/taxi — or a release the post-move lineup check rejects), or UNVERIFIED. The labels never change the underlying SAFE, PROTECTED, or UNVERIFIED state, and a player under a protection rule is never a releasable roster spot.
- Manager plan: restates the final decision for the top of Waivers — best move, why, expected roster improvement, evidence strength in the engine's own vocabulary, contingent backup claims (each verified on its own, alternatives only), FAAB balance with descriptive league market history, the top three drop candidates, and one status per position (UPGRADE, FILL, MONITOR, NEED, SURPLUS, HOLD, UNVERIFIED, BLOCKED, NOT APPLICABLE). Its bid line is always "VALUE-BASED BID UNAVAILABLE" except the existing provisional K/DEF slot-fill guardrail; it never derives a move, a drop, or a bid.

## League FAAB Market Evidence

- Contract: `waiver.faab_market.v1`, owned by `services/waiver_market_evidence.py`; recommendation impact `INFORMATIONAL_ONLY`.
- Source: stored Sleeper transaction weeks (`GET /v1/league/{league_id}/transactions/{week}`), written only by `python refresh_sleeper_transactions.py`. The Waivers page reads stored history and never fetches transactions.
- Measures: completed and failed waiver claims with failure reasons such as a lost competing claim or a roster limit; contested and uncontested claims, grouped only by the same Sleeper player, week, and waiver run (identical Sleeper processing time), where a competing claim is another team's failed claim that Sleeper marks as claimed by another owner; observed bid distributions (lowest, highest, and median with N; a single observation is labelled) for completed, failed, contested, and uncontested claims; exact-player and same-position history, with league-wide history only when a position has no completed sample; and current team budgets (league budget minus each roster's `waiver_budget_used`).
- Bids: a bid counts only as a whole, non-negative amount within a known league budget; a missing bid is never zero. Completed bids are what Sleeper charged; failed bids were not charged. Sleeper does not publish its tie-break rule.
- Coverage: only weeks proven closed or final by later-week Sleeper transactions count; see League Transaction History in `DATA_FRESHNESS_POLICY.md`.
- Decision use: descriptive only. It never changes an ADD, DROP, MONITOR, HOLD, or PASS decision and never produces a bid amount, bid range, winning estimate, probability, or demand score.

## Waiver Role and Opportunity Evidence (W6)

- Contracts: `waiver.opportunity_observation.v1` (one player's completed game as the stored sources recorded it), `waiver.opportunity_trend.v1` (direction across games), and `waiver.role_persistence.v1` (whether an observed change held). Owner: `services/waiver_role_evidence.py`, reading through `read_opportunity_observations` (`services/player_opportunity_reader.py`) and `read_snap_share_observations` (`services/snap_share_reader.py`). Tests: `tests/test_waiver_role_evidence.py` and the W6 route tests in `tests/test_waiver_availability.py`.
- Authority: `PRELIMINARY`; recommendation impact `INFORMATIONAL_ONLY`; `decision_effect = NONE`. Under W6 no opportunity metric can alter waiver rank, ADD/DROP, drop safety, rest-of-season materiality, replacement context, confidence, or FAAB, and none produces a score, forecast, bid, or breakout label.
- Identity and scope: players link only through the Waivers route's existing exact GSIS identity; names never match. Metrics by position: QB snap share and carries; RB snap share, carries, and targets; WR and TE snap share and targets. K and DEF are NOT APPLICABLE.
- **Offensive snap share**
  - Purpose: how much of the offense the player was on the field for; participation, not player value.
  - Scale/unit: the provider's 0-1 ratio of the team's offensive snaps in one completed game, shown as a percent, with the offensive snap count when stored.
  - Inputs: nflverse `snap_counts` `offense_pct` (Pro Football Reference), joined to GSIS through the nflverse players release and stored in `snap_share_evidence`.
  - Directionality: higher means more of the offense on the field; it does not mean a better player.
  - Freshness: `snap_share.evidence.v1`, measured from `retrieved_at` (see `DATA_FRESHNESS_POLICY.md`).
  - Missing data: no snap row means participation is unknown, never 0; a stored 0 stays 0. Non-offensive participation and non-finite or out-of-range values are INVALID, never zero.
  - Decision use: `INFORMATIONAL_ONLY`.
- **Targets**
  - Purpose: how many passes were thrown to the player.
  - Scale/unit: whole-number count per completed game.
  - Inputs: nflverse `stats_player_week` `targets`, stored by GSIS ID in `player_opportunity_evidence`.
  - Directionality: higher means more passes thrown to the player.
  - Freshness: `opportunity.evidence.v1`, measured from `retrieved_at`.
  - Missing data: no stats row means unavailable for that game (the source lists only players credited with a statistic), never 0; a stored 0 stays 0; negative, fractional, or non-finite values are INVALID.
  - Decision use: `INFORMATIONAL_ONLY`.
- **Carries**
  - Purpose: how many times the player ran the ball.
  - Scale/unit: rushing attempts per completed game as published by nflverse (designed runs are not separated).
  - Inputs: nflverse `stats_player_week` `carries`, stored in `player_opportunity_evidence`.
  - Directionality: higher means more rushing attempts.
  - Freshness: `opportunity.evidence.v1`, measured from `retrieved_at`.
  - Missing data: as for targets.
  - Decision use: `INFORMATIONAL_ONLY`.
- Completed games: an observation counts only when the automated schedule marks that game final. An incomplete game, including the current week's, is excluded and disclosed; rows for a later week or another season are rejected.
- Direction (`waiver.opportunity_trend.v1`): over the player's latest supported completed games (up to 3), a metric is up when it never falls and rises at least once, down when it never rises and falls at least once, mixed when it does both, and unchanged otherwise. The result is DIRECTION UP, DIRECTION DOWN, FLAT, MIXED (both directions, or metrics disagree), CURRENT ROLE ONLY (one supported game), or INSUFFICIENT EVIDENCE. Direction is the sign of change, not its size; no magnitude threshold exists, so a direction never means a significant change. A player is compared only with himself, never ranked against others.
- Sample: NO EVIDENCE (0 supported games), CURRENT ROLE ONLY (1), LIMITED HISTORY (2), or MULTI-GAME HISTORY (3).
- Gaps: a bye is shown as a bye, and a week without a stored row as no stored row (did not play, inactive, or not recorded; the source does not say which). Neither is a zero or a decline. A player with no supported row in 3 or more completed non-bye weeks since his last supported game is HISTORICAL ONLY.
- Observed persistence (`waiver.role_persistence.v1`): PERSISTED ACROSS OBSERVED GAMES when an up or down change held in every later game of a 3-game window for each moving metric, or an unchanged role held across 3 games; otherwise DURATION UNVERIFIED. It looks back only. TEMPORARY_ROLE_RISK is reserved and never produced because no stored source verifies a teammate's absence or return.
- Future duration: always UNVERIFIED (NOT APPLICABLE for K and DEF). Observed persistence is not future duration.
- Production: Full-PPR points for the same games (`FULL_PPR` rows only) are shown beside the role and never blended into direction or persistence; any comparison sentence is descriptive only.
- Result states: CURRENT, HISTORICAL ONLY, NO EVIDENCE, UNAVAILABLE (no exact GSIS identity), CONTRADICTORY (conflicting identity, team, or duplicate rows, never averaged), BLOCKED, and NOT APPLICABLE; other teams' players in the lookup are NOT EVALUATED. Missing role evidence does not mean a poor player. The coverage summary counts these states by position against the published candidate population.
- Not supported (not in the stored sources): route participation, target share and rush share against provider team totals, red-zone and goal-line usage, air yards, and pass attempts or dropbacks.

## Confidence

- Purpose: Express evidence certainty, not player quality.
- Must be separate from projected outcome.
- Required inputs: Source availability, freshness, completeness, agreement, and blocker state.
- A high-quality player may still have low evidence confidence.

## Impact

- Purpose: Estimate how a recommendation changes weekly lineup, depth, risk, or rest-of-season outlook.
- Required presentation: Name the affected area and direction of change.
- Missing-data behavior: Do not present precise impact values without supported inputs.

## Integrity and lineage fields

- **Domain:** Data area being evaluated.
- **Status:** Whether that domain is ready, degraded, blocked, stale, or unavailable.
- **Timestamp:** When the source fact or refresh was recorded.
- **Age:** Time elapsed since the recorded timestamp.
- **Blocker:** Missing or invalid evidence that disables or lowers confidence in a recommendation.
- **Lineage:** Source and transformation path used to produce the displayed fact.

Manager-facing pages must explain which recommendation is affected. Technical detail should be collapsible.

## Survivor Win Probability

- Purpose: Estimated probability the recommended team wins its game outright this week.
- Scale: 0-100%, higher is better.
- Inputs: Market, Elo, and situational win-probability blend from `market_intelligence_predictions.model_probability`.
- Directionality: Higher is more favorable.
- Source: `market_refresh.py` / The Odds API-derived market intelligence predictions.
- Freshness: Tied to `market_updated_at` on the matched game; threshold `survivor-market-intelligence-v1` (FRESH ≤12h, AGING ≤24h, STALE beyond).
- Missing-data behavior: If the current week has no matched prediction row, the recommendation is `UNAVAILABLE`, not a neutral probability.
- Decision use: Primary driver of the current-week pick when the week is `OPEN`.
- Owner contract: `survivor_intelligence.build_recommendations`.
- Tests: `tests/test_survivor_intelligence.py`, `tests/test_survivor_status_contract.py`.

## Survivor Evidence Confidence (displayed as "Evidence Agreement Score")

- Purpose: Measures how closely market, Elo, and situational signals agree for this matchup. It is evidence certainty, not team quality, and is not a probability of the pick being correct.
- Scale: 0-100%, computed as `1 - (max(component) - min(component)) * 2`, clamped to [0,1]. Higher means more agreement.
- Inputs: `market_home_probability`, `elo_home_probability`, `situation_home_probability`.
- Directionality: Higher is more agreement (not higher win chance).
- Source: `survivor_intelligence.stability_score`.
- Freshness: Inherits the matched game's `market_updated_at`.
- Missing-data behavior: If any of the three components (`market_home_probability`, `elo_home_probability`, `situation_home_probability`) is missing, `stability_score()` returns `None` and the UI shows "Unavailable" — it no longer defaults missing components to 0.5, which previously produced a misleading 100% "agreement" when all three were absent.
- Decision use: Secondary risk signal in the Survivor Risk Center; never used to override Win Probability.
- Owner contract: `survivor_intelligence.stability_score`.
- Tests: `tests/test_survivor_intelligence.py`.

## Future Value

- Purpose: Average win probability across a team's strongest remaining scheduled games this season, to support save-for-later decisions.
- Scale: 0-100% when available; otherwise `None`/Unavailable. Never a neutral 0.50 substitute.
- Inputs: `nfl_schedule` rows for weeks after the active week, matched to `market_intelligence_predictions` via `future_predictions()`.
- Directionality: Higher means more valuable to preserve for a later week.
- Source: `survivor_intelligence.remaining_schedule_value`, which returns `{available, value, weeks, missing_reason}`.
- Freshness: Same market-intelligence freshness window as Win Probability, evaluated per matched future game.
- Missing-data behavior: `available=False`, `value=None`, `missing_reason='SURVIVOR_FUTURE_EVIDENCE_UNAVAILABLE'`. The UI shows "Unavailable" and must not say "limited future value" or "Future cost: LOW" in this case.
- Decision use: Drives Save For Later and the future-preservation term of Survivor Score, only when available.
- Owner contract: `survivor_intelligence.remaining_schedule_value`.
- Tests: `tests/test_survivor_intelligence.py::test_missing_future_evidence_is_none_not_fifty_percent`.

## Survivor Score

- Purpose: Overall strategy-weighted ranking value used to order candidates.
- Scale: 0-100%, strategy-dependent weights, higher is a stronger pick.
- Inputs and directionality:
  - When Future Value is available (`survivor_score_basis='current_future_stability'`): `current_probability * w0 + future_preservation * w1 + stability * w2`, weights per strategy (Protect Lead 0.78/0.12/0.10, Balanced 0.72/0.18/0.10, Gain Ground 0.66/0.24/0.10).
  - When Future Value is unavailable (`survivor_score_basis='current_stability_only'`): recalculated from supported components only — `current_probability * w0 + stability * w1` (Protect Lead 0.90/0.10, Balanced 0.88/0.12, Gain Ground 0.85/0.15). This is a disclosed, reduced-scope formula, not the same score with a hidden neutral substitute.
- Missing-data behavior: The `survivor_score_basis` field must always be disclosed alongside the score so the manager knows whether future preservation was included.
- Decision use: Determines candidate ranking/ordering.
- Owner contract: `survivor_intelligence.build_recommendations`.
- Tests: `tests/test_survivor_intelligence.py::test_strategy_names_resolve_to_current_implemented_weights`.

## Future Opportunity Cost

- Purpose: Manager-facing statement of the cost of using a team now versus saving it, derived only from Future Value.
- Scale: LOW / MEDIUM / HIGH (thresholds: HIGH ≥70%, MEDIUM ≥58%, otherwise LOW) — only when Future Value is available. Otherwise "Unavailable".
- Inputs: `future_available`, `future_value`.
- Directionality: HIGH means a greater cost to using the team now (more valuable to save).
- Missing-data behavior: Must render "Unavailable", never "LOW", when Future Value is unavailable.
- Decision use: Displayed in the Pick This Week hero as "Future cost".
- Owner contract: `templates/survivor_intelligence.html` primary-card block, `survivor_intelligence.build_recommendations`.
- Tests: `tests/test_survivor_intelligence.py::test_missing_future_evidence_is_none_not_fifty_percent`.

## My Team DEF Recommendation (experimental)

- Contract: `my_team.def_recommendation.v1` (`services/defense_decision_comparison.recommend_defense`), applied by `build_lineup_decision(..., defense_evidence=...)`. Status: PRELIMINARY, experimental equal-vote rule — not a validated prediction model.
- Scope: only when the lineup has exactly one DEF-only slot (two or more → NOT_APPLIED) and the engine kept it without a supported basis (`CURRENT_KEPT`). Supported (`SUPPORTED_VALUE`, ranks), pinned (locked/unverified), and other slots are never overridden; non-DEF slots are unchanged. Without `defense_evidence` the output is unchanged.
- Inputs: the starter and every rostered bench DEF that passes the hard gates (never a free agent); league-scored weekly projection; this week's expert consensus rank; stored nflverse team statistics (`read_team_defense`, CURRENT only) with the season schedule.
- Families (each casts at most one vote; nothing is weighted or scored): FORECAST = projection + expert consensus counted once (projection order wins when expert agrees, is even, or sits out; expert decides when the projection does not order or sits out; disagreement = SPLIT, no vote). RECENT_TREND = each defense's own last-4-game sacks and takeaways. MATCHUP = this week's opponent offense sacks allowed and giveaways. Observed families count per statistic: a statistic's season and last-4 windows collapse to one lean (one side, or one side + even); windows that disagree make the statistic split.
- Rule (per starter-vs-alternative pair): families with usable data count as compared (voting, SPLIT, or compared-and-even); sat-out families do not. Fewer than 2 compared = LIMITED. CHANGE only when the alternative has strictly more votes AND at least 2 families actually voted; a 1–0 lean, a tie, or all-even = CLOSE_CALL; otherwise KEEP. Every non-CHANGE result keeps the starter. Basis `DEFENSE_EVIDENCE` (decision confidence PRELIMINARY, status Stable for keeps) for CHANGE, KEEP and CLOSE_CALL (a close call is a preliminary keep with a close-call reason); LIMITED, BLOCKED, UNAVAILABLE and NOT_APPLIED only attach text and leave the engine's decision and confidence unchanged. The head-to-head record uses a neutral state (WINNER with the winner's id, or UNDECIDED); DEF-rule changes are labelled "(PRELIMINARY, experimental)" in the slot status, summary, headline and change lists.
- Several alternatives: one CHANGE → recommend it; several → strictly largest vote margin; tied at the top with exactly two → the same rule head-to-head decides (decisive only with ≥2 families voting and unequal votes); otherwise CLOSE_CALL keeping the starter and naming the tied alternatives. Every evaluated and gated alternative is listed with its result or reason.
- Projection freshness (provisional, user-approved, this rule only): `jerrygm.def_recommendation.provisional.v1` — provider `generated_at` ≤ 72 hours old, not in the future, same season/week, shared by both defenses, and before kickoff; otherwise the projection sits out (it never blocks by itself). Weekly Score v2 and other positions remain SHADOW/INFORMATIONAL_ONLY.
- Hard gates: unresolved identity or provider identity conflict, locked game, bye, unverified kickoff, Out/unavailable, provider availability conflict, alternative not on the roster. A gated starter → BLOCKED with neutral text ("No experimental DEF recommendation: …"), no action and never "Keep"; a gated alternative is excluded and listed with its reason. Uncertain availability is listed as evidence against.
- Failure handling: unreadable/stale/unverified stored statistics fail closed to UNAVAILABLE evidence (observed families sit out → usually LIMITED, keep); an error while evaluating the rule is logged and attaches an UNAVAILABLE recommendation with the engine's decision unchanged.
- Output: recommended/other defense, per-family votes and reasons, supporting evidence, evidence against, uncertainty, and magnitudes (projection values/ranges and delta, ranks and gap, per-indicator values with games, missing games, weeks, small-sample notes). No score, probability, weight, or percentage.
- Tracking: DEF players' pre-kickoff snapshots carry `slot_basis` and an additive `defense_recommendation` summary; the post-week review shows both defenses' final Sleeper points beside it.
- Limitations: past results do not guarantee future results; points allowed is not in the observed source; observed figures are not opponent-adjusted.
- Tests: `tests/test_defense_decision_comparison.py`.

## My Team Position Recommendation (experimental)

- Contract: `my_team.position_recommendation.v1` (`services/position_decision_comparison.recommend_position_group`), applied by `build_lineup_decision(..., position_evidence=...)`. Status: PRELIMINARY, experimental equal-vote rule (same rule as the DEF recommendation) — not a validated prediction model. Without `position_evidence` the output is unchanged.
- Scope: dedicated QB/RB/WR/TE slots (eligible positions exactly one of those) that the engine kept without a supported basis (`CURRENT_KEPT`). FLEX/SUPER_FLEX slots and their occupants are never evaluated and never alternatives; supported, pinned and replacement slots are NOT_APPLIED. Alternatives: rostered bench players of the same position.
- Families (each at most one vote): FORECAST = the DEF rule's forecast unchanged (league-scored JerryGM projection + expert consensus counted once; `jerrygm.def_recommendation.provisional.v1` freshness: ≤72 h, same season/week/run, before kickoff). OPPORTUNITY = average over each player's last 4 games actually played through the last completed week (≥3 required, no game dropped): RB touch share + snap share, WR/TE target share + snap share, QB snap share (carries shown as context). Vote only when every metric leads for the same player by its margin; opposite leads = SPLIT; otherwise even. Season average and last-4-vs-earlier direction are context only. MATCHUP = the week's opponent's raw Full PPR points allowed per game to the position (derived from `player_opportunity_evidence`, weeks 1..last completed; all 32 defenses with ≥6 games each, else the family sits out); vote when the opponents' rank gap is ≥8 unless their last-4 allowance points the other way (SPLIT). Raw Full PPR, not league-scored, informational everywhere else.
- Provisional thresholds `my_team.position_recommendation.provisional.v1` (this rule only): share lead ≥0.03, snap-share lead ≥0.05, matchup rank gap ≥8, 4-game window with ≥3 games, ≥6 games per defense. Shown in output, snapshots and the collapsed card details.
- Rule: CHANGE needs ≥2 families compared, strictly more alternative votes and ≥2 families voting; 1–0 or tie = CLOSE_CALL (keep); <2 compared = LIMITED. At most one swap per position group: the qualifying bench/starter pair with the strictly largest vote margin; other qualifying pairs and any top tie are CLOSE_CALL keeps with the reason. Basis `POSITION_EVIDENCE` (PRELIMINARY, status Stable for keeps; changes labelled "(PRELIMINARY, experimental)").
- Hard gates (neutral BLOCKED text / alternative excluded with reason): identity or provider conflict, not on the roster, Out/IR/Suspended (engine non-playing set), Doubtful bench player, bye, locked game, unverified kickoff, slot eligibility, provider availability conflict. A Doubtful or Questionable starter is still evaluated; uncertain availability is listed as evidence against.
- Taxi-squad and IR/reserve bench players (Sleeper `taxi`/`reserve`) are not active roster spots: the lineup engine never recommends them (availability `NOT_ACTIVE_ROSTER`), and the DEF/position rules gate them as `ALTERNATIVE_NOT_ACTIVE_ROSTER`. A flagged current starter keeps the existing behavior.
- Opportunity sits out for a player whose latest game is stale: more than `MAX_MISSED_TEAM_GAMES` (1) of his team's games since then (team game weeks derived from the same points-allowed rows; a verified bye is excused; when the team's game weeks are unknown every week counts). Matchup SPLIT threshold `MATCHUP_RECENT_SPLIT_GAP` = 0 (any opposite last-4 difference).
- A Questionable bench player may still win a CHANGE: the change label adds " — confirm <player> is active before kickoff", a `POSITION_RULE_GAME_STATUS` re-check trigger (Out/Doubtful → re-evaluate) is listed under "Decisions to re-check before kickoff", and the Questionable line stays in the evidence against.
- DynastyProcess identity last-verified copy (`services/dynastyprocess_identity_source.py`): each fully validated live fetch of `db_playerids.csv` is persisted atomically (temp file + fsync + `os.replace`) to gitignored `instance/dynastyprocess-identities.json` with raw bytes (base64), version sha, source URL, `source_recorded_at` (commit date), `retrieved_at`, `cached_at`, sha256, schema, license and row counts; an invalid download never overwrites it. When live fails, the copy is used only after full re-verification (structure, checksum, version/date format, the same CSV duplicate/conflict validation, row counts equal to those saved) and only while `source_recorded_at` is within the PROVISIONAL `CACHED_SOURCE_MAX_AGE` (14 days; cache save time is never source currency); otherwise the live blocker is returned (fail closed). Results stay `AVAILABLE` with `retrieval_mode` `LIVE` or `CACHED_FALLBACK` plus `live_blocker`, `cached_at`, `source_recorded_at` and a limitation ("Cached copy of DynastyProcess version <sha8> (source recorded <date>); live refresh failed: <blocker>"), shown on the Waivers role source line and in the My Team position-card limitations. Cached ID→ID mappings are treated exactly as live; no rule branches on the mode. Live is retried after `NEGATIVE_CACHE_SECONDS`. A live download whose source date is unparseable, in the future or already older than the bound is returned as today but not persisted. The stored sha256 detects corruption (truncation, bit rot, partial writes), not deliberate local tampering: the file is local, mode 0600 and gitignored, and anyone able to edit it can also recompute the checksum. Tests: `tests/test_dynastyprocess_identity_source.py` (suite-wide isolation in `tests/conftest.py`).
- Identity: My Team crosswalk first; players it leaves unresolved use the same DynastyProcess sleeper_id→gsis_id path as Waivers (`attach_waiver_opportunity_identity`); never name-matched. Unresolved → the OPPORTUNITY family sits out for that pair.
- Failure handling: read errors fail closed to UNAVAILABLE evidence (logged); usage rows that do not reach the last completed week make the observed families unavailable; an evaluation error is logged and attaches UNAVAILABLE with the engine's decision unchanged.
- Tracking: pre-kickoff snapshots carry `slot_basis` and an additive `position_recommendation` summary (no version bump).
- Tests: `tests/test_position_decision_comparison.py`.

## Waiver Candidate Comparison and Low-Cost Drop (waiver decision batch, Dec 2026, experimental)

- Contract: `waiver.candidate_comparison.provisional.v1` (`services/waiver_candidate_comparison.compare_candidates`), applied by `services/waiver_roster_decision._candidate_lean`. Status: PRELIMINARY, labelled "PRELIMINARY — experimental equal-vote rule".
- Scope: only the must-fill and current-week-upgrade intents, only between the top two same-position (QB/RB/WR/TE) eligible candidates when both have this-week expert ranks and their expert ranges overlap (near tie, `expert_separation` SPLIT). Outside a near tie, ECR order stands. Candidates must already pass every hard gate (verified unrostered, identity, eligibility, fresh healthy status, kickoff lock, bye); the rule never promotes a gated player.
- Families (one vote each), reused from `services/position_decision_comparison` rather than duplicated: FORECAST = this-week ECR (abstains if stale/missing); OPPORTUNITY = last-4 supported games role level from `player_opportunity_evidence` (share lead ≥0.03, snap lead ≥0.05, `MAX_MISSED_TEAM_GAMES` staleness; identity only via the resolved DynastyProcess/crosswalk GSIS id — unresolved sits out); MATCHUP = derived points allowed to the position (all 32 defenses with ≥6 games, rank gap ≥8).
- Rule: the lean changes the order only when the challenger has strictly more family votes and ≥2 families vote; otherwise ECR order stands. Read failures, stale or missing evidence make a family sit out (never a zero). Output shows supporting and conflicting evidence with magnitudes; no score, percentage, or confidence is produced.
- Must-fill slot with no current-week ranks: options are ordered by fresh rest-of-season ECR (disclosed as PRELIMINARY) instead of name order; without any rank, stable name order remains.
- Low-cost drop `waiver.low_cost_drop.v1` (`_low_cost_drop`): a FALLBACK only. `_safe_drop` first tries the existing verified same-position release (e.g. the replaced starter has a CLEAR ROS EDGE) and then the existing cross-position release; only when neither yields a drop, and only for must-fill or current-week-upgrade intents, is a low-cost drop considered. Eligible: a bench player (not a starter, not the add, not reserve/taxi, not held by a hard protect, lock verified OPEN/BYE) who cannot play this week — fresh Out, IR-designated, or on a verified bye in the league's final fantasy week — whose position stays at or above its depth target after the release, with post-move lineup safety passing. Two further gates, both required: (1) the add is REQUIRED (must-fill) or MATERIAL, or the add is at the released player's position; (2) the released player's position has STRONG waiver replacement (`replacement_context`: ≥2 healthy addable players whose best expert ROS rank reaches the player's worst) or the current week is the league's final fantasy week. No ROS-value threshold is invented. For eligible players the CLEAR ROS EDGE / non-overlapping-range test is not required; the reason is stated in words (e.g. "Out this week; WR depth stays at 4 of 4 after the release") plus the replacement or final-week basis. Questionable or healthy players keep the existing rule; if no drop passes, the existing behavior stands. Not relaxed (no defined threshold): "unranked/very low this week" and byes outside the final week.
- Final week: the waiver decision receives the same bracket-aware final fantasy week as the playoff push (`final_fantasy_week(settings, bracket)`, Sleeper winners bracket read once per request in LIVE mode).
- Evidence reads: candidate-comparison evidence is read once per request for every lean-eligible candidate (single connection, points-allowed read once); a failure is logged once and the OPPORTUNITY/MATCHUP families sit out. Reused helpers are imported through public names (`position_decision_comparison.opportunity_family`/`matchup_family`, `defense_decision_comparison.expert_input`/`forecast_family`/`decide_families`).
- Drop judgement: the plan's drop candidates and the playoff-push "players to protect" list are reconciled from the same drop status — a player cannot be both, and a player the Priority Move releases is never shown as KEEP/protected.
- FAAB budget line: remaining budget vs league median remaining (verified budgets only); in the league's final fantasy week the plan adds "unspent FAAB has no value after this week". No bid number is produced without the existing K/DEF slot-fill guardrail basis.
- Position status: when the lean changes the add, the position's `best_candidate` and reason name the lean's pick and keep the ECR fact (the demoted player has the better consensus rank this week).
- Final-week drop `waiver.final_week_drop.v1` (`_final_week_safe_drop`, Week 17 championship batch C1): only when `week == final_fantasy_week` (unknown final week → never final) and only for must-fill / current-week-upgrade intents. Order: (1) the existing low-cost release of a bench player who cannot play this week (an Out or bye player gives up nothing in the final week, so he goes before a playable player — a deliberate deviation from the design's same → cross → low order); (2) a same-position release whose this-week ECR is strictly worse than the add's — bench first (worst this-week rank first), then the replaced starter; ROS is not consulted; non-overlapping expert ranges → ESTABLISHED, overlapping → PRELIMINARY (badge on the move card), missing ranges or a missing this-week rank → no release; (3) cross-position releases stay ROS-gated (deferred). Protections, lock state, identity, ownership, health freshness and post-move lineup safety still apply. Label "ADD + DROP — CHAMPIONSHIP WEEK"; ROS-only depth moves are suppressed; with no executable move the verdict states "No supported add — this is the last fantasy week, so unspent FAAB has no later use in this season" instead of Save FAAB. Non-final weeks are unchanged.
- QB insurance `waiver.depth_insurance.provisional.v1` (`_insurance_block`): a separate block, always OPTIONAL / PRELIMINARY, never MATERIAL, never a Priority Move and never a verdict change. Positions allow-list `INSURANCE_POSITIONS = ("QB",)` (TE deferred). Trigger: after the Priority Moves the QB count equals the required starters and is below the depth target, the starter's game is not locked and he is not Out. Candidates: current-week-actionable (healthy, identity-verified, unrostered, unlocked, not on bye) by this-week ECR; within overlapping expert ranges a kickoff after the starter's ("late-swap cover") is preferred over an earlier one ("covers only news known before his kickoff"). Starter Questionable/Doubtful changes only the label (STARTER AT RISK). Release options: only the engine's RELEASABLE drop candidates not used by an executable Priority Move, in drop order, each with its consequence (depth before → after, Out this week, later-week availability given up, lineup-safety result), labelled "alternatives — choose one, not cumulative"; no default drop is named. Save FAAB is withheld while a candidate exists; with no release the block says "no verified release available".
- Championship view `waiver.championship_view.v1` (`services/waiver_playoff_push._championship_view`): playoff phase only; "SEMIFINAL VIEW" in a non-final playoff week; in the final week "CHAMPIONSHIP VIEW" only for the championship (p=1) game, "3RD-PLACE GAME VIEW" for the p=3 game, and "FINAL-WEEK VIEW" while the bracket game is unresolved (R1). Rows QB/RB/WR/TE/FLEX/K/DEF × best supported upgrade / backup / protect / monitor restate the Priority Moves, kicker, defense and insurance outputs; no new decision. FLEX lists facts only (starter and kickoff). Bracket FAAB (remaining budget of the teams alive in the current round) is shown only when every balance and bracket slot is verified by Sleeper, else omitted.
- Repair round R1 (batch C1): in the final week a MUST_FILL may release a slot occupant who cannot play (fresh Out/IR or verified bye) without a rank comparison, still behind `_drop_hold`, lock and `_post_move_safety` (stale health stays blocked). Final-week drop status and RELEASABLE ordering use this week's ECR only (cannot-play first, then worst this-week rank; unranked bench is kept); final-week text never cites rest-of-season value, and a cross-position release that stays ROS-gated says so. Insurance text is trigger-first ("ONLY IF <starter> is ruled out before <kickoff>: add …. If <starter> is active: no move."), shows "health as of", uses a strict later-kickoff test for "late-swap cover", and after the starter's game locks becomes an informational next-week line (non-final) or "Insurance no longer actionable" (final week). One `watchlist` {protect, locked, monitor} feeds both the plan rows and the playoff view; `rank_validity` states when this week's ranks expire (source date + age limit) or an explicit INSUFFICIENT line. `final_week_text` appears only for PASS/OPTIONAL (an incomplete-evidence wording for INSUFFICIENT_EVIDENCE; never ACT). Bracket FAAB includes the final round's championship (p=1) and 3rd-place (p=3) games once Sleeper resolves them, else a disclosure; the view is CHAMPIONSHIP VIEW only for the p=1 game, 3RD-PLACE GAME VIEW for p=3, FINAL-WEEK VIEW when unresolved.
- Repair round R2 (batch C1, final week only): a same-position starter who cannot play (fresh Out/IR or verified bye) is a release candidate ahead of bench players, even when a bench player covers his slot (the post-move lineup is re-validated by `_post_move_safety`; protections and locks still hold; stale, Questionable and Doubtful never qualify); the low-cost release also considers cross-position starters who cannot play. Such a starter's drop status is never PROTECTED "…or if he cannot play" while he cannot play. Final-week move cards without a this-week release (MONITOR, open-spot ADD) argue this week only: IMPACT states the this-week edge and the real blocker (e.g. missing expert ranges → "expert ranges for this week aren't available, so the edge can't be verified"), REST OF SEASON reads "Final fantasy week — no later weeks to protect." and the ROS materiality / replacement rows are hidden; `value_combination` is FINAL_WEEK.
- Tests: `tests/test_waiver_candidate_comparison.py`, `tests/test_waiver_roster_decision.py`, `tests/test_waiver_playoff_push.py`.
