"""Observed team-defense evidence (services/team_defense_evidence.py, waiver.defense_matchup_evidence.v1) and its scheduled refresh step."""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

import refresh_opportunity_evidence as refresh_module
from services import team_defense_evidence as evidence_module
from services.team_defense_evidence import (CONTRACT_ID, STAT_FIELDS, compare_week, defense_injuries, defense_matchup_view, normalize_team_weeks,
                                            publish_team_defense, read_team_defense, team_profile)

ENV = {"OPPORTUNITY_EVIDENCE_MAX_AGE_SECONDS": "86400"}
NOW = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)
SCHEDULE_SOURCE = "automated:nflverse-schedules:games.csv.gz:sha256:test"
# Six teams, three games a week (home, away). Weeks 1-6 are final, Week 7 is this week, and Weeks 8-10 are the playoffs.
ROTATION = ([("CIN", "KC"), ("JAX", "PIT"), ("LAR", "TEN")], [("PIT", "CIN"), ("KC", "LAR"), ("TEN", "JAX")],
            [("CIN", "JAX"), ("PIT", "TEN"), ("LAR", "KC")], [("TEN", "CIN"), ("KC", "PIT"), ("JAX", "LAR")],
            [("CIN", "LAR"), ("PIT", "KC"), ("JAX", "TEN")])
WEEK_GAMES = {1: ROTATION[0], 2: ROTATION[1], 3: ROTATION[2], 4: ROTATION[3], 5: ROTATION[4], 6: ROTATION[0], 7: ROTATION[0], 8: ROTATION[2],
              9: ROTATION[3], 10: ROTATION[4]}
COMPLETED, THIS_WEEK = 6, 7
PLAYOFFS = {"position": "BYE", "round_weeks": {"1": 8, "2": 9, "3": 10}}
# Per-game values in STAT_FIELDS order: the team's defense (sacks, interceptions, fumble recoveries, TDs), then its offense (sacks taken,
# interceptions thrown, fumbles lost). Pittsburgh's defense is ahead of Cincinnati's; Kansas City's offense rarely gives anything away.
DEFAULTS = {"CIN": (2, 1, 0, 0, 2, 1, 0), "PIT": (3, 1, 1, 1, 2, 1, 0), "KC": (2, 0, 0, 0, 1, 0, 0), "JAX": (2, 1, 0, 0, 3, 1, 1),
            "LAR": (2, 1, 0, 0, 2, 1, 0), "TEN": (2, 1, 0, 0, 2, 1, 1)}
NFLVERSE_CODES = {"LAR": "LA"}


def schedule(completed=COMPLETED, unfinished=()):
    return [{"week": week, "home_team": home, "away_team": away, "game_time_utc": NOW - timedelta(days=7 * (THIS_WEEK - week)),
             "result": "3" if week <= completed and (week, home) not in unfinished else None, "source": SCHEDULE_SOURCE}
            for week, games in WEEK_GAMES.items() for home, away in games]


def raw(game_week, side, other, *, overrides=None, **fields):
    """One stats_team_week row as nflverse publishes it (strings, the Rams spelled LA); `fields` overrides any column as published."""
    values = dict(zip(STAT_FIELDS, DEFAULTS[side]), **(overrides or {}))
    row = {"season": "2026", "week": str(game_week), "season_type": "REG", "team": NFLVERSE_CODES.get(side, side),
           "opponent_team": NFLVERSE_CODES.get(other, other), "game_id": f"2026_{game_week:02d}_{other}_{side}",
           **{field: str(value) for field, value in values.items()}}
    row.update(fields)
    return row


def raw_rows(through=COMPLETED, overrides=None):
    return [raw(week, team, opponent, overrides=(overrides or {}).get((week, team)))
            for week in range(1, through + 1) for home, away in WEEK_GAMES[week] for team, opponent in ((home, away), (away, home))]


def evidence_for(rows, *, through=COMPLETED, retrieved=NOW - timedelta(hours=1), authority="automated:nflverse"):
    return {"contract_id": CONTRACT_ID, "season": 2026, "through_week": through, **normalize_team_weeks(rows, season=2026, through_week=through),
            "provenance": {"source": authority, "source_authority": authority, "source_location": evidence_module.RELEASE_URL.format(season=2026),
                           "version": "stats_team_week_2026", "checksum": "sha-test", "source_recorded_at": (retrieved - timedelta(minutes=30)).isoformat(),
                           "retrieved_at": retrieved.isoformat(), "attribution": evidence_module.ATTRIBUTION}}


