"""Coherent team projections from player lines.

Pure functions (no I/O) so the invariants can be unit-tested directly:

* only a ~10-man rotation gets minutes, and team minutes always add up to 240;
* counting stats scale with minutes (per-minute rates are kept), so shrinking a
  22-man roster to a rotation cannot inflate team points;
* the team box score is derived from the player sums: points are a whole number
  equal to 2*FGM + 3PM + FTM, OREB + DREB = REB, assists never exceed FGM;
* confidence intervals are recomputed last so each estimate sits inside its own interval;
* the split of points between the two teams follows the win probability, so the
  projected margin can never favour the underdog;
* any invariant that still fails downgrades the block (``projection_status = "degraded"``).
"""
from __future__ import annotations

import copy
import math
from typing import Dict, Iterable, List, Optional

ROTATION_SIZE = 10
MINUTES_TARGET = 240.0
MINUTES_CAP = 42.0
MINUTES_CAP_CI = 48.0
OREB_SHARE = 0.23
# Share of team points from threes / free throws used to size the shooting line.
THREE_POINT_SHARE = 0.34
FREE_THROW_SHARE = 0.15
AST_FGM_MAX_RATIO = 0.85
POINTS_MIN = 85.0
POINTS_MAX = 135.0
POINTS_PER_WIN_PROB_PCT = 1.0 / 3.0  # ~3 percentage points of win probability per point of margin
MARGIN_CAP = 15

STAT_KEYS = ("projected_points", "projected_rebounds", "projected_assists")
CI_KEYS = (
    "projected_minutes_ci_low", "projected_minutes_ci_high",
    "projected_points_ci_low", "projected_points_ci_high",
    "projected_rebounds_ci_low", "projected_rebounds_ci_high",
    "projected_assists_ci_low", "projected_assists_ci_high",
)
_INTERVALS = (
    ("projected_minutes", "minutes_rmse", MINUTES_CAP_CI),
    ("projected_points", "PTS_rmse", None),
    ("projected_rebounds", "REB_rmse", None),
    ("projected_assists", "AST_rmse", None),
)


