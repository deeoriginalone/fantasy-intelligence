# Season-Management Page Requirements

## Fantasy Intelligence 2.0 Page Direction

The six primary destinations are Command Center, My Team, Waivers, Trades, Survivor, and NFL Intelligence. The Command Center summarizes Start/Sit, Waivers, Trades, Survivor, What Changed, and alerts, then links to owning pages instead of duplicating their engines.

Page work is decision-first, league-specific, personal-use, informational-first, and proportional to manager value. Existing page contracts and read-only behavior remain preserved.

## Evidence-first page rule

The product follows `DATA -> EVIDENCE -> CONFIDENCE -> MODEL -> DECISION`. Fantasy Intelligence is a personal, single-manager, read-only decision-support application. Authority and usefulness are separate; authority completion alone is not a recommendation prerequisite.

Repository-wide recommendation states:
- **ESTABLISHED** -> **RECOMMENDATION** when the applicable supporting contract is complete.
- **PRELIMINARY** -> **RECOMMENDATION WITH DISCLOSURE** when useful, truthful inputs exist but authority is incomplete.
- **INSUFFICIENT** -> **NO RECOMMENDATION** when inputs cannot support a meaningful recommendation.
- **CONTRADICTORY** -> **BLOCKED** when supported facts conflict.

A `PRELIMINARY` recommendation requires verified identity and ownership, disclosed evidence level, freshness, and limitations, and a read-only presentation that cannot create an incorrect fantasy decision. Disclose confidence rationale when available; never fabricate confidence, freshness, probability, authority, identity, or evidence. `BLOCKED` is reserved for unresolved identity or ownership, contradictory or corrupted evidence, unsafe recommendation risk, or transaction-safety risk. Missing authority paperwork or a threshold sign-off alone is not a blocker when the underlying evidence may truthfully be used and the preliminary recommendation remains safe; prohibited or unpermitted use remains blocked. Use `INSUFFICIENT` when evidence is too weak or missing for a meaningful recommendation. Specific metric/page contracts may restrict an individual signal to context-only when that signal alone cannot safely support a recommendation.

## Navigation Reconciliation Target

Primary navigation is planned as Command Center, My Team, Waivers, Trades, Survivor, NFL Intelligence, and What Changed. Command Center summarizes League Overview, Must Act, Start/Sit Summary, Waiver Priorities, Trade Watch, Survivor Status, NFL Intelligence Highlights, What Changed, and Risk Alerts, then links to owning pages without duplicating their engines.

League Overview is planned to merge into Command Center. Market Intelligence is planned to merge into NFL Intelligence, which owns Top Picks, Top Risk Games, Game Predictions, Market Intelligence, Weather, Injury Context, Insights, Blockers, and Diagnostics. Draft Board and Mock Draft remain preserved for Season Planning; Sleeper Hub, Draft Day Readiness, Draft Intelligence & Learning Center, Imports, Readiness, and Diagnostics are planned Admin destinations.

Navigation, merge, redirect, archive, and Admin placement work remains pending implementation and validation.

## Shared requirements for all six pages

- Use shared league, roster, ownership, team-needs, freshness, and explanation contracts.
- Show decision-critical source and freshness in manager-friendly language.
- Fail closed for stale, unavailable, or contradictory evidence.
- Explain every displayed score, rank, baseline, grade, fit, confidence, and impact value.
- Put recommended action and fantasy impact before technical diagnostics.
- Preserve read-only decision support.
- Do not require a manager-maintained CSV or manual upload for routine weekly decisions. CSV-backed evidence is a disclosed last-resort bootstrap or recovery input and must fail closed when stale.

## All-Season Page Quality Standard

Each page must earn advancement independently. Technical tests are necessary but insufficient: the current page must also be trustworthy, action-oriented, explainable, useful in unavailable or degraded states, readable on desktop and mobile, and valuable during normal weekly use before work moves to another page.

## Product usefulness gate

Every substantial page or evidence batch must name the manager-facing decision it enables or protects, the current workflow that consumes it, the incorrect decision it prevents, the next useful personal-season outcome, and the smallest safe implementation. A foundation without a planned near-term consumer is normally deferred unless it repairs a demonstrated correctness, privacy, security, data-integrity, or repository-recovery risk.