def stored(tmp_path, rows=None, **kwargs):
    path = tmp_path / "team-defense.json"
    publish_team_defense(path, evidence_for(raw_rows() if rows is None else rows, **kwargs))
    return path


def read(path, *, completed=COMPLETED, now=NOW, **kwargs):
    return read_team_defense(path, season=2026, schedule_rows=schedule(completed, **kwargs), environ=ENV, now=now)


def matchup(evidence, *, playoffs=PLAYOFFS, catalog=None):
    return defense_matchup_view(evidence, current={"team": "CIN", "player": "Cincinnati Bengals"}, alternative={"team": "PIT", "player": "Pittsburgh Steelers"},
                                alternative_basis="every published expert ranks them ahead", week=THIS_WEEK, playoffs=playoffs, schedule_rows=schedule(),
                                catalog=catalog or {}, week_expert="Week 7 expert ranks are not published yet.", playoff_expert="ROS consensus line")


def keys(value):
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in keys(item)}
    return set()


# Source validation: season, week, identity, duplicates, and missing values.

def test_only_completed_regular_season_rows_of_the_season_are_kept_and_every_exclusion_is_counted():
    rows = raw_rows(through=THIS_WEEK) + [raw(3, "CIN", "JAX", season="2025"), raw(3, "PIT", "TEN", season_type="POST"), raw(3, "KC", "LAR", week="x")]
    result = normalize_team_weeks(rows, season=2026, through_week=COMPLETED)
    assert result["weeks"] == [1, 2, 3, 4, 5, 6] and len(result["rows"]) == 36
    # Week 7 has not been played to completion, so its six rows are excluded, never counted as final.
    assert result["excluded"] == {"NOT_REGULAR_SEASON": 1, "OTHER_SEASON": 1, "WEEK_INVALID": 1, "WEEK_NOT_COMPLETED": 6}
    with pytest.raises(ValueError, match="NFLVERSE_TEAM_STATS_SCHEMA_UNVERIFIED: \\['sacks_suffered'\\]"):
        normalize_team_weeks([{key: value for key, value in raw(1, "CIN", "KC").items() if key != "sacks_suffered"}], season=2026, through_week=1)


def test_team_codes_are_normalized_and_an_unresolved_team_is_excluded():
    rows = raw_rows() + [raw(2, "CIN", "PIT", team="XYZ"), raw(2, "CIN", "PIT", team=""), raw(2, "CIN", "PIT", opponent_team="")]
    result = normalize_team_weeks(rows, season=2026, through_week=COMPLETED)
    assert result["excluded"] == {"TEAM_IDENTITY_UNRESOLVED": 3}
    # nflverse spells the Rams LA; the stored rows use the repository (Sleeper) code on both sides of each game.
    assert sorted(row["week"] for row in result["rows"] if row["team"] == "LAR") == [1, 2, 3, 4, 5, 6]
    assert "LA" not in {row["team"] for row in result["rows"]} | {row["opponent"] for row in result["rows"]}
    assert (result["reconciliation"]["team_games_checked"], result["reconciliation"]["opponent_row_unmatched"]) == (36, 0)
    # The cross-check compares a defense's own figures with the opposing offense's row for the same game and only counts differences.
    pair = normalize_team_weeks([raw(1, "CIN", "KC", overrides={"def_interceptions": 0}), raw(1, "KC", "CIN")], season=2026, through_week=1)
    assert pair["reconciliation"] == {"team_games_checked": 2, "opponent_row_unmatched": 0, "sack_differences": 1, "interception_differences": 1,
                                      "fumble_recovery_differences": 0}


def test_identical_duplicates_collapse_and_conflicting_duplicates_leave_the_week_incomplete(tmp_path):
    rows = raw_rows() + [raw(2, "PIT", "CIN"), raw(3, "CIN", "JAX", overrides={"def_sacks": 9})]
    result = normalize_team_weeks(rows, season=2026, through_week=COMPLETED)
    assert result["excluded"] == {"DUPLICATE_CONFLICT": 2, "DUPLICATE_IDENTICAL": 1}
    assert (3, "CIN") not in {(row["week"], row["team"]) for row in result["rows"]} and len(result["rows"]) == 35
    view = read(stored(tmp_path, rows))
    assert (view["currency"], view["completeness"], view["verified_through_week"], view["blocker"]) == ("NOT_CURRENT", "PARTIAL", 2, "TEAM_DEFENSE_PIPELINE_INCOMPLETE")
    # Partial coverage keeps only the fully verified weeks, so the figures match the "through Week 2" they are labelled with.
    assert max(row["week"] for row in view["rows"]) == 2


