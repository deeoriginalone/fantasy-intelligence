"""waiver.candidate_comparison.provisional.v1: a PRELIMINARY lean between two same-position waiver candidates in a near tie.

Used only inside the waiver engine's must-fill and this-week-upgrade intents, and only when the two best eligible candidates at one
position (QB/RB/WR/TE) both have a fresh this-week consensus rank and their published expert ranges overlap (a near tie). Outside a near
tie the consensus (ECR) order stands untouched.

It reuses the My Team experimental equal-vote rule (``services.position_decision_comparison`` / ``services.defense_decision_comparison``)
instead of duplicating it:

* FORECAST - this week's expert consensus rank only (no projection is used here; the projection input always sits out).
* OPPORTUNITY - each player's last-4-games role level from stored usage rows, same margins (share 0.03, snap 0.05) and the same
  MAX_MISSED_TEAM_GAMES staleness rule. Identity is the resolved GSIS ID only (DynastyProcess/crosswalk); unresolved players sit out.
* MATCHUP - this week's opponent's derived points allowed to the position (all 32 defenses with at least 6 games, rank gap at least 8).

The lean picks the challenger only with strictly more family votes and at least two families voting; otherwise the ECR order stands.
A failed or missing evidence read makes the observed families sit out (never zero). Nothing is weighted, scored, or turned into a
percentage; candidates are never ordered across positions.
"""
from __future__ import annotations

from typing import Any, Mapping

from services.defense_decision_comparison import EXPERIMENTAL_LIMITATION, PAST_RESULTS, SIDES
from services.defense_decision_comparison import decide_families as _decide
from services.defense_decision_comparison import expert_input as _expert_input
from services.defense_decision_comparison import forecast_family as _forecast_family
from services.position_decision_comparison import FAMILY_NAMES, MATCHUP_LABEL, POSITIONS, THRESHOLD_TEXT, THRESHOLDS
from services.position_decision_comparison import matchup_family as _matchup_family
from services.position_decision_comparison import opportunity_family as _opportunity_family

CONTRACT_ID = "waiver.candidate_comparison.provisional.v1"
LABEL = "PRELIMINARY — experimental equal-vote rule"
RULE = ("Applies only between the two best same-position eligible candidates whose this-week expert ranges overlap (a near tie). Three evidence "
        "families each cast at most one equal vote: this week's expert consensus, each player's recent opportunity (last 4 games played), and "
        "this week's opponent matchup. The lower-ranked candidate moves ahead only with strictly more votes and at least two families voting; "
        "otherwise the consensus order stands. No score, weight, or percentage is used.")
NO_PROJECTION = {"key": "WEEKLY_PROJECTION", "kind": "PROJECTION", "state": "UNAVAILABLE", "usable": False, "leans": "NONE", "generated_at": None,
                 "reason": "No projection is used in the waiver comparison; only this week's expert consensus forms the forecast family."}
UNREAD = {"state": "UNAVAILABLE", "reason": "Stored usage and points-allowed evidence was not read.", "players": {}, "allowed": {"state": "UNAVAILABLE"}}


def eligible_position(position: Any) -> bool:
    return str(position or "").upper() in POSITIONS


def candidate_view(model: Mapping[str, Any]) -> dict[str, Any]:
    """The comparison's view of one engine candidate model (only fields the reused family helpers read)."""
    rank = model.get("week_rank") or {}
    context = model.get("context") or {}
    ranked = rank.get("state") == "RANKED" and isinstance(rank.get("ecr"), (int, float))
    return {"player_id": str(model.get("id") or ""), "player": model.get("name"), "position": model.get("position"), "nfl_team": context.get("team"),
            "opponent": context.get("opponent"),
            "consensus_rank": ({"state": "AVAILABLE", "ecr": float(rank["ecr"]), "label": f"{model.get('position')} ECR {float(rank['ecr']):.1f}"} if ranked
                               else {"state": "UNAVAILABLE", "reason": "no fresh this-week consensus rank"})}