At least one active priority must materially improve a manager-facing START, SIT, FLEX, MONITOR, ADD, DROP, TRADE FOR, TRADE AWAY, or Survivor decision. Infrastructure-only work may not indefinitely displace those outcomes.

The primary measure of progress is improved fantasy-football decision quality for the owner. A foundation with no identified near-term consumer is normally deferred. If the required usefulness questions cannot be answered, defer unless the work protects repository integrity, security, ownership correctness, freshness correctness, identity correctness, or prevents major data corruption.

## Fantasy Intelligence Dashboard

### Must show
- Current league and season context when verified
- Draft state and start time when verified
- Date/time formatted as Month Day, Year, Time with Pacific Time zone label
- Data last checked
- Highest-priority action or alert
- Agreement with overlapping My Team and Weekly Command Center facts

### Must not show
- Raw timestamps
- Unsupported states without explanation
- Hard-coded or stale values presented as current

## My Team

### Must show
- Full-PPR team needs for QB, RB, WR, TE, FLEX, K, and DEF
- Starter Strength, Depth, Risk, and Playoff Readiness when supported
- Recommended lineup with player, opponent, projection or supported weekly value, matchup context, health, confidence, and reason
- Current health source and age
- “Why this recommendation is trusted” summary

### Must explain or remove
- Overall grade
- Weekly Score
- Matchup rank
- Redundant slot and position presentation

## Weekly Lineup Intelligence

### Must show
- START, SIT, FLEX, or MONITOR decisions
- Manager-facing lineup readiness
- Baseline definition
- Weekly Score definition
- Matchup and health evidence
- Exact recommendation affected by each blocker
- League-slot-valid recommended lineup

### Must not show
- Ambiguous HOLD decisions
- Unknown values presented as neutral
- Technical integrity fields without fantasy impact

## Waiver and FAAB Center

- Extend the existing read-only PRE-WAIVER ACTION CENTER with a BEST ADDITIONAL PLAYER subcard for QB/RB/WR/TE and a separate KICKER OPTIONS card. The skill-position card restates only the shared decision's executable move; otherwise it says NO UPGRADE VERIFIED and shows same-position ROS options separately, never comparing ECR across positions or inventing an add/drop. The kicker card shows the rostered kicker, verified schedule, same-position fresh ROS alternatives, shared current-week decision, Sleeper's actual kicker scoring rules, and explicit missing weekly rank, attempts, or weather evidence. A ROS-only kicker edge stays preliminary and cannot authorize a transaction or bypass safe-drop checks. Display all configured Sleeper D/ST scoring rules, including points-allowed tiers, beside the defense evidence; missing scoring stays unavailable, points allowed remains unavailable in observed matchup data, and no projected defense score is derived.
- In DEFENSE OPTIONS, list every verified available defense with a fresh ROS rank and valid expert range rather than capping the board at six; unranked or invalid-range candidates are not given a rank or described as inferior.

