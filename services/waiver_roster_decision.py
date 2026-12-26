"""W1 waiver roster decision engine: compare verified available players with the manager's own roster.

Pure and read-only. It consumes contracts the waiver route already builds (verified candidates, the
current Sleeper roster and lineup, the identity-verified FantasyPros consensus via DynastyProcess,
schedule-owned bye and kickoff-lock evidence, league settings, and the verified FAAB balance) and never
reads the network or database or submits a claim, drop, or bid.

Consensus ranks are ordinal and position-specific: lower ECR is better, ranks are never converted into
fantasy points, never compared across positions, and an unranked player is never treated as worse.
Rest-of-season ranks are used only for bench/depth comparisons, including whether a player can be released.

W3 publishes the waiver.ros_value.v1 contract: per-player rest-of-season states from the same DynastyProcess
snapshot, same-position comparisons only, protected players with reasons, and a post-move lineup check. A drop is
recommended only when fresh rest-of-season evidence for both players and the post-move roster both support it.

W4 adds waiver.ros_materiality.v1 and waiver.replacement_context.v1. An ordinal ROS ECR edge authorizes a release only
when the published expert ranges are clearly separated (the candidate's worst expert rank is better than the roster
player's best). Replacement context describes, per position, how many verified available players reach a player's
expert range. Neither produces points, percentages, a value score, or a FAAB amount.

waiver.cross_position_drop.v1 lets a move release a bench player at a different position when no same-position release is verified:
the candidate must fill a verified need (the shared team-needs depth target) or be an expert-unanimous starter upgrade, and rank ahead
of the player he displaces at his own position for the rest of the season; the released player must be an unprotected, unlocked,
ranked bench player at a surplus position that keeps its depth target, with STRONG waiver replacement depth, and the post-move lineup
check must pass. Ranks are still never compared across positions.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any, Mapping, Sequence

from services.game_lock import build_game_lock, kickoff_display
from services.schedule_bye_evidence import team_bye_evidence
from services.team_codes import canonical_team
from services.team_needs import team_needs_contract
from services.waiver_candidate_comparison import compare_candidates, eligible_position as lean_position

LOGGER = logging.getLogger(__name__)
CONTRACT_ID = "waiver.roster_decision.v1"
POSITIONS = ("QB", "RB", "WR", "TE", "K", "DEF")
CONSENSUS_SOURCE = "FantasyPros consensus via DynastyProcess"
SLOT_POSITIONS = {
    "QB": ("QB",), "RB": ("RB",), "WR": ("WR",), "TE": ("TE",), "K": ("K",), "DEF": ("DEF",), "DST": ("DEF",),
    "FLEX": ("RB", "WR", "TE"), "W/R/T": ("RB", "WR", "TE"), "WR/RB/TE": ("RB", "WR", "TE"),
    "WRRB_FLEX": ("RB", "WR"), "REC_FLEX": ("WR", "TE"), "SUPER_FLEX": ("QB", "RB", "WR", "TE"),
}
COVERAGE_HEALTH = ("HEALTHY", "QUESTIONABLE")
UNUSABLE_HEALTH = ("OUT", "IR")
DROPPABLE_LOCK_STATES = ("OPEN", "BYE")
NO_SAFE_DROP_REASON = "CANDIDATE IMPROVES THE ROSTER, BUT NO SAFE DROP IS VERIFIED."
FAAB_DISCLOSURE = "Advanced FAAB valuation is not yet supported."
ROS_UNAVAILABLE_LABEL = "REST-OF-SEASON VALUE: UNAVAILABLE"
KIND_LABELS = {"MUST_FILL": "Must fill this week", "CURRENT_WEEK_UPGRADE": "Current-week upgrade", "DEPTH_UPGRADE": "Bench depth (rest of season)"}
DECISION_LABELS = {"ADD": "ADD", "ADD_DROP": "ADD + DROP", "MONITOR": "MONITOR"}
URGENCY_ORDER = {"REQUIRED": 0, "MATERIAL": 1, "OPTIONAL": 2}
KIND_ORDER = {"MUST_FILL": 0, "CURRENT_WEEK_UPGRADE": 1, "DEPTH_UPGRADE": 2}
UNRANKED = {"state": "UNRANKED", "ecr": None}
ROS_VALUE_CONTRACT_ID = "waiver.ros_value.v1"
ROS_PLAYER_STATES = ("RANKED", "UNRANKED", "STALE", "IDENTITY_UNRESOLVED", "POSITION_CONFLICT", "SCORING_UNSUPPORTED", "SOURCE_UNAVAILABLE", "BLOCKED")
ROS_IDENTITY_FAILURES = frozenset({"PROVIDER_ID_ABSENT_FROM_CROSSWALK", "SLEEPER_ID_MISSING", "DUPLICATE_PROVIDER_ID", "DUPLICATE_SLEEPER_ID",
                                   "CONTEXTUAL_IDENTITY_AMBIGUOUS", "TEAM_DEFENSE_IDENTITY_UNVERIFIED", "DUPLICATE_RANK_PLAYER_ID"})
HEALTH_RISK_STATES = ("QUESTIONABLE", "DOUBTFUL")
MOVE_STATE_LABELS = {
    "ADD_DROP": "ADD + DROP", "ADD_DROP_FINAL_WEEK": "ADD + DROP — CHAMPIONSHIP WEEK", "ADD_DROP_CROSS": "ADD + DROP — CROSS-POSITION", "ADD_DROP_LOW_COST": "ADD + DROP — PLAYER WHO CANNOT PLAY THIS WEEK", "ADD": "ADD — OPEN ROSTER SPOT", "NO_SAFE_DROP": "MONITOR — NO SAFE DROP VERIFIED",
    "ROS_VALUE_UNAVAILABLE": "MONITOR — ROS VALUE UNAVAILABLE", "QUESTIONABLE": "MONITOR — HEALTH DESIGNATION",
    "FLEX_CROSS_POSITION": "MONITOR — CROSS-POSITION CHOICE REQUIRED", "NO_CANDIDATE": "MONITOR — NO VERIFIED REPLACEMENT",
    "ROS_EDGE_NOT_MATERIAL": "MONITOR — CLOSE ROS CALL", "ROS_MATERIALITY_UNVERIFIED": "MONITOR — ROS MATERIALITY UNVERIFIED",
}
ROS_MATERIALITY_CONTRACT_ID = "waiver.ros_materiality.v1"
REPLACEMENT_CONTEXT_CONTRACT_ID = "waiver.replacement_context.v1"
MATERIALITY_BLOCKERS = ("ROS_EDGE_NOT_MATERIAL", "ROS_MATERIALITY_UNVERIFIED")
MATERIALITY_LABELS = {"CLEAR_EDGE": "CLEAR ROS EDGE", "CLOSE_CALL": "CLOSE ROS CALL", "TIED": "COMPARABLE ROS VALUE", "ROSTER_BETTER": "ROSTER PLAYER AHEAD",
                      "UNVERIFIED": "MATERIALITY UNVERIFIED", "NOT_COMPARABLE": "NOT COMPARABLE", "NOT_APPLICABLE": "NOT APPLICABLE"}
REPLACEMENT_LABELS = {"STRONG": "REPLACEMENT DEPTH STRONG", "LIMITED": "REPLACEMENT DEPTH LIMITED", "SCARCE": "NO COMPARABLE REPLACEMENT",
                      "UNVERIFIED": "REPLACEMENT CONTEXT UNVERIFIED"}
REPLACEMENT_RULE = ("Comparable means a healthy, addable available player at the same position whose fresh rest-of-season expert range reaches this "
                    "player's range (his best published expert rank is at or ahead of this player's worst). STRONG: two or more comparable players, so one "
                    "competing claim still leaves another; LIMITED: exactly one; SCARCE: none.")
POSITION_PLURALS = {"QB": "QBs", "RB": "RBs", "WR": "WRs", "TE": "TEs", "K": "kickers", "DEF": "defenses"}
CROSS_POSITION_CONTRACT_ID = "waiver.cross_position_drop.v1"
CROSS_POSITION_RULE = ("A bench player at a different position is released only when no same-position release is verified and: the candidate is healthy, "
                       "verified available, and fresh-ranked for the rest of the season; he fills a required slot, fills a position below its supported "
                       "depth target, or is a starter upgrade every published expert agrees on (or a clear rest-of-season edge), and he ranks ahead of the "
                       "player he displaces at his own position for the rest of the season; the released player is an unprotected, unlocked bench player "
                       "with a fresh rank, the weakest releasable player at a position that stays at or above its depth target, and has STRONG waiver "
                       "replacement depth; and every starting slot, including FLEX, stays fillable. Ranks are never compared across positions.")
CROSS_ADD_BASIS_TEXT = {"REQUIRED_SLOT_FILL": "fills a required starting slot this week", "VERIFIED_NEED": "fills a verified depth need",
                        "UNANIMOUS_STARTER_UPGRADE": "is a starter upgrade every published expert agrees on this week",
                        "CLEAR_ROS_EDGE": "is clearly ahead for the rest of the season"}
LOW_COST_DROP_RULE_ID = "waiver.low_cost_drop.v1"
LOW_COST_DROP_RULE = ("For a must-fill or this-week upgrade, when no same-position bench release with a clear rest-of-season edge is verified, a bench "
                      "player who cannot play this week (fresh Out or IR designation, or a verified bye in the league's final fantasy week) is released "
                      "before a playable starter, if he is not protected or locked, his position stays at or above its supported depth target after the "
                      "release, and every starting slot, including FLEX, stays fillable. No rest-of-season edge is required for him; Questionable or "
                      "healthy players keep the normal rule. Ranks are never compared across positions.")
LOW_COST_STARTER_RULE = (" In the league's final fantasy week the same release also applies to a starter at another position who cannot play this week "
                         "(fresh Out or IR, or a verified bye): his slot must stay fillable after the release.")
DROP_CANDIDATES_CONTRACT_ID = "waiver.drop_candidates.v1"
FINAL_WEEK_DROP_RULE_ID = "waiver.final_week_drop.v1"
FINAL_WEEK_DROP_RULE = ("In the league's verified final fantasy week, a release for a must-fill or current-week upgrade is judged on this week only: a "
                        "same-position player may be released when his fresh this-week consensus rank is strictly worse than the add's, every hold passes "
                        "(not already used, not protected, game not locked) and every starting slot stays fillable. A same-position starter who cannot "
                        "play this week (fresh Out/IR, or a verified bye) goes first, then a bench player who cannot play (the existing low-cost release); "
                        "then bench players, worst this-week rank first, then the replaced starter. Rest-of-season value is not consulted. Non-overlapping expert ranges: ESTABLISHED; "
                        "overlapping ranges: PRELIMINARY; missing ranges: no release. When no same-position release is verified, the championship-week "
                        "cross-position release (waiver.final_week_cross_position_drop.v1) applies.")
FINAL_WEEK_CROSS_RULE_ID = "waiver.final_week_cross_position_drop.v1"
FINAL_WEEK_CROSS_RULE = ("In the league's verified final fantasy week, when no same-position release is verified, a bench player at a different position may "
                         "be released for a healthy add that fills a required slot or is a current-week starter upgrade with published expert ranges. No "
                         "rest-of-season edge or waiver replacement depth is required: no later fantasy week exists. The released player must be unprotected, "
                         "unlocked, not already used, fresh-ranked this week and ranked behind every ranked starter at his own position (so he would not start), "
                         "at a position that stays at or above its supported depth target; every starting slot, including FLEX, must stay fillable. "
                         "Non-overlapping expert ranges for the upgrade: ESTABLISHED; overlapping ranges, an unranked slot fill, or a near-tie lean that "
                         "changed the consensus order: PRELIMINARY; missing ranges: no release. Ranks are never compared across positions.")
FINAL_WEEK_REST_TEXT = "Final fantasy week — no later weeks to protect."
FINAL_WEEK_BLOCKER_TEXT = {
    "FINAL_WEEK_SEPARATION_UNVERIFIED": "expert ranges for this week aren't available, so the edge can't be verified",
    "FINAL_WEEK_ROSTER_AHEAD_THIS_WEEK": "every same-position player who could be released ranks at or ahead of the add this week",
    "FINAL_WEEK_ROSTER_UNRANKED": "the player who would be released has no current-week rank, so he is not treated as worse this week",
    "FINAL_WEEK_CANDIDATE_UNRANKED": "the add has no current-week rank, so a release can't be verified",
    "LINEUP_COVERAGE": "no release keeps every starting slot filled this week",
    "PROTECTED": "the players who could be released are protected this week",
    "LOCK_UNVERIFIED": "the players who could be released are locked or their lock state is unverified",
    "DROP_ALREADY_USED": "the only releasable player is already the drop for a higher-priority move",
    "NO_SAME_POSITION_RELEASE": "no same-position player on your active roster can be released, and no release at another position was verified",
}
FINAL_WEEK_NO_ADD_TEXT = "No supported add — this is the last fantasy week, so unspent FAAB has no later use in this season"
FINAL_WEEK_INCOMPLETE_TEXT = ("No supported add yet — this week's evidence is incomplete, so check again before kickoff; this is the last fantasy week, "
                              "so unspent FAAB has no later use in this season")
INSURANCE_CONTRACT_ID = "waiver.depth_insurance.provisional.v1"
# Allow-list: positions whose starting slot only that position can fill. TE is deferred (owner decision); K and DEF have their own cards.
INSURANCE_POSITIONS = ("QB",)
INSURANCE_AVAILABLE_STATES = ("AVAILABLE_WITH_RELEASE", "AVAILABLE_OPEN_SPOT", "CANDIDATE_NO_RELEASE")
INSURANCE_STATE_ORDER = ("AVAILABLE_WITH_RELEASE", "AVAILABLE_OPEN_SPOT", "CANDIDATE_NO_RELEASE", "NEXT_WEEK_INFO", "NO_CANDIDATE", "NOT_APPLICABLE", "UNAVAILABLE")
INSURANCE_RULE = ("Optional, PRELIMINARY insurance for an allow-listed position whose active count after the Priority Moves equals its required starters "
                  "and is below its depth target: healthy, identity-verified, unrostered, unlocked available players not on a bye this week, ordered by "
                  "this-week consensus (a later kickoff is preferred when expert ranges overlap). A release may come only from the engine's existing "
                  "RELEASABLE drop candidates not already used by a Priority Move; each is an alternative, not cumulative. Insurance never enters the "
                  "Priority Moves, is never MATERIAL and never changes the verdict.")
MANAGER_PLAN_CONTRACT_ID = "waiver.manager_plan.v1"
VALUE_BID_UNAVAILABLE = "VALUE-BASED BID UNAVAILABLE"
CURRENT_WEEK_NOT_YET_PUBLISHED = "CURRENT_WEEK_NOT_YET_PUBLISHED"


def normalize_position(value: Any) -> str:
    value = str(value or "").upper().strip()
    return "DEF" if value == "DST" else value


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if isfinite(float(value)) else None


def consensus_rank_row_is_current(row: Any, *, horizon_data: Mapping[str, Any] | None, position: Any, horizon: str, season: Any, week: Any) -> bool:
    """The waiver consensus-rank validity rule: same position, horizon, PPR scoring, season and week, within the source age limit."""
    horizon_data = horizon_data or {}
    if not isinstance(row, Mapping):
        return False
    ecr = row.get("ecr")
    return (
        normalize_position(row.get("position")) == normalize_position(position)
        and row.get("horizon") == horizon
        and row.get("scoring") == "PPR"
        and row.get("season") == season
        and (horizon != "this_week" or row.get("week") == week)
        and isinstance(row.get("source_age_seconds"), (int, float))
        and isinstance(horizon_data.get("max_age_seconds"), (int, float))
        and 0 <= row["source_age_seconds"] <= horizon_data["max_age_seconds"]
        and isinstance(ecr, (int, float)) and not isinstance(ecr, bool)
        and isfinite(float(ecr)) and float(ecr) > 0
    )


def consensus_rank(horizon_data: Mapping[str, Any] | None, player_id: Any, *, position: Any, horizon: str, season: Any, week: Any) -> dict[str, Any]:
    horizon_data = horizon_data or {}
    row = (horizon_data.get("ranks") or {}).get(str(player_id or ""))
    if not consensus_rank_row_is_current(row, horizon_data=horizon_data, position=position, horizon=horizon, season=season, week=week):
        return {**UNRANKED, "horizon": horizon}
    return {
        "state": "RANKED", "horizon": horizon, "ecr": float(row["ecr"]),
        "expert_best_rank": _number(row.get("expert_best_rank")), "expert_worst_rank": _number(row.get("expert_worst_rank")),
        "expert_rank_sd": _number(row.get("expert_rank_sd")), "expert_range_state": _range_state(row),
        "source": row.get("source") or horizon_data.get("source") or CONSENSUS_SOURCE,
        "source_date": row.get("source_date"), "source_age_seconds": row.get("source_age_seconds"), "week": row.get("week"),
        "freshness_state": "FRESH",
    }


def _ranked(rank: Mapping[str, Any] | None) -> bool:
    return (rank or {}).get("state") == "RANKED"


def _rank_key(rank: Mapping[str, Any] | None) -> tuple[int, float]:
    return (0, rank["ecr"]) if _ranked(rank) else (1, 0.0)


def _range_text(rank: Mapping[str, Any]) -> str | None:
    best, worst = rank.get("expert_best_rank"), rank.get("expert_worst_rank")
    return f"{best:g}–{worst:g}" if best is not None and worst is not None else None


def _range_state(row: Mapping[str, Any]) -> str:
    """Expert-range integrity: VALID only for a complete, positive range that brackets the consensus rank (best <= ECR <= worst)."""
    published = row.get("expert_range_state")
    if published in ("MISSING", "INVALID"):
        return published
    ecr, best, worst, sd = (row.get(key) for key in ("ecr", "expert_best_rank", "expert_worst_rank", "expert_rank_sd"))
    if best is None and worst is None:
        return "MISSING"
    if any(_number(value) is None for value in (ecr, best, worst)) or best <= 0 or not best <= ecr <= worst:
        return "INVALID"
    if sd is not None and (_number(sd) is None or sd < 0):
        return "INVALID"
    return "VALID"


def expert_separation(candidate_rank: Mapping[str, Any], roster_rank: Mapping[str, Any]) -> dict[str, Any]:
    """UNANIMOUS only when both expert ranges are valid and the candidate's worst published expert rank is ahead of the roster player's best one."""
    valid = all(_range_state(rank) == "VALID" for rank in (candidate_rank, roster_rank))
    candidate_range, roster_range = (_range_text(candidate_rank), _range_text(roster_rank)) if valid else (None, None)
    if not valid:
        state = "UNVERIFIED"
    else:
        state = "UNANIMOUS" if candidate_rank["expert_worst_rank"] < roster_rank["expert_best_rank"] else "SPLIT"
    return {"state": state, "candidate_range": candidate_range, "roster_range": roster_range,
            "rule": "UNANIMOUS when the candidate's worst published expert rank is better than the roster player's best published expert rank."}


def week_context(team: Any, *, season: Any, week: Any, bye_rows: Sequence[Mapping[str, Any]] | None, schedule_rows: Sequence[Mapping[str, Any]] | None,
                 now: Any = None, mode: str = "LIVE", schedule_max_age_seconds: Any = None) -> dict[str, Any]:
    code = canonical_team(team)
    bye = team_bye_evidence(bye_rows, season=season, team=code, week=week, now=now)
    bye_verified = bye.get("authoritative") is True
    on_bye = bye_verified and bye.get("is_current_week_bye") is True
    lock = build_game_lock(code, schedule_rows=schedule_rows, season=season, week=week, now=now, is_bye=on_bye,
                           bye_authoritative=True if on_bye else None, mode=mode, max_age_seconds=schedule_max_age_seconds)
    return {"team": code, "bye_verified": bye_verified, "on_bye": on_bye, "bye_week": bye.get("bye_week"), "lock_state": lock.get("state"),
            "lock_reason": lock.get("reason"), "opponent": lock.get("opponent"), "venue": lock.get("venue"), "kickoff_display": lock.get("kickoff_display"),
            "kickoff_utc": lock.get("kickoff_utc")}


def _valid_week(season: Any, week: Any) -> bool:
    return (isinstance(season, int) and not isinstance(season, bool) and season > 0
            and isinstance(week, int) and not isinstance(week, bool) and 1 <= week <= 18)


def _duration_text(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
        return "an unknown time"
    days, remainder = divmod(int(abs(seconds)), 86400)
    hours = remainder // 3600
    parts = ([f"{days} day{'s' if days != 1 else ''}"] if days else []) + ([f"{hours} hour{'s' if hours != 1 else ''}"] if hours or not days else [])
    return " ".join(parts)


def ranking_horizon_summary(rankings: Mapping[str, Any] | None, horizon: str, *, full_ppr: Any) -> dict[str, Any]:
    """Horizon evidence state (AVAILABLE, STALE, SCORING_UNSUPPORTED, SOURCE_UNAVAILABLE, BLOCKED) from the newest upstream source date."""
    rankings = rankings or {}
    data = dict((rankings.get("horizons") or {}).get(horizon) or {})
    ranks = data.get("ranks") or {}
    max_age = data.get("max_age_seconds")
    latest, age, freshness = data.get("latest_source_date"), data.get("latest_source_age_seconds"), data.get("freshness_state")
    if freshness is None and ranks:
        # Evaluations without the source summary: derive it from rank rows that carry their own upstream source date and age.
        rows = [row for row in ranks.values() if isinstance(row, Mapping) and row.get("source_date")]
        ages = [row["source_age_seconds"] for row in rows if isinstance(row.get("source_age_seconds"), (int, float)) and not isinstance(row.get("source_age_seconds"), bool)]
        age = min(ages) if ages else None
        latest = max((str(row["source_date"]) for row in rows), default=None)
        freshness = ("UNAVAILABLE" if age is None or latest is None or not isinstance(max_age, (int, float)) else "FUTURE_DATED" if age < 0
                     else "FRESH" if age <= max_age else "STALE")
    freshness = freshness or "UNAVAILABLE"
    label = "rest-of-season" if horizon == "rest_of_season" else "current-week"
    coverage = dict(data.get("week_coverage") or {}) if horizon == "this_week" else {}
    if full_ppr is not True:
        state, blocker = "SCORING_UNSUPPORTED", "LEAGUE_NOT_FULL_PPR"
        reason = "League reception scoring is not verified as Full PPR, so PPR consensus ranks cannot be applied."
    elif freshness == "STALE":
        state, blocker = "STALE", "SOURCE_STALE"
        reason = f"The newest {label} consensus was published {latest}, {_duration_text(age)} ago; the limit is {_duration_text(max_age)}."
    elif freshness == "FUTURE_DATED":
        state, blocker, reason = "BLOCKED", "SOURCE_FUTURE_DATED", f"The {label} consensus carries a future source date ({latest}), so it cannot be trusted."
    elif freshness == "FRESH" and data.get("state") == "AVAILABLE" and ranks:
        state, blocker = "AVAILABLE", None
        reason = f"Fresh {label} consensus published {latest} ({_duration_text(age)} old; limit {_duration_text(max_age)})."
    elif freshness == "FRESH" and coverage.get("state") == "EARLIER_WEEK_ONLY":
        # A fresh scrape of last week's file: the publisher has not rolled over to the new NFL week yet. Nothing is wrong with identity.
        state, blocker = "SOURCE_UNAVAILABLE", CURRENT_WEEK_NOT_YET_PUBLISHED
        reason = (f"Week {coverage.get('target_week')} consensus ranks are not published yet: the source's newest file (scraped {latest}) "
                  f"still ranks Week {coverage.get('latest_source_week')} games. They are used automatically once the source publishes them.")
    elif freshness == "FRESH":
        state, blocker, reason = "BLOCKED", "NO_VERIFIED_RANKS", f"The {label} consensus is current, but no rank passed season and identity verification."
    elif ranks:
        state, blocker = "BLOCKED", "SOURCE_FRESHNESS_UNVERIFIED"
        reason = f"{label.capitalize()} consensus ranks are loaded, but no upstream source date and age limit verify their freshness, so they are not used."
    else:
        state, blocker = "SOURCE_UNAVAILABLE", "RANKING_SOURCE_UNAVAILABLE"
        reason = f"No {label} consensus is loaded" + (f" ({rankings['refresh_error']})" if rankings.get("refresh_error") else "") + "."
    identity_failures: dict[str, str] = {}
    for diagnostic in data.get("diagnostics") or []:
        failure = str(diagnostic.get("reason") or "")
        if failure == "POSITION_CONFLICT" or failure in ROS_IDENTITY_FAILURES:
            # Research candidates share the published name and position; they stay unresolved and never receive the rank.
            linked = ([match.get("sleeper_id") for match in diagnostic.get("crosswalk_matches") or []] + [diagnostic.get("player_id")]
                      + [candidate.get("player_id") for candidate in diagnostic.get("investigation_candidates") or []])
            for player_id in linked:
                if player_id not in (None, "", "NA"):
                    identity_failures.setdefault(str(player_id), failure)
    by_position: dict[str, int] = {}
    if state == "AVAILABLE":
        for row in ranks.values():
            position = normalize_position((row or {}).get("position"))
            by_position[position] = by_position.get(position, 0) + 1
    return {"horizon": horizon, "state": state, "blocker": blocker, "reason": reason, "source": rankings.get("source") or CONSENSUS_SOURCE,
            "source_date": latest, "age_seconds": age, "max_age_seconds": max_age, "freshness_state": freshness,
            "ranked_count": sum(by_position.values()), "ranked_by_position": by_position, "retrieved_at": rankings.get("last_successful_refresh"),
            "refresh_error": rankings.get("refresh_error"), "version": rankings.get("version"), "identity_failures": identity_failures,
            "week_coverage": coverage or None,
            "freshness_rule": "Freshness comes only from the upstream scrape date; reading or re-downloading the cache never renews it."}


def ros_player_value(summary: Mapping[str, Any], rankings: Mapping[str, Any] | None, player_id: Any, position: Any, *, season: Any) -> dict[str, Any]:
    """One player's waiver.ros_value.v1 state; a missing rank stays UNRANKED and is never replaced by a number."""
    pid, position = str(player_id or ""), normalize_position(position)
    view = {"contract_id": ROS_VALUE_CONTRACT_ID, "player_id": pid, "position": position, "ros_ecr": None, "source": summary.get("source"),
            "source_date": summary.get("source_date"), "age_seconds": summary.get("age_seconds"), "freshness_state": summary.get("freshness_state"),
            "identity_method": None, "evidence_state": None, "blocker": None, "range_state": "NOT_RANKED", "expert_best_rank": None,
            "expert_worst_rank": None, "expert_rank_sd": None}
    if summary.get("state") != "AVAILABLE":
        state = summary.get("state") if summary.get("state") in {"STALE", "SCORING_UNSUPPORTED", "SOURCE_UNAVAILABLE"} else "BLOCKED"
        return {**view, "evidence_state": state, "blocker": summary.get("blocker")}
    data = ((rankings or {}).get("horizons") or {}).get("rest_of_season") or {}
    row = (data.get("ranks") or {}).get(pid)
    if row is None:
        failure = (summary.get("identity_failures") or {}).get(pid)
        if failure:
            return {**view, "evidence_state": "POSITION_CONFLICT" if failure == "POSITION_CONFLICT" else "IDENTITY_UNRESOLVED", "blocker": failure}
        return {**view, "evidence_state": "UNRANKED", "blocker": "NO_ROS_RANK"}
    if normalize_position(row.get("position")) != position:
        return {**view, "evidence_state": "POSITION_CONFLICT", "blocker": "POSITION_CONFLICT"}
    if not consensus_rank_row_is_current(row, horizon_data=data, position=position, horizon="rest_of_season", season=season, week=None):
        return {**view, "evidence_state": "BLOCKED", "blocker": "ROS_RANK_ROW_INVALID"}
    if not row.get("source_date"):
        return {**view, "evidence_state": "BLOCKED", "blocker": "ROS_SOURCE_DATE_MISSING"}
    range_state = _range_state(row)
    valid = range_state == "VALID"
    # An invalid or missing expert range keeps the rank; it only withholds materiality evidence.
    return {**view, "ros_ecr": float(row["ecr"]), "source_date": row.get("source_date"), "age_seconds": row.get("source_age_seconds"),
            "freshness_state": "FRESH", "identity_method": row.get("identity_method"), "evidence_state": "RANKED", "range_state": range_state,
            "expert_best_rank": float(row["expert_best_rank"]) if valid else None, "expert_worst_rank": float(row["expert_worst_rank"]) if valid else None,
            "expert_rank_sd": _number(row.get("expert_rank_sd")) if valid else None}