def _f(value, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return float(default)
    return default if math.isnan(out) else out


def _is_out(player: dict) -> bool:
    if str(player.get("availability", "")).lower() in {"out", "inactive"}:
        return True
    return "availability_multiplier" in player and _f(player.get("availability_multiplier"), 1.0) <= 0.0


def fit_minutes(minutes: List[float], target: float = MINUTES_TARGET, cap: float = MINUTES_CAP) -> List[float]:
    """Scale minutes to sum to ``target`` with no one above ``cap`` (water-filling).

    If the players cannot cover the target (fewer than target/cap of them) everyone
    plays ``cap`` and the shortfall is left for the invariant check to flag.
    """
    n = len(minutes)
    if n == 0:
        return []
    if n * cap <= target:
        return [cap] * n
    out: List[Optional[float]] = [None] * n
    for _ in range(n + 1):
        free = [i for i in range(n) if out[i] is None]
        if not free:
            break
        remaining = target - sum(v for v in out if v is not None)
        weight = sum(max(minutes[i], 0.0) for i in free)
        if weight <= 0:
            share = remaining / len(free)
            proposal = {i: share for i in free}
        else:
            proposal = {i: max(minutes[i], 0.0) * remaining / weight for i in free}
        over = [i for i in free if proposal[i] > cap]
        if not over:
            for i in free:
                out[i] = proposal[i]
            break
        for i in over:
            out[i] = cap
    return [round(v if v is not None else 0.0, 2) for v in out]


def finalize_rotation(
    players: Iterable[dict],
    *,
    rotation_size: int = ROTATION_SIZE,
    minutes_target: float = MINUTES_TARGET,
    minutes_cap: float = MINUTES_CAP,
) -> List[dict]:
    """Keep the top ``rotation_size`` by minutes, make minutes sum to the target,
    and rescale counting stats with minutes. Returns new dicts."""
    out = [dict(p) for p in players]
    eligible = [p for p in out if not _is_out(p) and _f(p.get("projected_minutes")) > 0.0]
    eligible.sort(key=lambda p: (-_f(p.get("projected_minutes")), -_f(p.get("projected_points"))))
    rotation = eligible[:rotation_size]
    rotation_ids = {id(p) for p in rotation}

    for p in out:
        if id(p) in rotation_ids:
            continue
        p["projected_minutes"] = 0.0
        for key in STAT_KEYS:
            p[key] = 0.0
        p["in_rotation"] = False

    old = [max(_f(p.get("projected_minutes")), 0.0) for p in rotation]
    new = fit_minutes(old, minutes_target, minutes_cap)
    for p, before, after in zip(rotation, old, new):
        ratio = (after / before) if before > 1e-9 else 0.0
        for key in STAT_KEYS:
            p[key] = round(max(0.0, _f(p.get(key))) * ratio, 2)
        p["projected_minutes"] = after
        p["in_rotation"] = True
    # Absorb 2-decimal rounding so minutes add up to exactly the target when reachable.
    if rotation and len(rotation) * minutes_cap > minutes_target:
        resid = round(minutes_target - sum(p["projected_minutes"] for p in rotation), 2)
        if resid:
            top = max(rotation, key=lambda p: p["projected_minutes"])
            top["projected_minutes"] = round(min(minutes_cap, top["projected_minutes"] + resid), 2)
    return out


def _set_total(players: List[dict], key: str, target: float) -> None:
    """Scale ``key`` so the players sum to ``target``, absorbing rounding in the top player."""
    if not players:
        return
    current = sum(_f(p.get(key)) for p in players)
    if current > 0:
        factor = target / current
        for p in players:
            p[key] = round(max(0.0, _f(p.get(key)) * factor), 2)
    resid = round(target - sum(_f(p.get(key)) for p in players), 2)
    if resid and current > 0:
        top = max(players, key=lambda p: _f(p.get(key)))
        top[key] = round(max(0.0, _f(top.get(key)) + resid), 2)


def _rate(row, keys: Iterable[str], default: float, lo: float, hi: float) -> float:
    raw = default
    for key in keys:
        try:
            value = row.get(key) if row is not None else None
        except Exception:
            value = None
        value = _f(value, 0.0)
        if value > 0:
            raw = value / 100.0 if value > 1.0 else value
            break
    return min(hi, max(lo, raw))


def _clamped_count(row, keys: Iterable[str], default: float, lo: float, hi: float) -> int:
    value = default
    for key in keys:
        try:
            raw = row.get(key) if row is not None else None
        except Exception:
            raw = None
        raw = _f(raw, 0.0)
        if raw > 0:
            value = raw
            break
    return int(round(min(hi, max(lo, value))))


def build_team_totals(players: List[dict], team_row=None) -> Dict[str, object]:
    """Derive a coherent team box score. Mutates rotation players so their points,
    rebounds and assists sum exactly to the team totals."""
    active = [p for p in players if _f(p.get("projected_minutes")) > 0.0]
    pts = int(round(sum(_f(p.get("projected_points")) for p in active)))
    reb = int(round(sum(_f(p.get("projected_rebounds")) for p in active)))
    _set_total(active, "projected_points", float(pts))
    _set_total(active, "projected_rebounds", float(reb))

    fg3m = int(round(THREE_POINT_SHARE * pts / 3.0))
    ftm = int(round(FREE_THROW_SHARE * pts))
    if (pts - fg3m - ftm) % 2:
        ftm += 1
    fgm = max(0, (pts - fg3m - ftm) // 2)
    if fg3m > fgm:
        fg3m = fgm
        ftm = pts - 2 * fgm - fg3m  # keep points = 2*FGM + 3PM + FTM
        if ftm < 0:
            ftm = 0

    fg_pct = _rate(team_row, ("fg_pct_last10", "FG_PCT"), 0.47, 0.42, 0.52)
    fg3_pct = _rate(team_row, ("fg3_pct_last10", "FG3_PCT"), 0.36, 0.31, 0.40)
    ft_pct = _rate(team_row, ("ft_pct_last10", "FT_PCT"), 0.78, 0.70, 0.85)
    fga = max(fgm, int(round(fgm / fg_pct)))
    fg3a = min(fga, max(fg3m, int(round(fg3m / fg3_pct))))
    fta = max(ftm, int(round(ftm / ft_pct)))

    ast_sum = sum(_f(p.get("projected_assists")) for p in active)
    ast_max = AST_FGM_MAX_RATIO * fgm
    if ast_sum > ast_max > 0:
        for p in active:
            p["projected_assists"] = round(_f(p.get("projected_assists")) * ast_max / ast_sum, 2)
    ast = int(round(sum(_f(p.get("projected_assists")) for p in active)))
    ast = min(ast, fgm)
    _set_total(active, "projected_assists", float(ast))

    oreb = int(round(OREB_SHARE * reb))
    dreb = reb - oreb
    minutes = round(sum(_f(p.get("projected_minutes")) for p in active), 1)
    stl = _clamped_count(team_row, ("STL", "stl"), 7, 4, 12)
    blk = _clamped_count(team_row, ("BLK", "blk"), 5, 2, 9)
    tov = _clamped_count(team_row, ("TOV", "tov", "TO"), 13, 9, 19)
    pf = _clamped_count(team_row, ("PF", "pf"), 19, 15, 25)

    return {
        "projected_points": float(pts), "points": float(pts),
        "projected_rebounds": float(reb), "rebounds": float(reb),
        "projected_assists": float(ast), "assists": float(ast),
        "projected_minutes": minutes, "minutes": minutes,
        "fgm": fgm, "fga": fga, "fg": f"{fgm}-{fga}", "projected_fgm": fgm, "projected_fga": fga,
        "fg3m": fg3m, "fg3a": fg3a, "three": f"{fg3m}-{fg3a}", "projected_fg3m": fg3m, "projected_fg3a": fg3a,
        "ftm": ftm, "fta": fta, "ft": f"{ftm}-{fta}", "projected_ftm": ftm, "projected_fta": fta,
        "oreb": oreb, "dreb": dreb,
        "steals": stl, "projected_steals": stl,
        "blocks": blk, "projected_blocks": blk,
        "turnovers": tov, "projected_turnovers": tov,
        "fouls": pf, "projected_fouls": pf,
        "source": "player_sum+derived_box",
    }


def recompute_intervals(players: List[dict], uncertainty: Optional[dict]) -> None:
    """Re-centre confidence intervals on the final estimates (call after normalization)."""
    if not uncertainty:
        return
    z = _f(uncertainty.get("z_value"), 1.28)
    for p in players:
        if not any(k in p for k in CI_KEYS):
            continue
        for stat, sigma_key, upper in _INTERVALS:
            value = _f(p.get(stat))
            half = z * _f(uncertainty.get(sigma_key), 0.0)
            if value <= 0:
                low, high = 0.0, 0.0
            else:
                low = max(0.0, value - half)
                high = value + half
                if upper is not None:
                    high = min(upper, high)
            p[f"{stat}_ci_low"] = round(low, 2)
            p[f"{stat}_ci_high"] = round(high, 2)


def invariant_violations(block: dict) -> List[str]:
    """Names of every basketball invariant the block breaks (empty list = coherent)."""
    players = block.get("players") or []
    totals = block.get("totals") or {}
    if not players or not totals:
        return []
    bad: List[str] = []
    pts, reb, ast = _f(totals.get("points")), _f(totals.get("rebounds")), _f(totals.get("assists"))
    fgm, fga = _f(totals.get("fgm")), _f(totals.get("fga"))
    fg3m, fg3a = _f(totals.get("fg3m")), _f(totals.get("fg3a"))
    ftm, fta = _f(totals.get("ftm")), _f(totals.get("fta"))
    if abs(pts - (2 * fgm + fg3m + ftm)) > 0.5:
        bad.append("points_vs_shooting")
    if abs(reb - (_f(totals.get("oreb")) + _f(totals.get("dreb")))) > 0.5:
        bad.append("rebounds_vs_oreb_dreb")
    if ast > fgm:
        bad.append("assists_exceed_fgm")
    if not POINTS_MIN <= pts <= POINTS_MAX:
        bad.append("team_points_out_of_range")
    if abs(_f(totals.get("minutes")) - MINUTES_TARGET) > 1.0:
        bad.append("team_minutes_not_240")
    if fgm > fga or fg3m > fg3a or ftm > fta or fg3m > fgm:
        bad.append("made_exceeds_attempted")
    for key, label in (("projected_points", "points"), ("projected_rebounds", "rebounds"), ("projected_assists", "assists")):
        if abs(sum(_f(p.get(key)) for p in players) - _f(totals.get(label))) > 0.1:
            bad.append("totals_not_player_sum")
            break
    if any(_f(p.get(k)) < 0 for p in players for k in STAT_KEYS + ("projected_minutes",)):
        bad.append("negative_values")
    for p in players:
        for stat, _sigma, _upper in _INTERVALS:
            low, high = p.get(f"{stat}_ci_low"), p.get(f"{stat}_ci_high")
            if low is None or high is None:
                continue
            if not _f(low) - 0.011 <= _f(p.get(stat)) <= _f(high) + 0.011:
                bad.append("estimate_outside_interval")
                break
        else:
            continue
        break
    return bad


BOX_INPUT_KEYS = (
    "fg_pct_last10", "FG_PCT", "fg3_pct_last10", "FG3_PCT", "ft_pct_last10", "FT_PCT",
    "STL", "BLK", "TOV", "PF",
)


def box_inputs(team_row) -> dict:
    """Plain-dict copy of the few team-row columns the derived box reads (JSON-safe)."""
    out = {}
    for key in BOX_INPUT_KEYS:
        try:
            value = team_row.get(key) if team_row is not None else None
        except Exception:
            value = None
        value = _f(value, 0.0)
        if value > 0:
            out[key] = value
    return out


def finalize_block(block: dict, team_row=None, uncertainty: Optional[dict] = None) -> dict:
    """Rotation + minutes + derived box + intervals + invariant check for one team block."""
    block = dict(block)
    players = finalize_rotation(block.get("players") or [])
    block["players"] = players
    if not players:
        return block
    block["base_projection_status"] = block.get("projection_status") or "player_model"
    inputs = box_inputs(team_row)
    block["box_inputs"] = inputs
    active = [p for p in players if _f(p.get("projected_minutes")) > 0.0]
    block["totals"] = build_team_totals(active, inputs)
    uncertainty = uncertainty or block.get("interval_model")
    if uncertainty:
        block["interval_model"] = dict(uncertainty)
    recompute_intervals(players, uncertainty)
    return apply_checks(block)


def apply_checks(block: dict) -> dict:
    """Set ``projection_status`` to ``degraded`` when an invariant fails, else restore the base status."""
    violations = invariant_violations(block)
    block.pop("invariant_violations", None)
    base = block.get("base_projection_status") or block.get("projection_status") or "player_model"
    if violations:
        block["invariant_violations"] = violations
        block["projection_status"] = "degraded"
        note = "Projected team stat line failed consistency checks (" + ", ".join(violations) + ")."
        existing = str(block.get("coverage_note") or "").strip()
        if note not in existing:
            block["coverage_note"] = f"{existing} {note}".strip()
    else:
        block["projection_status"] = base
    return block


def margin_for_probability(home_prob: float) -> int:
    """Projected home margin implied by a win probability (about 3 points of win % per point)."""
    margin = (float(home_prob) - 0.5) * 100.0 * POINTS_PER_WIN_PROB_PCT
    margin = max(-MARGIN_CAP, min(MARGIN_CAP, margin))
    rounded = int(round(margin))
    if rounded == 0 and abs(float(home_prob) - 0.5) > 0.005:
        rounded = 1 if home_prob > 0.5 else -1
    return rounded


def align_to_win_probability(projections: dict, home_prob: float) -> dict:
    """Return a copy of ``{home, away}`` blocks whose point split follows ``home_prob``.

    The combined total stays the sum of the player projections; only the home/away split
    moves (each team's player points are rescaled), and each team box is then rebuilt and
    re-checked. The favourite therefore always has the higher projected score. When the split
    would push a team outside [POINTS_MIN, POINTS_MAX] (a high combined total with a wide
    margin), both teams shift by the same amount, so the margin is kept and the range holds.
    """
    out = copy.deepcopy(projections)
    home, away = out.get("home") or {}, out.get("away") or {}
    if not (home.get("players") and away.get("players") and home.get("totals") and away.get("totals")):
        return out
    total = int(round(_f(home["totals"].get("points")) + _f(away["totals"].get("points"))))
    margin = margin_for_probability(home_prob)
    if (total - margin) % 2:
        total += 1
    home_pts = (total + margin) // 2
    away_pts = total - home_pts
    shift = max(0, max(home_pts, away_pts) - int(POINTS_MAX)) - max(0, int(POINTS_MIN) - min(home_pts, away_pts))
    home_pts, away_pts = home_pts - shift, away_pts - shift
    for block, target in ((home, home_pts), (away, away_pts)):
        active = [p for p in block["players"] if _f(p.get("projected_minutes")) > 0.0]
        _set_total(active, "projected_points", float(target))
        block["totals"] = build_team_totals(active, block.get("box_inputs") or {})
        recompute_intervals(block["players"], block.get("interval_model"))
        apply_checks(block)
    return out