### Current verified behavior
- Validate player ownership and eligibility before showing add options; explain player-specific outcomes, including why a player is unavailable. For example, Isaiah Likely and Kaimi Fairbairn are explained as rostered.
- Use fresh current-week ECR for waiver ordering: lower ECR ranks higher. Stale ECR blocks ranking; candidates without ECR remain unranked. Comparable candidates may remain tied.
- Keep historical production and usage informational; they do not create a waiver rank, and they reorder candidates only inside the PRELIMINARY near-tie candidate lean (`waiver.candidate_comparison.provisional.v1`: same-position candidates whose this-week expert ranges overlap, labelled "PRELIMINARY — experimental equal-vote rule").
- Use the recommendation vocabulary below. Display order alone does not communicate player quality.
- Distinguish slot-fill recommendations and their provisional guardrails from best-player rankings. A slot-fill result does not prove which player is best.
- State that any shown FAAB guardrails are provisional, not winning bids. Winning-bid estimation and player-value-to-FAAB conversion are unavailable.
- Discover candidates from the live Sleeper player catalog by exact Sleeper player ID, excluding every player on any league roster, including reserve and taxi. Unavailable, incomplete, stale, or duplicate ownership blocks the list, and the candidate funnel reconciles excluded and published players.
- Compare candidates' consensus ranks only with same-position players on the manager's own roster and lineup. State each supported move as ADD + DROP, ADD + DROP — CROSS-POSITION, ADD — OPEN ROSTER SPOT, or MONITOR with its exact reason, under a verdict of ACT, OPTIONAL, NO WAIVER MOVE RECOMMENDED, INSUFFICIENT EVIDENCE, or BLOCKED. Show "Save FAAB." only when rest-of-season depth and its materiality were also evaluated.
- Low-cost drop (`waiver.low_cost_drop.v1`, fallback only after the existing verified same-position and cross-position releases): a bench player who cannot play this week (fresh Out, IR-designated, or on a verified bye in the final fantasy week), whose position stays at or above its depth target, with lineup safety passing, for a required/material or same-position add and with strong waiver replacement or in the final fantasy week. The reason is stated in words, e.g. "Out this week; WR depth stays at 4 of 4 after the release".
- Recommend a same-position drop when fresh rest-of-season consensus ranks the candidate ahead with non-overlapping expert ranges (CLEAR ROS EDGE), the dropped player is neither protected nor locked, and every starting slot, including FLEX, can still be filled after the move and after higher-priority moves. A close rest-of-season call never releases that same-position player.
- When no same-position release is verified, recommend a cross-position drop (`waiver.cross_position_drop.v1`) only when the candidate is healthy, verified available, and fresh-ranked for the rest of the season; fills a required slot, fills a position below its shared team-needs depth target, or is an expert-unanimous starter upgrade (or a clear rest-of-season edge); and, unless he fills a required slot, ranks ahead of the player he displaces at his own position for the rest of the season. The released player must be an unprotected, unlocked bench player with a fresh rest-of-season rank, the weakest releasable player at a position that stays at or above its depth target, with STRONG waiver replacement depth, and the post-move lineup check must pass. Ranks are never compared across positions; when releases at several positions qualify, the one with more verified waiver replacements is chosen. Otherwise the move stays MONITOR with the checks that failed.
- Verify each backup claim on its own (a backup never inherits the primary drop) and present backups as alternatives, never cumulative claims.
- After the WAIVER PLAN, show the PRE-WAIVER ACTION CENTER (`waiver.playoff_push.v1`, read-only, live league only), in nine parts: (1) CURRENT OBJECTIVE from the verified week, record, opponent, and Sleeper's bracket (described as provisional standings only before the playoffs start); (2) WAIVER DEADLINE, which Sleeper's public API does not publish, so it always reads DEADLINE NOT VERIFIED — CHECK SLEEPER beside the observed processing times of past waiver runs from stored league transactions (history, never a deadline); (3) TOP PRIORITY (tagged RECOMMENDATION for a required or material Priority Move, OPTIONAL for a close-call one); (4) RUNNING BACK OPTIONS: NO RB ADD NECESSARY / RB ADD NEEDED / RB COVER NOT VERIFIED from the decision's slot needs and health watch (FLEX cover counts), BEST SUPPORTED WEEK N RB OPTION, BEST INJURY INSURANCE OPTION, BEST PLAYOFF DEPTH OPTION, and a collapsed injury-opening watchlist with observed roles (missing roles are stated, never zero); (5) DEFENSE OPTIONS: CURRENT DEFENSE, the PRIORITY MOVE that adds a defense when there is one, and TOP AVAILABLE ALTERNATIVE (the defense clearly ahead for the rest of the season, else the top available by rest-of-season consensus; labelled ALSO WATCH (INFORMATIONAL) beside a Priority Move defense add, with the observed calls described as comparing your defense with that alternative only), the observed calls BEST WEEK N DEFENSE, BEST PLAYOFF DEFENSE (your remaining playoff games; the first round is skipped when Sleeper's provisional bracket gives you a bye), and BEST CHAMPIONSHIP DEFENSE, a WEEK N MATCHUP COMPARISON table, a PLAYOFF MATCHUP COMPARISON, collapsed DEFENSIVE STATISTICS and EVIDENCE AND LIMITATIONS, then KEEP, REPLACE FOR WEEK N, PLAYOFF DEFENSE TO WATCH, and ADD AN EXTRA PLAYOFF DEFENSE (a watchlist that states, for each engine-listed bench release, which defenses you would hold after the Priority Move; not checked by the waiver engine and never a recommendation; it never pairs a defense with itself or with one already held or being added, and reads "Covered by Priority Move #N" when that move already adds the best defense and no other is clearly ahead) (each with this-week value, playoff value, evidence, missing evidence, roster cost, and drop safety), SAFE DROP STATUS, and RECOMMENDED NEXT ACTION (when the decision's defense move adds a defense without releasing yours, every option restates that move: a this-week move is the WEEK N replacement while your defense stays rostered, a rest-of-season depth move needs no replacement, and no option describes releasing your defense); (6) SAFE DROP STATUS (NO SAFE DROP VERIFIED unless the decision lists a verified or releasable bench player) with the engine's protection reasons; (7) FAAB CONTEXT (balance and descriptive league history; "Value-based bid unavailable"); (8) WHAT CHANGES WHEN RANKINGS ARRIVE; and (9) DATA LIMITATIONS. Every item carries one action state: RECOMMENDATION (only the shared decision's executable moves), PRELIMINARY RECOMMENDATION (a fresh rest-of-season edge, such as a defense every published expert ranks ahead of the starting defense, while this week's ranks are missing; never executable without a verified drop), INFORMATIONAL WATCHLIST (screening evidence), MONITOR, NO RECOMMENDATION, or BLOCKED (contradictory or unverified ownership, identity, or roster evidence, which withholds the whole section). When fresh current-week ranks arrive, the next page view shows the authoritative Priority Moves and drops every preliminary item; nothing is promoted automatically, stale rest-of-season evidence supports no preliminary item, and nothing is submitted. The defense comparison uses only observed team statistics from completed games (`waiver.defense_matchup_evidence.v1`: sacks and takeaways per game for each defense, sacks allowed and giveaways per game for each opponent's offense, season to date and over the last 4 games, with sample sizes) and the verified schedule (home and away). A defense is named only when every observed indicator favors it or is even; otherwise the call reads NO CLEAR WINNER and lists which statistics favor each side. Expert rest-of-season consensus is shown on its own line, never mixed into the observed call. No score, rating, ranking, projection, or percentage is derived; points allowed is not available and says so; statistics that are not current are shown for reference and never compared; and the statistics never change an option, action state, protection, FAAB figure, or order. Playoff picture, readiness, and roster plan stay collapsed.
- Open the page with the WAIVER PLAN (`waiver.manager_plan.v1`), restating the shared decision: best move (ADD and DROP), why, expected roster improvement, evidence strength, backup claim (if #1 fails), FAAB balance with descriptive league market history ("Value-based bid unavailable"), the most expendable bench players (`waiver.drop_candidates.v1`, ordered by evidence, never a score), and a status per position (UPGRADE, FILL, MONITOR, NEED, SURPLUS, HOLD, UNVERIFIED). Supporting evidence and diagnostics stay below it, collapsed.
- WAIVER PLAN action rows (batch C1): Best move, Backup option (QB insurance summary or "None needed"), Who to drop (the verified drop; insurance releases only as alternatives), Who to protect, Who to monitor, Save FAAB? (Yes/No with reason), Before kickoff (the earliest lock among the best move's add/drop and the insured starter's kickoff from verified schedule data, else "NOT VERIFIED — CHECK SLEEPER"); the FAAB line adds the final-week note. No bid suggestion or probability.
- WAIVER PLAN layout (R1): Best move and Urgency, then the action rows (Backup option; Who to drop as "Now: <drop> — part of Priority Move #N." with insurance releases only on a separate "Only if you add QB insurance: release ONE of …" line; Who to protect with a separate "Locked (can't be dropped)" line; Who to monitor; Save FAAB? separating the move from the spending, with remaining budget and the verified bracket opponent's budget; Before kickoff as a numbered, time-ordered deadline list; Ranks expiry), then the reasoning rows under "Why this move" ("If the #1 claim fails" replaces "Backup claim (if #1 fails)"). The drop list is titled "If you need a roster spot (not a recommendation to drop)". The playoff view cells carry `data-label`s; outside the plan and insurance block, insurance is a short conditional pointer.
- DEPTH INSURANCE (`waiver.depth_insurance.provisional.v1`) is shown after the Priority Moves as OPTIONAL · PRELIMINARY with trigger, candidates and kickoff labels, and release options as alternatives; it never appears as a Priority Move. Final-week releases (`waiver.final_week_drop.v1`) show "ADD + DROP — CHAMPIONSHIP WEEK" and a PRELIMINARY badge when expert ranges overlap. In the playoffs the action center shows the SEMIFINAL / CHAMPIONSHIP VIEW (`waiver.championship_view.v1`) table, which must agree with the Priority Moves.
- The Waiver Move Checker repeats the Priority Moves decision and options for the selected player from the same contract, in the Priority Moves wording: ADD for an executable move, CANDIDATE while it is monitored, and NO ADD RECOMMENDED with the move's reason when no player is supported (never an empty ADD). Its observed-production check stays informational, explains when its top candidate differs, and never shows HOLD: a result that does not favor replacing the selected player reads KEEP <player> (marked as the current starter when he starts); when a priority move releases him for its own reasons, it reads NO PRODUCTION UPGRADE OVER <player>, or PRODUCTION EDGE OVER <player> when the candidate scored more. Candidate Evidence shows team need from the shared team-needs contract and fresh consensus as the ranking authority when it is available; Candidate Evidence, Position Details, and the Player-to-Roster Checks state a priority player's drop from the shared decision: the verified drop, "Not needed — open roster spot", "None verified" with the move state, or "Not evaluated" when no supported ADD exists yet. A depth move whose weakest-bench comparison player is released by a higher-priority move compares against the weakest ranked bench player still on the roster and says so. A verified Sleeper week is shown as current; a stale stored app week is explained, not flagged as a conflict.
- The Move Checker's informational observed-production check (`selected-waiver-comparison.v1`) reads ADD <candidate> → DROP <player> only when the shared decision itself releases that player for that candidate (an executable Priority Move or a verified backup claim). Otherwise it reads PRODUCTION EDGE OVER <player> · <candidate> · observed production, informational, its roster effect and suggested drop restate the decision's DROP STATUS and ROSTER SPOT for the player, and its FAAB line reads "Not suggested by this informational check." The check's own provisional band is never shown.
- Show positional replacement context (how many comparable healthy, addable players remain available) as information only.
- Show league FAAB market history from stored Sleeper transaction weeks (completed and failed claims, contested and uncontested claims, exact-player and same-position samples with N, and current team budgets) as descriptive evidence. It never changes a move and is not a recommended bid.
- Show observed completed-game role and opportunity evidence for current candidates and the manager's roster: offensive snap share, targets, and carries per completed game, linked only by exact GSIS identity, with byes and missing games disclosed and never shown as zeros. Label it HISTORICAL ONLY when the stored sources are not current, and NOT APPLICABLE for K and DEF.
- Show an informational role direction (DIRECTION UP, DIRECTION DOWN, FLAT, MIXED, or CURRENT ROLE ONLY), observed multi-game persistence, and a separate FUTURE DURATION shown as UNVERIFIED. Role evidence never changes candidate ordering (outside the separate near-tie lean's OPPORTUNITY family, which reads player_opportunity_evidence directly), a move, drop safety, FAAB evidence, confidence, or recommendation authority.

### Recommendation vocabulary

- **BEST SUPPORTED OPTION** — A player whose fresh authoritative evidence supports ranking above available alternatives. Disclose the ranking basis; this is not a guarantee of fantasy points.
- **COMPARABLE OPTION** — An available candidate among others that current supported evidence cannot separate. Comparable options are not ranked by display position; display order is not player quality.
- **SLOT-FILL OPTION** — Addresses a verified roster problem, such as a bye week, empty starter slot, or verified absence. It does not imply that the player is the best player available.
- **BLOCKED OPTION** — A recommendation cannot be safely produced. Examples include stale ranking evidence, ownership uncertainty, unresolved identity, or unsupported health evidence. Explain the blocker.
- **PLAYER-SPECIFIC OUTCOME** — Gives the exact reason a player is rostered, excluded, unavailable, blocked, stale, unsupported, or unrankable. For example, explain that Isaiah Likely or Kaimi Fairbairn is rostered rather than showing only a general list-level message.

Stale ECR blocks ranking. Missing ECR produces **UNRANKED**; it does not mean the candidate is worse than another unranked player. Historical production and historical usage are informational only and do not create or replace a rank. Provisional guardrails are not winning bids. Winning-bid estimation and player-value-to-FAAB conversion are unavailable.

### Future requirements—not current behavior
- Forward-looking expected duration of value; observed persistence does not establish how long a role will last.
- Calibrated opportunity materiality; role direction is only the sign of change, with no magnitude threshold.
- Role- or opportunity-driven ranking, including any integrated player-value score that uses role evidence.
- Player-value scoring or other ranking based on team need, schedule, or replacement value.
- Comparing rest-of-season or current-week ranks across positions, and an integrated cross-position player value; cross-position drops rest on surplus, need, and replaceability instead.
- Future-week bye and lineup coverage in drop safety (the post-move check covers the current week and positional fillability only).
- Winning-bid estimation and player-value-to-FAAB conversion.

### Blocking rule
- If ownership or eligibility cannot be verified, the candidate recommendation list is blocked.

## Trade Target Center

### Must show
- Why the target fits this roster
- Team weakness addressed
- Assets given up
- Weekly, depth, risk, and rest-of-season impact when supported
- Counterparty fit and feasibility when supported
- Schedule, bye-week, injury, and positional-surplus effects

### Must distinguish
- Good player
- Good trade value
- Good trade for this roster

## Weekly Command Center

### Primary sections
1. Start/Sit
2. Waiver/Drop
3. Trade Watch
4. Injury/Availability
5. Upcoming Risk
6. Data Alerts

### Must show
- Highest-impact action first
- Deadline
- Confidence
- Expected benefit
- Blocked or degraded recommendations and why

### Technical detail
- Integrity and lineage diagnostics should be secondary and collapsible.

## Survivor Intelligence (UX.8)

Survivor Intelligence is a primary in-season destination within the same manager workflow as Decision Center, My Team, Waivers, Trades, and NFL Intelligence. It is not one of the six season-management pages listed above, but it reuses the shared requirements (freshness, fail-closed behavior, explainability, action-first ordering, and read-only decision support).

### Must show
- Verified survivor season and week; never a guessed or hard-coded active week
- Used-team history, sourced from verified persistence, not inferred from an empty read
- Exact used-team exclusion from any current or future recommendation
- An explicit already-selected week state (`PENDING_RESULT` or `COMPLETED`) whenever a selection already exists for the requested week, showing the recorded team and result as the primary fact
- Exactly one supported current-week action, and only when the requested week is verified `OPEN` (no existing selection, verified schedule week)
- Alternatives only when they are actionable and eligible for an `OPEN` week
- Win probability displayed separately from evidence confidence; confidence must not be presented as a probability of correctness
- Future opportunity cost only when supported by verified future schedule and prediction evidence; otherwise Unavailable, never a neutral fallback value
- Truthful multi-week roadmap unavailability when no supported optimizer exists
- The exact recommendation effect (DEGRADED/BLOCKED/UNAVAILABLE) of stale or missing evidence, with a disclosed reason code
- Read-only behavior toward any external survivor platform; no external transaction is ever submitted
- Manager-friendly (Pacific Time) retrieval/verification time, with the raw source timestamp preserved only in collapsed lineage
- Collapsed-by-default full rankings, metric explanations, and data-quality/lineage sections; rankings for an already-selected week are labeled "Model snapshot for Week N (non-actionable)"

### Must not show
- A second actionable recommendation or "Record team as pick" control for a week that already has a recorded selection
- A neutral 50% (or other invented) Future Value when future schedule/prediction evidence is unavailable
- "Future cost: LOW/MEDIUM/HIGH" unless future evidence actually supports it
- A guessed next survivor week; if unverifiable, render "NEXT WEEK UNAVAILABLE"
- Public pick percentage or leverage data (not sourced from a supported provider)

### Blocking rule
- A history-read failure must render `ELIGIBILITY BLOCKED` and publish no recommendation; it must never be treated as "no teams used yet."