def compare_ros_values(candidate: Mapping[str, Any], roster: Mapping[str, Any], *, candidate_name: Any, roster_name: Any) -> dict[str, Any]:
    """Same-position rest-of-season comparison (lower ECR is better); ranks at different positions are never compared."""
    if candidate.get("position") != roster.get("position"):
        return {"state": "NOT_COMPARABLE", "reason": f"Rest-of-season ranks are positional; a {candidate.get('position')} rank is never compared with a {roster.get('position')} rank."}
    for name, value in ((candidate_name, candidate), (roster_name, roster)):
        if value.get("evidence_state") != "RANKED":
            state_text = str(value.get("evidence_state") or "UNAVAILABLE").replace("_", " ").lower()
            return {"state": "UNVERIFIED", "blocker": value.get("blocker"), "reason": f"{name} has no fresh rest-of-season rank ({state_text})."}
    position, candidate_ecr, roster_ecr = candidate["position"], candidate["ros_ecr"], roster["ros_ecr"]
    # Ordinal order only: whether the edge is meaningful is decided by ros_materiality, never by this ECR order.
    if candidate_ecr < roster_ecr:
        state, reason = "CANDIDATE_BETTER", f"{candidate_name} ranks ahead of {roster_name} for the rest of the season ({position} ROS ECR {candidate_ecr:.1f} vs {roster_ecr:.1f}; lower is better)."
    elif candidate_ecr > roster_ecr:
        state, reason = "ROSTER_BETTER", f"{roster_name} ranks ahead of {candidate_name} for the rest of the season ({position} ROS ECR {roster_ecr:.1f} vs {candidate_ecr:.1f}; lower is better)."
    else:
        state, reason = "TIED", f"Rest-of-season consensus does not separate them (both {position} ROS ECR {candidate_ecr:.1f})."
    return {"state": state, "candidate_ecr": candidate_ecr, "roster_ecr": roster_ecr, "reason": reason}


def _span(value: Mapping[str, Any]) -> str | None:
    return f"{value['expert_best_rank']:g}–{value['expert_worst_rank']:g}" if value.get("range_state") == "VALID" else None


def ros_materiality(candidate: Mapping[str, Any], roster: Mapping[str, Any], *, candidate_name: Any, roster_name: Any) -> dict[str, Any]:
    """waiver.ros_materiality.v1: whether a same-position rest-of-season edge is clearly separated by the published expert ranges.

    ROS ECR stays an ordinal positional rank (lower is better). CLEAR_EDGE needs the candidate's worst published expert rank to
    be better than the roster player's best one; no ECR-gap threshold, points, percentage, or dispersion score is used.
    """
    position, candidate_ecr, roster_ecr = candidate.get("position"), candidate.get("ros_ecr"), roster.get("ros_ecr")
    view = {"contract_id": ROS_MATERIALITY_CONTRACT_ID, "position": position, "candidate": candidate_name, "roster": roster_name,
            "candidate_ecr": candidate_ecr, "roster_ecr": roster_ecr, "candidate_range": _span(candidate), "roster_range": _span(roster),
            "candidate_sd": candidate.get("expert_rank_sd"), "roster_sd": roster.get("expert_rank_sd"),
            "rule": "CLEAR_EDGE only when the candidate's worst published expert rank is better than the roster player's best (lower is better)."}

    def result(state, separation, evidence_state, effect, reason, summary=None):
        return {**view, "state": state, "label": MATERIALITY_LABELS[state], "separation": separation, "evidence_state": evidence_state,
                "decision_effect": effect, "reason": reason, "summary": summary or reason}

    if position != roster.get("position"):
        return result("NOT_COMPARABLE", "NOT_APPLICABLE", "NOT_APPLICABLE", "NOT_APPLICABLE",
                      f"Rest-of-season ranks are positional; a {position} rank is never compared with a {roster.get('position')} rank.")
    for name, value in ((candidate_name, candidate), (roster_name, roster)):
        if value.get("evidence_state") != "RANKED":
            state_text = str(value.get("evidence_state") or "UNAVAILABLE").replace("_", " ").lower()
            return result("UNVERIFIED", "UNVERIFIED", "ROS_UNVERIFIED", "DOES_NOT_SUPPORT_RELEASE",
                          f"{name} has no fresh rest-of-season rank ({state_text}), so a rest-of-season edge cannot be verified.")
    if candidate_ecr == roster_ecr:
        return result("TIED", "UNVERIFIED" if not (_span(candidate) and _span(roster)) else "OVERLAPPING", "AVAILABLE", "DOES_NOT_SUPPORT_RELEASE",
                      f"Rest-of-season consensus does not separate them (both {position} ROS ECR {candidate_ecr:.1f}).")
    ahead, behind = (candidate_name, roster_name) if candidate_ecr < roster_ecr else (roster_name, candidate_name)
    order = f"{ahead} ranks ahead of {behind} for the rest of the season ({position} ROS ECR {min(candidate_ecr, roster_ecr):.1f} vs {max(candidate_ecr, roster_ecr):.1f}; lower is better)"
    missing = [name for name, value in ((candidate_name, candidate), (roster_name, roster)) if value.get("range_state") != "VALID"]
    if missing:
        invalid = any(value.get("range_state") == "INVALID" for value in (candidate, roster))
        evidence = "RANGE_INVALID" if invalid else "RANGE_MISSING"
        problem = "failed integrity checks" if invalid else "are unavailable"
        if candidate_ecr > roster_ecr:
            return result("ROSTER_BETTER", "UNVERIFIED", evidence, "KEEP_ROSTER_PLAYER", f"{order}.")
        return result("UNVERIFIED", "UNVERIFIED", evidence, "DOES_NOT_SUPPORT_RELEASE",
                      f"{order}, but the expert ranges for {' and '.join(missing)} {problem}, so consensus separation cannot be verified.")
    if candidate_ecr > roster_ecr:
        apart = roster["expert_worst_rank"] < candidate["expert_best_rank"]
        return result("ROSTER_BETTER", "NON_OVERLAPPING" if apart else "OVERLAPPING", "AVAILABLE", "KEEP_ROSTER_PLAYER",
                      f"{order}" + (f", and their expert ranges do not overlap ({roster_name} {_span(roster)} vs {candidate_name} {_span(candidate)})." if apart else "."))
    if candidate["expert_worst_rank"] < roster["expert_best_rank"]:
        return result("CLEAR_EDGE", "NON_OVERLAPPING", "AVAILABLE", "SUPPORTS_RELEASE",
                      f"Clear rest-of-season edge: every published expert rank for {candidate_name} ({_span(candidate)}) is better than every published "
                      f"expert rank for {roster_name} ({_span(roster)}); {position} ROS ECR {candidate_ecr:.1f} vs {roster_ecr:.1f}.",
                      f"Expert ranges do not overlap ({candidate_name} {_span(candidate)} vs {roster_name} {_span(roster)}).")
    return result("CLOSE_CALL", "OVERLAPPING", "AVAILABLE", "DOES_NOT_SUPPORT_RELEASE",
                  f"{order}, but their expert ranges overlap ({candidate_name} {_span(candidate)} vs {roster_name} {_span(roster)}), so the edge is a close call.",
                  f"Expert ranges overlap ({candidate_name} {_span(candidate)} vs {roster_name} {_span(roster)}), so the rest-of-season edge is a close call, not a clear upgrade.")


def _pool_entry(model: Mapping[str, Any]) -> dict[str, Any]:
    return {**model["ros_value"], "player": model["name"], "team": model["context"]["team"]}