def test_a_missing_statistic_is_unavailable_never_zero_and_shrinks_only_its_own_sample():
    rows = raw_rows(overrides={(6, "CIN"): {"def_sacks": ""}, (5, "CIN"): {"def_sacks": "NA"}, (4, "CIN"): {"def_sacks": 0},
                               (3, "CIN"): {"fumble_recovery_opp": "-1"}})
    result = normalize_team_weeks(rows, season=2026, through_week=COMPLETED)
    assert result["missing_values"]["def_sacks"] == 2 and result["missing_values"]["fumble_recovery_opp"] == 1
    assert result["invalid_values"] == {"fumble_recovery_opp": 1}
    sacks = team_profile(result["rows"], "CIN")["metrics"]["sacks"]
    # Weeks 1-3 had 2 sacks and Week 4 a verified zero; Weeks 5-6 are unavailable, so the average is 6 / 4 games, not 6 / 6.
    assert (sacks["season"]["value"], sacks["season"]["games"], sacks["season"]["unavailable"]) == (1.5, 4, 2)
    assert (sacks["recent"]["value"], sacks["recent"]["games"], sacks["recent"]["unavailable"], sacks["recent"]["weeks"]) == (1.0, 2, 2, [3, 4, 5, 6])
    takeaways = team_profile(result["rows"], "CIN")["metrics"]["takeaways"]["season"]
    assert (takeaways["value"], takeaways["games"], takeaways["unavailable"]) == (1.0, 5, 1)


def test_sacks_takeaways_and_opponent_figures_are_per_game_averages_of_each_teams_own_rows():
    rows = normalize_team_weeks(raw_rows(overrides={(6, "PIT"): {"def_sacks": 7, "def_interceptions": 3, "fumble_recovery_opp": 1}}),
                                season=2026, through_week=COMPLETED)["rows"]
    pit, jax = team_profile(rows, "PIT"), team_profile(rows, "JAX")
    assert pit["games"] == 6 and pit["recent_weeks"] == [3, 4, 5, 6]
    assert round(pit["metrics"]["sacks"]["season"]["value"], 4) == round(22 / 6, 4) and pit["metrics"]["sacks"]["recent"]["value"] == 4.0
    assert round(pit["metrics"]["takeaways"]["season"]["value"], 4) == round(14 / 6, 4) and pit["metrics"]["takeaways"]["recent"]["value"] == 2.5
    assert (pit["interceptions"]["total"], pit["fumble_recoveries"]["total"], pit["def_tds"]["total"]) == (8, 6, 6)
    # Jacksonville's offense: 3 sacks taken and 1 interception + 1 fumble lost every game.
    assert (jax["metrics"]["sacks_allowed"]["season"]["value"], jax["metrics"]["giveaways"]["season"]["value"]) == (3.0, 2.0)


# Reading the stored file: currency, completeness, freshness, and no retrieval.