def compare_candidates(leader: Mapping[str, Any], challenger: Mapping[str, Any], *, evidence: Mapping[str, Any] | None,
                       separation: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Compare the ECR leader (CURRENT) with the next candidate (ALTERNATIVE). Returns the lean and its evidence; never raises on missing data."""
    views = {"CURRENT": candidate_view(leader), "ALTERNATIVE": candidate_view(challenger)}
    position = str(views["CURRENT"]["position"] or "").upper()
    names = {side: views[side]["player"] or views[side]["player_id"] for side in SIDES}
    evidence = evidence if isinstance(evidence, Mapping) else UNREAD
    expert = _expert_input(views, names, label_prefix=position)
    families = [_forecast_family(NO_PROJECTION, expert, names, noun="players"), _opportunity_family(views, names, evidence, position),
                _matchup_family(views, names, evidence, position)]
    decision = _decide(families, names, views, family_names=FAMILY_NAMES, noun="players")
    change = decision["state"] == "CHANGE"
    chosen, other = ("ALTERNATIVE", "CURRENT") if change else ("CURRENT", "ALTERNATIVE")
    votes = decision["votes"]
    voted = {side: [FAMILY_NAMES[family["key"]] for family in families if family["vote"] == side] for side in SIDES}
    if change:
        why = (f"{names['ALTERNATIVE']} moves ahead of {names['CURRENT']} ({LABEL}): {votes['ALTERNATIVE']} evidence families favor "
               f"{names['ALTERNATIVE']} ({', '.join(voted['ALTERNATIVE'])})" + (f"; {', '.join(voted['CURRENT'])} favors {names['CURRENT']}" if voted["CURRENT"] else "")
               + ". The expert ranges overlap, so the consensus order alone does not separate them.")
    else:
        if decision["cast"] < 2:
            detail = (f"only {decision['cast']} evidence famil{'y' if decision['cast'] == 1 else 'ies'} voted; at least 2 are needed")
        elif votes["ALTERNATIVE"] == votes["CURRENT"]:
            detail = f"the evidence families tie {votes['CURRENT']}–{votes['ALTERNATIVE']}"
        else:
            detail = f"{votes['CURRENT']} of {decision['cast']} voting families favor {names['CURRENT']}"
        why = f"Consensus order stands: {names['CURRENT']} stays ahead of {names['ALTERNATIVE']} ({detail})."
    family_rows = [{"key": family["key"], "name": FAMILY_NAMES[family["key"]], "state": family["state"],
                    "vote": names.get(family["vote"]) if family["vote"] in SIDES else None, "reason": family["reason"],
                    "details": list(family.get("details") or [])} for family in families]
    return {
        "contract_id": CONTRACT_ID, "label": LABEL, "evidence_level": "PRELIMINARY", "position": position,
        "state": "LEAN_CHANGE" if change else "ECR_ORDER_STANDS", "rule_state": decision["state"], "changes_order": change,
        "leader": {"player_id": views["CURRENT"]["player_id"], "player": names["CURRENT"], "ecr": views["CURRENT"]["consensus_rank"].get("ecr")},
        "challenger": {"player_id": views["ALTERNATIVE"]["player_id"], "player": names["ALTERNATIVE"], "ecr": views["ALTERNATIVE"]["consensus_rank"].get("ecr")},
        "chosen": names[chosen], "chosen_id": views[chosen]["player_id"], "other": names[other],
        "near_tie": {"state": (separation or {}).get("state"), "leader_range": (separation or {}).get("candidate_range"),
                     "challenger_range": (separation or {}).get("roster_range")},
        "votes": {names["CURRENT"]: votes["CURRENT"], names["ALTERNATIVE"]: votes["ALTERNATIVE"]},
        "families_compared": decision["compared"], "families_voting": decision["cast"], "families": family_rows,
        "supporting": list(decision["supporting"]), "against": list(decision["against"]), "uncertainty": list(decision["uncertainty"]),
        "why": why, "rule": RULE, "thresholds": dict(THRESHOLDS), "threshold_text": THRESHOLD_TEXT,
        "limitations": [EXPERIMENTAL_LIMITATION, PAST_RESULTS, MATCHUP_LABEL],
        "evidence_state": evidence.get("state") or "UNAVAILABLE",
    }
