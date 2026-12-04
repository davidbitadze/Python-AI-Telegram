from __future__ import annotations

from datetime import datetime
import os

from src.config import PAIRS, TBILISI_TZ
from src.levels import (
    _avg_range,
    _cluster_swings,
    _compute_macro_envelope,
    _find_swings,
    _measure_zone_chew,
)
from src.main import build_3h_from_1h, drop_forming_candle, fetch_with_retry
from src.trend_detector import analyze_30m_trend, analyze_3h_trend


def _bucket_label(pos: float) -> str:
  if pos >= 0.75:
    return "ზედა (TOP)"
  if pos <= 0.25:
    return "ქვედა (BOT)"
  return "შუა (MID)"


def inspect_pair_levels(
    pair: str,
    candles_30m: list[dict],
    candles_3h: list[dict] | None = None,
    lookback_30m: int = 240,
) -> dict:
  recent_30m = candles_30m[-min(len(candles_30m), lookback_30m) :]
  avg_rng = _avg_range(recent_30m, lookback=40)
  if not recent_30m or avg_rng <= 0:
    return {"pair": pair, "error": "NO_DATA"}

  last_close = float(recent_30m[-1]["close"])
  env = _compute_macro_envelope(recent_30m, avg_rng)
  r_lo = env["range_low"]
  r_span = max(env["range_span"], avg_rng)

  t30 = analyze_30m_trend(recent_30m)
  t3h = analyze_3h_trend(candles_3h or [])

  sh_30m, sl_30m = _find_swings(recent_30m, left=3, right=3)
  sh_3h, sl_3h = ([], [])
  if candles_3h and len(candles_3h) >= 10:
    sh_3h, sl_3h = _find_swings(candles_3h[-48:], left=2, right=2)

  half_w = avg_rng * 0.45
  all_htf = sh_3h + sl_3h

  found_zones: list[dict] = []
  groups = [
      ("TOP", _cluster_swings(sh_30m, half_w, min_touches=2)),
      ("BOT", _cluster_swings(sl_30m, half_w, min_touches=2)),
      ("MID_POOL", _cluster_swings(sh_30m + sl_30m, half_w, min_touches=2)),
  ]

  for grp_name, zones in groups:
    for z in zones:
      pos = round((z["center"] - r_lo) / r_span, 3)
      bucket = _bucket_label(pos)
      if grp_name == "TOP" and bucket != "ზედა (TOP)":
        continue
      if grp_name == "BOT" and bucket != "ქვედა (BOT)":
        continue
      if grp_name == "MID_POOL" and bucket != "შუა (MID)":
        continue

      touches, crosses = _measure_zone_chew(
          recent_30m, z["low"], z["high"], start_idx=z["first_idx"]
      )
      htf_match = any(
          abs(s["price"] - z["center"]) <= avg_rng * 1.3 for s in all_htf
      )
      dist_atr = round(abs(last_close - z["center"]) / avg_rng, 2)

      found_zones.append({
          "bucket": bucket,
          "center": z["center"],
          "zone": f"{z['low']}–{z['high']}",
          "pos": pos,
          "span_bars": z.get("span_bars", 0),
          "htf_3h": htf_match,
          "touches": touches,
          "crosses": crosses,
          "dist_atr": dist_atr,
      })

  found_zones.sort(
      key=lambda item: (item["dist_atr"], -int(item["htf_3h"]), item["crosses"])
  )

  return {
      "pair": pair,
      "close": round(last_close, 5),
      "bias_30m": t30["bias"],
      "bias_3h": t3h["bias"],
      "range_lo": env["range_low"],
      "range_mid": env["range_mid"],
      "range_hi": env["range_high"],
      "zones": found_zones[:6],
  }


def run_level_lab(pairs: list[str] | None = None) -> None:
  now_tbilisi = datetime.now(TBILISI_TZ)
  env_pairs = (os.environ.get("PAIRS_OVERRIDE") or "").strip()
  target_pairs = (
      pairs
      or (
          [p.strip().upper() for p in env_pairs.split(",") if p.strip()]
          if env_pairs
          else None
      )
      or PAIRS
  )
  print(
      f"=== LEVEL LAB SCAN | {now_tbilisi.strftime('%Y-%m-%d %H:%M %Z')} "
      f"| pairs={len(target_pairs)} ==="
  )

  for pair in target_pairs:
    try:
      c30 = drop_forming_candle(
          fetch_with_retry(pair, "30min", outputsize=250), now_tbilisi, 30
      )
      c1h = drop_forming_candle(
          fetch_with_retry(pair, "1h", outputsize=140), now_tbilisi, 60
      )
      c3h = build_3h_from_1h(c1h)
      res = inspect_pair_levels(pair, c30, c3h)
    except Exception as exc:
      print(f"\n[{pair}] ERROR: {exc}")
      continue

    if "error" in res:
      print(f"\n[{pair}] {res['error']}")
      continue

    print(
        f"\n[{pair}] close={res['close']} | 30M={res['bias_30m']} | 3H={res['bias_3h']} "
        f"| macro=({res['range_lo']} / mid {res['range_mid']} / {res['range_hi']})"
    )
    if not res["zones"]:
      print("  -> დონეები ვერ დაჯგუფდა")
      continue
    for z in res["zones"]:
      htf_tag = "3H+30M" if z["htf_3h"] else "30M_ONLY"
      print(
          f"  -> {z['bucket']:12s} | zone={z['zone']} (pos={z['pos']}) | {htf_tag:7s} "
          f"| span={z['span_bars']}b | touches={z['touches']} | crosses={z['crosses']} | dist={z['dist_atr']} ATR"
      )


if __name__ == "__main__":
  run_level_lab()
