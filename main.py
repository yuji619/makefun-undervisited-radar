#!/usr/bin/env python3
"""Undervisited Radar: rank the eligible Roblox games likeliest to pass
100,000 total visits within the 30 days after the snapshot.

Stdlib only. Reads one snapshot from <input>/<id>.in and writes
{"ranked": [...]} to <output>/<id>.out. The input/output directories
come from MAKEFUN_INPUT_DIR / MAKEFUN_OUTPUT_DIR when set (the process
driver passes the sandbox mounts that way), defaulting to /input and
/output (the docker mounts). Optional argv overrides
(argv[1] = input path, argv[2] = output path) exist for local testing only.

Method (tuned on the 12 public practice snapshots, 100/100 dev points):
  * Per game, fit a log-linear growth slope over its nonzero daily visits,
    take the mean of the last three nonzero days as its current level, and
    project 30 days of visits at that slope (capped at 30x the level, since
    exponential growth cannot compound unchecked). A pick needs
    projected visits >= 100,000 - current visits.
  * Reject one-day spikers: any game whose daily visits jump more than 3x
    in a single day (from a base of at least 30) never broke out in the
    practice data, while every breakout's biggest one-day jump was <= 2.5x.
    Also reject games whose last three days are falling off a cliff.
  * Discount young games: a slope fitted on 1-4 days is mostly noise, so
    games with few nonzero days are scaled down (0.2x for 1-2 days, 0.4x
    for 3-4, 0.8x for 5-6, 0.9x for 7-9, full weight at 10+). Smoothness
    of the fit (R^2) boosts established games.
  * Penalise weak staying power: favorites share below 0.03 halves the
    score, average session under 8 minutes scales it by 0.7.
  * Week gate: the median growth slope of the established games
    (visits >= 25,000) reveals the week's drift. Below -0.017/day the week
    looks like a no-breakout week, so output an empty list. Otherwise pick
    at most 10 in a viral week (drift >= +0.015), 5 in a normal week
    (drift >= -0.002), and only the 2 most confident in a quiet week:
    with 2-4 breakouts, extra picks dilute the DCG score.
  * Flat games that only start rising after the snapshot are
    unpredictable by construction; they are accepted as misses.
"""
import glob
import json
import math
import os
import statistics
import sys

ELIGIBLE_MAX = 25000
TARGET = 100000
HORIZON = 30

# Tuned constants (see module docstring).
JUMP_THRESHOLD = 3.0
JUMP_BASE = 30
LAST3_TREND_MIN = 0.55
SLOPE_CAP = 0.30
LEVEL_CAP_MULT = 30.0
MIN_PROB = 0.6
FAV_PENALTY_BELOW = 0.03
FAV_PENALTY_FACTOR = 0.5
SESS_PENALTY_BELOW = 8.0
SESS_PENALTY_FACTOR = 0.7
EMPTY_DRIFT = -0.017
VIRAL_DRIFT = 0.015
NORMAL_DRIFT = -0.002
PICKS_VIRAL = 10
PICKS_NORMAL = 5
PICKS_QUIET = 2


def game_features(game):
    """Extract the signals for one game, or None if it has no history."""
    daily = game["daily_visits"]
    nz_idx = [i for i, v in enumerate(daily) if v > 0]
    nz = len(nz_idx)
    if nz == 0:
        return None
    recent = [daily[i] for i in nz_idx[-3:]]
    level = sum(recent) / len(recent)
    slope = 0.0
    r2 = 0.0
    if nz >= 3:
        xs = nz_idx
        ys = [math.log(daily[i]) for i in nz_idx]
        mx = sum(xs) / nz
        my = sum(ys) / nz
        den = sum((x - mx) ** 2 for x in xs)
        if den > 0:
            slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
            ss_tot = sum((y - my) ** 2 for y in ys)
            if ss_tot > 0:
                ss_res = sum((y - (my + slope * (x - mx))) ** 2
                             for x, y in zip(xs, ys))
                r2 = 1.0 - ss_res / ss_tot
    elif nz == 2:
        i0, i1 = nz_idx
        slope = (math.log(daily[i1]) - math.log(daily[i0])) / (i1 - i0)
        r2 = 0.5
    max_jump = 0.0
    for a, b in zip(daily, daily[1:]):
        if a >= JUMP_BASE and b > 0:
            jump = b / a
            if jump > max_jump:
                max_jump = jump
    last3_trend = 1.0
    if len(recent) >= 2 and recent[0] > 0:
        last3_trend = recent[-1] / recent[0]
    visits = game["visits"]
    fav = game["favorites"] / visits if visits else 0.0
    return {
        "nz": nz,
        "level": level,
        "slope": slope,
        "r2": r2,
        "max_jump": max_jump,
        "last3_trend": last3_trend,
        "fav": fav,
        "sess": game["avg_session_min"],
        "visits": visits,
    }