def _replacement_pools(candidate_models: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per-position replacement population, grouped and sorted once: verified available players with a fresh ROS rank, a valid expert range, and a supported add."""
    pools = {}
    for position in POSITIONS:
        at = [model for model in candidate_models if model["position"] == position]
        ranked = [model for model in at if model["ros_value"]["evidence_state"] == "RANKED"]
        capable = [model for model in ranked if model["ros_value"]["range_state"] == "VALID"]
        actionable = [model for model in ranked if model["depth_addable"]]
        comparison = sorted((model for model in capable if model["depth_addable"]), key=lambda model: (model["ros_value"]["ros_ecr"], model["name"], model["id"]))
        pools[position] = {"position": position, "comparison": [_pool_entry(model) for model in comparison],
                           "counts": {"available": len(at), "ros_ranked": len(ranked), "ros_unranked": len(at) - len(ranked), "materiality_capable": len(capable),
                                      "actionable": len(actionable), "comparison": len(comparison)}}
    return pools


def _option_text(entry: Mapping[str, Any]) -> str:
    return f"{entry['player']} ({entry['position']} ROS ECR {entry['ros_ecr']:.1f}, experts {_span(entry)})"


def _possessive(name: Any) -> str:
    return f"{name}'" if str(name).endswith("s") else f"{name}'s"


def _names(names: Sequence[Any]) -> str:
    names = [str(name) for name in names]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def replacement_context(value: Mapping[str, Any], name: Any, pool: Mapping[str, Any] | None, *, exclude_ids: Sequence[Any] = ()) -> dict[str, Any]:
    """waiver.replacement_context.v1: how replaceable one player's rest-of-season tier is from the verified available pool at his position.

    Positional only, built from the W2 universe and W3 evidence; it never yields points, a value score, or a FAAB amount.
    """
    position = value.get("position")
    plural = POSITION_PLURALS.get(position, f"{position}s")
    base = {"contract_id": REPLACEMENT_CONTEXT_CONTRACT_ID, "player": name, "player_id": value.get("player_id"), "position": position,
            "counts": dict((pool or {}).get("counts") or {}), "rule": REPLACEMENT_RULE, "comparable_count": None, "clearly_ahead_count": None,
            "population": None, "nearest": []}

    def unverified(reason):
        return {**base, "state": "UNVERIFIED", "label": REPLACEMENT_LABELS["UNVERIFIED"], "reason": reason}

    if value.get("evidence_state") != "RANKED":
        return unverified(f"{name} has no fresh rest-of-season rank, so replaceability cannot be judged.")
    if value.get("range_state") != "VALID":
        return unverified(f"{_possessive(name)} rest-of-season expert range is unavailable or failed integrity checks, so replaceability cannot be judged.")
    subject, skipped = str(value.get("player_id")), {str(player_id) for player_id in exclude_ids}
    comparison = (pool or {}).get("comparison") or []
    recommended = [entry["player"] for entry in [*((pool or {}).get("recommended_adds") or []), *(entry for entry in comparison if str(entry["player_id"]) in skipped)]
                   if str(entry["player_id"]) != subject]
    note = f" Excludes {_names(recommended)}, already recommended to add." if recommended else ""
    options = [entry for entry in comparison if str(entry["player_id"]) not in skipped | {subject}]
    if not options:
        return unverified(f"No healthy, addable available {position} has a fresh rest-of-season rank with a valid expert range, so replaceability cannot be judged.{note}")
    reach = [entry for entry in options if entry["expert_best_rank"] <= value["expert_worst_rank"]]
    ahead = [entry for entry in reach if entry["expert_worst_rank"] < value["expert_best_rank"]]
    band, owner = _span(value), _possessive(name)
    if len(reach) >= 2:
        state = "STRONG"
        named = f" of them, {_names([entry['player'] for entry in ahead])}," if 0 < len(ahead) <= 3 else " of them"
        reason = (f"{len(reach)} healthy available {plural} have fresh rest-of-season expert ranges reaching {owner} ({band})"
                  + (f"; {len(ahead)}{named} {'is' if len(ahead) == 1 else 'are'} clearly ahead" if ahead else "") + f".{note}")
    elif reach:
        state = "LIMITED"
        reason = f"Only {_option_text(reach[0])} reaches {owner} rest-of-season expert range ({band})" + (" and is clearly ahead." if ahead else ".") + note
    else:
        state = "SCARCE"
        reason = f"No healthy available {position} reaches {owner} rest-of-season expert range ({band}); the best available is {_option_text(options[0])}.{note}"
    return {**base, "state": state, "label": REPLACEMENT_LABELS[state], "comparable_count": len(reach), "clearly_ahead_count": len(ahead),
            "population": len(options), "nearest": [dict(entry) for entry in (reach or options)[:3]], "reason": reason}


def player_value_context(decision: Mapping[str, Any] | None, ros_value: Mapping[str, Any], name: Any, *, rostered: bool) -> dict[str, Any]:
    """Lookup view for one player: ROS materiality against the natural comparison and replacement context, from the decision's stored pools.

    A rostered player is compared with the best verified available player at his position; an available player is compared with
    your weakest rest-of-season-ranked active player at that position.
    """
    position = ros_value.get("position")
    pool = (((decision or {}).get("replacement") or {}).get("positions") or {}).get(position)
    if not pool:
        reason = "Rest-of-season materiality and replacement context were not evaluated for this position."
        return {"materiality": {"state": "NOT_APPLICABLE", "label": MATERIALITY_LABELS["NOT_APPLICABLE"], "reason": reason},
                "replacement": {"state": "UNVERIFIED", "label": REPLACEMENT_LABELS["UNVERIFIED"], "reason": reason, "nearest": []}}
    context = replacement_context(ros_value, name, pool)
    verified = next((move for move in (decision or {}).get("moves") or [] if (move.get("drop") or {}).get("player_id") == ros_value.get("player_id")), None)
    if rostered and verified and verified["drop"].get("basis") == "cross_position":
        # Released for a player at a different position: positional ranks are not compared, so no materiality applies to him.
        add = verified.get("add") or {}
        reason = (f"Verified release for ADD {add.get('player')} ({add.get('position')}), a different position: the release rests on {position} surplus and "
                  f"waiver replacement depth, never on a cross-position rank comparison.")
        return {"materiality": {"state": "NOT_APPLICABLE", "label": "CROSS-POSITION RELEASE", "reason": reason}, "replacement": context}
    if rostered and verified and verified["drop"].get("basis") == "low_week_cost":
        add = verified.get("add") or {}
        return {"materiality": {"state": "NOT_APPLICABLE", "label": "LOW-COST RELEASE",
                                "reason": f"Verified release for ADD {add.get('player')}: {verified['drop']['reason']}"}, "replacement": context}
    if rostered and verified:
        # He is already the verified drop of a priority move: the materiality that matters is against the player replacing him.
        return {"materiality": verified["drop"]["materiality"], "replacement": context}
    if rostered:
        best = next((entry for entry in pool["comparison"] if str(entry["player_id"]) != str(ros_value.get("player_id"))), None)
        materiality = (ros_materiality(best, ros_value, candidate_name=best["player"], roster_name=name) if best else
                       {"state": "NOT_APPLICABLE", "label": MATERIALITY_LABELS["NOT_APPLICABLE"],
                        "reason": f"No healthy available {position} has a fresh rest-of-season rank with a valid expert range to compare."})
    else:
        reference = pool.get("reference")
        materiality = (ros_materiality(ros_value, reference["ros_value"], candidate_name=name, roster_name=reference["player"]) if reference else
                       {"state": "NOT_APPLICABLE", "label": MATERIALITY_LABELS["NOT_APPLICABLE"],
                        "reason": f"You have no active {position} with a fresh rest-of-season rank to compare with."})
    return {"materiality": materiality, "replacement": context}


def _player_view(model: Mapping[str, Any] | None, *, include_ros: bool = False) -> dict[str, Any] | None:
    if not model:
        return None
    view = {"player_id": model["id"], "player": model["name"], "position": model["position"], "team": model["context"]["team"],
            "rank": dict(model["week_rank"]), "health_state": model["health_state"], "lock_state": model["context"]["lock_state"],
            "opponent": model["context"]["opponent"], "venue": model["context"]["venue"], "kickoff_display": model["context"]["kickoff_display"],
            "on_bye": model["context"]["on_bye"]}
    if include_ros:
        view["ros_rank"] = dict(model["ros_rank"])
        view["ros_value"] = dict(model["ros_value"])
    return view


def build_waiver_roster_decision(*, roster: Sequence[Mapping[str, Any]] | None, candidates: Sequence[Mapping[str, Any]] | None,
                                 rankings: Mapping[str, Any] | None, league_settings: Mapping[str, Any] | None, season: Any, week: Any,
                                 schedule_rows: Sequence[Mapping[str, Any]] | None = None, bye_rows: Sequence[Mapping[str, Any]] | None = None,
                                 now: Any = None, mode: str = "LIVE", pool_allowed: bool = False, pool_blockers: Sequence[str] = (),
                                 owned_player_ids: Sequence[Any] | None = None, roster_capacity: Any = None,
                                 empty_required_slots: Sequence[str] | None = None, faab_balance: Mapping[str, Any] | None = None,
                                 schedule_max_age_seconds: Any = None, team_needs: Mapping[str, Any] | None = None,
                                 final_week: Any = None, candidate_evidence_reader: Any = None) -> dict[str, Any]:
    """Return the waiver.roster_decision.v1 contract: verdict, priority moves, and per-position outcomes.

    final_week is the league's final fantasy week when verified (else None); it only lets a bench player on a final-week bye count as a
    low-cost release. candidate_evidence_reader(player_ids) returns stored usage/points-allowed evidence (read_position_evidence shape) for the
    PRELIMINARY near-tie candidate lean (waiver.candidate_comparison.provisional.v1); None or a failed read makes those families sit out.

    team_needs is the page's shared team-needs result; it must match the contract recomputed from the active roster, otherwise
    positional need and surplus are CONTRADICTORY and no cross-position release is made.
    """
    settings = dict(league_settings or {})
    horizons = dict((rankings or {}).get("horizons") or {})
    this_week_data = dict(horizons.get("this_week") or {})
    ros_data = dict(horizons.get("rest_of_season") or {})
    full_ppr = settings.get("full_ppr") is True
    ranks_usable = full_ppr and this_week_data.get("state") == "AVAILABLE" and bool(this_week_data.get("ranks"))
    week_summary = ranking_horizon_summary(rankings, "this_week", full_ppr=full_ppr)
    not_yet_published = full_ppr and not ranks_usable and week_summary["blocker"] == CURRENT_WEEK_NOT_YET_PUBLISHED
    ros_summary = ranking_horizon_summary(rankings, "rest_of_season", full_ppr=full_ppr)
    ros_available = ros_summary["state"] == "AVAILABLE"
    balance = dict(faab_balance or {})
    result = {
        "contract_id": CONTRACT_ID, "season": season, "week": week, "decision_effect": "RECOMMENDATION_ONLY", "submits_transactions": False,
        "final_week": final_week if isinstance(final_week, int) and not isinstance(final_week, bool) else None,
        "moves": [], "positions": {}, "hold_positions": [], "insufficient_positions": [], "lineup_notes": [], "health_watch": [], "blockers": [],
        "evidence": {"source": CONSENSUS_SOURCE, "week": week, "this_week_state": "AVAILABLE" if ranks_usable else "UNAVAILABLE",
                     "this_week_blocker": None if ranks_usable else week_summary["blocker"], "this_week_reason": week_summary["reason"],
                     "rest_of_season_state": ros_summary["state"], "scoring": "PPR consensus; league Full PPR" if full_ppr else "League scoring not verified as Full PPR"},
        "rest_of_season": {"state": ros_summary["state"], "label": None if ros_available else ROS_UNAVAILABLE_LABEL,
                           "reason": (f"{ros_summary['reason']} It is used for bench depth and drop safety, never for current-week ordering."
                                      if ros_available else f"{ros_summary['reason']} Rest-of-season value and drop safety are not evaluated."),
                           **{key: ros_summary[key] for key in ("source", "source_date", "age_seconds", "max_age_seconds", "freshness_state", "retrieved_at", "blocker")}},
        "ros_value": {"contract_id": ROS_VALUE_CONTRACT_ID, "summary": {key: value for key, value in ros_summary.items() if key != "identity_failures"},
                      "roster": {}, "candidates": {}, "drop_status": {}, "no_same_position_upgrade": [], "protected": {}, "coverage": {}},
        "replacement": {"contract_id": REPLACEMENT_CONTEXT_CONTRACT_ID, "rule": REPLACEMENT_RULE, "positions": {}, "players": {}},
        "depth_notes": [],
        "team_needs": {"state": "UNAVAILABLE", "positions": {}, "source": "shared team-needs contract",
                       "reason": "Team needs were not evaluated because the roster comparison did not run."},
        "drop_candidates": {"contract_id": DROP_CANDIDATES_CONTRACT_ID, "state": "UNAVAILABLE", "players": [], "rule": None},
        "insurance": {"contract_id": INSURANCE_CONTRACT_ID, "state": "UNAVAILABLE", "items": [], "rule": INSURANCE_RULE,
                      "reason": "Insurance was not evaluated because the roster comparison did not run."},
        "protect": [], "kickoffs": {}, "watchlist": {"protect": [], "locked": [], "monitor": []},
        "rank_validity": _rank_validity(week_summary, week),
        "faab": {"state": balance.get("state") or "UNAVAILABLE", "remaining": balance.get("remaining") if balance.get("state") == "AVAILABLE" else None,
                 "budget": balance.get("budget") if balance.get("state") == "AVAILABLE" else None, "disclosure": FAAB_DISCLOSURE},
        "move_checker_focus": None,
    }

    roster = [dict(player) for player in (roster or []) if isinstance(player, Mapping)]
    blockers = []
    if not pool_allowed:
        blockers.extend(pool_blockers or ["WAIVER_OWNERSHIP_OR_ELIGIBILITY_UNVERIFIED"])
    if settings.get("state") != "AVAILABLE":
        blockers.append(settings.get("blocker") or "LEAGUE_SETTINGS_UNAVAILABLE")
    if not roster:
        blockers.append("WAIVER_OWNER_ROSTER_UNAVAILABLE")
    elif any(not str(player.get("player_id") or "").strip() or normalize_position(player.get("position")) not in POSITIONS for player in roster):
        blockers.append("WAIVER_ROSTER_IDENTITY_UNVERIFIED")
    if blockers:
        result["blockers"] = list(dict.fromkeys(blockers))
        for position in POSITIONS:
            result["positions"][position] = _position_summary(position, "BLOCKED", "Withheld: a hard safety check failed.")
        return _finish(result, "BLOCKED", global_reasons=["A hard safety contract failed: " + ", ".join(result["blockers"]) + "."])

    if not _valid_week(season, week):
        result["blockers"] = ["CURRENT_WEEK_UNVERIFIED"]
        for position in POSITIONS:
            result["positions"][position] = _position_summary(position, "INSUFFICIENT_EVIDENCE", "The current NFL week is not verified, so bye, lock, and current-week ranks cannot be checked.")
        result["insufficient_positions"] = list(POSITIONS)
        return _finish(result, "INSUFFICIENT_EVIDENCE", global_reasons=["The current NFL week is not verified."])

    context = dict(season=season, week=week, bye_rows=bye_rows, schedule_rows=schedule_rows, now=now, mode=mode, schedule_max_age_seconds=schedule_max_age_seconds)
    ros = {"summary": ros_summary, "rankings": rankings, "data": ros_data, "available": ros_available}
    models = [_roster_model(player, ranks_usable, this_week_data, ros, context) for player in roster]
    roster_ids = {model["id"] for model in models}
    active = [model for model in models if not model["reserve"] and not model["taxi"]]
    if any(model["is_starter"] is None for model in active):
        result["blockers"] = ["CURRENT_LINEUP_UNVERIFIED"]
        for position in POSITIONS:
            result["positions"][position] = _position_summary(position, "INSUFFICIENT_EVIDENCE", "Your current Sleeper lineup could not be verified.")
        result["insufficient_positions"] = list(POSITIONS)
        return _finish(result, "INSUFFICIENT_EVIDENCE", global_reasons=["Your current Sleeper lineup could not be verified."])
    team_need_view = _team_needs_view(team_needs, active, settings)
    result["team_needs"] = team_need_view

    owned = {str(value) for value in (owned_player_ids or [])} | roster_ids
    candidate_models = []
    seen = set()
    for raw in candidates or []:
        model = _candidate_model(raw, owned, ranks_usable, this_week_data, ros, context)
        if model and model["id"] not in seen:
            seen.add(model["id"])
            candidate_models.append(model)

    starting_slots = {normalize_position(key): int(value or 0) for key, value in (settings.get("starter_slots") or {}).items()}
    flex_positions = {normalize_position(value) for value in settings.get("flex_eligible_positions") or []}
    evaluated_positions = [position for position in POSITIONS if starting_slots.get(position, 0) > 0 or position in flex_positions]
    global_reasons = []
    if not full_ppr:
        global_reasons.append("League reception scoring is not verified as Full PPR, so PPR consensus ranks cannot be applied.")
    elif not_yet_published:
        global_reasons.append(week_summary["reason"])
    elif not ranks_usable:
        global_reasons.append("No fresh current-week consensus ranks are available.")
    unranked_reason = f"Week {week} consensus ranks are not published yet." if not_yet_published else None

    needs, lineup_gaps = _slot_needs(settings, active, empty_required_slots)
    bench = [model for model in active if model["is_starter"] is False]
    protected = set()
    protections = {}
    covering = []
    covers = {}  # occupant id -> the bench player the engine verified to cover his slot (used for a final-week starter release's lineup line)
    for need in sorted(needs, key=lambda item: (len(item["coverage_positions"]) > 1, item["index"])):
        cover, leaders = _coverage(need, bench, protected)
        if leaders:
            occupant_name = (need.get("occupant") or {}).get("name")
            trigger = "verified bye" if need["trigger"] == "BYE" else "empty slot" if need["trigger"] == "EMPTY_SLOT" else "injury"
            for leader in leaders:
                protected.add(leader["id"])
                protections[leader["id"]] = (f"Can cover the {need['slot']} slot this week" + (f" for {occupant_name}" if occupant_name else "")
                                             + f" ({trigger}); consensus ranks are positional, so no cross-position best backup is named.")
            need["coverage"] = leaders
            options = "; ".join(f"{leader['name']} ({leader['position']}" + (", Questionable" if leader["health_state"] == "QUESTIONABLE" else "") + ")" for leader in leaders)
            result["lineup_notes"].append({"slot": need["slot"], "player": None, "player_id": None, "replaces": occupant_name, "trigger": need["trigger"], "health_state": None,
                                           "options": [{"player": leader["name"], "player_id": leader["id"], "position": leader["position"], "health_state": leader["health_state"]}
                                                       for leader in leaders],
                                           "note": f"{need['slot']} has verified internal coverage" + (f" for {occupant_name}" if occupant_name else "")
                                                   + f" from {'/'.join(leader['position'] for leader in leaders)} bench options: {options}. Consensus ranks are positional, "
                                                   "so no cross-position best is named; choose who starts. No waiver move is needed."})
        if cover:
            protected.add(cover["id"])
            protections[cover["id"]] = (f"Covers the {need['slot']} slot this week" + (f" for {need['occupant']['name']}" if need.get("occupant") else "")
                                        + f" ({'verified bye' if need['trigger'] == 'BYE' else 'empty slot' if need['trigger'] == 'EMPTY_SLOT' else 'injury'}).")
            need["coverage"] = cover
            covering.append({**cover, "lineup_slot": need["slot"], "covering_for": (need.get("occupant") or {}).get("name")})
            if need.get("occupant"):
                covers[need["occupant"]["id"]] = {"player": cover["name"], "player_id": cover["id"], "slot": need["slot"]}
            result["lineup_notes"].append({"slot": need["slot"], "player": cover["name"], "player_id": cover["id"], "replaces": (need.get("occupant") or {}).get("name"),
                                           "trigger": need["trigger"], "health_state": cover["health_state"],
                                           "note": f"Start {cover['name']} in the {need['slot']} slot" + (f" for {need['occupant']['name']}" if need.get("occupant") else "")
                                                   + (" (Questionable)" if cover["health_state"] == "QUESTIONABLE" else "") + "; no waiver move is needed."})
    protections.update(_health_risk_protections(active, bench, protections, result["health_watch"]))
    for model in active:
        if model["context"]["lock_state"] == "LOCKED":
            protections.setdefault(model["id"], "His game has already kicked off this week, so his roster spot is locked.")

    evidence_cache = {}
    # Every candidate the near-tie lean could compare (QB/RB/WR/TE with a this-week rank): their stored evidence is read in ONE call per
    # request (one connection; points allowed read once), on first use; a failure is recorded once and every pair's observed families sit out.
    lean_ids = sorted({str(model["id"]) for model in candidate_models if lean_position(model["position"]) and _ranked(model["week_rank"])})

    def read_evidence(player_ids):
        """Stored evidence for the near-tie lean, read at most once per request; a missing reader or failed read leaves the observed families out."""
        if "evidence" not in evidence_cache:
            if candidate_evidence_reader is None:
                evidence_cache["evidence"] = None
            else:
                ids = sorted(set(lean_ids) | {str(value) for value in player_ids})
                try:
                    evidence_cache["evidence"] = candidate_evidence_reader(ids)
                except Exception:  # noqa: BLE001 - a failed read never blocks the decision; the families sit out
                    LOGGER.exception("Waiver candidate comparison evidence read failed; observed families sit out")
                    evidence_cache["evidence"] = {"state": "UNAVAILABLE", "reason": "The stored usage evidence read failed.", "players": {},
                                                  "allowed": {"state": "UNAVAILABLE"}}
        return evidence_cache["evidence"]

    intents = []
    used_adds = set()
    need_occupants = {need["occupant"]["id"] for need in needs if need.get("occupant")}
    position_status = {}
    for need in needs:
        if need.get("coverage"):
            continue
        intent = _candidate_lean(_must_fill_intent(need, candidate_models, used_adds), read_evidence)
        intents.append(intent)
        if intent.get("add"):
            used_adds.add(intent["add"]["id"])
        for position in need["positions"]:
            position_status.setdefault(position, ("MUST_FILL", f"The {need['slot']} slot needs a starter this week: {_trigger_text(need)}."))

    for position in evaluated_positions:
        if position in position_status:
            continue
        status, reason, intent, disclosure = _current_week_position(position, active, candidate_models, used_adds, need_occupants, ranks_usable, global_reasons, lineup_gaps, covering,
                                                                    unranked_reason=unranked_reason)
        if intent:
            leader = intent.get("add")
            intent = _candidate_lean(intent, read_evidence)
            intents.append(intent)
            if intent.get("add"):
                used_adds.add(intent["add"]["id"])
            if leader and intent.get("add") and intent["add"]["id"] != leader["id"]:
                # The PRELIMINARY lean changed the add: the position summary names the lean's pick and keeps the consensus fact.
                pick, over = intent["add"], intent.get("over") or {}
                reason = (f"{pick['name']} also ranks ahead of {over.get('name')} this week and is preferred over {leader['name']} (the better "
                          f"consensus rank this week) by the PRELIMINARY near-tie lean.")
                disclosure = {**disclosure, "best_candidate": _player_view(pick)}
        position_status[position] = (status, reason)
        result["positions"][position] = _position_summary(position, status, reason, **disclosure)

    # waiver.final_week_drop.v1: rest-of-season depth moves have no later week to pay off in the league's final fantasy week.
    if ros_available and not _is_final_week({"week": week, "final_week": result["final_week"]}):
        for position in evaluated_positions:
            intent = _depth_intent(position, active, candidate_models, used_adds, protections)
            if intent:
                intents.append(intent)
                used_adds.add(intent["add"]["id"])

    open_spots = max(0, int(roster_capacity) - len(active)) if isinstance(roster_capacity, int) and not isinstance(roster_capacity, bool) else 0
    sequence = [str(slot).upper() for slot in settings.get("starter_slot_sequence") or []]
    drop_context = {"active": active, "protections": protections, "covers": covers, "used_drops": set(), "added": [], "ros": ros_summary, "needs": team_need_view,
                    "week": week, "final_week": final_week if isinstance(final_week, int) and not isinstance(final_week, bool) else None,
                    "slot_positions": [SLOT_POSITIONS[slot] for slot in sequence if slot in SLOT_POSITIONS], "pools": _replacement_pools(candidate_models)}
    moves = []
    for intent in sorted(intents, key=lambda item: (URGENCY_ORDER[item["urgency"]], KIND_ORDER[item["kind"]], POSITIONS.index(item["position"]) if item["position"] in POSITIONS else 9)):
        move = _resolve(intent, drop_context, open_spots)
        if move is None:
            continue
        if move["kind"] == "DEPTH_UPGRADE" and move["decision"] == "MONITOR" and move.get("drop_blocker") in MATERIALITY_BLOCKERS:
            result["depth_notes"].append(_depth_note(move))
            continue
        if move["decision"] == "ADD":
            open_spots -= 1
        add_model = move.pop("_add_model")
        if move["decision"] in ("ADD", "ADD_DROP"):
            drop_context["added"].append(add_model)
        if move.get("drop"):
            drop_context["used_drops"].add(move["drop"]["player_id"])
        moves.append(move)
    for priority, move in enumerate(moves, 1):
        move["priority"] = priority
    result["moves"] = moves
    result["ros_value"].update(_ros_value_block(models, candidate_models, moves, drop_context))
    result["replacement"] = _replacement_block(drop_context)
    result["drop_candidates"] = _drop_candidates_block(active, moves, drop_context, result["replacement"], drop_status=result["ros_value"]["drop_status"],
                                                       value_holds=result["ros_value"]["no_same_position_upgrade"])
    result["insurance"] = _insurance_block(active, candidate_models, moves, drop_context, result["drop_candidates"], open_spots)
    result["protect"] = [{"player_id": model["id"], "player": model["name"], "position": model["position"], "reason": protections[model["id"]]}
                         for model in active if model["id"] in protections]
    result["watchlist"] = _watchlist(result, models, active, moves)
    result["kickoffs"] = {model["id"]: {"player": model["name"], "kickoff_utc": model["context"].get("kickoff_utc"),
                                        "kickoff_display": model["context"].get("kickoff_display"), "lock_state": model["context"].get("lock_state")}
                          for model in [*active, *candidate_models]}

    for position in evaluated_positions:
        if position not in result["positions"]:
            status, reason = position_status.get(position, ("INSUFFICIENT_EVIDENCE", "No supported comparison was completed."))
            result["positions"][position] = _position_summary(position, status, reason)
    for position in POSITIONS:
        if position not in evaluated_positions:
            result["positions"][position] = _position_summary(position, "NOT_APPLICABLE", "This league has no starting slot for this position.")
    result["hold_positions"] = [position for position in POSITIONS if result["positions"][position]["status"] in ("HOLD", "LOCKED")]
    result["insufficient_positions"] = [position for position in POSITIONS if result["positions"][position]["status"] == "INSUFFICIENT_EVIDENCE"]
    focus = next((move for move in moves if move.get("over") or move.get("drop") or move.get("slot_player")), None)
    if focus:
        player = focus.get("over") or focus.get("slot_player") or focus.get("drop")
        result["move_checker_focus"] = {"player_id": player["player_id"], "player": player["player"], "position": player["position"], "move_priority": focus["priority"]}
    if result["insufficient_positions"] and not global_reasons:
        global_reasons.append("Comparisons could not be completed for: " + ", ".join(result["insufficient_positions"]) + ".")
    verdict = _verdict_state(moves, result["insufficient_positions"])
    return _finish(result, verdict, global_reasons=global_reasons)


def _ros_views(ros, player_id, position, context):
    value = ros_player_value(ros["summary"], ros["rankings"], player_id, position, season=context["season"])
    rank = (consensus_rank(ros["data"], player_id, position=position, horizon="rest_of_season", season=context["season"], week=context["week"])
            if ros["available"] and value["evidence_state"] == "RANKED" else {**UNRANKED, "horizon": "rest_of_season"})
    return value, rank


def _roster_model(player, ranks_usable, this_week_data, ros, context):
    position = normalize_position(player.get("position"))
    player_id = str(player.get("player_id") or "")
    week_rank = consensus_rank(this_week_data, player_id, position=position, horizon="this_week", season=context["season"], week=context["week"]) if ranks_usable else dict(UNRANKED)
    ros_value, ros_rank = _ros_views(ros, player_id, position, context)
    health = player.get("health_state")
    return {"id": player_id, "name": player.get("player") or player_id, "position": position, "is_starter": player.get("is_starter"),
            "lineup_index": player.get("lineup_index"), "lineup_slot": player.get("lineup_slot"), "reserve": player.get("reserve") is True,
            "taxi": player.get("taxi") is True, "health_state": health, "health_fresh": player.get("health_freshness_state") == "FRESH",
            "health_as_of": (player.get("health_fetched_at") or player.get("injury_updated_at") or player.get("health_updated_at")
                             or player.get("last_health_update")), "week_rank": week_rank, "ros_rank": ros_rank, "ros_value": ros_value, "context": week_context(player.get("team"), **context)}


def _candidate_model(raw, owned, ranks_usable, this_week_data, ros, context):
    raw = dict(raw or {})
    player_id = str(raw.get("player_id") or "").strip()
    position = normalize_position(raw.get("position"))
    if not player_id or player_id in owned or position not in POSITIONS:
        return None
    if raw.get("identity_state") != "RESOLVED" or raw.get("ownership_state") != "VERIFIED" or raw.get("eligibility_state") != "VERIFIED":
        return None
    health = raw.get("health_state")
    if raw.get("health_freshness_state") != "FRESH" or raw.get("health_source") != "Sleeper API" or health not in COVERAGE_HEALTH:
        return None
    ctx = week_context(raw.get("team"), **context)
    week_rank = consensus_rank(this_week_data, player_id, position=position, horizon="this_week", season=context["season"], week=context["week"]) if ranks_usable else dict(UNRANKED)
    ros_value, ros_rank = _ros_views(ros, player_id, position, context)
    playable = ctx["lock_state"] == "OPEN" and ctx["bye_verified"] and not ctx["on_bye"]
    return {"id": player_id, "name": raw.get("player") or player_id, "position": position, "health_state": health, "monitor_only": health == "QUESTIONABLE",
            "current_week_actionable": health == "HEALTHY" and playable, "questionable_playable": health == "QUESTIONABLE" and playable,
            "depth_addable": health == "HEALTHY" and ctx["lock_state"] in DROPPABLE_LOCK_STATES, "week_rank": week_rank, "ros_rank": ros_rank,
            "ros_value": ros_value, "context": ctx}


def _team_needs_view(supplied, active, settings):
    """The shared team-needs contract for the active roster. A page copy that disagrees with it is CONTRADICTORY and authorizes no release."""
    computed = team_needs_contract([{"position": model["position"]} for model in active], settings)
    available = bool(computed) and all(item.get("state") == "AVAILABLE" for item in computed.values())
    view = {"state": "AVAILABLE" if available else "UNAVAILABLE", "positions": computed, "source": "shared team-needs contract",
            "reason": None if available else "League roster settings are not verified, so positional depth targets are unavailable."}
    if isinstance(supplied, Mapping) and supplied:
        keys = ("state", "rostered_or_eligible", "depth_target", "required_slots")
        mismatched = [position for position, item in computed.items()
                      if tuple((supplied.get(position) or {}).get(key) for key in keys) != tuple(item.get(key) for key in keys)]
        if mismatched:
            view.update(state="CONTRADICTORY", reason=(f"The page's team-needs result disagrees with your active roster at {', '.join(mismatched)}, "
                                                       "so positional need and surplus are not used."))
    return view


def _slot_needs(settings, active, empty_required_slots):
    sequence = [str(slot).upper() for slot in settings.get("starter_slot_sequence") or []]
    occupants = {model["lineup_index"]: model for model in active if model["is_starter"] is True and isinstance(model["lineup_index"], int)}
    reported_empty = [normalize_position(slot) for slot in empty_required_slots] if isinstance(empty_required_slots, (list, tuple)) else None
    needs, gaps = [], []
    for index, slot in enumerate(sequence):
        positions = SLOT_POSITIONS.get(slot)
        if not positions:
            continue
        occupant = occupants.get(index)
        if occupant is None:
            if reported_empty is not None and normalize_position(slot) in reported_empty:
                needs.append({"index": index, "slot": slot, "positions": positions, "coverage_positions": positions, "trigger": "EMPTY_SLOT", "occupant": None})
            else:
                gaps.append({"index": index, "slot": slot, "positions": positions})
            continue
        if occupant["context"]["lock_state"] == "LOCKED":
            continue
        if occupant["context"]["on_bye"]:
            needs.append({"index": index, "slot": slot, "positions": (occupant["position"],), "coverage_positions": positions, "trigger": "BYE", "occupant": occupant})
        elif occupant["health_fresh"] and occupant["health_state"] in UNUSABLE_HEALTH:
            needs.append({"index": index, "slot": slot, "positions": (occupant["position"],), "coverage_positions": positions, "trigger": "UNUSABLE_HEALTH", "occupant": occupant})
    return needs, gaps


def _can_cover(model):
    ctx = model["context"]
    return ctx["bye_verified"] and not ctx["on_bye"] and ctx["lock_state"] == "OPEN" and model["health_fresh"] and model["health_state"] in COVERAGE_HEALTH


def _coverage(need, bench, protected):
    """Bench coverage for one slot need, as (single cover, per-position leaders).

    Consensus ranks are positional, so options are ranked only within one position: a like-for-like option at the occupant's
    position first, otherwise the only eligible position. When several other positions could cover a multi-position slot, no
    cross-position best is named and the best option at each position is returned instead.
    """
    options = [model for model in bench if model["id"] not in protected and model["position"] in need["coverage_positions"] and _can_cover(model)]
    if not options:
        return None, []

    def key(model):
        return model["health_state"] != "HEALTHY", _rank_key(model["week_rank"]), model["name"], model["id"]

    occupant = need.get("occupant")
    same = [model for model in options if occupant is not None and model["position"] == occupant["position"]]
    single = same or (options if len({model["position"] for model in options}) == 1 else [])
    if single:
        return min(single, key=key), []
    return None, [min(group, key=key) for position in need["coverage_positions"] if (group := [model for model in options if model["position"] == position])]


def _trigger_text(need):
    occupant = need.get("occupant")
    if need["trigger"] == "BYE":
        return f"{occupant['name']} is on a verified bye"
    if need["trigger"] == "UNUSABLE_HEALTH":
        return f"{occupant['name']} is listed {occupant['health_state']}"
    return "the required slot is empty in your Sleeper lineup"


def _must_fill_intent(need, candidate_models, used_adds):
    intent = {"kind": "MUST_FILL", "urgency": "REQUIRED", "slot": need["slot"], "trigger": need["trigger"], "trigger_text": _trigger_text(need),
              "slot_player": need.get("occupant"), "over": None, "replaced": None}
    positions = need["positions"]
    intent["position"] = positions[0] if len(positions) == 1 else need["slot"]
    if len(positions) > 1:
        leaders = []
        for position in positions:
            pool = sorted((model for model in candidate_models if model["position"] == position and model["current_week_actionable"] and model["id"] not in used_adds),
                          key=lambda model: (_rank_key(model["week_rank"]), model["name"], model["id"]))
            if pool:
                leaders.append(pool[0])
        intent.update(add=None, fallbacks=leaders, forced_monitor="FLEX_CROSS_POSITION",
                      monitor_detail="This slot accepts several positions; consensus ranks are not compared across positions, so choose among the listed per-position leaders.")
        return intent
    pool = sorted((model for model in candidate_models if model["position"] == positions[0] and model["current_week_actionable"] and model["id"] not in used_adds),
                  key=lambda model: (_rank_key(model["week_rank"]), model["name"], model["id"]))
    if not pool:
        intent.update(add=None, fallbacks=[], forced_monitor="NO_CANDIDATE",
                      monitor_detail=f"No verified, healthy, unlocked {positions[0]} with a current game is available.")
        return intent
    ranked_count = sum(1 for model in pool if _ranked(model["week_rank"]))
    ordering = "CURRENT_CONSENSUS_RANK" if ranked_count else "VERIFIED_EQUIVALENT_OPTIONS"
    if not ranked_count and any(_ranked(model["ros_rank"]) for model in pool):
        # PRELIMINARY tiebreak: with no current-week rank at all, fresh rest-of-season consensus orders the options instead of their names.
        pool.sort(key=lambda model: (_rank_key(model["ros_rank"]), model["name"], model["id"]))
        ordering = "ROS_TIEBREAK_PRELIMINARY"
    # The occupant who cannot play this week is releasable only through the rest-of-season starter rules in _safe_drop.
    intent.update(add=pool[0], fallbacks=pool[1:4], ordering=ordering,
                  ranked_count=ranked_count, unranked_count=len(pool) - ranked_count, replaced=need.get("occupant"))
    return intent


def _candidate_lean(intent, read_evidence):
    """waiver.candidate_comparison.provisional.v1 inside a must-fill or this-week-upgrade intent: when the two best same-position candidates
    both have a fresh this-week rank and their expert ranges overlap (a near tie), the PRELIMINARY equal-vote rule may put the second one
    first. Otherwise, or when the rule does not change the order, the consensus order stands. Only already-eligible candidates are compared."""
    if intent is None or intent.get("forced_monitor") or intent.get("kind") not in ("MUST_FILL", "CURRENT_WEEK_UPGRADE"):
        return intent
    leader, fallbacks = intent.get("add"), list(intent.get("fallbacks") or [])
    if leader is None or not fallbacks or not lean_position(leader["position"]):
        return intent
    challenger = fallbacks[0]
    if (challenger["position"] != leader["position"] or not (_ranked(leader["week_rank"]) and _ranked(challenger["week_rank"]))
            or not (leader.get("current_week_actionable") and challenger.get("current_week_actionable"))):
        return intent
    separation = expert_separation(leader["week_rank"], challenger["week_rank"])
    if separation["state"] != "SPLIT":
        return intent
    comparison = compare_candidates(leader, challenger, evidence=read_evidence([leader["id"], challenger["id"]]), separation=separation)
    if comparison["changes_order"]:
        intent = _with_add(intent, challenger, [leader, *fallbacks[1:]])
    return {**intent, "candidate_comparison": comparison}


def _current_week_position(position, active, candidate_models, used_adds, need_occupants, ranks_usable, global_reasons, lineup_gaps, covering=(), *, unranked_reason=None):
    starters = [model for model in active if model["is_starter"] is True and model["position"] == position and model["id"] not in need_occupants]
    starters += [model for model in covering if model["position"] == position]
    locked = [model for model in starters if model["context"]["lock_state"] == "LOCKED"]
    comparable = [model for model in starters if model["context"]["lock_state"] != "LOCKED"]
    ranked_starters = [model for model in comparable if _ranked(model["week_rank"])]
    unranked_starters = [model for model in comparable if not _ranked(model["week_rank"])]
    pool = [model for model in candidate_models if model["position"] == position and model["id"] not in used_adds]
    healthy = [model for model in pool if model["current_week_actionable"]]
    healthy_ranked = sorted((model for model in healthy if _ranked(model["week_rank"])), key=lambda model: (model["week_rank"]["ecr"], model["name"], model["id"]))
    questionable_ranked = sorted((model for model in pool if model["questionable_playable"] and _ranked(model["week_rank"])),
                                 key=lambda model: (model["week_rank"]["ecr"], model["name"], model["id"]))
    unranked_count = len(healthy) - len(healthy_ranked)
    disclosure = {"ranked_candidates": len(healthy_ranked), "unranked_candidates": unranked_count,
                  "starters": [{"player": model["name"], "player_id": model["id"], "rank": dict(model["week_rank"]), "lock_state": model["context"]["lock_state"]} for model in starters],
                  "best_candidate": _player_view(healthy_ranked[0]) if healthy_ranked else None,
                  "locked_starters": [model["name"] for model in locked], "unranked_starters": [model["name"] for model in unranked_starters]}
    if not ranks_usable:
        return "INSUFFICIENT_EVIDENCE", unranked_reason or (global_reasons[0] if global_reasons else "Current-week consensus ranks are unavailable."), None, disclosure
    if any(position in gap["positions"] for gap in lineup_gaps):
        return "INSUFFICIENT_EVIDENCE", "An unfilled lineup slot for this position could not be verified in your Sleeper lineup.", None, disclosure
    if not starters:
        return "INSUFFICIENT_EVIDENCE", f"No current {position} starter was found to compare.", None, disclosure
    if not comparable:
        return "LOCKED", "Your starters' games have already kicked off; no current-week move is possible.", None, disclosure
    target = max(ranked_starters, key=lambda model: (model["week_rank"]["ecr"], model["name"])) if ranked_starters else None
    upgrades = [model for model in healthy_ranked if target and model["week_rank"]["ecr"] < target["week_rank"]["ecr"]]
    if upgrades:
        primary = upgrades[0]
        separation = expert_separation(primary["week_rank"], target["week_rank"])
        intent = {"kind": "CURRENT_WEEK_UPGRADE", "urgency": "MATERIAL" if separation["state"] == "UNANIMOUS" else "OPTIONAL", "position": position,
                  "slot": target["lineup_slot"], "add": primary, "over": target, "replaced": target, "fallbacks": upgrades[1:4], "materiality": separation}
        return "UPGRADE", f"{primary['name']} ranks ahead of {target['name']} this week.", intent, disclosure
    if unranked_starters:
        names = ", ".join(model["name"] for model in unranked_starters)
        return "INSUFFICIENT_EVIDENCE", f"{names} has no current consensus rank; an available player cannot be shown better than an unranked starter.", None, disclosure
    questionable = [model for model in questionable_ranked if model["week_rank"]["ecr"] < target["week_rank"]["ecr"]]
    if questionable:
        primary = questionable[0]
        intent = {"kind": "CURRENT_WEEK_UPGRADE", "urgency": "OPTIONAL", "position": position, "slot": target["lineup_slot"], "add": primary, "over": target,
                  "replaced": target, "fallbacks": questionable[1:4], "materiality": expert_separation(primary["week_rank"], target["week_rank"]),
                  "forced_monitor": "QUESTIONABLE", "monitor_detail": f"{primary['name']} is listed Questionable; a health designation prevents a supported ADD."}
        return "UPGRADE", f"{primary['name']} ranks ahead of {target['name']} but is Questionable.", intent, disclosure
    if healthy_ranked:
        return "HOLD", f"Your {position} starter(s) rank ahead of every ranked available {position} this week.", None, disclosure
    if not healthy:
        return "HOLD", f"No verified, healthy, unlocked {position} with a current game is available this week.", None, disclosure
    return "INSUFFICIENT_EVIDENCE", f"No available {position} has a current consensus rank to compare.", None, disclosure


def _depth_intent(position, active, candidate_models, used_adds, protected):
    bench = [model for model in active if model["is_starter"] is False and model["position"] == position and model["id"] not in protected]
    ranked_bench = [model for model in bench if _ranked(model["ros_rank"])]
    if not ranked_bench:
        return None
    weakest = max(ranked_bench, key=lambda model: (model["ros_rank"]["ecr"], model["name"]))
    pool = sorted((model for model in candidate_models if model["position"] == position and model["depth_addable"] and _ranked(model["ros_rank"]) and model["id"] not in used_adds
                   and model["ros_rank"]["ecr"] < weakest["ros_rank"]["ecr"]), key=lambda model: (model["ros_rank"]["ecr"], model["name"], model["id"]))
    if not pool:
        return None
    return {"kind": "DEPTH_UPGRADE", "urgency": "OPTIONAL", "position": position, "slot": "BENCH", "add": pool[0], "over": weakest, "replaced": None,
            "fallbacks": pool[1:4], "materiality": expert_separation(pool[0]["ros_rank"], weakest["ros_rank"])}


def _health_risk_protections(active, bench, protections, watch=None):
    """Keep a backup for each unlocked starter carrying a Questionable or Doubtful designation.

    Ranks are positional, so when the slot accepts several positions the best eligible backup at each position is kept
    instead of choosing between positions. When a watch list is supplied, each at-risk starter and the backups kept for him are
    appended to it (display only; the protections are the same either way).
    """
    held = {}
    starters = sorted((model for model in active if model["is_starter"] is True),
                      key=lambda model: (model["lineup_index"] if isinstance(model["lineup_index"], int) else 99, model["id"]))
    for starter in starters:
        if starter["context"]["lock_state"] == "LOCKED" or not starter["health_fresh"] or starter["health_state"] not in HEALTH_RISK_STATES:
            continue
        slot = str(starter.get("lineup_slot") or starter["position"]).upper()
        kept = []
        for position in SLOT_POSITIONS.get(slot, (starter["position"],)):
            options = [model for model in bench if model["position"] == position and model["id"] not in protections and model["id"] not in held and _can_cover(model)]
            options.sort(key=lambda model: (model["health_state"] != "HEALTHY", _rank_key(model["week_rank"]), model["name"], model["id"]))
            if options:
                held[options[0]["id"]] = f"Backup for {starter['name']} ({starter['health_state'].title()}) at {slot} this week."
                kept.append(options[0])
        if watch is not None:
            watch.append({"player_id": starter["id"], "player": starter["name"], "position": starter["position"], "slot": slot,
                          "health_state": starter["health_state"], "team": starter["context"]["team"],
                          "backups": [{"player_id": model["id"], "player": model["name"], "position": model["position"], "health_state": model["health_state"]}
                                      for model in kept]})
    return held


def _max_filled_slots(slot_positions, player_positions):
    """Most starting slots fillable at once: a bipartite matching of slots to players by position eligibility."""
    owner = [None] * len(player_positions)

    def assign(slot, seen):
        for index, position in enumerate(player_positions):
            if index in seen or position not in slot_positions[slot]:
                continue
            seen.add(index)
            if owner[index] is None or assign(owner[index], seen):
                owner[index] = slot
                return True
        return False

    return sum(1 for slot in range(len(slot_positions)) if assign(slot, set()))


def _plays_this_week(model):
    if "current_week_actionable" in model:
        return bool(model["current_week_actionable"] or model["questionable_playable"])
    if model["context"]["lock_state"] == "LOCKED":
        return model["is_starter"] is True
    return _can_cover(model)


def _coverage_loss(before, add, drop, slots):
    after = [model for model in before if model["id"] != drop["id"]] + ([add] if add else [])
    if _max_filled_slots(slots, [model["position"] for model in after]) < _max_filled_slots(slots, [model["position"] for model in before]):
        return "would leave a starting slot with no eligible player on your roster."
    week_before = _max_filled_slots(slots, [model["position"] for model in before if _plays_this_week(model)])
    if _max_filled_slots(slots, [model["position"] for model in after if _plays_this_week(model)]) < week_before:
        return "would leave fewer starting slots covered this week (bye, injury, or kickoff lock)."
    return None


def _post_move_safety(add, drop, context):
    """A release must not reduce the starting slots (including FLEX) the roster can fill this week or for the season,
    whether the move is made on its own or after the higher-priority moves already recommended."""
    slots = context["slot_positions"]
    if not slots:
        return {"state": "UNSAFE", "reason": "League starting slots are not verified, so post-move lineup safety cannot be checked."}
    baselines = [("", context["active"])]
    if context["used_drops"] or context["added"]:
        after_moves = [model for model in context["active"] if model["id"] not in context["used_drops"]] + list(context["added"])
        baselines.append((" after the higher-priority moves", after_moves))
    for timing, before in baselines:
        loss = _coverage_loss(before, add, drop, slots)
        if loss:
            return {"state": "UNSAFE", "reason": f"Releasing {drop['name']}{timing} {loss}"}
    if _is_final_week(context):
        # Final fantasy week: there is no later week, so the coverage claim is this week's only (never a rest-of-season promise).
        return {"state": "SAFE", "reason": "Every starting slot, including FLEX, can still be filled this week (the league's final fantasy week)."}
    return {"state": "SAFE", "reason": "Every starting slot, including FLEX, can still be filled this week and for the rest of the season."}


def _drop_hold(member, context):
    if member["id"] in context["used_drops"]:
        return "DROP_ALREADY_USED", f"{member['name']} is already the drop for a higher-priority move."
    if member["id"] in context["protections"]:
        return "PROTECTED", f"{member['name']} is protected: {context['protections'][member['id']]}"
    lock = member["context"]["lock_state"]
    if lock not in DROPPABLE_LOCK_STATES:
        return "LOCK_UNVERIFIED", f"{member['name']} cannot be released because his game lock state is {'unverified' if lock == 'LOCK_UNVERIFIED' else str(lock).lower()}."
    return None


def _drop_view(add, member, comparison, materiality, safety, role):
    position = member["position"]
    lead = {"BENCH": f"{member['name']} is your weakest releasable {position} for the rest of the season",
            "REPLACED_STARTER": f"{member['name']} leaves the lineup and ranks behind {add['name']} for the rest of the season",
            "SLOT_OCCUPANT": f"{member['name']} cannot play this week and ranks behind {add['name']} for the rest of the season"}[role]
    return {"player_id": member["id"], "player": member["name"], "position": position, "basis": "rest_of_season", "add_ecr": comparison["candidate_ecr"],
            "drop_ecr": comparison["roster_ecr"], "role": role, "ros_comparison": comparison, "materiality": materiality, "safety": safety, "ros_value": member["ros_value"],
            "reason": f"{lead} ({position} ROS ECR {comparison['roster_ecr']:.1f} vs {comparison['candidate_ecr']:.1f}; expert ranges {materiality['roster_range']} vs "
                      f"{materiality['candidate_range']} do not overlap); {safety['reason'][0].lower()}{safety['reason'][1:]}"}


def _is_final_week(context):
    """True only in the league's verified final fantasy week (final_week from final_fantasy_week); an unknown final week is never final."""
    final, week = (context or {}).get("final_week"), (context or {}).get("week")
    return isinstance(final, int) and not isinstance(final, bool) and isinstance(week, int) and not isinstance(week, bool) and week == final


def _no_drop(code, detail, material=False, materiality=None, subject=None):
    return {"drop": None, "code": code, "detail": detail, "material": material, "materiality": materiality, "subject": subject}


def _safe_drop(intent, context):
    """A verified release for one add: same position first, then waiver.cross_position_drop.v1, else the exact same-position blocker.

    material reports whether any same-position pairing cleared the materiality gate, so a close call is distinguishable from a safety block.
    A cross-position finding is added to the blocker only when it says something the same-position explanation does not.
    """
    add, ros = intent["add"], context["ros"]
    if _is_final_week(context) and intent["kind"] in ("MUST_FILL", "CURRENT_WEEK_UPGRADE"):
        return _final_week_safe_drop(intent, context)
    if ros["state"] != "AVAILABLE":
        return _no_drop("ROS_VALUE_UNAVAILABLE", f"A safe release cannot be verified because rest-of-season value is unavailable: {ros['reason']}")
    if add["ros_value"]["evidence_state"] != "RANKED":
        state = add["ros_value"]["evidence_state"].replace("_", " ").lower()
        return _no_drop("CANDIDATE_ROS_UNRANKED", f"{add['name']} has no fresh rest-of-season rank ({state}), so releasing a roster player for him cannot be verified.")
    same = _same_position_drop(intent, context)
    if same["drop"]:
        return same
    cross = _cross_position_drop(intent, context)
    if cross["drop"]:
        return {**cross, "same_position": {"code": same["code"], "detail": same["detail"]}}
    if intent["kind"] in ("MUST_FILL", "CURRENT_WEEK_UPGRADE"):
        # waiver.low_cost_drop.v1 is a fallback only: every existing verified release (same position, then cross position) is tried first.
        low = _low_cost_drop(intent, context)
        if low:
            return {"drop": low, "code": None, "detail": None, "material": True, "same_position": {"code": same["code"], "detail": same["detail"]}}
    if cross["note"]:
        same["detail"] = f"{same['detail']} {cross['note']}"
    same["cross_position"] = cross["evaluation"]
    return same


def _final_week_safe_drop(intent, context):
    """waiver.final_week_drop.v1 release order. First the existing low-cost release (waiver.low_cost_drop.v1) of a bench player who cannot play
    this week: in the final fantasy week he gives up nothing, so he is released before anyone who can still score. Then the same-position
    release on this week's ranks; then the championship-week cross-position release (waiver.final_week_cross_position_drop.v1), which needs no
    rest-of-season evidence. Else the same-position blocker."""
    same = _final_week_same_position_drop(intent, context)
    if same["drop"] and same["drop"].get("cannot_play"):
        # A same-position starter who cannot play (fresh Out/IR, or a verified bye) goes first: he scores nothing in the final week.
        return same
    low = _low_cost_drop(intent, context)
    if low:
        return {"drop": low, "code": None, "detail": None, "material": True, "same_position": {"code": same["code"], "detail": same["detail"]}}
    if same["drop"]:
        return same
    cross = _final_week_cross_position_drop(intent, context)
    if cross["drop"]:
        return {**cross, "same_position": {"code": same["code"], "detail": same["detail"]}}
    if cross["note"]:
        same["detail"] = f"{same['detail']} {cross['note']}"
    same["cross_position"] = cross["evaluation"]
    return same


def _final_week_cross_add(intent, context):
    """Add side of waiver.final_week_cross_position_drop.v1 as (confidence or None, separation, why-not, preliminary reason)."""
    add = intent["add"]
    if (context.get("needs") or {}).get("state") != "AVAILABLE":
        reason = str((context.get("needs") or {}).get("reason") or "position depth targets are unavailable").rstrip(".")
        return None, None, f"A release at a different position is not evaluated: {reason}.", None
    if add.get("health_state") != "HEALTHY":
        return None, None, f"{add['name']} is not listed healthy, so no player at a different position is released for him.", None
    reasons = []
    if intent["kind"] == "MUST_FILL":
        separation = None
        if not _ranked(add["week_rank"]):
            reasons.append(f"{add['name']} has no current-week consensus rank; he is preferred only because the slot is otherwise empty")
    else:
        over = intent.get("over")
        if over is None or not (_ranked(add["week_rank"]) and _ranked(over["week_rank"])) or not add["week_rank"]["ecr"] < over["week_rank"]["ecr"]:
            return None, None, f"{add['name']} is not verified ahead of your starter this week, so no player at a different position is released for him.", None
        separation = expert_separation(add["week_rank"], over["week_rank"])
        if separation["state"] == "UNVERIFIED":
            return None, separation, (f"Expert rank ranges for {add['name']} or {over['name']} are missing this week, so the upgrade can't be verified and "
                                      "no player at a different position is released."), None
        if separation["state"] != "UNANIMOUS":
            reasons.append(f"expert ranges for {add['name']} and {over['name']} overlap ({separation['candidate_range']} vs {separation['roster_range']})")
    if (intent.get("candidate_comparison") or {}).get("changes_order"):
        reasons.append("the near-tie candidate comparison, not consensus order, put this add first")
    return ("PRELIMINARY" if reasons else "ESTABLISHED"), separation, None, ("; ".join(reasons) or None)


def _final_week_cross_position_drop(intent, context):
    """waiver.final_week_cross_position_drop.v1: the championship-week release of a bench player at a different position, judged on this week only.

    Within a position the worst this-week rank goes first; between positions the larger surplus over the depth target, then POSITIONS order.
    Ranks are never compared across positions.
    """
    add = intent["add"]
    confidence, separation, blocked, preliminary = _final_week_cross_add(intent, context)
    evaluation = {"contract_id": FINAL_WEEK_CROSS_RULE_ID, "rule": FINAL_WEEK_CROSS_RULE, "add": {"player_id": add["id"], "player": add["name"],
                  "position": add["position"], "kind": intent["kind"], "current_week_separation": (separation or {}).get("state")},
                  "confidence": confidence, "options": [], "state": None}
    result = {"drop": None, "code": None, "detail": None, "material": False, "materiality": None, "subject": None, "evaluation": evaluation, "note": None}
    if confidence is None:
        evaluation["state"] = "NOT_SUPPORTED"
        result["note"] = blocked
        return result
    needs = (context.get("needs") or {}).get("positions") or {}
    options = []
    for position in POSITIONS:
        if position == add["position"]:
            continue
        bench = [model for model in context["active"] if model["is_starter"] is False and model["position"] == position and model["id"] != add["id"]]
        if not bench:
            continue
        count, target = _position_count(position, context), (needs.get(position) or {}).get("depth_target")
        starters = [model for model in context["active"] if model["is_starter"] is True and model["position"] == position and not _cannot_play_reason(model, context)]
        unranked_starter = next((model for model in starters if not _ranked(model["week_rank"])), None)
        worst_starter_ecr = max((model["week_rank"]["ecr"] for model in starters if _ranked(model["week_rank"])), default=None)
        first = None
        for member in sorted(bench, key=lambda model: ((0, -model["week_rank"]["ecr"]) if _ranked(model["week_rank"]) else (1, 0.0), model["name"], model["id"])):
            option = {"player_id": member["id"], "player": member["name"], "position": position, "week_ecr": member["week_rank"]["ecr"] if _ranked(member["week_rank"]) else None,
                      "count": count, "count_after": count - 1, "depth_target": target, "safety": None, "blocker": None, "reason": None, "_model": member}
            held = _drop_hold(member, context)
            if held:
                option.update(blocker=held[0], reason=held[1])
            elif not _ranked(member["week_rank"]):
                option.update(blocker="FINAL_WEEK_ROSTER_UNRANKED", reason=f"{member['name']} has no fresh current-week rank, so he is not treated as expendable and is kept")
            elif unranked_starter is not None:
                option.update(blocker="FINAL_WEEK_STARTER_UNRANKED", reason=f"your {position} starter {unranked_starter['name']} has no current-week rank, so "
                                                                         f"{member['name']} can't be verified as a non-starter this week")
            elif worst_starter_ecr is not None and not member["week_rank"]["ecr"] > worst_starter_ecr:
                option.update(blocker="FINAL_WEEK_ROSTER_AHEAD_THIS_WEEK", reason=f"{member['name']} ranks at or ahead of one of your {position} starters this week, so he is kept")
            elif not isinstance(target, int) or isinstance(target, bool) or count - 1 < target:
                option.update(blocker="DEPTH_BELOW_TARGET", reason=f"{position} depth would fall to {count - 1}, below the supported target of {target}")
            else:
                option["safety"] = _post_move_safety(add, member, context)
                if option["safety"]["state"] != "SAFE":
                    option.update(blocker="LINEUP_COVERAGE", reason=option["safety"]["reason"])
            first = first or option
            if option["blocker"] is None:
                first = option
                break
            if option["blocker"] == "DEPTH_BELOW_TARGET":
                break
        options.append(first)
    evaluation["options"] = [{key: value for key, value in option.items() if key != "_model"} for option in options]
    eligible = [option for option in options if option["blocker"] is None]
    if not eligible:
        evaluation["state"] = "NO_ELIGIBLE_RELEASE" if options else "NO_OPTIONS"
        result["note"] = ("A championship-week release at a different position was checked: " + "; ".join(
            f"{option['player']} ({option['position']}) — {option['reason']}" for option in options) + "." if options else None)
        return result
    chosen = min(eligible, key=lambda option: (-(option["count_after"] - option["depth_target"]), POSITIONS.index(option["position"]), option["player"], option["player_id"]))
    evaluation.update(state="VERIFIED", chosen=chosen["player_id"])
    result.update(drop=_final_week_cross_view(add, chosen, confidence, separation, preliminary, evaluation), material=True)
    return result


def _final_week_cross_view(add, option, confidence, separation, preliminary, evaluation):
    member = option["_model"]
    position = member["position"]
    plural = POSITION_PLURALS.get(position, f"{position}s")
    stub_reason = "This is the league's final fantasy week, so rest-of-season value is not weighed."
    stub = {"state": "NOT_APPLICABLE", "label": "FINAL FANTASY WEEK", "reason": stub_reason, "summary": stub_reason, "roster": member["name"],
            "candidate_ecr": None, "roster_ecr": None, "candidate_range": None, "roster_range": None}
    reason = (f"{member['name']} is your weakest releasable {position} this week ({position} ECR {option['week_ecr']:.1f}, behind every ranked {position} "
              f"starter) at a position that keeps {option['count_after']} {plural} against a supported depth target of {option['depth_target']}. "
              f"This is the league's final fantasy week, so no later week is given up and no rest-of-season edge is required. "
              f"{option['safety']['reason']} Ranks are not compared across positions.")
    return {"player_id": member["id"], "player": member["name"], "position": position, "basis": "final_week", "rule_id": FINAL_WEEK_CROSS_RULE_ID,
            "rule": FINAL_WEEK_CROSS_RULE, "role": "CROSS_POSITION_BENCH", "confidence": confidence, "preliminary_reason": preliminary,
            "add_ecr": None, "drop_ecr": option["week_ecr"], "week_separation": dict(separation) if separation else None, "cross_position_release": True,
            "ros_comparison": dict(stub), "materiality": dict(stub), "safety": option["safety"], "ros_value": member["ros_value"],
            "surplus": {"position": position, "count": option["count"], "count_after": option["count_after"], "depth_target": option["depth_target"]},
            "cross_position": evaluation, "reason": reason}


def _final_week_same_position_drop(intent, context):
    """Same-position championship-week release judged on this week's consensus only (rest of season is not consulted), else the exact blocker."""
    add = intent["add"]
    position, add_rank = add["position"], add["week_rank"]
    occupant = intent.get("replaced") if intent["kind"] == "MUST_FILL" else None
    if occupant is not None and _cannot_play_reason(occupant, context):
        # A slot occupant who cannot play (fresh Out/IR, or a verified bye) scores nothing in the final week: no rank comparison is needed,
        # but the hold (protection/lock/used) and post-move lineup checks still apply. Stale health never qualifies (_cannot_play_reason).
        held = _drop_hold(occupant, context)
        if held:
            return _no_drop(*held)
        safety = _post_move_safety(add, occupant, context)
        if safety["state"] != "SAFE":
            return _no_drop("LINEUP_COVERAGE", safety["reason"])
        return {"drop": _final_week_cannot_play_view(add, occupant, _cannot_play_reason(occupant, context), safety), "code": None, "detail": None, "material": True}
    blockers = []
    # Rostered same-position starters who cannot play go before the bench (R2): the add can take his slot, or a bench player who covers him moves
    # into it; _post_move_safety re-validates the whole post-move lineup. Stale, Questionable and Doubtful never qualify (_cannot_play_reason).
    out_starters = sorted((member for member in context["active"] if member["is_starter"] is True and member["position"] == position
                           and member["id"] != add["id"] and member is not occupant and _cannot_play_reason(member, context)),
                          key=lambda member: (member["name"], member["id"]))
    for member in out_starters:
        held = _drop_hold(member, context)
        if held:
            blockers.append(held)
            continue
        safety = _post_move_safety(add, member, context)
        if safety["state"] == "SAFE":
            return {"drop": _final_week_cannot_play_view(add, member, _cannot_play_reason(member, context), safety, role="CANNOT_PLAY_STARTER", context=context),
                    "code": None, "detail": None, "material": True}
        blockers.append(("LINEUP_COVERAGE", safety["reason"]))
    if not _ranked(add_rank):
        return _no_drop("FINAL_WEEK_CANDIDATE_UNRANKED", f"{add['name']} has no fresh current-week consensus rank, so a championship-week release cannot be verified.")
    starter_separation = intent.get("materiality") if intent["kind"] == "CURRENT_WEEK_UPGRADE" else None

    def weigh(member):
        held = _drop_hold(member, context)
        if held:
            blockers.append(held)
            return None
        rank = member["week_rank"]
        if not _ranked(rank):
            blockers.append(("FINAL_WEEK_ROSTER_UNRANKED", f"{member['name']} has no fresh current-week consensus rank, so he is not treated as worse than "
                                                           f"{add['name']} this week and is kept."))
            return None
        if not rank["ecr"] > add_rank["ecr"]:
            blockers.append(("FINAL_WEEK_ROSTER_AHEAD_THIS_WEEK", f"{member['name']} ranks at or ahead of {add['name']} this week ({position} ECR "
                                                                  f"{rank['ecr']:.1f} vs {add_rank['ecr']:.1f}), so he is kept."))
            return None
        separation = expert_separation(add_rank, rank)
        if separation["state"] == "UNVERIFIED":
            blockers.append(("FINAL_WEEK_SEPARATION_UNVERIFIED", f"Expert rank ranges for {add['name']} or {member['name']} are missing this week, so how "
                                                                 f"decisive the edge is cannot be verified and {member['name']} is not released."))
            return None
        return member, separation

    def confidence(separation):
        both = [separation] + ([starter_separation] if starter_separation else [])
        return "ESTABLISHED" if all((item or {}).get("state") == "UNANIMOUS" for item in both) else "PRELIMINARY"

    bench = [member for member in context["active"] if member["is_starter"] is False and member["position"] == position]
    eligible = [item for item in (weigh(member) for member in bench) if item]
    for member, separation in sorted(eligible, key=lambda item: (-item[0]["week_rank"]["ecr"], item[0]["name"], item[0]["id"])):
        safety = _post_move_safety(add, member, context)
        if safety["state"] == "SAFE":
            return {"drop": _final_week_drop_view(add, member, separation, confidence(separation), safety, "BENCH"), "code": None, "detail": None, "material": True}
        blockers.append(("LINEUP_COVERAGE", safety["reason"]))
    replaced = intent.get("replaced")
    if replaced is not None:
        role = "SLOT_OCCUPANT" if intent["kind"] == "MUST_FILL" else "REPLACED_STARTER"
        weighed = weigh(replaced)
        if weighed:
            member, separation = weighed
            safety = _post_move_safety(add, member, context)
            if safety["state"] == "SAFE":
                return {"drop": _final_week_drop_view(add, member, separation, confidence(separation), safety, role), "code": None, "detail": None, "material": True}
            blockers.append(("LINEUP_COVERAGE", safety["reason"]))
    if not blockers:
        return _no_drop("NO_SAME_POSITION_RELEASE", f"No {position} on your active roster can be released for {add['name']}.")
    return _no_drop(blockers[0][0], " ".join(dict.fromkeys(detail for _, detail in blockers)))


def _starter_lineup_change(add, member, context, safety=None):
    """The lineup change a released starter needs (R3): the add takes a same-position slot; otherwise the bench cover the engine verified; else a
    generic instruction only when a playable bench player at his position exists (R4); else a lineup reset, claimed only after the post-move
    lineup check passed. A cover is never invented."""
    slot = member.get("lineup_slot") or member["position"]
    if add["position"] == member["position"]:
        return f"Start {add['name']} at {slot} in place of {member['name']} after the move."
    cover = (context.get("covers") or {}).get(member["id"])
    if cover:
        return f"Start {cover['player']} at {cover['slot']} after the move."
    used = context.get("used_drops") or set()
    playable = [model for model in context.get("active") or [] if model["is_starter"] is False and model["position"] == member["position"]
                and model["id"] != member["id"] and model["id"] not in used and model.get("health_fresh") is True
                and model.get("health_state") not in (*UNUSABLE_HEALTH, "DOUBTFUL") and (model.get("context") or {}).get("lock_state") == "OPEN"
                and (model.get("context") or {}).get("bye_verified") and not (model.get("context") or {}).get("on_bye")]
    if playable:
        return f"Start a bench {member['position']} in his {slot} slot after the move."
    if (safety or {}).get("state") == "SAFE":
        return "Reset your lineup after the move so every starting slot is filled (the post-move lineup check passed with a different arrangement)."
    return None


def _final_week_cannot_play_view(add, member, why, safety, role="SLOT_OCCUPANT", context=None):
    """Final-week release of a starter (the slot occupant, or another same-position starter) who cannot play this week (ESTABLISHED: he scores
    nothing, and no later week exists)."""
    position = member["position"]
    stub_reason = "This is the league's final fantasy week, so rest-of-season value is not weighed."
    stub = {"state": "NOT_APPLICABLE", "label": "FINAL FANTASY WEEK", "reason": stub_reason, "summary": stub_reason, "roster": member["name"],
            "candidate_ecr": None, "roster_ecr": None, "candidate_range": None, "roster_range": None}
    week_rank = member["week_rank"]
    change = _starter_lineup_change(add, member, context or {}, safety) if role == "CANNOT_PLAY_STARTER" else None
    return {"player_id": member["id"], "player": member["name"], "position": position, "basis": "final_week", "rule_id": FINAL_WEEK_DROP_RULE_ID,
            **({"lineup_change": change} if change else {}),
            "rule": FINAL_WEEK_DROP_RULE, "role": role, "confidence": "ESTABLISHED", "add_ecr": (add["week_rank"] or {}).get("ecr") if _ranked(add["week_rank"]) else None,
            "drop_ecr": week_rank["ecr"] if _ranked(week_rank) else None, "week_separation": None, "cannot_play": why,
            "ros_comparison": dict(stub), "materiality": dict(stub), "safety": safety, "ros_value": member["ros_value"],
            "reason": (f"{member['name']} cannot play this week ({why}) and this is the league's final fantasy week, so releasing him for {add['name']} "
                       f"gives up nothing; {safety['reason'][0].lower()}{safety['reason'][1:]}" + (f" {change}" if change else ""))}


def _final_week_drop_view(add, member, separation, confidence, safety, role):
    position = member["position"]
    add_ecr, drop_ecr = add["week_rank"]["ecr"], member["week_rank"]["ecr"]
    lead = {"BENCH": f"{member['name']} is your weakest releasable {position} this week",
            "REPLACED_STARTER": f"{member['name']} leaves the lineup and ranks behind {add['name']} this week",
            "SLOT_OCCUPANT": f"{member['name']} cannot play this week and ranks behind {add['name']} this week"}[role]
    overlap = "do not overlap" if separation["state"] == "UNANIMOUS" else "overlap, so this release is PRELIMINARY"
    stub_reason = "This is the league's final fantasy week, so rest-of-season value is not weighed."
    stub = {"state": "NOT_APPLICABLE", "label": "FINAL FANTASY WEEK", "reason": stub_reason, "summary": stub_reason, "roster": member["name"],
            "candidate_ecr": None, "roster_ecr": None, "candidate_range": None, "roster_range": None}
    return {"player_id": member["id"], "player": member["name"], "position": position, "basis": "final_week", "rule_id": FINAL_WEEK_DROP_RULE_ID,
            "rule": FINAL_WEEK_DROP_RULE, "role": role, "confidence": confidence, "add_ecr": add_ecr, "drop_ecr": drop_ecr, "week_separation": dict(separation),
            "ros_comparison": dict(stub), "materiality": dict(stub), "safety": safety, "ros_value": member["ros_value"],
            "reason": (f"{lead} ({position} ECR {drop_ecr:.1f} vs {add_ecr:.1f}; expert ranges {separation['roster_range']} vs {separation['candidate_range']} "
                       f"{overlap}). This is the league's final fantasy week, so no later week is given up; "
                       f"{safety['reason'][0].lower()}{safety['reason'][1:]}")}


def _same_position_drop(intent, context):
    """Same-position release supported by fresh, clearly separated rest-of-season evidence and the post-move lineup check, else the exact blocker."""
    add = intent["add"]
    position = add["position"]
    blockers, not_material = [], []

    def weigh(member, role):
        held = _drop_hold(member, context)
        if held:
            blockers.append(held)
            return None
        comparison = compare_ros_values(add["ros_value"], member["ros_value"], candidate_name=add["name"], roster_name=member["name"])
        if comparison["state"] == "UNVERIFIED":
            blockers.append(("ROSTER_ROS_UNRANKED", comparison["reason"]))
            return None
        if comparison["state"] != "CANDIDATE_BETTER":
            edge = "slot fill" if intent["kind"] == "MUST_FILL" else "current-week edge"
            blockers.append(("ROSTER_ROS_STRONGER", comparison["reason"] + ("" if role == "BENCH" else f" The {edge} is short-term, so {member['name']} is kept.")))
            return None
        materiality = ros_materiality(add["ros_value"], member["ros_value"], candidate_name=add["name"], roster_name=member["name"])
        if materiality["state"] != "CLEAR_EDGE":
            code = "ROS_EDGE_NOT_MATERIAL" if materiality["state"] == "CLOSE_CALL" else "ROS_MATERIALITY_UNVERIFIED"
            not_material.append((code, f"{materiality['reason']} Releasing {member['name']} is not supported.", materiality, member))
            return None
        return member, comparison, materiality

    bench = [member for member in context["active"] if member["is_starter"] is False and member["position"] == position]
    eligible = [item for item in (weigh(member, "BENCH") for member in bench) if item]
    material = bool(eligible)
    for member, comparison, materiality in sorted(eligible, key=lambda item: (-item[1]["roster_ecr"], item[0]["name"], item[0]["id"])):
        safety = _post_move_safety(add, member, context)
        if safety["state"] == "SAFE":
            return {"drop": _drop_view(add, member, comparison, materiality, safety, "BENCH"), "code": None, "detail": None, "material": True}
        blockers.append(("LINEUP_COVERAGE", safety["reason"]))
    replaced = intent.get("replaced")
    if replaced is not None:
        role = "SLOT_OCCUPANT" if intent["kind"] == "MUST_FILL" else "REPLACED_STARTER"
        weighed = weigh(replaced, role)
        if weighed:
            material = True
            member, comparison, materiality = weighed
            safety = _post_move_safety(add, member, context)
            if safety["state"] == "SAFE":
                return {"drop": _drop_view(add, member, comparison, materiality, safety, role), "code": None, "detail": None, "material": True}
            blockers.append(("LINEUP_COVERAGE", safety["reason"]))
    if not material and not_material:
        # The blocked release reported first is the weakest rest-of-season player, matching the order in which drops are chosen.
        chosen = sorted([item for item in not_material if item[0] == "ROS_EDGE_NOT_MATERIAL"] or not_material,
                        key=lambda item: (-item[3]["ros_value"]["ros_ecr"], item[3]["name"], item[3]["id"]))
        return _no_drop(chosen[0][0], " ".join(dict.fromkeys([item[1] for item in chosen] + [detail for _, detail in blockers])),
                        materiality=chosen[0][2], subject=chosen[0][3])
    combined = blockers + [item[:2] for item in not_material]
    if not combined:
        return _no_drop("NO_SAME_POSITION_RELEASE", f"No {position} on your active roster can be released for {add['name']}.")
    return _no_drop(combined[0][0], " ".join(dict.fromkeys(detail for _, detail in combined)), material)


def _position_count(position, context):
    """Active players at one position after the higher-priority moves already recommended."""
    used = context["used_drops"]
    return (sum(1 for model in context["active"] if model["position"] == position and model["id"] not in used)
            + sum(1 for model in context["added"] if model["position"] == position))


def _cannot_play_reason(member, context):
    """Why a bench player has no value this week (and the label for it), or None. Questionable/Doubtful/healthy players never qualify."""
    if member["health_fresh"] and member["health_state"] in UNUSABLE_HEALTH:
        return "Out this week" if member["health_state"] == "OUT" else "On IR this week"
    ctx = member["context"]
    if _is_final_week(context) and ctx["bye_verified"] and ctx["on_bye"]:
        return "On a verified bye in the league's final fantasy week"
    return None


def _low_cost_drop(intent, context):
    """LOW-COST release (waiver.low_cost_drop.v1), a fallback after every existing verified release: an unprotected, unlocked bench player who
    cannot play this week, at a position that stays at or above its supported depth target, with every starting slot still fillable.

    Two further gates (no rest-of-season value threshold is invented): the add must be REQUIRED or MATERIAL, or at the released player's own
    position; and the released player's position must have STRONG waiver replacement (waiver.replacement_context.v1), unless this is the
    league's final fantasy week. No rest-of-season edge is required; returns a drop view or None."""
    needs = context.get("needs") or {}
    if needs.get("state") != "AVAILABLE":
        return None
    add = intent["add"]
    final_week = _is_final_week(context)
    excluded = [model["id"] for model in context["added"]] + [add["id"]]
    options = []
    for member in context["active"]:
        # Final week (R2): a cross-position starter who cannot play is also a candidate (same-position ones go through the final-week drop first).
        starter_ok = final_week and member["is_starter"] is True and member["position"] != add["position"]
        if (member["is_starter"] is not False and not starter_ok) or member["id"] == add["id"]:
            continue
        why = _cannot_play_reason(member, context)
        if why is None or _drop_hold(member, context) is not None:
            continue
        same = member["position"] == add["position"]
        if not same and intent.get("urgency") not in ("REQUIRED", "MATERIAL"):
            continue
        target = ((needs.get("positions") or {}).get(member["position"]) or {}).get("depth_target")
        count = _position_count(member["position"], context)
        if not isinstance(target, int) or isinstance(target, bool) or count - 1 + (1 if same else 0) < target:
            continue
        replacement = replacement_context(member["ros_value"], member["name"], context["pools"].get(member["position"]), exclude_ids=excluded)
        if replacement["state"] != "STRONG" and not final_week:
            continue
        options.append((member, why, count, target, replacement))
    options.sort(key=lambda item: (item[0]["position"] != add["position"], item[0]["is_starter"] is not True, -(item[2] - item[3]),
                                   (0, -item[0]["ros_value"]["ros_ecr"]) if item[0]["ros_value"].get("evidence_state") == "RANKED" else (1, 0.0),
                                   item[0]["name"], item[0]["id"]))
    for member, why, count, target, replacement in options:
        safety = _post_move_safety(add, member, context)
        if safety["state"] == "SAFE":
            return _low_cost_view(add, member, why, count, target, safety, context, replacement)
    return None


def _low_cost_view(add, member, why, count, target, safety, context, replacement=None):
    position, value = member["position"], member["ros_value"]
    ranked = value.get("evidence_state") == "RANKED"
    week, final = context.get("week"), context.get("final_week")
    later = ""
    if final is not None and isinstance(week, int) and week < final:
        weeks = f"Week {final}" if final == week + 1 else f"Weeks {week + 1}–{final}"
        later = f" Releasing him gives up whatever he could score in {weeks}" + (f" ({position} ROS ECR {value['ros_ecr']:.1f})." if ranked else ".")
    elif final is None and ranked:
        later = f" His rest-of-season {position} ECR is {value['ros_ecr']:.1f}; that later value is given up."
    reason_text = f"{why}; no rest-of-season edge is required for a player who cannot play this week."
    stub = {"state": "NOT_APPLICABLE", "label": "LOW-COST RELEASE", "reason": reason_text, "summary": reason_text, "roster": member["name"],
            "candidate_ecr": None, "roster_ecr": value.get("ros_ecr") if ranked else None, "candidate_range": None, "roster_range": None}
    cross = position != add["position"]
    after = count - (1 if cross else 0)
    strong = (replacement or {}).get("state") == "STRONG"
    replace_text = f" {replacement['label']}: {replacement['reason']}" if strong else (
        " This is the league's final fantasy week, so no later week is given up." if _is_final_week(context) else "")
    reason = (f"{why}; {position} depth stays at {after} of {target} after the release.{later}{replace_text} {safety['reason']}"
              + (" Ranks are not compared across positions." if cross else ""))
    starter = member["is_starter"] is True  # final week only (R2): a starter who cannot play; bench releases keep LOW_COST_BENCH
    change = _starter_lineup_change(add, member, context, safety) if starter else None
    if change:
        reason = f"{reason} {change}"
    return {**({"lineup_change": change} if change else {}),"player_id": member["id"], "player": member["name"], "position": position, "basis": "low_week_cost",
            "role": "CANNOT_PLAY_STARTER" if starter else "LOW_COST_BENCH",
            "add_ecr": None, "drop_ecr": value.get("ros_ecr") if ranked else None, "ros_comparison": dict(stub), "materiality": dict(stub),
            "safety": safety, "ros_value": value, "cannot_play": why, "rule_id": LOW_COST_DROP_RULE_ID, "rule": LOW_COST_DROP_RULE + (LOW_COST_STARTER_RULE if starter else ""),
            "surplus": {"position": position, "count": count, "count_after": after, "depth_target": target}, "cross_position_release": cross,
            "replacement": dict(replacement) if replacement else None,
            "reason": reason}


def _weakest_remaining_bench(position, context):
    """The weakest rest-of-season-ranked bench player at one position still on the roster after the higher-priority moves, else None."""
    remaining = [model for model in context["active"] if model["is_starter"] is False and model["position"] == position
                 and model["id"] not in context["used_drops"] and _ranked(model["ros_rank"])]
    return max(remaining, key=lambda model: (model["ros_rank"]["ecr"], model["name"], model["id"])) if remaining else None


def _cross_position_add(intent, context):
    """Candidate side of waiver.cross_position_drop.v1 as (basis or None, evidence, note).

    The note is None when the same-position explanation already says why (the displaced player was weighed and kept).
    """
    add, needs = intent["add"], context.get("needs") or {}
    position = add["position"]
    count, target = _position_count(position, context), ((needs.get("positions") or {}).get(position) or {}).get("depth_target")
    displaced = intent.get("replaced") if intent["kind"] == "MUST_FILL" else intent.get("over")
    if intent["kind"] == "DEPTH_UPGRADE" and displaced is not None and displaced["id"] in context["used_drops"]:
        # The weakest bench player was already released by a higher-priority move; compare with the weakest one still on the roster.
        displaced = _weakest_remaining_bench(position, context)
    evidence = {"player_id": add["id"], "player": add["name"], "position": position, "kind": intent["kind"], "count": count, "depth_target": target,
                "displaced": {"player_id": displaced["id"], "player": displaced["name"], "position": displaced["position"]} if displaced else None,
                "current_week_separation": (intent.get("materiality") or {}).get("state") if intent["kind"] == "CURRENT_WEEK_UPGRADE" else None,
                "ros_comparison": None, "ros_materiality": None}
    if needs.get("state") != "AVAILABLE":
        note = f"A release at a different position is not evaluated: {needs.get('reason')}" if needs.get("state") == "CONTRADICTORY" else None
        return None, evidence, note
    if add.get("health_state") != "HEALTHY":
        return None, evidence, None
    if intent["kind"] == "MUST_FILL":
        return "REQUIRED_SLOT_FILL", evidence, None
    if displaced is None:
        return None, evidence, None
    comparison = compare_ros_values(add["ros_value"], displaced["ros_value"], candidate_name=add["name"], roster_name=displaced["name"])
    evidence.update(ros_comparison=comparison,
                    ros_materiality=ros_materiality(add["ros_value"], displaced["ros_value"], candidate_name=add["name"], roster_name=displaced["name"]))
    if comparison["state"] != "CANDIDATE_BETTER":
        if _drop_hold(displaced, context) is None:
            return None, evidence, None
        return None, evidence, f"{comparison['reason']} A short-term edge does not release a player at a different position either."
    if isinstance(target, int) and count < target:
        return "VERIFIED_NEED", evidence, None
    if evidence["current_week_separation"] == "UNANIMOUS":
        return "UNANIMOUS_STARTER_UPGRADE", evidence, None
    if evidence["ros_materiality"]["state"] == "CLEAR_EDGE":
        return "CLEAR_ROS_EDGE", evidence, None
    return None, evidence, (f"{add['name']} ranks ahead of {displaced['name']} for the rest of the season, but {position} depth is not below its supported "
                            f"target ({count} of {target}) and no horizon shows an edge every published expert agrees on, so no player at a different "
                            "position is released for him.")


def _cross_position_options(add, context):
    """For each different position with a releasable bench player, the weakest one who passes every release check, else the first check failed.

    Protected, locked, already-used, and unranked players are never released and are not reported as options (unranked is not worse).
    """
    needs = (context.get("needs") or {}).get("positions") or {}
    excluded = [model["id"] for model in context["added"]] + [add["id"]]
    options = []
    for position in POSITIONS:
        if position == add["position"]:
            continue
        members = sorted((model for model in context["active"] if model["is_starter"] is False and model["position"] == position
                          and _drop_hold(model, context) is None and model["ros_value"]["evidence_state"] == "RANKED"),
                         key=lambda model: (-model["ros_value"]["ros_ecr"], model["name"], model["id"]))
        if not members:
            continue
        count, target = _position_count(position, context), (needs.get(position) or {}).get("depth_target")
        first = None
        for member in members:
            replacement = replacement_context(member["ros_value"], member["name"], context["pools"].get(position), exclude_ids=excluded)
            option = {"player_id": member["id"], "player": member["name"], "position": position, "ros_ecr": member["ros_value"]["ros_ecr"],
                      "range": _span(member["ros_value"]), "count": count, "count_after": count - 1, "depth_target": target, "replacement": replacement,
                      "safety": None, "blocker": None, "reason": None, "_model": member}
            if not isinstance(target, int) or count - 1 < target:
                option.update(blocker="DEPTH_BELOW_TARGET", reason=f"{position} depth would fall to {count - 1}, below the supported target of {target}")
            elif replacement["state"] != "STRONG":
                option.update(blocker="REPLACEMENT_NOT_STRONG", reason=f"{replacement['label'].lower()} on waivers ({replacement['reason']})")
            else:
                option["safety"] = _post_move_safety(add, member, context)
                if option["safety"]["state"] != "SAFE":
                    option.update(blocker="LINEUP_COVERAGE", reason=option["safety"]["reason"])
            first = first or option
            if option["blocker"] is None or option["blocker"] == "DEPTH_BELOW_TARGET":
                first = option
                break
        options.append(first)
    return options


def _cross_position_drop(intent, context):
    """waiver.cross_position_drop.v1 for one add: a verified release at a different position, or the evaluation that blocked it."""
    add = intent["add"]
    basis, add_evidence, note = _cross_position_add(intent, context)
    evaluation = {"contract_id": CROSS_POSITION_CONTRACT_ID, "rule": CROSS_POSITION_RULE, "add": add_evidence, "basis": basis, "options": [], "state": None}
    result = {"drop": None, "code": None, "detail": None, "material": False, "materiality": None, "subject": None, "evaluation": evaluation, "note": None}
    if basis is None:
        evaluation["state"] = "NOT_SUPPORTED"
        result["note"] = note
        return result
    options = _cross_position_options(add, context)
    evaluation["options"] = [{key: value for key, value in option.items() if key != "_model"} for option in options]
    eligible = [option for option in options if option["blocker"] is None]
    if not eligible:
        evaluation["state"] = "NO_ELIGIBLE_RELEASE" if options else "NO_OPTIONS"
        if options:
            result["note"] = ("A release at a different position was checked: " + "; ".join(f"{option['player']} ({option['position']}) — {option['reason']}"
                                                                                          for option in options) + ".")
        return result
    # Replaceability decides between positions (more available players clearly ahead, then reaching his range); ranks are never compared.
    chosen = min(eligible, key=lambda option: (-(option["replacement"]["clearly_ahead_count"] or 0), -(option["replacement"]["comparable_count"] or 0),
                                               -(option["count_after"] - option["depth_target"]), POSITIONS.index(option["position"]), option["player"], option["player_id"]))
    evaluation.update(state="VERIFIED", chosen=chosen["player_id"])
    result.update(drop=_cross_drop_view(add, chosen, add_evidence, basis, evaluation), material=True)
    return result


def _cross_drop_view(add, option, add_evidence, basis, evaluation):
    member, replacement = option["_model"], option["replacement"]
    position, value, displaced = member["position"], member["ros_value"], add_evidence["displaced"]
    comparison = add_evidence["ros_comparison"] or {"state": "NOT_APPLICABLE", "reason": f"{add['name']} fills a required slot; no {add['position']} on your roster is displaced."}
    materiality = add_evidence["ros_materiality"] or {"state": "NOT_APPLICABLE", "label": MATERIALITY_LABELS["NOT_APPLICABLE"], "reason": comparison["reason"]}
    plural = POSITION_PLURALS.get(position, f"{position}s")
    add_text = {"REQUIRED_SLOT_FILL": f"{add['name']} fills a required {add['position']} starting slot this week",
                "VERIFIED_NEED": f"{add['name']} fills a verified {add['position']} depth need ({add_evidence['count']} rostered against a target of {add_evidence['depth_target']})",
                "UNANIMOUS_STARTER_UPGRADE": f"{add['name']} is a {add['position']} starter upgrade every published expert agrees on this week",
                "CLEAR_ROS_EDGE": f"{add['name']} is clearly ahead for the rest of the season"}[basis]
    if displaced and comparison.get("state") == "CANDIDATE_BETTER":
        add_text += (f" and ranks ahead of {displaced['player']}, who is kept, for the rest of the season ({add['position']} ROS ECR "
                     f"{comparison['candidate_ecr']:.1f} vs {comparison['roster_ecr']:.1f}; {materiality['label']})")
    reason = (f"{member['name']} is your weakest releasable {position} for the rest of the season ({position} ROS ECR {value['ros_ecr']:.1f}"
              + (f", experts {_span(value)}" if _span(value) else "") + f") at a surplus position ({option['count']} {plural} against a supported depth target of "
              f"{option['depth_target']}, leaving {option['count_after']}), and {replacement['comparable_count']} healthy available {plural} have fresh "
              f"rest-of-season expert ranges reaching his, so he is replaceable from waivers. {add_text}. {option['safety']['reason']} "
              "Ranks are not compared across positions.")
    return {"player_id": member["id"], "player": member["name"], "position": position, "basis": "cross_position", "role": "CROSS_POSITION_BENCH",
            "add_ecr": None, "drop_ecr": value["ros_ecr"], "ros_comparison": comparison, "materiality": materiality, "safety": option["safety"],
            "ros_value": value, "replacement": replacement, "add_basis": basis, "add_basis_text": CROSS_ADD_BASIS_TEXT[basis], "displaced": displaced,
            "surplus": {"position": position, "count": option["count"], "count_after": option["count_after"], "depth_target": option["depth_target"]},
            "cross_position": evaluation, "reason": reason}


def _with_add(intent, add, fallbacks):
    """The intent re-pointed at another listed option, with that option's own expert separation (and current-week urgency) recomputed."""
    updated = {**intent, "add": add, "fallbacks": list(fallbacks)[:3]}
    if intent["kind"] == "CURRENT_WEEK_UPGRADE" and not intent.get("forced_monitor"):
        separation = expert_separation(add["week_rank"], intent["over"]["week_rank"])
        updated.update(materiality=separation, urgency="MATERIAL" if separation["state"] == "UNANIMOUS" else "OPTIONAL")
    elif intent["kind"] == "DEPTH_UPGRADE":
        updated["materiality"] = expert_separation(add["ros_rank"], intent["over"]["ros_rank"])
    return updated


def _post_move_view(intent, context):
    """The intent as the manager sees it once the higher-priority moves are made. Display only: moves are resolved and verified with the
    unchanged intent.

    A DEPTH_UPGRADE names its weakest bench player before any move is resolved. When a higher-priority move already releases him, the
    comparison is shown against the weakest ranked bench player still on the roster (the same player the cross-position check compares
    with), or against nobody when none remains. Expert separation is recomputed only while the add still ranks ahead of that player.
    """
    over = intent.get("over")
    if intent["kind"] != "DEPTH_UPGRADE" or over is None or over["id"] not in context["used_drops"]:
        return intent
    remaining = _weakest_remaining_bench(over["position"], context)
    add = intent.get("add")
    ahead = add is not None and remaining is not None and add["ros_rank"]["ecr"] < remaining["ros_rank"]["ecr"]
    return {**intent, "over": remaining, "released_over": over, "still_ahead": ahead,
            "materiality": expert_separation(add["ros_rank"], remaining["ros_rank"]) if ahead else None}


def _depth_why(add, shown):
    position, over = shown["position"], shown.get("over")
    if over is None:
        return (f"Rest-of-season {position} consensus rank {add['ros_rank']['ecr']:.1f} (lower is better); no ranked bench {position} is left to compare "
                "after the higher-priority moves.")
    return f"Rest-of-season {position} consensus rank {add['ros_rank']['ecr']:.1f} vs {over['ros_rank']['ecr']:.1f} for your weakest bench {position} (lower is better)."


def _horizon_views(intent, move, context, outcome=None):
    """Current week, rest of season, ROS materiality and replacement context for one move; they are never collapsed into one value.

    The rest-of-season comparison is made against the player who would leave the roster: the verified drop, otherwise the release
    that was blocked as not material, otherwise the player the candidate would replace.
    """
    ros = context["ros"]
    add, kind, drop = intent.get("add"), intent["kind"], move.get("drop")
    target = intent.get("over") or intent.get("replaced") or intent.get("slot_player")
    blocked = (outcome or {}).get("subject")
    if kind == "CURRENT_WEEK_UPGRADE":
        current = {"state": "CANDIDATE_BETTER", "add_ecr": add["week_rank"]["ecr"], "roster_ecr": target["week_rank"]["ecr"], "roster": target["name"],
                   "text": f"{add['name']} ECR {add['week_rank']['ecr']:.1f} vs {target['name']} ECR {target['week_rank']['ecr']:.1f}: {add['name']} is stronger this week."}
    elif kind == "MUST_FILL":
        occupant = intent.get("slot_player")
        filler = (f"{add['name']} (ECR {add['week_rank']['ecr']:.1f})" if add and _ranked(add["week_rank"]) else add["name"] if add else "No verified player")
        current = {"state": "SLOT_FILL", "text": (f"{occupant['name']} cannot play this week; " if occupant else "The slot is empty; ") + f"{filler} fills the {intent.get('slot')} slot."}
    else:
        current = {"state": "NOT_COMPARED", "text": "Bench depth move: your current-week lineup is unchanged."}
    materiality = None
    cross = bool(drop) and drop.get("basis") == "cross_position"
    low = bool(drop) and drop.get("basis") == "low_week_cost"
    final = bool(drop) and drop.get("basis") == "final_week"
    # R2: in the final week a move without a this-week release (MONITOR, open-spot ADD) argues this week only; no later week is protected.
    final_only = _is_final_week(context) and not final and not cross and not low
    # R3: a final-week low-cost release (bench or cannot-play starter) also gives up no later week, so its REST OF SEASON row is the final-week line.
    low_final = low and _is_final_week(context)
    if final:
        # waiver.final_week_drop.v1: no later fantasy week exists, so no rest-of-season comparison is made or shown as a reason.
        rest = {**drop["ros_comparison"], "roster": drop["player"], "text": drop["ros_comparison"]["reason"], "final_week": True}
    elif final_only or low_final:
        rest = {"state": "NOT_APPLICABLE", "label": "FINAL FANTASY WEEK", "roster": None, "text": FINAL_WEEK_REST_TEXT, "final_week": True}
    elif ros["state"] != "AVAILABLE":
        rest = {"state": ros["state"], "text": ros["reason"]}
    elif cross:
        # A cross-position release keeps the displaced player; the rest-of-season comparison stays at the candidate's own position.
        rest = {**drop["ros_comparison"], "roster": (drop.get("displaced") or {}).get("player"), "text": drop["ros_comparison"]["reason"]}
        materiality = drop["materiality"] if (drop.get("displaced") or {}).get("player") else None
    elif drop and not low:
        rest = {**drop["ros_comparison"], "roster": drop["player"], "text": drop["ros_comparison"]["reason"]}
        materiality = drop["materiality"]
    elif add and blocked is not None:
        comparison = compare_ros_values(add["ros_value"], blocked["ros_value"], candidate_name=add["name"], roster_name=blocked["name"])
        rest = {**comparison, "roster": blocked["name"], "text": comparison["reason"]}
        materiality = outcome["materiality"]
    elif add and target:
        comparison = compare_ros_values(add["ros_value"], target["ros_value"], candidate_name=add["name"], roster_name=target["name"])
        rest = {**comparison, "roster": target["name"], "text": comparison["reason"]}
        materiality = ros_materiality(add["ros_value"], target["ros_value"], candidate_name=add["name"], roster_name=target["name"])
    else:
        rest = {"state": "NOT_APPLICABLE", "text": "No same-position rest-of-season comparison applies to this move."}
    rest.update(source=ros["source"], source_date=ros["source_date"], freshness_state=ros["freshness_state"])
    subject = ({"ros_value": drop["ros_value"], "name": drop["player"]} if drop else {"ros_value": blocked["ros_value"], "name": blocked["name"]} if blocked is not None
               else {"ros_value": target["ros_value"], "name": target["name"]} if target else None)
    replacement = None
    if subject is not None and ros["state"] == "AVAILABLE":
        replacement = replacement_context(subject["ros_value"], subject["name"], context["pools"].get(subject["ros_value"]["position"]),
                                          exclude_ids=[model["id"] for model in context["added"]])
    clear = (materiality or {}).get("state") == "CLEAR_EDGE"
    if final:
        combination = "FINAL_WEEK"
        lead = (f"Fills a required {intent.get('slot') or add['position']} slot in the championship week" if kind == "MUST_FILL"
                else f"Championship-week upgrade over {target['name']}" + (", who stays on your roster" if drop.get("cross_position_release") else ""))
        impact = f"{lead}; {drop['player']} ({drop['position']}) is released; no later fantasy week exists, so rest-of-season value is not weighed"
    elif final_only:
        combination, impact = "FINAL_WEEK", _final_week_impact(intent, move, target)
    elif cross:
        combination = "CROSS_POSITION_RELEASE"
        released = f"{drop['player']} ({drop['position']}), surplus depth with strong waiver replacement, is released"
        if kind == "MUST_FILL":
            impact = f"Fills a required {intent.get('slot') or add['position']} slot this week; {released}"
        elif kind == "DEPTH_UPGRADE":
            kept = (drop.get("displaced") or {}).get("player") or target["name"]
            impact = f"Adds {add['position']} depth for the rest of the season while {kept} stays; your current-week lineup is unchanged; {released}"
        else:
            impact = (f"Current-week upgrade over {target['name']}, who stays as {add['position']} depth; for the rest of the season {add['name']} also ranks "
                      f"ahead of him ({(materiality or {}).get('label') or 'materiality unverified'}); {released}")
    elif low:
        combination = "LOW_COST_RELEASE"
        lead = (f"Fills a required {intent.get('slot') or add['position']} slot this week" if kind == "MUST_FILL"
                else f"Current-week upgrade over {target['name']}, who stays on your roster")
        impact = f"{lead}; {drop['player']} ({drop['position']}) is released because he cannot play this week ({drop['cannot_play'].lower()})"
    elif kind == "MUST_FILL":
        combination, impact = "REQUIRED_SLOT_FILL", "Fills a required starter slot this week"
        if clear and drop:
            impact += f"; {add['name']} is also clearly ahead of {drop['player']}, who is released, for the rest of the season"
    elif kind == "DEPTH_UPGRADE":
        combination = "C_DEPTH"
        if clear:
            impact = "Rest-of-season depth upgrade (bench); your current-week lineup is unchanged"
        elif target is None:
            impact = (f"Rest-of-season {add['position']} bench add; no ranked bench {add['position']} is left to compare after the higher-priority moves; "
                      "your current-week lineup is unchanged")
        else:
            spot = " for an open roster spot" if move.get("decision") == "ADD" else ""
            impact = f"Rest-of-season bench add{spot}, not a clear upgrade over {target['name']}; your current-week lineup is unchanged"
    elif rest.get("state") == "CANDIDATE_BETTER" and clear:
        combination = "A_BOTH"
        if drop and drop["player_id"] != target["id"]:
            impact = f"Current-week upgrade over {target['name']}; rest-of-season value clearly improves over {drop['player']}, who is released"
        else:
            # Overlapping current-week expert ranges (SPLIT) make this week a close call even when the rest-of-season edge is clear.
            if (intent.get("materiality") or {}).get("state") == "SPLIT":
                impact = f"Clear rest-of-season upgrade over {target['name']}; this week is a close call"
            else:
                impact = f"Current-week and clear rest-of-season upgrade over {target['name']}"
    elif rest.get("state") == "CANDIDATE_BETTER":
        combination = "A_CLOSE_ROS"
        impact = (f"Current-week upgrade; for the rest of the season the edge over {rest['roster']} is "
                  + ("a close call" if (materiality or {}).get("state") == "CLOSE_CALL" else "not verified") + ", so it does not justify a season-long release")
    elif rest.get("state") == "ROSTER_BETTER":
        combination, impact = "B_SHORT_TERM", f"Short-term current-week edge only; {rest['roster']} keeps more rest-of-season value"
    else:
        combination, impact = "D_CURRENT_WEEK_ONLY", "Current-week upgrade; rest-of-season value is not verified, so no longer-term conclusion is drawn"
    return current, rest, materiality, replacement, combination, impact


def _final_week_impact(intent, move, target):
    """Final-week IMPACT for a move without a this-week release: this week's reasoning and the real blocker; rest of season is never argued."""
    add, kind = intent.get("add"), intent["kind"]
    if kind == "MUST_FILL":
        lead = f"Fills a required {intent.get('slot') or (add or {}).get('position')} slot in the championship week"
    elif kind == "CURRENT_WEEK_UPGRADE" and add and target and _ranked(add["week_rank"]) and _ranked(target["week_rank"]):
        lead = (f"Championship-week upgrade over {target['name']} ({add['position']} ECR {add['week_rank']['ecr']:.1f} vs "
                f"{target['week_rank']['ecr']:.1f} this week)")
    else:
        lead = "Final fantasy week: judged on this week's consensus only"
    if move.get("decision") == "ADD":
        tail = "an open roster spot means nobody is released"
    elif move.get("decision") == "MONITOR" and move.get("drop_blocker"):
        tail = f"not executable yet: {FINAL_WEEK_BLOCKER_TEXT.get(move['drop_blocker'], 'no safe release is verified this week')}"
    elif move.get("decision") == "MONITOR":
        tail = f"not executable yet: {str(move.get('reason') or 'no supported add exists').rstrip('.').lower()}"
    else:
        tail = "judged on this week only"
    return f"{lead}; {tail}; no later fantasy week exists, so rest-of-season value is not weighed"


def _fallback_views(fallbacks, subject, ros_available, intent=None, context=None, open_spots=0):
    """Backups with their own ROS materiality against the same roster player and their own claim check.

    A verified drop is never inherited by a backup: each contingent claim is verified with that backup as the add. Backups are
    alternatives if the first claim fails, never cumulative claims.
    """
    views = []
    for model in fallbacks:
        view = _player_view(model, include_ros=True)
        if subject is not None and ros_available:
            materiality = ros_materiality(model["ros_value"], subject["ros_value"], candidate_name=model["name"], roster_name=subject["name"])
            view["ros_materiality"] = {"state": materiality["state"], "label": materiality["label"], "against": subject["name"]}
        if intent is not None and not intent.get("forced_monitor"):
            if open_spots > 0:
                view["claim"] = {"state": "ADD", "drop": None, "blocker": None, "reason": "An active roster spot is open, so nobody is released."}
            else:
                outcome = _safe_drop(_with_add(intent, model, []), context)
                drop = outcome["drop"]
                view["claim"] = {"state": "ADD_DROP" if drop else "MONITOR", "blocker": outcome["code"],
                                 "drop": {key: drop[key] for key in ("player_id", "player", "position", "basis")} if drop else None,
                                 "reason": drop["reason"] if drop else outcome["detail"]}
        views.append(view)
    return views


def _resolve(intent, context, open_spots):
    """One priority move. With a full roster, the first listed option (best current-week or rest-of-season order first) whose release
    passes every W3 safety check and the W4 materiality gate is recommended; an option already added by a higher-priority move is skipped."""
    ros = context["ros"]
    added = {model["id"] for model in context["added"]}
    passed_over, outcome = None, None
    if intent.get("add") is not None:
        options = [model for model in [intent["add"], *(intent.get("fallbacks") or [])] if model["id"] not in added]
        if not options:
            return None
        if options[0] is not intent["add"]:
            intent = _with_add(intent, options[0], options[1:])
        if not intent.get("forced_monitor") and open_spots <= 0:
            attempts = []
            for option in options:
                attempts.append((option, _safe_drop(_with_add(intent, option, []), context)))
                if attempts[-1][1]["drop"]:
                    break
            chosen, outcome = attempts[-1] if attempts[-1][1]["drop"] else attempts[0]
            if chosen is not intent["add"]:
                first, first_attempt = attempts[0]
                rank = first["ros_rank"] if intent["kind"] == "DEPTH_UPGRADE" else first["week_rank"]
                rank_text = (f"{first['position']} {'ROS ECR' if intent['kind'] == 'DEPTH_UPGRADE' else 'ECR'} {rank['ecr']:.1f}" if _ranked(rank) else "unranked")
                materiality = first_attempt.get("materiality")
                summary = (f"releasing {materiality['roster']} for {first['name']} is not supported: {materiality['summary'][0].lower()}{materiality['summary'][1:]}"
                           if materiality else first_attempt["detail"])
                passed_over = {"player_id": first["id"], "player": first["name"], "position": first["position"], "rank_text": rank_text,
                               "blocker": first_attempt["code"], "reason": first_attempt["detail"], "summary": summary}
                intent = _with_add(intent, chosen, [option for option in options if option is not chosen])
    add = intent.get("add")
    shown = _post_move_view(intent, context)
    move = {"kind": intent["kind"], "kind_label": KIND_LABELS[intent["kind"]], "urgency": intent["urgency"], "position": intent["position"], "slot": intent.get("slot"),
            "add": _player_view(add, include_ros=True), "over": _player_view(shown.get("over"), include_ros=True), "slot_player": _player_view(intent.get("slot_player"), include_ros=True),
            "fallbacks": [], "drop": None, "drop_state": None, "drop_blocker": None, "reason": None, "monitor_detail": None, "passed_over": passed_over,
            "materiality": shown.get("materiality"), "materiality_text": None, "trigger": intent.get("trigger"), "ordering": intent.get("ordering"), "disclosures": []}
    comparison = intent.get("candidate_comparison")
    if comparison:
        move["candidate_comparison"] = comparison
        move["disclosures"].append(f"{comparison['label']}: {comparison['why']}")
    if intent["kind"] == "MUST_FILL":
        move["why"] = f"Required: {intent['trigger_text']}."
        if intent.get("ordering") == "VERIFIED_EQUIVALENT_OPTIONS":
            move["disclosures"].append("No current consensus rank separates these options; the order is stable, not a quality ranking.")
        elif intent.get("ordering") == "ROS_TIEBREAK_PRELIMINARY":
            move["disclosures"].append("PRELIMINARY: no option has a current-week rank, so they are ordered by fresh rest-of-season consensus "
                                       "(unranked options last), not by this week's value.")
        elif intent.get("unranked_count"):
            move["disclosures"].append(f"{intent['ranked_count']} ranked option(s) ordered by current consensus; {intent['unranked_count']} unranked option(s) follow and were not used to prove superiority.")
    elif intent["kind"] == "CURRENT_WEEK_UPGRADE":
        move["why"] = f"Current-week {intent['position']} consensus rank {add['week_rank']['ecr']:.1f} vs {intent['over']['week_rank']['ecr']:.1f} (lower is better)."
    else:
        move["why"] = _depth_why(add, shown)
    if add and intent["kind"] != "DEPTH_UPGRADE":
        rank = add["week_rank"]
        move["evidence"] = {"source": rank.get("source") or CONSENSUS_SOURCE, "horizon": "this_week", "week": rank.get("week"), "source_date": rank.get("source_date"),
                            "freshness_state": rank.get("freshness_state") if _ranked(rank) else "UNAVAILABLE"}
    elif add:
        rank = add["ros_rank"]
        move["evidence"] = {"source": rank.get("source") or CONSENSUS_SOURCE, "horizon": "rest_of_season", "week": None, "source_date": rank.get("source_date"), "freshness_state": rank.get("freshness_state")}
    else:
        move["evidence"] = None
    materiality = shown.get("materiality") or {}
    over_name = (shown.get("over") or {}).get("name")
    if materiality.get("state") == "UNANIMOUS":
        move["materiality_text"] = (f"Expert ranges do not overlap: every published expert rank for {add['name']} ({materiality['candidate_range']}) is better than "
                                    f"every published expert rank for {over_name} ({materiality['roster_range']}).")
    elif materiality.get("state") == "SPLIT":
        move["materiality_text"] = f"CLOSE CALL: expert rank ranges overlap ({materiality['candidate_range']} vs {materiality['roster_range']})."
    elif materiality:
        move["materiality_text"] = "Expert rank ranges are unavailable, so how decisive this edge is cannot be verified."
    forced = intent.get("forced_monitor")
    if forced:
        move.update(decision="MONITOR", reason={"QUESTIONABLE": "HEALTH DESIGNATION PREVENTS A SUPPORTED ADD.", "FLEX_CROSS_POSITION": "CROSS-POSITION CHOICE REQUIRED.",
                                                 "NO_CANDIDATE": "NO VERIFIED AVAILABLE REPLACEMENT."}[forced], monitor_detail=intent.get("monitor_detail"), drop_state="NOT_EVALUATED",
                    state_label=MOVE_STATE_LABELS[forced], drop_safety={"state": "NOT_EVALUATED", "reason": "No supported ADD exists yet, so no release is evaluated."})
    elif open_spots > 0:
        move.update(decision="ADD", drop_state="NOT_REQUIRED", state_label=MOVE_STATE_LABELS["ADD"],
                    drop_safety={"state": "NOT_REQUIRED", "reason": "An active roster spot is open, so nobody is released."})
        move["disclosures"].append("Your roster has an open active spot, so no drop is needed.")
    elif outcome["drop"]:
        cross = outcome["drop"].get("basis") == "cross_position"
        low = outcome["drop"].get("basis") == "low_week_cost"
        final = outcome["drop"].get("basis") == "final_week"
        move.update(decision="ADD_DROP", drop=outcome["drop"], drop_state="VERIFIED",
                    state_label=MOVE_STATE_LABELS["ADD_DROP_CROSS" if cross else "ADD_DROP_LOW_COST" if low else "ADD_DROP_FINAL_WEEK" if final else "ADD_DROP"],
                    drop_safety={"state": "SUPPORTED", "reason": outcome["drop"]["reason"]})
        if final:
            move["confidence"] = outcome["drop"]["confidence"]
            if outcome["drop"].get("rule_id") == FINAL_WEEK_CROSS_RULE_ID:
                same = outcome.get("same_position") or {}
                move["cross_position"] = outcome["drop"]["cross_position"]
                move["disclosures"].append("Championship-week cross-position release (waiver.final_week_cross_position_drop.v1): judged on this week only; "
                                           "no later fantasy week exists, so no rest-of-season edge is required. Ranks are not compared across positions."
                                           + (f" No same-position release was verified: {same['detail']}" if same.get("detail") else ""))
                if move["confidence"] == "PRELIMINARY":
                    move["disclosures"].append(f"PRELIMINARY: {outcome['drop'].get('preliminary_reason')}.")
            else:
                move["disclosures"].append("Championship-week release (waiver.final_week_drop.v1): judged on this week's consensus only; no later fantasy week exists.")
                if move["confidence"] == "PRELIMINARY":
                    move["disclosures"].append("PRELIMINARY: expert ranges overlap; the release is supported by consensus order, not by unanimous expert separation.")
        if low and _is_final_week(context) and intent["kind"] == "CURRENT_WEEK_UPGRADE":
            # waiver.final_week_drop.v1: a final-week low-cost release carries the same confidence label as the week-rank release.
            move["confidence"] = "ESTABLISHED" if (intent.get("materiality") or {}).get("state") == "UNANIMOUS" else "PRELIMINARY"
            if move["confidence"] == "PRELIMINARY":
                move["disclosures"].append("PRELIMINARY: expert ranges for the add and the replaced starter overlap this week.")
        if low:
            move["disclosures"].append(f"Low-cost release: {outcome['drop']['player']} cannot play this week, so no rest-of-season edge is required to "
                                       "release him; his position stays at its depth target and every starting slot stays fillable."
                                       + (" Ranks are not compared across positions." if outcome["drop"].get("cross_position_release") else ""))
        if cross:
            same = outcome.get("same_position") or {}
            move["cross_position"] = outcome["drop"]["cross_position"]
            move["disclosures"].append("Cross-position release: positional ranks are never compared across positions; this release rests on the released "
                                       "player's positional surplus, his waiver replacement depth, and the post-move lineup check."
                                       + (f" No same-position release was verified: {same['detail']}" if same.get("detail") else ""))
    else:
        code = outcome["code"]
        label = code if code in ("ROS_VALUE_UNAVAILABLE", *MATERIALITY_BLOCKERS) else "NO_SAFE_DROP"
        move.update(decision="MONITOR", reason=NO_SAFE_DROP_REASON, monitor_detail=outcome["detail"], drop_state="UNVERIFIED", drop_blocker=code,
                    state_label=MOVE_STATE_LABELS[label], drop_safety={"state": "NOT_SUPPORTED", "blocker": code, "reason": outcome["detail"]})
        if outcome.get("cross_position"):
            move["cross_position"] = outcome["cross_position"]
    released = shown.get("released_over")
    if released is not None:
        position = intent["position"]
        move["released_over"] = {"player_id": released["id"], "player": released["name"], "position": released["position"]}
        move["disclosures"].append(f"{released['name']} is already released by a higher-priority move, so "
                                   + (f"this compares against your weakest bench {position} still on the roster." if shown.get("over") is not None
                                      else f"no ranked bench {position} is left to compare."))
        if move["decision"] == "MONITOR" and shown.get("over") is not None and not shown["still_ahead"]:
            move["reason"] = "NO LONGER AN UPGRADE AFTER THE HIGHER-PRIORITY MOVES."
    (move["current_week"], move["rest_of_season"], move["ros_materiality"], move["replacement_context"],
     move["value_combination"], move["impact"]) = _horizon_views(shown, move, context, outcome)
    target = (outcome or {}).get("subject") or shown.get("over") or intent.get("replaced") or intent.get("slot_player")
    cross = bool(move["drop"]) and (move["drop"].get("basis") in ("cross_position", "low_week_cost") or bool(move["drop"].get("cross_position_release")))
    # Backups are judged against the player who leaves the roster; after a cross-position release that is still the displaced same-position player.
    subject = ({"ros_value": move["drop"]["ros_value"], "name": move["drop"]["player"]} if move["drop"] and not cross
               else {"ros_value": target["ros_value"], "name": target["name"]} if target else None)
    move["fallbacks"] = _fallback_views(intent.get("fallbacks") or [], subject, ros["state"] == "AVAILABLE", intent=intent, context=context, open_spots=open_spots)
    if ros["state"] != "AVAILABLE" and intent["kind"] != "DEPTH_UPGRADE":
        move["disclosures"].append(ROS_UNAVAILABLE_LABEL)
    move["decision_label"] = DECISION_LABELS[move["decision"]]
    move["_add_model"] = add
    return move


def _depth_note(move):
    """A same-position ROS comparison that is not a meaningful upgrade (close call or unverified separation): shown under HOLD, never as churn."""
    state = "CLOSE_CALL" if move["drop_blocker"] == "ROS_EDGE_NOT_MATERIAL" else "UNVERIFIED"
    materiality = move.get("ros_materiality") or {}
    text = (f"{materiality['reason']} No release is recommended." if materiality.get("state") in ("CLOSE_CALL", "UNVERIFIED") else move["monitor_detail"])
    return {"position": move["position"], "state": state, "label": MATERIALITY_LABELS[state], "add": move["add"], "over": move["over"],
            "ros_materiality": materiality, "replacement_context": move["replacement_context"], "fallbacks": move["fallbacks"],
            "blocker": move["drop_blocker"], "detail": move["monitor_detail"], "text": text}


def _drop_status(model, move, context, candidates, value_holds=None):
    """Why one roster player is or is not releasable: SAFE, PROTECTED, or UNVERIFIED, with the actual reason.

    A release is judged with its replacement, exactly as a recommended drop is: SAFE needs an available, addable same-position
    player, not already a recommended add, who is clearly ahead for the rest of the season and keeps every starting slot covered.
    A PROTECTED status that rests only on same-position value (no available player ranks better, the only better ones are already
    recommended adds, or their expert ranges overlap his) is also recorded in value_holds; protection rules and lineup coverage are not.
    """
    def value_hold(reason):
        if value_holds is not None:
            value_holds.add(model["id"])
        return {"state": "PROTECTED", "reason": reason}

    if move:
        return {"state": "SAFE", "reason": f"Verified drop for ADD {move['add']['player']}: {move['drop']['reason']}"}
    if model["reserve"] or model["taxi"]:
        return {"state": "PROTECTED", "reason": f"On {'IR (reserve)' if model['reserve'] else 'the taxi squad'}; releasing him would not open an active roster spot."}
    if model["id"] in context["protections"]:
        return {"state": "PROTECTED", "reason": context["protections"][model["id"]]}
    if model["is_starter"] is True:
        if _is_final_week(context):
            why = _cannot_play_reason(model, context)
            if why:
                target = ((((context.get("needs") or {}).get("positions") or {}).get(model["position"]) or {}).get("depth_target"))
                depth = (f" Releasing him for a player at another position would also take {model['position']} depth below its target of {target}."
                         if isinstance(target, int) and not isinstance(target, bool) and _position_count(model["position"], context) - 1 < target else "")
                return {"state": "UNVERIFIED", "reason": f"Cannot play this week ({why}): in the league's final fantasy week he gives up nothing, but no "
                                                         f"supported add that keeps every starting slot filled was verified to release him.{depth}"}
            week = model["week_rank"]
            rank = f" ({model['position']} ECR {week['ecr']:.1f} this week)" if _ranked(week) else ""
            return {"state": "PROTECTED", "reason": f"This-week starter{rank}: in the league's final fantasy week he is released only for a same-position "
                                                    "player ranked ahead of him this week, or if he cannot play."}
        return {"state": "PROTECTED", "reason": "Current starter: released only for a same-position player who is stronger this week and clearly ahead for the rest of the season."}
    if model["context"]["lock_state"] not in DROPPABLE_LOCK_STATES:
        return {"state": "UNVERIFIED", "reason": "His game lock state could not be verified, so a release cannot be checked."}
    if _is_final_week(context):
        return _final_week_drop_status(model, context, candidates, value_hold)
    if context["ros"]["state"] != "AVAILABLE":
        return {"state": "UNVERIFIED", "reason": f"Rest-of-season value is unavailable: {context['ros']['reason']}"}
    value, position = model["ros_value"], model["position"]
    if value["evidence_state"] != "RANKED":
        return {"state": "UNVERIFIED", "reason": f"No fresh rest-of-season rank ({value['evidence_state'].replace('_', ' ').lower()}), so releasing him cannot be verified."}
    better = sorted((candidate for candidate in candidates if candidate["position"] == position and candidate["depth_addable"]
                     and candidate["ros_value"]["evidence_state"] == "RANKED" and candidate["ros_value"]["ros_ecr"] < value["ros_ecr"]),
                    key=lambda candidate: (candidate["ros_value"]["ros_ecr"], candidate["name"], candidate["id"]))
    added = {candidate["id"] for candidate in context["added"]}
    open_better = [candidate for candidate in better if candidate["id"] not in added]
    if not better:
        return value_hold(f"No available {position} has a better fresh rest-of-season rank than his {position} ROS ECR {value['ros_ecr']:.1f}, "
                          "so releasing him would give up rest-of-season value.")
    if not open_better:
        names = ", ".join(candidate["name"] for candidate in better)
        return value_hold(f"The only available {position} with a better fresh rest-of-season rank ({names}) "
                          f"{'is' if len(better) == 1 else 'are'} already a recommended add, so releasing him as well would give up rest-of-season value.")
    judged = [(candidate, ros_materiality(candidate["ros_value"], value, candidate_name=candidate["name"], roster_name=model["name"])) for candidate in open_better]
    first_loss = None
    for replacement, materiality in judged:
        if materiality["state"] != "CLEAR_EDGE":
            continue
        safety = _post_move_safety(replacement, model, context)
        if safety["state"] == "SAFE":
            return {"state": "SAFE", "reason": f"Releasable: available {replacement['name']} is clearly ahead of him for the rest of the season "
                                               f"({position} ROS ECR {replacement['ros_value']['ros_ecr']:.1f} vs {value['ros_ecr']:.1f}; expert ranges "
                                               f"{materiality['candidate_range']} vs {materiality['roster_range']} do not overlap) and the lineup stays covered; "
                                               "no current move uses this release."}
        first_loss = first_loss or safety["reason"]
    if first_loss:
        return {"state": "PROTECTED", "reason": first_loss}
    best = judged[0][0]
    if any(materiality["state"] == "CLOSE_CALL" for _, materiality in judged):
        return value_hold(f"Available {position} players rank ahead of him (best: {best['name']}, {position} ROS ECR {best['ros_value']['ros_ecr']:.1f} "
                          f"vs his {value['ros_ecr']:.1f}), but none is clearly ahead: their expert ranges overlap his, so releasing him would not be a meaningful upgrade.")
    return {"state": "UNVERIFIED", "reason": f"Available {position} players rank ahead of him (best: {best['name']}), but expert ranges are unavailable, "
                                             "so consensus separation cannot be verified."}


def _final_week_drop_status(model, context, candidates, value_hold):
    """waiver.final_week_drop.v1 drop status for a bench player: judged on this week's consensus only (no later fantasy week exists).
    A player who cannot play is releasable when the lineup stays covered; an unranked player is kept; a ranked player is releasable only
    when an available, addable same-position player ranks ahead of him this week with non-overlapping expert ranges."""
    position, week = model["position"], model["week_rank"]
    why = _cannot_play_reason(model, context)
    if why:
        safety = _post_move_safety(None, model, context)
        if safety["state"] == "SAFE":
            return {"state": "SAFE", "reason": f"Releasable: {why[0].lower()}{why[1:]} in the league's final fantasy week, so releasing him gives up nothing "
                                               "and the lineup stays covered; no current move uses this release."}
        return {"state": "PROTECTED", "reason": safety["reason"]}
    if not _ranked(week):
        return value_hold("This-week depth option: he has no fresh current-week consensus rank, so he is not treated as worse and is kept.")
    label = f"{position} ECR {week['ecr']:.1f} this week"
    better = sorted((candidate for candidate in candidates if candidate["position"] == position and candidate["depth_addable"]
                     and not (candidate["context"]["bye_verified"] and candidate["context"]["on_bye"])
                     and _ranked(candidate["week_rank"]) and candidate["week_rank"]["ecr"] < week["ecr"]),
                    key=lambda candidate: (candidate["week_rank"]["ecr"], candidate["name"], candidate["id"]))
    added = {candidate["id"] for candidate in context["added"]}
    open_better = [candidate for candidate in better if candidate["id"] not in added]
    if not better:
        return value_hold(f"This-week depth option ({label}): no available {position} ranks ahead of him this week.")
    if not open_better:
        names = ", ".join(candidate["name"] for candidate in better)
        return value_hold(f"This-week depth option ({label}): the only available {position} ranked ahead of him this week ({names}) "
                          f"{'is' if len(better) == 1 else 'are'} already a recommended add.")
    first_loss, split = None, False
    for replacement in open_better:
        separation = expert_separation(replacement["week_rank"], week)
        if separation["state"] != "UNANIMOUS":
            split = split or separation["state"] == "SPLIT"
            continue
        safety = _post_move_safety(replacement, model, context)
        if safety["state"] == "SAFE":
            return {"state": "SAFE", "reason": f"Releasable: available {replacement['name']} ranks ahead of him this week ({position} ECR "
                                               f"{replacement['week_rank']['ecr']:.1f} vs {week['ecr']:.1f}; expert ranges {separation['candidate_range']} vs "
                                               f"{separation['roster_range']} do not overlap) and the lineup stays covered; no current move uses this release."}
        first_loss = first_loss or safety["reason"]
    if first_loss:
        return {"state": "PROTECTED", "reason": first_loss}
    best = open_better[0]
    if split:
        return value_hold(f"This-week depth option ({label}): available {position} players rank ahead of him this week (best: {best['name']}, "
                          f"{position} ECR {best['week_rank']['ecr']:.1f}), but their expert ranges overlap his, so releasing him is not a clear upgrade.")
    return {"state": "UNVERIFIED", "reason": f"Available {position} players rank ahead of him this week (best: {best['name']}), but expert ranges are "
                                             "unavailable, so the separation cannot be verified."}


def _ros_value_block(models, candidate_models, moves, context):
    verified = {move["drop"]["player_id"]: move for move in moves if move.get("drop")}

    def coverage(group):
        by_position, states = {}, {}
        for model in group:
            state = model["ros_value"]["evidence_state"]
            states[state] = states.get(state, 0) + 1
            bucket = by_position.setdefault(model["position"], {"ranked": 0, "unranked": 0, "materiality_capable": 0})
            bucket["ranked" if state == "RANKED" else "unranked"] += 1
            bucket["materiality_capable"] += model["ros_value"]["range_state"] == "VALID"
        return {"ranked": sum(bucket["ranked"] for bucket in by_position.values()), "unranked": sum(bucket["unranked"] for bucket in by_position.values()),
                "materiality_capable": sum(bucket["materiality_capable"] for bucket in by_position.values()), "by_position": by_position, "states": states}

    value_holds = set()
    drop_status = {model["id"]: _drop_status(model, verified.get(model["id"]), context, candidate_models, value_holds) for model in models}
    return {"roster": {model["id"]: model["ros_value"] for model in models}, "candidates": {model["id"]: model["ros_value"] for model in candidate_models},
            "drop_status": drop_status, "no_same_position_upgrade": sorted(value_holds),
            "protected": dict(context["protections"]), "coverage": {"roster": coverage(models), "candidates": coverage(candidate_models)}}


def _replacement_block(context):
    """waiver.replacement_context.v1 for the page: per-position pools without players already recommended as adds, each position's
    weakest rest-of-season-ranked active player as its reference, and every active player's own context."""
    added = {model["id"] for model in context["added"]}
    positions = {}
    for position, pool in context["pools"].items():
        comparison = [entry for entry in pool["comparison"] if entry["player_id"] not in added]
        remaining = {"position": position, "comparison": comparison, "best_available": comparison[:3],
                     "recommended_adds": [{"player_id": entry["player_id"], "player": entry["player"]} for entry in pool["comparison"] if entry["player_id"] in added],
                     "counts": {**pool["counts"], "recommended_adds_excluded": len(pool["comparison"]) - len(comparison), "remaining": len(comparison)}}
        ranked = [model for model in context["active"] if model["position"] == position and model["ros_value"]["evidence_state"] == "RANKED"]
        reference = max(ranked, key=lambda model: (model["ros_value"]["ros_ecr"], model["name"], model["id"])) if ranked else None
        remaining["reference"] = ({"player": reference["name"], "player_id": reference["id"], "is_starter": reference["is_starter"], "ros_value": reference["ros_value"],
                                   "context": replacement_context(reference["ros_value"], reference["name"], remaining)} if reference else None)
        positions[position] = remaining
    players = {model["id"]: replacement_context(model["ros_value"], model["name"], positions.get(model["position"])) for model in context["active"]}
    return {"contract_id": REPLACEMENT_CONTEXT_CONTRACT_ID, "rule": REPLACEMENT_RULE, "positions": positions, "players": players}


DROP_CANDIDATE_ORDER = {"VERIFIED_DROP": 0, "RELEASABLE": 1, "KEEP": 2, "UNVERIFIED": 3}
DROP_CANDIDATE_LABELS = {"VERIFIED_DROP": "VERIFIED DROP", "RELEASABLE": "RELEASABLE IF THE SPOT IS NEEDED", "KEEP": "KEEP", "UNVERIFIED": "NOT EVALUATED"}
DROP_CANDIDATES_RULE = ("Bench players ordered from most to least expendable by verified evidence, never by a score: verified drops of priority moves first; "
                        "then players whose release keeps their position at its supported depth target and who have STRONG waiver replacement depth "
                        "(more available players clearly ahead, then more whose expert range reaches his); then players to keep; then players without "
                        "a fresh rest-of-season rank, who are not treated as worse. Each entry is an alternative, not a cumulative plan.")


DROP_CANDIDATES_FINAL_WEEK_RULE = ("League's final fantasy week: bench players are ordered by this week's evidence only, never by rest of season: verified "
                                   "drops of priority moves first; then releasable players (position stays at its depth target and the lineup stays "
                                   "covered) who cannot play this week, then the worst this-week consensus rank; players without a fresh this-week rank "
                                   "are kept. Each entry is an alternative, not a cumulative plan.")


def _final_week_candidate_entry(model, count, target, context, drop_status, value_holds):
    """One final-week drop-candidate entry judged on this week only (waiver.final_week_drop.v1)."""
    position, week = model["position"], model["week_rank"]
    why = _cannot_play_reason(model, context)
    ranked = _ranked(week)
    depth_ok = isinstance(target, int) and count - 1 >= target
    safety = _post_move_safety(None, model, context)
    reasons = [(f"{position}: {count} rostered against a supported depth target of {target}" + (" (surplus)" if isinstance(target, int) and count > target else "")
                + ("; releasing him keeps the target." if depth_ok else f"; releasing him would leave {count - 1}, below the target."))]
    if why:
        reasons.append(f"{why}: in the league's final fantasy week he gives up nothing.")
    elif ranked:
        reasons.append(f"{position} ECR {week['ecr']:.1f} this week; in the final fantasy week releases are ordered by this week's consensus only.")
    else:
        reasons.append("No fresh current-week consensus rank, so he is not treated as worse and is kept.")
    if safety["state"] != "SAFE":
        reasons.append(safety["reason"])
    status = drop_status.get(model["id"]) or {}
    hard_hold = status.get("state") == "PROTECTED" and model["id"] not in value_holds
    if hard_hold and status.get("reason") and status["reason"] not in reasons:
        reasons.append(status["reason"])
    releasable = depth_ok and safety["state"] == "SAFE" and not hard_hold and bool(why or ranked)
    return {"state": "RELEASABLE" if releasable else "KEEP", "reasons": reasons, "cannot_play": why}


def _drop_candidates_block(active, moves, context, replacement, drop_status=None, value_holds=()):
    """waiver.drop_candidates.v1: the bottom of the roster, from most to least expendable, with the evidence for each player.

    One drop judgement: a player whose drop status is PROTECTED by a protection rule or a lineup-coverage loss (not only by same-position
    value) is never listed as releasable, so no player is both "to protect" and "releasable"."""
    drop_status, value_holds = drop_status or {}, set(value_holds or ())
    needs = context.get("needs") or {}
    positions = needs.get("positions") or {}
    verified = {move["drop"]["player_id"]: move for move in moves if move.get("drop")}
    independent = {**context, "used_drops": set()}
    final_week = _is_final_week(context)
    bench = [model for model in active if model["is_starter"] is False]
    weakest = {}
    for model in bench:
        if _drop_hold(model, independent) is None and model["ros_value"]["evidence_state"] == "RANKED":
            current = weakest.get(model["position"])
            if current is None or (model["ros_value"]["ros_ecr"], model["name"]) > (current["ros_value"]["ros_ecr"], current["name"]):
                weakest[model["position"]] = model
    entries = []
    for model in bench:
        position, value = model["position"], model["ros_value"]
        count = sum(1 for other in active if other["position"] == position)
        target = (positions.get(position) or {}).get("depth_target")
        own = (replacement.get("players") or {}).get(model["id"]) or {}
        week = model["week_rank"]
        entry = {"player_id": model["id"], "player": model["name"], "position": position, "team": model["context"]["team"],
                 "ros_ecr": value.get("ros_ecr"), "ros_range": _span(value) if value.get("evidence_state") == "RANKED" else None,
                 "ros_state": value.get("evidence_state"), "week_ecr": week.get("ecr") if _ranked(week) else None,
                 "count": count, "depth_target": target, "replacement_state": own.get("state"), "replacement_label": own.get("label"),
                 "comparable_count": own.get("comparable_count"), "clearly_ahead_count": own.get("clearly_ahead_count"), "priority": None, "reasons": []}
        held = _drop_hold(model, independent)
        if model["id"] in verified:
            move = verified[model["id"]]
            entry.update(state="VERIFIED_DROP", priority=move.get("priority"), reasons=[f"Verified drop for ADD {move['add']['player']}: {move['drop']['reason']}"])
        elif held:
            entry.update(state="KEEP", reasons=[held[1]])
        elif final_week and needs.get("state") == "AVAILABLE":
            entry.update(_final_week_candidate_entry(model, count, target, independent, drop_status, value_holds))
        elif context["ros"]["state"] != "AVAILABLE" or value.get("evidence_state") != "RANKED" or needs.get("state") != "AVAILABLE":
            why = (f"no fresh rest-of-season rank ({str(value.get('evidence_state') or 'unavailable').replace('_', ' ').lower()})"
                   if context["ros"]["state"] == "AVAILABLE" and value.get("evidence_state") != "RANKED" else
                   "rest-of-season value is unavailable" if context["ros"]["state"] != "AVAILABLE" else (needs.get("reason") or "team needs are unavailable"))
            entry.update(state="UNVERIFIED", reasons=[f"Not ranked here: {why}; an unranked player is not treated as worse."])
        else:
            depth_ok = isinstance(target, int) and count - 1 >= target
            replaceable = own.get("state") == "STRONG"
            # A bare release (no add) must keep every starting slot, including FLEX, fillable this week and for the season.
            safety = _post_move_safety(None, model, independent)
            reasons = [(f"{position}: {count} rostered against a supported depth target of {target}" + (" (surplus)" if count > target else "")
                        + ("; releasing him keeps the target." if depth_ok else f"; releasing him would leave {count - 1}, below the target."))]
            reasons.append(f"{own.get('label')}: {own.get('reason')}")
            if safety["state"] != "SAFE":
                reasons.append(safety["reason"])
            if weakest.get(position) is not None and weakest[position]["id"] != model["id"]:
                reasons.append(f"{weakest[position]['name']} ranks below him at {position} for the rest of the season, so he would be released first.")
            status = drop_status.get(model["id"]) or {}
            hard_hold = status.get("state") == "PROTECTED" and model["id"] not in value_holds
            if hard_hold and status.get("reason") and status["reason"] not in reasons:
                reasons.append(status["reason"])
            entry.update(state="RELEASABLE" if depth_ok and replaceable and safety["state"] == "SAFE" and not hard_hold else "KEEP", reasons=reasons)
        entry["label"] = DROP_CANDIDATE_LABELS[entry["state"]]
        entries.append(entry)
    if final_week:
        # waiver.final_week_drop.v1: players who cannot play first, then the worst this-week consensus rank; rest of season is not consulted.
        entries.sort(key=lambda entry: (DROP_CANDIDATE_ORDER[entry["state"]], entry["priority"] or 0, 0 if entry.get("cannot_play") else 1,
                                        -(entry["week_ecr"] if entry["week_ecr"] is not None else -1),
                                        POSITIONS.index(entry["position"]) if entry["position"] in POSITIONS else 9, entry["player"], entry["player_id"]))
        for rank, entry in enumerate(entries, 1):
            entry["order"] = rank
        return {"contract_id": DROP_CANDIDATES_CONTRACT_ID, "state": "AVAILABLE" if needs.get("state") == "AVAILABLE" else "PARTIAL",
                "rule": DROP_CANDIDATES_FINAL_WEEK_RULE, "players": entries}
    entries.sort(key=lambda entry: (DROP_CANDIDATE_ORDER[entry["state"]], entry["priority"] or 0, -(entry["clearly_ahead_count"] or 0),
                                    -(entry["comparable_count"] or 0), -((entry["count"] - 1 - entry["depth_target"]) if isinstance(entry["depth_target"], int) else -99),
                                    POSITIONS.index(entry["position"]) if entry["position"] in POSITIONS else 9, entry["player"], entry["player_id"]))
    for rank, entry in enumerate(entries, 1):
        entry["order"] = rank
    return {"contract_id": DROP_CANDIDATES_CONTRACT_ID, "state": "AVAILABLE" if context["ros"]["state"] == "AVAILABLE" and needs.get("state") == "AVAILABLE" else "PARTIAL",
            "rule": DROP_CANDIDATES_RULE, "players": entries}


def _kickoff_time(context):
    try:
        return datetime.fromisoformat(str(context.get("kickoff_utc")).replace("Z", "+00:00")) if context.get("kickoff_utc") else None
    except ValueError:
        return None


def _insurance_later_cost(member, context):
    """What releasing one player gives up after this week (reuses the low-cost release horizon; never a projection)."""
    week, final = context.get("week"), context.get("final_week")
    value = member["ros_value"]
    ranked = value.get("evidence_state") == "RANKED"
    if _is_final_week(context):
        return "no later week is given up (final fantasy week)"
    if isinstance(final, int) and isinstance(week, int) and week < final:
        weeks = f"Week {final}" if final == week + 1 else f"Weeks {week + 1}–{final}"
        return f"gives up {weeks} availability" + (f" ({member['position']} ROS ECR {value['ros_ecr']:.1f})" if ranked else "")
    return "later-week value is given up (final fantasy week not verified)"


def _insurance_item(position, active, candidate_models, context, drop_candidates, open_spots):
    needs = context.get("needs") or {}
    item = {"position": position, "state": "UNAVAILABLE", "label": None, "reason": None, "starter": None, "candidates": [], "options": [],
            "options_label": "alternatives — choose one, not cumulative", "trigger": None, "count": None, "required_starters": None, "depth_target": None,
            "confidence": "PRELIMINARY", "urgency": "OPTIONAL", "material": False, "disclosures": []}
    if needs.get("state") != "AVAILABLE":
        return {**item, "reason": needs.get("reason") or "Team needs are unavailable, so depth insurance is not evaluated."}
    need = (needs.get("positions") or {}).get(position) or {}
    required, target = need.get("required_starters"), need.get("depth_target")
    count = _position_count(position, context)
    item.update(count=count, required_starters=required, depth_target=target)
    if not all(isinstance(value, int) and not isinstance(value, bool) for value in (required, target)) or required <= 0:
        return {**item, "state": "NOT_APPLICABLE", "reason": f"This league has no required {position} starter with a verified depth target."}
    if count != required or count >= target:
        return {**item, "state": "NOT_APPLICABLE", "reason": f"{count} {position} rostered against {required} required starter(s) and a depth target of {target}; no insurance gap."}
    starters = sorted((model for model in active if model["position"] == position and model["is_starter"] is True and model["id"] not in context["used_drops"]),
                      key=lambda model: (model["lineup_index"] if isinstance(model["lineup_index"], int) else 99, model["name"]))
    added_starter = None
    if not starters:
        # A Priority Move that swapped the starter: the added player is the starter after the moves (his own game context is used).
        added_starter = next((model for model in context["added"] if model["position"] == position), None)
        if added_starter is None:
            return {**item, "state": "NOT_APPLICABLE", "reason": f"No {position} is starting; the must-fill check owns an empty starting slot."}
        starters = [added_starter]
    starter = starters[0]
    starter_ctx = starter["context"]
    health_fresh = starter.get("health_fresh", True) if added_starter is None else True
    item["starter"] = {"player_id": starter["id"], "player": starter["name"], "health_state": starter["health_state"], "kickoff_display": starter_ctx.get("kickoff_display"),
                       "kickoff_utc": starter_ctx.get("kickoff_utc"), "lock_state": starter_ctx.get("lock_state"), "health_as_of": starter.get("health_as_of"),
                       "added_by_priority_move": added_starter is not None}
    item["health_as_of_text"] = (f"Sleeper health status as of {_as_of_text(starter.get('health_as_of'))} (retrieval time, not report time); "
                                 "an injury during his game is not covered by this check.") if starter.get("health_as_of") else (
                                 "Sleeper health retrieval time is not recorded; an injury during his game is not covered by this check.")
    if added_starter is not None:
        item["disclosures"].append(f"{starter['name']} becomes the {position} starter through a Priority Move; insurance is judged after that move.")
    if starter_ctx.get("lock_state") == "LOCKED":
        return _insurance_after_lock(item, position, starter, candidate_models, context)
    if health_fresh and starter["health_state"] in UNUSABLE_HEALTH:
        return {**item, "state": "NOT_APPLICABLE", "reason": f"{starter['name']} cannot play this week; the must-fill check handles the empty slot."}
    at_risk = health_fresh and starter["health_state"] in HEALTH_RISK_STATES
    item["label"] = f"INSURANCE — STARTER AT RISK ({str(starter['health_state']).title()})" if at_risk else "CONDITIONAL INSURANCE"
    if not health_fresh:
        item["disclosures"].append(f"{starter['name']}'s health status is not fresh, so his risk is not verified.")
    added = {model["id"] for model in context["added"]}
    pool = [model for model in candidate_models if model["position"] == position and model["current_week_actionable"] and model["id"] not in added]
    if not pool:
        return {**item, "state": "NO_CANDIDATE", "reason": f"No healthy, verified, unlocked {position} who plays this week is available."}
    starter_kick = _kickoff_time(starter_ctx)

    def kickoff_group(model):
        kick = _kickoff_time(model["context"])
        if kick is None or starter_kick is None:
            return 2, "KICKOFF_ORDER_UNVERIFIED", "kickoff order NOT VERIFIED — CHECK SLEEPER"
        if kick > starter_kick:
            return 0, "LATE_SWAP_COVER", "late-swap cover"
        if kick == starter_kick:
            return 1, "EARLY_KICKOFF", f"same kickoff as {starter['name']}: covers only news known before kickoff ({model['context'].get('kickoff_display')})"
        return 1, "EARLY_KICKOFF", f"covers only news known before his kickoff ({model['context'].get('kickoff_display')})"

    ranked = sorted((model for model in pool if _ranked(model["week_rank"])), key=lambda model: (model["week_rank"]["ecr"], model["name"], model["id"]))
    unranked = sorted((model for model in pool if not _ranked(model["week_rank"])),
                      key=lambda model: ((0, model["ros_value"]["ros_ecr"]) if model["ros_value"].get("evidence_state") == "RANKED" else (1, 0.0), model["name"], model["id"]))
    if ranked:
        # Close ranks (expert ranges overlapping the leader's) prefer a later kickoff; everyone else stays in consensus order.
        leader = ranked[0]
        close = [model for model in ranked if model is leader or expert_separation(leader["week_rank"], model["week_rank"])["state"] == "SPLIT"]
        close.sort(key=lambda model: (kickoff_group(model)[0], model["week_rank"]["ecr"], model["name"], model["id"]))
        ranked = close + [model for model in ranked if model not in close]
    else:
        item["disclosures"].append(f"No available {position} has a current-week consensus rank; candidates are listed by rest-of-season consensus (PRELIMINARY).")
    ordered = (ranked + unranked)[:3]
    for model in ordered:
        _, kick_state, kick_text = kickoff_group(model)
        rank = model["week_rank"]
        item["candidates"].append({**_player_view(model, include_ros=True), "kickoff_utc": model["context"].get("kickoff_utc"), "kickoff_state": kick_state,
                                   "kickoff_text": kick_text, "week_ecr": rank["ecr"] if _ranked(rank) else None})
    first = ordered[0]
    starter_kickoff = starter_ctx.get("kickoff_display") or "kickoff NOT VERIFIED — CHECK SLEEPER"
    others = [model["name"] for model in ordered[1:]]
    item["trigger"] = (f"ONLY IF {starter['name']} is ruled out before {starter_kickoff}: add {first['name']}"
                       + (f" (or {' or '.join(others)})" if others else "") + f". If {starter['name']} is active: no move.")
    week, final = context.get("week"), context.get("final_week")
    if not _is_final_week(context) and isinstance(week, int) and isinstance(final, int) and week < final:
        item["trigger"] += f" This is Week {week} cover only; the Week {week + 1} {position} decision is made with Week {week + 1} ranks."
    if open_spots > 0:
        return {**item, "state": "AVAILABLE_OPEN_SPOT", "reason": "An active roster spot is open, so nobody is released."}
    by_id = {model["id"]: model for model in active}
    used = set(context["used_drops"])
    first_safe = None
    for entry in (drop_candidates or {}).get("players") or []:
        member = by_id.get(entry.get("player_id"))
        if entry.get("state") != "RELEASABLE" or member is None or member["id"] in used:
            continue
        safety = _post_move_safety(first, member, context)
        before = _position_count(member["position"], context)
        after = before - 1 + (1 if member["position"] == position else 0)
        out = _cannot_play_reason(member, context)
        option = {"player_id": member["id"], "player": member["name"], "position": member["position"], "order": entry.get("order"),
                  "depth_before": before, "depth_after": after, "depth_target": entry.get("depth_target"), "cannot_play": out,
                  "later_cost": _insurance_later_cost(member, context), "safety": {"state": safety["state"], "reason": safety["reason"]}, "first_in_order": False}
        consequence = [f"{member['position']} depth {before} → {after} (target {entry.get('depth_target')})"]
        if out:
            consequence.append(out)
        consequence.append(option["later_cost"])
        consequence.append("lineup stays covered" if safety["state"] == "SAFE" else f"lineup check fails: {safety['reason']}")
        option["consequence"] = "; ".join(consequence)
        if safety["state"] == "SAFE" and first_safe is None:
            first_safe = option
            option["first_in_order"] = True
        item["options"].append(option)
    if first_safe is None:
        return {**item, "state": "CANDIDATE_NO_RELEASE",
                "reason": "No verified release available: no engine-releasable player keeps the lineup covered, so insurance would need a release the engine does not verify."}
    return {**item, "state": "AVAILABLE_WITH_RELEASE", "reason": "Release only from the engine's releasable players, in its drop order; choose one, not cumulative."}


def _rank_validity(summary, week):
    """When this week's consensus ranks stop being fresh (upstream scrape date + the age limit; never renewed by re-downloading), or an
    explicit INSUFFICIENT line when they are not usable. Display only."""
    label = f"Week {week}" if isinstance(week, int) else "This week's"
    expires = None
    try:
        if summary.get("source_date") and isinstance(summary.get("max_age_seconds"), (int, float)):
            published = datetime.fromisoformat(str(summary["source_date"]).replace("Z", "+00:00"))
            published = published.replace(tzinfo=timezone.utc) if published.tzinfo is None else published
            expires = published + timedelta(seconds=summary["max_age_seconds"])
    except ValueError:
        expires = None
    if summary.get("state") == "AVAILABLE" and expires is not None:
        display = kickoff_display(expires)
        return {"state": "AVAILABLE", "expires_utc": expires.astimezone(timezone.utc).isoformat(), "expires_display": display,
                "text": f"{label} ranks valid until {display} (source date {summary.get('source_date')}); rank-based moves need fresh ranks, so act before then "
                        "or after a newer publication."}
    return {"state": "INSUFFICIENT", "expires_utc": None, "expires_display": None,
            "text": f"INSUFFICIENT: {label} consensus ranks are not usable ({summary.get('reason') or 'no reason recorded'}), so no rank-based move or "
                    "insurance order is supported."}


def _watchlist(result, models, active, moves):
    """One protect/monitor source for the Waiver Plan rows and the playoff view (restated from the decision; no new judgement).

    protect: bench players whose drop status is PROTECTED and whom no move or releasable entry frees: same-position value holds first,
    then rule protections (coverage, health risk, IR/taxi), then locked bench players. locked: every active player whose game has kicked
    off (his roster spot cannot change). monitor: monitored Priority Moves, health watch, depth notes, the insurance trigger, and (before
    the final week) players who are Out this week, whose next-week status matters."""
    statuses = (result.get("ros_value") or {}).get("drop_status") or {}
    value_holds = set((result.get("ros_value") or {}).get("no_same_position_upgrade") or ())
    freed = {entry["player_id"] for entry in (result.get("drop_candidates") or {}).get("players") or [] if entry.get("state") in ("VERIFIED_DROP", "RELEASABLE")}
    freed |= {move["drop"]["player_id"] for move in moves if move.get("drop")}
    groups = {"VALUE": [], "RULE": [], "LOCKED": []}
    for model in models:
        status = statuses.get(model["id"]) or {}
        if model["is_starter"] is not False or status.get("state") != "PROTECTED" or model["id"] in freed:
            continue
        kind = ("LOCKED" if model["context"].get("lock_state") == "LOCKED" else "VALUE" if model["id"] in value_holds else "RULE")
        groups[kind].append({"player_id": model["id"], "player": model["name"], "position": model["position"], "reason": status.get("reason"), "kind": kind})
    locked = [{"player_id": model["id"], "player": model["name"], "position": model["position"], "is_starter": model["is_starter"]}
              for model in active if model["context"].get("lock_state") == "LOCKED"]
    monitor = []
    for move in moves:
        if move.get("decision") == "MONITOR":
            monitor.append({"position": move["position"], "player": (move.get("add") or {}).get("player"), "kind": "MONITOR_MOVE",
                            "text": f"{(move.get('add') or {}).get('player') or move['position']} ({move['position']}) — {move.get('state_label')}"})
    for watch in result.get("health_watch") or []:
        monitor.append({"position": watch.get("position"), "player": watch.get("player"), "kind": "HEALTH_WATCH",
                        "text": f"{watch.get('player')} ({watch.get('position')}, {str(watch.get('health_state') or '').title()}) — health watch"})
    for note in result.get("depth_notes") or []:
        monitor.append({"position": note.get("position"), "player": (note.get("add") or {}).get("player"), "kind": "DEPTH_NOTE",
                        "text": f"{(note.get('add') or {}).get('player')} ({note.get('position')}) — {note.get('label')}"})
    for item in (result.get("insurance") or {}).get("items") or []:
        starter = item.get("starter") or {}
        if item.get("state") in INSURANCE_AVAILABLE_STATES:
            when = starter.get("kickoff_display") if starter.get("kickoff_utc") else KICKOFF_UNVERIFIED_TEXT
            monitor.append({"position": item["position"], "player": starter.get("player"), "kind": "INSURANCE_TRIGGER",
                            "text": f"{starter.get('player')} ({item['position']}) — status before {when} (insurance trigger)"})
        elif item.get("state") == "NEXT_WEEK_INFO":
            monitor.append({"position": item["position"], "player": starter.get("player"), "kind": "INSURANCE_TRIGGER",
                            "text": f"{starter.get('player')} ({item['position']}) — status after his game (next-week {item['position']} line, informational)"})
    week = result.get("week")
    if not _is_final_week(result) and isinstance(week, int):
        for model in active:
            if model["health_fresh"] and model["health_state"] in UNUSABLE_HEALTH:
                monitor.append({"position": model["position"], "player": model["name"], "kind": "OUT_NEXT_WEEK",
                                "text": f"{model['name']} ({model['position']}, {'Out' if model['health_state'] == 'OUT' else 'IR'}) — Week {week + 1} status"})
    return {"protect": groups["VALUE"] + groups["RULE"] + groups["LOCKED"], "locked": locked, "monitor": monitor}


def _as_of_text(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _insurance_after_lock(item, position, starter, candidate_models, context):
    """The insured starter's game has kicked off: in the final fantasy week insurance is no longer actionable; earlier, an informational
    next-week line lists the available players whose own games have not kicked off (each can still be added before his own kickoff)."""
    if _is_final_week(context):
        return {**item, "state": "NOT_APPLICABLE", "reason": f"Insurance no longer actionable — {starter['name']}'s game is locked."}
    added = {model["id"] for model in context["added"]}
    pool = [model for model in candidate_models if model["position"] == position and model["current_week_actionable"] and model["id"] not in added]
    ordered = sorted(pool, key=lambda model: ((0, model["week_rank"]["ecr"]) if _ranked(model["week_rank"]) else (1, 0.0), model["name"], model["id"]))[:3]
    week = context.get("week")
    item.update(label=f"NEXT-WEEK {position} (informational)", confidence="PRELIMINARY", urgency="INFORMATIONAL")
    for model in ordered:
        rank = model["week_rank"]
        item["candidates"].append({**_player_view(model, include_ros=True), "kickoff_utc": model["context"].get("kickoff_utc"), "kickoff_state": "OWN_WINDOW",
                                   "kickoff_text": f"addable until his own kickoff ({model['context'].get('kickoff_display') or KICKOFF_UNVERIFIED_TEXT})",
                                   "week_ecr": rank["ecr"] if _ranked(rank) else None})
    next_week = f"Week {week + 1}" if isinstance(week, int) else "next week"
    item["trigger"] = (f"{starter['name']}'s game has kicked off, so this week's insurance is closed. If he is hurt in his game, check his status for "
                       f"{next_week}; the {position}s below can still be added before their own kickoffs. Informational, not a move.")
    if not ordered:
        return {**item, "state": "NEXT_WEEK_INFO", "reason": f"{starter['name']}'s game is locked; no available {position} with an open game window is verified."}
    return {**item, "state": "NEXT_WEEK_INFO", "reason": f"{starter['name']}'s game is locked; informational next-week {position} line."}


def _insurance_block(active, candidate_models, moves, context, drop_candidates, open_spots):
    """waiver.depth_insurance.provisional.v1: optional PRELIMINARY insurance shown beside the Priority Moves; it never enters them or the verdict."""
    items = [_insurance_item(position, active, candidate_models, context, drop_candidates, open_spots) for position in INSURANCE_POSITIONS]
    state = min((item["state"] for item in items), key=INSURANCE_STATE_ORDER.index) if items else "NOT_APPLICABLE"
    return {"contract_id": INSURANCE_CONTRACT_ID, "state": state, "items": items, "rule": INSURANCE_RULE, "confidence": "PRELIMINARY", "urgency": "OPTIONAL",
            "material": False, "enters_priority_moves": False, "reason": next((item["reason"] for item in items if item["state"] == state), None)}


def _position_summary(position, status, reason, **extra):
    ranked, unranked = extra.get("ranked_candidates"), extra.get("unranked_candidates")
    summary = {"position": position, "status": status, "reason": reason, "ranked_candidates": ranked, "unranked_candidates": unranked,
               "starters": extra.get("starters") or [], "best_candidate": extra.get("best_candidate"), "locked_starters": extra.get("locked_starters") or [],
               "unranked_starters": extra.get("unranked_starters") or []}
    summary["rank_disclosure"] = (f"{ranked} ranked candidate(s) compared; {unranked} additional player(s) were unranked and were not used to prove superiority."
                                  if isinstance(ranked, int) and isinstance(unranked, int) else None)
    return summary


def _verdict_state(moves, insufficient_positions):
    if any(move["urgency"] == "REQUIRED" for move in moves) or any(
        move["kind"] == "CURRENT_WEEK_UPGRADE" and move["urgency"] == "MATERIAL" and move["decision"] in ("ADD", "ADD_DROP") for move in moves
    ):
        return "ACT"
    if moves:
        return "OPTIONAL"
    if insufficient_positions:
        return "INSUFFICIENT_EVIDENCE"
    return "PASS"


def _finish(result, state, *, global_reasons):
    moves, holds = result["moves"], result["hold_positions"]
    executable = [move for move in moves if move["decision"] in ("ADD", "ADD_DROP")]
    # A pass is a full pass only when rest-of-season depth and its materiality were evaluated too; otherwise "Save FAAB" is withheld.
    unverified_depth = sorted({note["position"] for note in result.get("depth_notes") or [] if note["state"] == "UNVERIFIED"})
    full_pass = state == "PASS" and (result.get("rest_of_season") or {}).get("state") == "AVAILABLE" and not unverified_depth
    final_week = _is_final_week(result)
    insurance = [item for item in (result.get("insurance") or {}).get("items") or [] if item.get("state") in INSURANCE_AVAILABLE_STATES]
    if final_week or insurance:
        # Final fantasy week: unspent FAAB has no later use. Insurance: an optional add exists, so "Save FAAB" would contradict it.
        full_pass = False
    if state == "BLOCKED":
        headline, detail = "BLOCKED", "Waiver recommendations are withheld because a hard safety check failed."
    elif state == "ACT":
        headline = "ACT"
        detail = f"{len(executable)} supported move(s) to make before waivers run." if executable else "A required starter slot needs a move; review the priority moves."
    elif state == "OPTIONAL":
        headline, detail = "OPTIONAL", "Supported improvements exist, but none is required and some need your judgment."
    elif state == "PASS":
        headline = "NO WAIVER MOVE RECOMMENDED"
        detail = "Your supported current roster options rank ahead of the available alternatives at the positions that could be compared."
        if (result.get("rest_of_season") or {}).get("state") != "AVAILABLE":
            detail += (" Rest-of-season depth upgrades were not evaluated because rest-of-season value is unavailable; "
                       "refresh it before deciding to save FAAB.")
        elif unverified_depth:
            detail += (f" Rest-of-season expert separation could not be verified for {', '.join(unverified_depth)} depth, "
                       "so saving FAAB is not yet supported.")
        if insurance:
            with_release = [item["position"] for item in insurance if item.get("state") != "CANDIDATE_NO_RELEASE"]
            no_release = [item["position"] for item in insurance if item.get("state") == "CANDIDATE_NO_RELEASE"]
            if with_release:
                detail += (f" Optional {'/'.join(with_release)} insurance is available (PRELIMINARY); "
                           "saving FAAB is not recommended until you decide.")
            if no_release:
                detail += (f" An optional {'/'.join(no_release)} insurance candidate exists (PRELIMINARY), but no verified release is available; "
                           "saving FAAB is not recommended until you decide.")
    else:
        headline, detail = "INSUFFICIENT EVIDENCE", "The roster comparison could not be completed, so no move or pass can be supported."
        evidence = result.get("evidence") or {}
        if not result.get("blockers") and evidence.get("this_week_blocker") == CURRENT_WEEK_NOT_YET_PUBLISHED:
            week = result.get("week")
            headline = f"WAITING FOR WEEK {week} RANKS"
            detail = (f"Week {week} consensus ranks are not published yet, so this week's starts and upgrades cannot be compared; "
                      + ("rest-of-season depth and drop safety were still checked, and no supported move resulted."
                         if (result.get("rest_of_season") or {}).get("state") == "AVAILABLE"
                         else "rest-of-season value is unavailable too, so no move or pass can be supported."))
    result["verdict"] = {
        "state": state, "headline": headline, "detail": detail, "reasons": list(dict.fromkeys(global_reasons or [])),
        "save_faab": full_pass, "save_faab_text": "Save FAAB." if full_pass else None,
        # G3: the "no later use" line is for a pass or optional state; incomplete evidence says so instead of reading as "nothing to do"; never for ACT.
        "final_week_text": (None if not final_week or executable else FINAL_WEEK_NO_ADD_TEXT if state in ("PASS", "OPTIONAL")
                            else FINAL_WEEK_INCOMPLETE_TEXT if state == "INSUFFICIENT_EVIDENCE" else None),
        "hold_text": " · ".join(holds) if holds else None,
        "counts": {"moves": len(moves), "executable": len(executable), "monitor": sum(1 for move in moves if move["decision"] == "MONITOR")},
    }
    return result


def _first_sentence(text: Any) -> str:
    text = str(text or "").strip()
    end = text.find(". ")
    return text if end < 0 else text[:end + 1]


def _plan_evidence(move: Mapping[str, Any]) -> list[str]:
    """How strong each part of a move's evidence is, in the engine's own vocabulary (no score)."""
    lines = []
    separation = (move.get("materiality") or {}).get("state")
    if move.get("kind") == "CURRENT_WEEK_UPGRADE":
        lines.append({"UNANIMOUS": "This week: every published expert ranks him ahead (expert ranges do not overlap).",
                      "SPLIT": "This week: ahead by consensus, but expert ranges overlap (close call)."}.get(separation, "This week: expert ranges unavailable."))
    elif move.get("kind") == "MUST_FILL":
        lines.append("This week: fills a required starting slot.")
    materiality = move.get("ros_materiality") or {}
    if materiality.get("label"):
        against = (move.get("rest_of_season") or {}).get("roster")
        lines.append(f"Rest of season: {materiality['label']}" + (f" vs {against}." if against else "."))
    drop = move.get("drop") or {}
    replacement = move.get("replacement_context") or {}
    if drop and replacement.get("label"):
        lines.append(f"Release: {replacement['label']} for {drop.get('player')} ({drop.get('position')}).")
    return lines


def _add_line(move: Mapping[str, Any]) -> str:
    """The move's add in the Priority Moves wording: ADD when the move is executable, CANDIDATE while it is monitored, and NO ADD RECOMMENDED
    when no player is supported (the move's monitor reason says why); never an empty or missing player."""
    add = (move.get("add") or {}).get("player")
    if not add:
        return "NO ADD RECOMMENDED"
    return f"{'CANDIDATE' if move.get('decision') == 'MONITOR' else 'ADD'} {add}"


def _plan_move(move: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not move:
        return None
    add, drop = move.get("add") or {}, move.get("drop") or {}
    claims = []
    for backup in move.get("fallbacks") or []:
        claim = backup.get("claim") or {}
        claims.append({"add": backup.get("player"), "add_id": backup.get("player_id"), "team": backup.get("team"), "position": backup.get("position"),
                       "state": claim.get("state") or "NOT_EVALUATED", "drop": (claim.get("drop") or {}).get("player"),
                       "drop_position": (claim.get("drop") or {}).get("position"), "reason": _first_sentence(claim.get("reason"))})
    return {"priority": move.get("priority"), "decision": move.get("decision"), "state_label": move.get("state_label"), "kind": move.get("kind"),
            "position": move.get("position"), "add": {"player_id": add.get("player_id"), "player": add.get("player"), "team": add.get("team"), "position": add.get("position")} if add else None,
            "add_line": _add_line(move),
            "drop": {"player_id": drop.get("player_id"), "player": drop.get("player"), "position": drop.get("position"), "basis": drop.get("basis"),
                     "cross_position_release": bool(drop.get("cross_position_release"))} if drop else None,
            "over": (move.get("over") or {}).get("player"), "why": " ".join(part for part in (move.get("why"), move.get("materiality_text")) if part),
            "improvement": move.get("impact"), "current_week": (move.get("current_week") or {}).get("text"), "rest_of_season": (move.get("rest_of_season") or {}).get("text"),
            "drop_safety": (move.get("drop_safety") or {}).get("reason"), "monitor_reason": move.get("monitor_detail"), "evidence": _plan_evidence(move),
            "claims": claims, "faab": move.get("faab") or {}, "market_lines": list((move.get("market") or {}).get("lines") or []),
            "candidate_comparison": move.get("candidate_comparison"), "urgency": move.get("urgency")}


def _plan_positions(decision: Mapping[str, Any]) -> list[dict[str, Any]]:
    moves, needs = decision.get("moves") or [], ((decision.get("team_needs") or {}).get("positions") or {})
    rows = []
    for position in POSITIONS:
        summary = (decision.get("positions") or {}).get(position) or {}
        need = needs.get(position) or {}
        at = [move for move in moves if move.get("position") == position]
        released = [move for move in moves if move.get("decision") == "ADD_DROP" and (move.get("drop") or {}).get("position") == position]
        status = summary.get("status")
        if any(move.get("decision") in ("ADD", "ADD_DROP") for move in at):
            label = "FILL" if any(move.get("kind") == "MUST_FILL" for move in at) else "UPGRADE"
        elif at:
            label = "MONITOR"
        elif status in ("BLOCKED", "NOT_APPLICABLE"):
            label = status.replace("_", " ")
        elif need.get("strategic_need") == "ADD_STARTER":
            label = "NEED"
        elif need.get("depth_status") == "ABOVE_TARGET" or released:
            label = "SURPLUS"
        elif status == "INSUFFICIENT_EVIDENCE":
            label = "UNVERIFIED"
        else:
            label = "HOLD"
        details = []
        if need.get("state") == "AVAILABLE" and status != "NOT_APPLICABLE":
            depth = {"BELOW_TARGET": " (below target)", "ABOVE_TARGET": " (surplus)", "AT_TARGET": ""}.get(need.get("depth_status"), "")
            details.append(f"{need.get('rostered_or_eligible')} rostered · depth target {need.get('depth_target')}{depth}")
        for move in at:
            add = (move.get("add") or {}).get("player") or "no add recommended"
            details.append(f"#{move.get('priority')} {move.get('state_label')}: {add}" + (f" over {move['over']['player']}" if move.get("over") else ""))
        for move in released:
            details.append(f"{move['drop']['player']} released by #{move.get('priority')}")
        for item in (decision.get("insurance") or {}).get("items") or []:
            if item.get("position") == position and item.get("state") in INSURANCE_AVAILABLE_STATES and item.get("candidates"):
                details.append(f"Optional insurance (PRELIMINARY): {item['candidates'][0]['player']}")
        if not at and summary.get("reason"):
            details.append(summary["reason"])
        rows.append({"position": position, "label": label, "status": status, "detail": " · ".join(details)})
    return rows


def _plan_faab(decision: Mapping[str, Any], move: Mapping[str, Any] | None, market: Mapping[str, Any] | None) -> dict[str, Any]:
    """FAAB evidence for the plan: the verified balance and descriptive league history only; no value-based bid is derived."""
    balance, market = decision.get("faab") or {}, dict(market or {})
    budget = (market.get("budget_context") or {})
    distribution = budget.get("distribution") or {}
    position = (move or {}).get("position")
    summary = (market.get("position_summaries") or {}).get(position) or {}
    guardrail = (move or {}).get("faab") or {}
    median = distribution.get("median_remaining") if budget.get("state") == "AVAILABLE" else None
    lines = []
    if balance.get("state") == "AVAILABLE" and balance.get("remaining") is not None:
        lines.append(f"You have ${balance.get('remaining')}" + (f" of ${balance.get('budget')}" if balance.get("budget") is not None else "") + " FAAB remaining"
                     + (f"; the league median remaining is ${median} ({distribution.get('n')}/{budget.get('total')} teams verified)" if median is not None else "")
                     + ".")
    final_week, week = decision.get("final_week"), decision.get("week")
    if isinstance(final_week, int) and final_week == week:
        lines.append("This is the league's final fantasy week: unspent FAAB has no value after this week.")
    return {"state": balance.get("state"), "budget_lines": lines, "final_week": final_week if isinstance(final_week, int) else None, "remaining": balance.get("remaining"), "budget": balance.get("budget"),
            "league_median_remaining": distribution.get("median_remaining") if budget.get("state") == "AVAILABLE" else None,
            "league_teams_verified": f"{distribution.get('n')}/{budget.get('total')}" if budget.get("state") == "AVAILABLE" else None,
            "market_state": market.get("state"), "market_label": market.get("label"), "scope": market.get("scope_text"), "position": position,
            "position_history": summary.get("text"), "contested_bids": (summary.get("contested_bids") or {}).get("text"),
            "uncontested_bids": (summary.get("uncontested_bids") or {}).get("text"),
            "player_history": next((line for line in ((move or {}).get("market") or {}).get("lines") or [] if line.startswith("Player history")), None),
            "coverage": (market.get("completeness") or {}).get("text"), "limitations": list(market.get("limitations") or []),
            "guardrail": guardrail if guardrail.get("state") == "PROVISIONAL" else None,
            "value_bid": VALUE_BID_UNAVAILABLE, "disclosure": FAAB_DISCLOSURE}


DROP_STATUS_LABELS = {"VERIFIED_DROP": "VERIFIED DROP", "SAFE": "RELEASABLE FOR A SAME-POSITION UPGRADE", "PROTECTED": "PROTECTED",
                      "NO_SAME_POSITION_UPGRADE": "NO SAME-POSITION UPGRADE", "UNVERIFIED": "UNVERIFIED"}


def roster_player_status(decision: Mapping[str, Any] | None, player_id: Any) -> dict[str, Any]:
    """The lookup's DROP STATUS and ROSTER SPOT for one rostered player, read from the shared decision (display only).

    DROP STATUS is the same-position check (waiver.ros_value.v1 drop_status): can an available player at his position replace him? ROSTER
    SPOT is waiver.drop_candidates.v1: can his spot be freed for a player at another position? A bench player kept only because no available
    player at his position is a verified rest-of-season upgrade (ros_value no_same_position_upgrade) reads NO SAME-POSITION UPGRADE, so he is
    never shown as PROTECTED beside a releasable roster spot. Every other PROTECTED status (a protection rule, a current starter, IR/taxi, or
    a release the post-move lineup check rejects) stays PROTECTED. The underlying states are unchanged.
    """
    pid = str(player_id or "")
    decision = decision or {}
    ros_value = decision.get("ros_value") or {}
    entry = next((item for item in (decision.get("drop_candidates") or {}).get("players") or [] if item.get("player_id") == pid), None)
    status = (ros_value.get("drop_status") or {}).get(pid)
    view = None
    if status:
        state = status.get("state")
        if any((move.get("drop") or {}).get("player_id") == pid for move in decision.get("moves") or []):
            key = "VERIFIED_DROP"
        elif state == "PROTECTED" and pid in set(ros_value.get("no_same_position_upgrade") or ()):
            key = "NO_SAME_POSITION_UPGRADE"
        else:
            key = state
        view = {**status, "label": DROP_STATUS_LABELS.get(key, str(state or "").replace("_", " "))}
    return {"drop_status": view, "roster_spot": entry}


MOVE_DROP_LINE_STATES = {"VERIFIED": "VERIFIED", "NOT_REQUIRED": "NOT_NEEDED", "UNVERIFIED": "NOT_VERIFIED", "NOT_EVALUATED": "NOT_EVALUATED"}
CLAIM_DROP_LINE_STATES = {"ADD_DROP": "VERIFIED", "ADD": "NOT_NEEDED", "MONITOR": "NOT_VERIFIED"}


def _drop_line(priority: Any, *, state: str, drop: Mapping[str, Any] | None, state_label: Any = None, backup: bool = False) -> dict[str, Any]:
    """What a priority ADD or backup claim does with the roster: a verified drop, no drop needed (open roster spot), a drop that is still
    required but not verified, or no release evaluated yet. The absence of a drop is never shown as missing evidence when none is needed."""
    claim = f"backup claim for Priority Move #{priority}" if backup else f"Priority Move #{priority}"
    line = {"state": state, "player_id": None, "player": None, "position": None}
    if state == "VERIFIED" and drop:
        verified = f"verified backup claim for Priority Move #{priority}" if backup else f"verified by Priority Move #{priority}"
        return {**line, "player_id": drop.get("player_id"), "player": drop.get("player"), "position": drop.get("position"),
                "text": f"{drop.get('player')} ({drop.get('position')}) — {verified}"}
    if state == "NOT_NEEDED":
        return {**line, "text": f"Not needed — open roster spot ({claim})"}
    if state == "NOT_VERIFIED":
        return {**line, "text": f"None verified ({state_label}, {claim})" if state_label else f"None verified ({claim})"}
    return {**line, "state": "NOT_EVALUATED", "text": f"Not evaluated — no supported ADD exists yet ({claim})"}


def priority_by_player(decision: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Each candidate's part in the Priority Moves (the ADD or a contingent backup claim) with its drop line, keyed by Sleeper player ID, so
    Candidate Evidence and the Player-to-Roster Checks restate the same decision. The first move that names a player wins."""
    entries: dict[str, dict[str, Any]] = {}
    for move in (decision or {}).get("moves") or []:
        priority = move.get("priority")
        if move.get("add"):
            entries.setdefault(str(move["add"].get("player_id")), {
                "role": "ADD", "priority": priority, "decision": move.get("decision"), "state_label": move.get("state_label"), "drop": move.get("drop"),
                "drop_line": _drop_line(priority, state=MOVE_DROP_LINE_STATES.get(move.get("drop_state"), "NOT_EVALUATED"), drop=move.get("drop"),
                                        state_label=move.get("state_label"))})
        for backup in move.get("fallbacks") or []:
            claim = backup.get("claim") or {}
            entries.setdefault(str(backup.get("player_id")), {
                "role": "BACKUP", "priority": priority, "claim": claim,
                "drop_line": _drop_line(priority, state=CLAIM_DROP_LINE_STATES.get(claim.get("state"), "NOT_EVALUATED"), drop=claim.get("drop"), backup=True)})
    return entries


def build_manager_plan(decision: Mapping[str, Any] | None, *, market: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """waiver.manager_plan.v1: the shared decision restated for the top of /waivers (what to do, who to add and drop, backup plan, FAAB evidence).

    Pure and read-only: it never re-derives a move, a drop, or a bid. League market history stays descriptive, so the bid line is always
    VALUE-BASED BID UNAVAILABLE unless the existing provisional K/DEF slot-fill guardrail applies.
    """
    decision = dict(decision or {})
    verdict = decision.get("verdict") or {}
    moves = decision.get("moves") or []
    executable = [move for move in moves if move.get("decision") in ("ADD", "ADD_DROP")]
    monitors = [move for move in moves if move.get("decision") == "MONITOR"]
    best = executable[0] if executable else None
    state = verdict.get("state") or "INSUFFICIENT_EVIDENCE"
    if best:
        add, drop = (best.get("add") or {}).get("player"), (best.get("drop") or {}).get("player")
        headline = f"ADD {add} · DROP {drop}" if drop else f"ADD {add} (open roster spot)"
    elif monitors:
        headline = f"MONITOR {(monitors[0].get('add') or {}).get('player') or monitors[0].get('position')} — no move is supported yet"
    elif state == "PASS":
        headline = "NO WAIVER MOVE RECOMMENDED" + (" · Save FAAB." if verdict.get("save_faab") else "")
    else:
        headline = verdict.get("headline") or state.replace("_", " ")
    candidates = [entry for entry in (decision.get("drop_candidates") or {}).get("players") or [] if entry.get("state") in ("VERIFIED_DROP", "RELEASABLE")]
    plan_best = _plan_move(best)
    insurance = [item for item in (decision.get("insurance") or {}).get("items") or [] if item.get("state") in INSURANCE_AVAILABLE_STATES]
    actions = _plan_action_rows(decision, verdict, best, monitors, insurance)
    return {"contract_id": MANAGER_PLAN_CONTRACT_ID, "state": state, "headline": headline, "detail": verdict.get("detail"), "reasons": list(verdict.get("reasons") or []),
            "best_move": plan_best, "backup_claims": (plan_best or {}).get("claims") or [], "more_moves": [_plan_move(move) for move in executable[1:]],
            "monitor": [_plan_move(move) for move in monitors], "faab": _plan_faab(decision, best or (monitors[0] if monitors else None), market),
            "drop_candidates": candidates[:3], "drop_candidates_rule": (decision.get("drop_candidates") or {}).get("rule"),
            "positions": _plan_positions(decision), "blockers": list(decision.get("blockers") or []), "submits_transactions": False, **actions}


KICKOFF_UNVERIFIED_TEXT = "NOT VERIFIED — CHECK SLEEPER"


def _option_lose_text(option, decision):
    """'<status this week>; you lose him for <weeks>' for one insurance release alternative (restated from the engine's option)."""
    week, final = decision.get("week"), decision.get("final_week")
    status = "Out this week" if option.get("cannot_play") else "can play this week"
    if _is_final_week(decision):
        return f"{status}; final fantasy week, nothing later is given up"
    if isinstance(final, int) and isinstance(week, int) and week < final:
        return f"{status}; you lose him for " + (f"Week {final}" if final == week + 1 else f"Weeks {week + 1}–{final}")
    return f"{status}; you lose him for the remaining weeks"


def _insurance_trigger_text(item):
    return str(item.get("trigger") or "").strip()


def _plan_deadline(utc, display, text):
    return (utc or "", text.format(when=display or KICKOFF_UNVERIFIED_TEXT), utc is None)


def _plan_action_rows(decision, verdict, best, monitors, insurance):
    """Action-first rows for the Waiver Plan, restated from the decision (no new decision logic, no bid, no probability). Protect and
    Monitor read the decision's watchlist, the same source as the playoff view."""
    kickoffs = decision.get("kickoffs") or {}
    week = decision.get("week")
    final = _is_final_week(decision)
    # Backup option: the optional insurance block (trigger first, then the candidates), an informational next-week line, or none needed.
    all_items = (decision.get("insurance") or {}).get("items") or []
    if insurance:
        parts = []
        for item in insurance:
            names = "; ".join(f"{cand['player']} ({cand.get('team')}, {cand.get('kickoff_text')})" for cand in item.get("candidates") or [])
            starter = item.get("starter") or {}
            health = f" {item['health_as_of_text']}" if item.get("health_as_of_text") else ""
            release = (" No verified release available." if item["state"] == "CANDIDATE_NO_RELEASE" else "")
            parts.append(f"{_insurance_trigger_text(item)} Candidates: {names}. {item['position']} insurance for {starter.get('player')} — "
                         f"{item.get('label')} (optional, PRELIMINARY).{release}{health}")
        backup = {"state": "INSURANCE", "text": " ".join(parts)}
    elif any(item.get("state") == "NEXT_WEEK_INFO" for item in all_items):
        item = next(item for item in all_items if item.get("state") == "NEXT_WEEK_INFO")
        names = "; ".join(f"{cand['player']} ({cand.get('team')}, {cand.get('kickoff_text')})" for cand in item.get("candidates") or [])
        backup = {"state": "NEXT_WEEK_INFO", "text": f"{_insurance_trigger_text(item)}" + (f" Available: {names}." if names else f" {item.get('reason')}")}
    elif final and any(item.get("state") == "NOT_APPLICABLE" and "no longer actionable" in str(item.get("reason")) for item in all_items):
        backup = {"state": "NONE", "text": next(item["reason"] for item in all_items if "no longer actionable" in str(item.get("reason")))}
    else:
        backup = {"state": "NONE", "text": "None needed"}
    # Who to drop: the move's verified drop now; insurance releases only behind the trigger, as alternatives.
    if best and best.get("drop"):
        drop_text = f"{best['drop']['player']} ({best['drop']['position']}) — part of Priority Move #{best.get('priority')}."
        if best["drop"].get("lineup_change"):
            drop_text += f" {best['drop']['lineup_change']}"
    elif best:
        drop_text = f"Nobody — open roster spot (Priority Move #{best.get('priority')})."
    else:
        drop_text = "Nobody — no Priority Move releases a player."
    insurance_drop = []
    for item in insurance:
        if item["state"] == "AVAILABLE_OPEN_SPOT":
            insurance_drop.append(f"Only if you add {item['position']} insurance: nobody (open roster spot).")
        elif item["state"] == "CANDIDATE_NO_RELEASE":
            insurance_drop.append(f"Only if you add {item['position']} insurance: no verified release available.")
        else:
            options = " or ".join(f"{option['player']} ({option['position']}; {_option_lose_text(option, decision)})"
                                  for option in item.get("options") or [] if (option.get("safety") or {}).get("state") == "SAFE")
            insurance_drop.append(f"Only if you add {item['position']} insurance: release ONE of {options} ({item.get('options_label') or 'alternatives — choose one, not cumulative'}).")
    # Who to protect / who to monitor: the shared watchlist.
    watch = decision.get("watchlist") or {}
    protect = [f"{entry['player']} ({entry['position']}) — {str(entry.get('reason') or '').strip().rstrip('.')}"
               for entry in watch.get("protect") or [] if entry.get("kind") != "LOCKED"]
    locked = [entry["player"] for entry in watch.get("locked") or []]
    if locked:
        protect.append("Locked (can't be dropped): " + ", ".join(locked))
    if not watch:
        protect = [f"{entry['player']} ({entry['position']}) — {entry['reason']}" for entry in decision.get("protect") or []]
    monitor = [entry["text"] for entry in watch.get("monitor") or []]
    # Save FAAB? The move and the spending are separate; no bid amount is invented (bid guidance stays in the FAAB line).
    if verdict.get("save_faab"):
        save = {"answer": "Yes", "reason": "No supported move and no optional insurance; rest-of-season depth was checked."}
    elif best:
        keep = ("This is the league's final fantasy week, so unspent FAAB has no later use." if final
                else f"Keep the rest for Week {week + 1}." if isinstance(week, int) else "Keep the rest for later weeks.")
        guardrail = (best.get("faab") or {}).get("state") == "PROVISIONAL"
        bid = ("Only a provisional guardrail range exists (see the FAAB line; not a projected winning bid)." if guardrail
               else "No supported bid amount exists (see the FAAB line).")
        save = {"answer": "Move recommended — bid not determined",
                "reason": (f"Priority Move #{best.get('priority')} is recommended. Whether it needs a FAAB bid is not verified (waiver claim versus "
                           f"free agent — check Sleeper). {bid} {keep}")}
    elif verdict.get("final_week_text"):
        save = {"answer": "No", "reason": verdict["final_week_text"] + "."
                + (" Optional insurance is offered (PRELIMINARY) — see Backup option; decide on it before kickoff." if insurance else "")}
    elif insurance:
        save = {"answer": "No", "reason": "Optional insurance is available (PRELIMINARY); decide on it before saving FAAB."}
    else:
        save = {"answer": "No", "reason": _first_sentence(verdict.get("detail")) or "Saving FAAB is not supported by the current evidence."}
    # Before kickoff: every deadline in time order (unverified ones last), numbered.
    deadlines = []
    for move in [move for move in decision.get("moves") or [] if move.get("decision") in ("ADD", "ADD_DROP")]:
        involved = [player for player in (move.get("add"), move.get("drop")) if player]
        known = [(kickoffs.get(player.get("player_id")) or {}) for player in involved]
        if involved and all(item.get("kickoff_utc") for item in known):
            player, item = min(zip(involved, known), key=lambda pair: pair[1]["kickoff_utc"])
            deadlines.append(_plan_deadline(item["kickoff_utc"], item.get("kickoff_display"),
                                            f"{{when}} — make Priority Move #{move.get('priority')} before {_possessive(player.get('player'))} game locks."))
        else:
            deadlines.append(_plan_deadline(None, None, f"{{when}} — Priority Move #{move.get('priority')} lock time."))
    for item in insurance:
        starter = item.get("starter") or {}
        deadlines.append(_plan_deadline(starter.get("kickoff_utc"), starter.get("kickoff_display"),
                                        f"{{when}} — {starter.get('player')} ({item['position']}) kicks off: the insurance decision must be made before then."))
    if deadlines:
        rank = decision.get("rank_validity") or {}
        if rank.get("expires_utc"):
            deadlines.append(_plan_deadline(rank["expires_utc"], rank.get("expires_display"), "{when} — " + (f"Week {week}" if isinstance(week, int) else "This week's")
                                            + " ranks expire; rank-based moves need fresh ranks after this."))
    deadlines.sort(key=lambda entry: (entry[2], entry[0]))
    lines = [f"{index}. {text}" for index, (_, text, _) in enumerate(deadlines, 1)] or ["No recommended move or insurance depends on a kickoff this week."]
    return {"backup_option": backup, "who_to_drop": {"text": drop_text, "insurance": insurance_drop}, "protect": protect, "monitor_rows": monitor,
            "save_faab": save, "before_kickoff": lines, "insurance": insurance, "rank_validity": decision.get("rank_validity")}


def selected_player_priority(decision: Mapping[str, Any] | None, player_id: Any) -> dict[str, Any] | None:
    """The Priority Moves decision involving one roster player, restated for the Waiver Move Checker so the two never diverge."""
    pid = str(player_id or "")
    if not pid or not decision:
        return None
    for move in decision.get("moves") or []:
        # A comparison re-pointed after a higher-priority release is display only; it never links the bench player to this move.
        replaced = (move.get("over") or {}).get("player_id") == pid and not move.get("released_over")
        role = ("REPLACED" if replaced else "SLOT" if (move.get("slot_player") or {}).get("player_id") == pid
                else "DROP" if (move.get("drop") or {}).get("player_id") == pid else None)
        if role:
            plan = _plan_move(move)
            primary = {"add": (move.get("add") or {}).get("player"), "add_id": (move.get("add") or {}).get("player_id"), "team": (move.get("add") or {}).get("team"),
                       "week_ecr": ((move.get("add") or {}).get("rank") or {}).get("ecr"), "ros_ecr": ((move.get("add") or {}).get("ros_value") or {}).get("ros_ecr"),
                       "state": move.get("decision"), "drop": (move.get("drop") or {}).get("player"), "drop_position": (move.get("drop") or {}).get("position")}
            options = ([primary] if move.get("add") else []) + [{"add": backup.get("player"), "add_id": backup.get("player_id"), "team": backup.get("team"),
                                    "week_ecr": (backup.get("rank") or {}).get("ecr") if (backup.get("rank") or {}).get("state") == "RANKED" else None,
                                    "ros_ecr": (backup.get("ros_value") or {}).get("ros_ecr"), "state": (backup.get("claim") or {}).get("state") or "NOT_EVALUATED",
                                    "drop": ((backup.get("claim") or {}).get("drop") or {}).get("player"),
                                    "drop_position": ((backup.get("claim") or {}).get("drop") or {}).get("position")} for backup in move.get("fallbacks") or []]
            # The selected player's own this-week consensus rank from the same evidence, and whether this executable move releases him,
            # so the Move Checker restates the move instead of reading "no upgrade" for a player the plan drops.
            # Only a this-week rank: the replaced starter's own rank, else the drop-candidate row's this-week ECR. A drop's `drop_ecr`
            # can be its rest-of-season ECR, so it is never used here; without a this-week rank the value stays None.
            over_rank = (move.get("over") or {}).get("rank") or {}
            listed = next((item for item in (decision.get("drop_candidates") or {}).get("players") or [] if str(item.get("player_id") or "") == pid), {})
            week_ecr = (over_rank.get("ecr") if (move.get("over") or {}).get("player_id") == pid and over_rank.get("state") == "RANKED"
                        else listed.get("week_ecr") if role == "DROP" else None)
            releases = move.get("decision") == "ADD_DROP" and str((move.get("drop") or {}).get("player_id") or "") == pid
            return {"state": "IN_PRIORITY_MOVE", "role": role, "move": plan, "options": options, "releases_selected": releases,
                    "executable": move.get("decision") in ("ADD", "ADD_DROP"), "drop_player": (move.get("drop") or {}).get("player"),
                    "priority": move.get("priority"), "add": (move.get("add") or {}).get("player"),
                    "selected_week_ecr": week_ecr if isinstance(week_ecr, (int, float)) and not isinstance(week_ecr, bool) else None}
    entry = next((item for item in (decision.get("drop_candidates") or {}).get("players") or [] if item.get("player_id") == pid), None)
    return {"state": "NO_PRIORITY_MOVE", "role": None, "move": None, "options": [], "drop_candidate": entry}


def production_check_release(decision: Mapping[str, Any] | None, selected_player: Mapping[str, Any] | None, candidate_id: Any) -> dict[str, Any]:
    """Whether the shared decision itself releases the selected player for this candidate.

    The Move Checker's observed-production check (selected-waiver-comparison.v1) may read ADD <candidate> → DROP <selected> only when an
    executable Priority Move, or one of its verified backup claims, adds exactly that candidate and drops exactly that player. Otherwise the
    check stays informational and this restates what the decision says about the selected player. It authorizes no release and no bid.
    """
    selected = selected_player or {}
    sid, cid = str(selected.get("player_id") or ""), str(candidate_id or "")
    name = selected.get("player") or "the selected player"
    releases = []
    for move in (decision or {}).get("moves") or []:
        priority, drop_id = move.get("priority"), str((move.get("drop") or {}).get("player_id") or "")
        if move.get("decision") == "ADD_DROP" and drop_id == sid:
            if str((move.get("add") or {}).get("player_id") or "") == cid:
                return {"state": "AUTHORIZED", "priority": priority, "text": f"verified by Priority Move #{priority}"}
            releases.append(f"Priority Move #{priority} (ADD {(move.get('add') or {}).get('player')})")
        for backup in move.get("fallbacks") or []:
            claim = backup.get("claim") or {}
            if (str(backup.get("player_id") or "") == cid and claim.get("state") == "ADD_DROP"
                    and str((claim.get("drop") or {}).get("player_id") or "") == sid):
                return {"state": "AUTHORIZED", "priority": priority, "text": f"verified backup claim for Priority Move #{priority}"}
    if releases:
        return {"state": "NOT_AUTHORIZED", "priority": None, "text": f"The waiver decision releases {name} only in {', '.join(releases)}, not for this player."}
    status = roster_player_status(decision, sid)
    drop_status, spot = status.get("drop_status") or {}, status.get("roster_spot") or {}
    parts = [f"DROP STATUS {drop_status['label']}" + (f": {drop_status['reason']}" if drop_status.get("reason") else "") if drop_status.get("label") else None,
             f"ROSTER SPOT {spot['label']}" if spot.get("label") else None]
    detail = " · ".join(part for part in parts if part)
    text = (f"The waiver decision does not release {name} ({detail})." if detail
            else f"The waiver decision has no supported release of {name}.")
    return {"state": "NOT_AUTHORIZED", "priority": None, "drop_status": drop_status.get("label"), "roster_spot": spot.get("label"), "text": text}