def test_the_reader_is_current_only_for_complete_schedule_matched_fresh_evidence(tmp_path, monkeypatch):
    def network(*args, **kwargs):
        raise AssertionError("reading stored evidence must never fetch")

    monkeypatch.setattr(urllib.request, "urlopen", network)
    path = stored(tmp_path)
    view = read(path)
    assert (view["currency"], view["completeness"], view["verified_through_week"], view["freshness_state"], len(view["rows"])) == ("CURRENT", "COMPLETE", 6, "FRESH", 36)
    assert view["source_recorded_at"] < view["retrieved_at"] and view["reason"].startswith("Completed games through Week 6")
    assert read(path, now=NOW + timedelta(hours=20))["currency"] == "CURRENT"
    stale = read(path, now=NOW + timedelta(days=2))
    assert (stale["currency"], stale["freshness_state"], stale["blocker"], len(stale["rows"])) == ("NOT_CURRENT", "STALE", "TEAM_DEFENSE_STALE", 36)
    # Week 7 is now final in the schedule but not yet stored: the evidence is behind, so it is not current however recently it was retrieved.
    behind = read(path, completed=THIS_WEEK)
    assert (behind["currency"], behind["completeness"], behind["verified_through_week"]) == ("NOT_CURRENT", "PARTIAL", 6)
    assert "Week 7 is not fully stored yet" in behind["reason"]
    assert read(tmp_path / "missing.json")["blocker"] == "TEAM_DEFENSE_NOT_STORED"
    (tmp_path / "corrupt.json").write_text("{not json", encoding="utf-8")
    assert (read(tmp_path / "corrupt.json")["currency"], read(tmp_path / "corrupt.json")["blocker"]) == ("BLOCKED", "TEAM_DEFENSE_UNREADABLE")
    payload = json.loads(path.read_text(encoding="utf-8"))
    (tmp_path / "manual.json").write_text(json.dumps({**payload, "provenance": {**payload["provenance"], "source_authority": "UNVERIFIED"}}), encoding="utf-8")
    assert read(tmp_path / "manual.json")["blocker"] == "TEAM_DEFENSE_SOURCE_UNVERIFIED"
    assert read_team_defense(path, season=2025, schedule_rows=schedule(), environ=ENV, now=NOW)["blocker"] == "TEAM_DEFENSE_OTHER_SEASON"
    assert read_team_defense(path, season=2026, schedule_rows=schedule(), environ={"OPPORTUNITY_EVIDENCE_MAX_AGE_SECONDS": "0"},
                             now=NOW)["blocker"] == "TEAM_DEFENSE_FRESHNESS_THRESHOLD_UNVERIFIED"


def test_a_row_whose_opponent_contradicts_the_schedule_is_never_used(tmp_path):
    rows = [row for row in raw_rows() if not (row["week"] == "2" and row["team"] == "PIT")] + [raw(2, "PIT", "KC")]
    view = read(stored(tmp_path, rows))
    assert (view["mismatched_rows"], view["verified_through_week"], view["currency"]) == (1, 1, "NOT_CURRENT")
    assert {row["week"] for row in view["rows"]} == {1}


def test_an_unfinished_game_keeps_its_whole_week_out_of_every_average(tmp_path):
    path = stored(tmp_path)
    view = read(path, unfinished={(6, "LAR")})
    assert (view["completed_through_week"], view["verified_through_week"], view["currency"]) == (5, 5, "CURRENT")
    assert max(row["week"] for row in view["rows"]) == 5 and team_profile(view["rows"], "CIN")["games"] == 5


# Publication and the scheduled refresh.