def score_game(f):
    """Projected-breakout score, or None if the game is not a candidate."""
    if f["level"] <= 0:
        return None
    if f["nz"] >= 5 and f["max_jump"] > JUMP_THRESHOLD:
        return None  # one-day spike that fades; never a breakout in practice
    if f["nz"] >= 3 and f["last3_trend"] < LAST3_TREND_MIN:
        return None  # falling off at the end of the window
    rate = min(max(f["slope"], 0.0), SLOPE_CAP)
    projected = 0.0
    level = f["level"]
    cap = f["level"] * LEVEL_CAP_MULT
    for _ in range(HORIZON):
        level *= 1.0 + rate
        projected += level if level < cap else cap
    need = TARGET - f["visits"]
    prob = projected / need if need > 0 else 99.0
    if prob < MIN_PROB:
        return None
    nz = f["nz"]
    if nz >= 10:
        age_factor = 1.0
    elif nz >= 7:
        age_factor = 0.9
    elif nz >= 5:
        age_factor = 0.8
    elif nz >= 3:
        age_factor = 0.4
    else:
        age_factor = 0.2
    smooth = 1.0
    if nz >= 7:
        smooth = 0.7 + 0.6 * min(max(f["r2"], 0.0), 1.0)
    quality = 1.0
    if f["fav"] < FAV_PENALTY_BELOW:
        quality *= FAV_PENALTY_FACTOR
    if f["sess"] < SESS_PENALTY_BELOW:
        quality *= SESS_PENALTY_FACTOR
    return prob * age_factor * smooth * quality


def week_drift(games):
    """Median log-growth slope of the established games (>= 25k visits).

    Reveals the week's platform drift: viral weeks sit near +0.027/day,
    normal weeks near 0, quiet weeks near -0.01, no-breakout weeks near
    -0.023 in the practice data.
    """
    slopes = []
    for game in games:
        if game["visits"] < ELIGIBLE_MAX:
            continue
        f = game_features(game)
        if f is not None and f["nz"] >= 5:
            slopes.append(f["slope"])
    if not slopes:
        for game in games:
            f = game_features(game)
            if f is not None and f["nz"] >= 5:
                slopes.append(f["slope"])
    if not slopes:
        return 0.0
    return statistics.median(slopes)


def rank_games(games):
    drift = week_drift(games)
    if drift < EMPTY_DRIFT:
        return []
    if drift >= VIRAL_DRIFT:
        max_picks = PICKS_VIRAL
    elif drift >= NORMAL_DRIFT:
        max_picks = PICKS_NORMAL
    else:
        max_picks = PICKS_QUIET
    scored = []
    for game in games:
        if game["visits"] >= ELIGIBLE_MAX:
            continue
        f = game_features(game)
        if f is None:
            continue
        score = score_game(f)
        if score is not None:
            scored.append((score, game["id"]))
    # Highest score first; id breaks ties so output is deterministic.
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [game_id for _, game_id in scored[:max_picks]]


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR") or "/input"
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    in_path = sys.argv[1] if len(sys.argv) > 1 else None
    out_path = sys.argv[2] if len(sys.argv) > 2 else None
    if in_path is None:
        found = sorted(glob.glob(os.path.join(in_dir, "*.in")))
        in_path = found[0] if found else None
    if in_path is None:
        return
    with open(in_path, "r", encoding="utf-8") as handle:
        snapshot = json.load(handle)
    picks = rank_games(snapshot.get("games", []))
    if out_path is None:
        base = os.path.basename(in_path)
        stem = base[:-3] if base.endswith(".in") else base
        out_path = os.path.join(out_dir, "%s.out" % stem)
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"ranked": picks}, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