def test_publication_is_atomic_and_a_failed_or_shrinking_publication_keeps_the_previous_file(tmp_path, monkeypatch):
    path = stored(tmp_path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="NFLVERSE_TEAM_STATS_SOURCE_UNVERIFIED"):
        publish_team_defense(path, evidence_for(raw_rows(), authority="UNVERIFIED"))
    with pytest.raises(ValueError, match="NFLVERSE_TEAM_STATS_COVERAGE_REGRESSION: 6 stored team-weeks"):
        publish_team_defense(path, evidence_for(raw_rows(through=5), through=5))

    def crash(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(evidence_module.json, "dump", crash)
    with pytest.raises(OSError, match="disk full"):
        publish_team_defense(path, evidence_for(raw_rows(), retrieved=NOW))
    assert path.read_bytes() == before and sorted(item.name for item in tmp_path.iterdir()) == ["team-defense.json"]


def test_the_scheduled_refresh_publishes_team_statistics_and_a_failed_run_keeps_the_previous_file(tmp_path, monkeypatch):
    target = tmp_path / "instance" / "nflverse-team-defense.json"
    monkeypatch.setattr(refresh_module, "TEAM_DEFENSE_PATH", target)
    assert refresh_module.TEAM_DEFENSE_KEY in dict(refresh_module.STEPS)
    acquired = []

    def acquire(url, *, season, through_week):
        acquired.append((url, season, through_week))
        return evidence_for(raw_rows(through=through_week), through=through_week, retrieved=datetime.now(timezone.utc))

    monkeypatch.setattr(evidence_module, "build_team_defense_evidence", acquire)

    def run(**kwargs):
        return refresh_module.refresh_opportunity_evidence(object(), season=2026, environ=ENV, schedule=lambda connection, season: schedule(),
                                                           stored=lambda connection, season: {}, evaluate=lambda *args: {},
                                                           steps=((refresh_module.TEAM_DEFENSE_KEY, refresh_module._team_defense_step),), **kwargs)

    dry = run(dry_run=True)
    assert dry["sources"]["stats_team_week"]["state"] == "DRY_RUN" and not target.exists()
    first = run()
    entry = first["sources"]["stats_team_week"]
    assert (first["status"], first["exit_code"], entry["state"], entry["rows_published"], entry["acquired"]["source_update"]) == ("success", 0, "PUBLISHED", 36, "FIRST_PUBLICATION")
    assert acquired[-1] == (evidence_module.RELEASE_URL.format(season=2026), 2026, COMPLETED)
    assert (entry["stored"]["currency"], entry["stored"]["verified_through_week"]) == ("CURRENT", 6)
    published = target.read_bytes()

    def timeout(url, *, season, through_week):
        raise OSError("<urlopen error timed out>")

    monkeypatch.setattr(evidence_module, "build_team_defense_evidence", timeout)
    failed = run()
    entry = failed["sources"]["stats_team_week"]
    assert (failed["status"], failed["exit_code"], entry["state"], entry["stage"], entry["prior_evidence"]) == ("failed", 1, "FAILED", "acquisition", "RETAINED")
    # Nothing was written, and the stored retrieval time is the previous run's own: a failed refresh never renews freshness.
    assert target.read_bytes() == published and entry["stored"]["retrieved_at"] == json.loads(published)["provenance"]["retrieved_at"]
    assert entry["stored_before"]["rows"] == 36


# The Cincinnati vs Pittsburgh comparison.

def test_matchups_come_from_the_verified_schedule_with_home_and_away(tmp_path):
    view = matchup(read(stored(tmp_path)))
    assert {item["week"]: (item["current_game"]["text"], item["alternative_game"]["text"]) for item in view["weeks"]} == {
        7: ("vs KC", "@JAX"), 8: ("vs JAX", "vs TEN"), 9: ("@TEN", "@KC"), 10: ("vs LAR", "vs KC")}
    assert [item["label"] for item in view["weeks"]] == ["Week 7 · this week", "Week 8 · playoff round 1 (your bye in Sleeper's provisional bracket)",
                                                         "Week 9 · semifinal", "Week 10 · championship"]
    assert [(call["label"], call["scope"]) for call in view["calls"]] == [
        ("BEST WEEK 7 DEFENSE", None), ("BEST PLAYOFF DEFENSE", "Weeks 9–10, your games with Sleeper's provisional bye"), ("BEST CHAMPIONSHIP DEFENSE", "Week 10")]
    # Without the bye, the playoff call covers every round.
    first_round = matchup(read(stored(tmp_path)), playoffs={**PLAYOFFS, "position": "ROUND_1"})
    assert first_round["calls"][1]["scope"] == "Weeks 8–10"


def test_cincinnati_vs_pittsburgh_names_a_defense_only_when_every_observed_indicator_agrees(tmp_path):
    view = matchup(read(stored(tmp_path)))
    week = view["weeks"][0]
    assert {item["favors"] for item in week["indicators"]} == {"ALTERNATIVE"} and len(week["indicators"]) == 8
    assert (week["call"], view["calls"][0]["headline"]) == ("FAVORS_ALTERNATIVE", "Pittsburgh Steelers — every observed indicator favors it or is even")
    assert week["explanation"].startswith("Favoring PIT: sacks (season 3.00 vs 2.00; last 4 games 3.00 vs 2.00), takeaways (season 2.00 vs 1.00; last 4 games "
                                          "2.00 vs 1.00), opponent sacks allowed (season JAX 3.00 vs KC 1.00; last 4 games JAX 3.00 vs KC 1.00)")
    # In the playoff weeks Cincinnati faces offenses (Tennessee, the Rams) that give away more than Kansas City, Pittsburgh's opponent, so
    # those weeks are mixed and name no winner.
    assert [(call["label"], call["state"]) for call in view["calls"][1:]] == [("BEST PLAYOFF DEFENSE", "MIXED"), ("BEST CHAMPIONSHIP DEFENSE", "MIXED")]
    assert view["calls"][1]["text"] == "Week 9: no clear winner (mixed); Week 10: no clear winner (mixed). Each week's indicators are in the playoff comparison."
    # One recent statistic the other way is enough to withhold the name: Cincinnati's pass rush over its last 4 games.
    hot = matchup(read(stored(tmp_path, raw_rows(overrides={(week, "CIN"): {"def_sacks": 5} for week in (3, 4, 5, 6)}))))
    assert hot["weeks"][0]["call"] == "MIXED" and hot["calls"][0]["headline"] == "NO CLEAR WINNER — the observed indicators are mixed"
    assert "Favoring CIN: sacks (season 4.00 vs 3.00; last 4 games 5.00 vs 3.00)." in hot["weeks"][0]["explanation"]
    profile = team_profile([], "CIN")
    assert compare_week({"CIN": profile, "PIT": profile, "KC": profile, "JAX": profile}, current="CIN", alternative="PIT",
                        current_game={"opponent": "KC"}, alternative_game={"opponent": "JAX"})["call"] == "INSUFFICIENT"
    rows = normalize_team_weeks(raw_rows(), season=2026, through_week=COMPLETED)["rows"]
    same = team_profile(rows, "LAR")
    assert compare_week({"CIN": same, "PIT": same, "KC": same, "JAX": same}, current="CIN", alternative="PIT", current_game={"opponent": "KC"},
                        alternative_game={"opponent": "JAX"})["call"] == "EVEN"
    assert compare_week({}, current="CIN", alternative="PIT", current_game=None, alternative_game={"opponent": "JAX"})["reason"] == (
        "CIN has no game this week in the stored schedule.")


def test_the_comparison_invents_no_score_rating_ranking_or_percentage(tmp_path):
    view = matchup(read(stored(tmp_path)))
    assert not {key for key in keys(view) if any(word in key.lower() for word in ("score", "rating", "rank", "probability", "confidence", "projection"))}
    assert "%" not in json.dumps(view)
    # Only the two defenses being compared are profiled; no league-wide defensive order exists.
    assert [profile["team"] for profile in view["defenses"]] == ["CIN", "PIT"] and view["recommendation_impact"] == "INFORMATIONAL_ONLY"
    assert view["limitations"][0].startswith("Points allowed, a major part of this league's defense scoring, is not in this source")


def test_evidence_that_is_not_current_is_shown_for_reference_but_never_compared(tmp_path):
    path = stored(tmp_path)
    stale = matchup(read(path, now=NOW + timedelta(days=2)))
    assert stale["state"] == "NOT_CURRENT" and {call["state"] for call in stale["calls"]} == {"WITHHELD"}
    assert all(item["call"] == "WITHHELD" for item in stale["weeks"]) and stale["weeks"][0]["indicators"]
    assert {indicator["favors"] for item in stale["weeks"] for indicator in item["indicators"]} == {"WITHHELD"}
    assert stale["calls"][0]["headline"] == "NOT COMPARED" and stale["limitation"].startswith("Observed team statistics are not current: Retrieved")
    missing = matchup(read(tmp_path / "missing.json"))
    assert (missing["state"], missing["calls"][0]["state"]) == ("UNAVAILABLE", "WITHHELD")
    assert missing["limitation"] == "Observed team statistics are unavailable: No team statistics are stored yet; the scheduled nflverse refresh publishes them."


def test_defensive_injuries_list_only_designated_top_of_depth_chart_defenders():
    catalog = {"1": {"full_name": "Edge Starter", "position": "LB", "team": "CIN", "depth_chart_position": "LOLB", "depth_chart_order": 1,
                     "injury_status": "Out", "injury_body_part": "Knee"},
               "2": {"full_name": "Corner Backup", "position": "CB", "team": "CIN", "depth_chart_order": 2, "injury_status": "Questionable"},
               "3": {"full_name": "Healthy End", "position": "DE", "team": "CIN", "depth_chart_order": 1, "injury_status": None},
               "4": {"full_name": "Starting Quarterback", "position": "QB", "team": "CIN", "depth_chart_order": 1, "injury_status": "Out"},
               "5": {"full_name": "Safety Starter", "position": "S", "team": "PIT", "depth_chart_position": "SS", "depth_chart_order": 1, "injury_status": "IR"}}
    assert defense_injuries(catalog, "CIN")["text"] == "Edge Starter (LOLB) Out — Knee"
    assert defense_injuries(catalog, "PIT")["players"] == [{"player": "Safety Starter", "slot": "SS", "status": "IR", "body_part": None}]
    assert defense_injuries(catalog, "KC")["text"] == "No top-of-depth-chart defender carries an injury designation."
    assert defense_injuries(None, "CIN")["state"] == "UNAVAILABLE"
