from __future__ import annotations

from datetime import datetime
import os
from statistics import mean

try:
  from src.config import PAIRS, TBILISI_TZ
  from src.levels import _avg_range, _find_swings, _measure_zone_chew
  from src.main import build_3h_from_1h, drop_forming_candle, fetch_with_retry
  from src.trend_detector import analyze_30m_trend, analyze_3h_trend
except ModuleNotFoundError:
  from config import PAIRS, TBILISI_TZ
  from levels import _avg_range, _find_swings, _measure_zone_chew
  from main import build_3h_from_1h, drop_forming_candle, fetch_with_retry
  from trend_detector import analyze_30m_trend, analyze_3h_trend


def _cluster_structural_pivots(
    pivots: list[dict],
    merge_tol: float,
    half_width: float,
) -> list[dict]:
  """აჯგუფებს ახლომდგომ სტრუქტურულ პივოტებს ერთიან სტრუქტურულ ნიშნულად."""
  if not pivots:
    return []

  sorted_p = sorted(pivots, key=lambda x: x["price"])
  clusters: list[list[dict]] = []
  cur: list[dict] = [sorted_p[0]]

  for p in sorted_p[1:]:
    c_mean = mean(item["price"] for item in cur)
    if abs(p["price"] - c_mean) <= merge_tol:
      cur.append(p)
    else:
      clusters.append(cur)
      cur = [p]
  clusters.append(cur)

  zones: list[dict] = []
  for cl in clusters:
    prices = [x["price"] for x in cl]
    center = mean(prices)
    low = center - half_width
    high = center + half_width
    has_high = any(x["kind"] == "HIGH" for x in cl)
    has_low = any(x["kind"] == "LOW" for x in cl)
    max_impulse = max(x["impulse_atr"] for x in cl)
    first_idx = min(x["index"] for x in cl)
    last_idx = max(x["index"] for x in cl)

    zones.append({
        "center": round(center, 5),
        "low": round(low, 5),
        "high": round(high, 5),
        "touches_3h": len(cl),
        "is_flip": has_high and has_low,
        "max_impulse_atr": round(max_impulse, 2),
        "first_idx": first_idx,
        "last_idx": last_idx,
        "span_3h": last_idx - first_idx,
    })

  return zones


def _extract_3h_pivots(candles_3h: list[dict], avg_rng_3h: float) -> list[dict]:
  """
    პოულობს 3H სვინგებს და ზომავს თითოეული წერტილიდან ფასის რეაქციის/ასხლეტის ძალას
    (მომდევნო 4 ცალ 3H სანთელში = 12 საათში).
    """
  sh_3h, sl_3h = _find_swings(candles_3h, left=2, right=2)
  n = len(candles_3h)
  pivots: list[dict] = []

  for s in sh_3h:
    idx = s["index"]
    look_end = min(n, idx + 5)
    min_after = min(float(candles_3h[j]["low"]) for j in range(idx + 1, look_end))
    impulse_atr = max(0.0, (s["price"] - min_after) / avg_rng_3h)
    pivots.append({
        "kind": "HIGH",
        "index": idx,
        "price": s["price"],
        "datetime": s.get("datetime"),
        "impulse_atr": impulse_atr,
    })

  for s in sl_3h:
    idx = s["index"]
    look_end = min(n, idx + 5)
    max_after = max(float(candles_3h[j]["high"]) for j in range(idx + 1, look_end))
    impulse_atr = max(0.0, (max_after - s["price"]) / avg_rng_3h)
    pivots.append({
        "kind": "LOW",
        "index": idx,
        "price": s["price"],
        "datetime": s.get("datetime"),
        "impulse_atr": impulse_atr,
    })

  return pivots


def _score_zone(z: dict, role: str) -> float:
  """
    აფასებს სტრუქტურული ნიშნულის ხარისხს:
    - მკვეთრი ასხლეტა (max_impulse_atr),
    - შუა დონისთვის (MID) Support<->Resistance Flip-ის ბონუსი,
    - სხეულით გადაკვეთების (crosses) ჯარიმა.
    """
  score = z["max_impulse_atr"] * 2.2 + min(z["touches_3h"], 4) * 1.1
  if role == "MID" and z["is_flip"]:
    score += 3.5
  elif z["is_flip"]:
    score += 1.0
  score -= z["crosses_3h"] * 3.0
  return round(score, 2)


def inspect_pair_levels(
    pair: str,
    candles_30m: list[dict],
    candles_3h: list[dict],
) -> dict:
  if not candles_3h or len(candles_3h) < 16 or not candles_30m:
    return {"pair": pair, "error": "INSUFFICIENT_DATA"}

  # ვიყენებთ ბოლო ~8 სავაჭრო დღის 3H სტრუქტურას (~64 ბარი)
  macro_3h = candles_3h[-min(len(candles_3h), 64) :]
  avg_rng_3h = _avg_range(macro_3h, lookback=24)
  avg_rng_30m = _avg_range(candles_30m[-120:], lookback=40)
  if avg_rng_3h <= 0 or avg_rng_30m <= 0:
    return {"pair": pair, "error": "ZERO_RANGE"}

  last_close = float(candles_30m[-1]["close"])
  t30 = analyze_30m_trend(candles_30m[-240:])
  t3h = analyze_3h_trend(macro_3h[-32:])

  pivots = _extract_3h_pivots(macro_3h, avg_rng_3h)
  zones = _cluster_structural_pivots(
      pivots,
      merge_tol=avg_rng_3h * 0.55,
      half_width=avg_rng_30m * 0.35,
  )

  abs_hi = max(float(c["high"]) for c in macro_3h)
  abs_lo = min(float(c["low"]) for c in macro_3h)
  span = max(abs_hi - abs_lo, avg_rng_3h)

  clean_zones: list[dict] = []
  for z in zones:
    touches_3h, crosses_3h = _measure_zone_chew(
        macro_3h, z["low"], z["high"], start_idx=z["first_idx"]
    )
    if crosses_3h > 2:
      continue
    pos = round((z["center"] - abs_lo) / span, 3)
    z["pos"] = pos
    z["touches_3h_all"] = touches_3h
    z["crosses_3h"] = crosses_3h
    z["dist_30m_atr"] = round(abs(last_close - z["center"]) / avg_rng_30m, 2)
    clean_zones.append(z)

  top_pool = [z for z in clean_zones if z["pos"] >= 0.72]
  bot_pool = [z for z in clean_zones if z["pos"] <= 0.28]
  mid_pool = [z for z in clean_zones if 0.30 <= z["pos"] <= 0.70]

  selected: list[tuple[str, dict]] = []
  for label, role, pool in (
      ("ზედა (TOP)", "TOP", top_pool),
      ("შუა (MID)", "MID", mid_pool),
      ("ქვედა (BOT)", "BOT", bot_pool),
  ):
    if not pool:
      continue
    best = max(pool, key=lambda item: _score_zone(item, role))
    best["score"] = _score_zone(best, role)
    selected.append((label, best))

  return {
      "pair": pair,
      "close": round(last_close, 5),
      "bias_30m": t30["bias"],
      "bias_3h": t3h["bias"],
      "macro_lo": round(abs_lo, 5),
      "macro_hi": round(abs_hi, 5),
      "selected": selected,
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
      f"=== LEVEL LAB v3 (8d 3H POINT) | {now_tbilisi.strftime('%Y-%m-%d %H:%M %Z')} "
      f"| pairs={len(target_pairs)} ==="
  )

  for pair in target_pairs:
    try:
      c30 = drop_forming_candle(
          fetch_with_retry(pair, "30min", outputsize=240), now_tbilisi, 30
      )
      c1h = drop_forming_candle(
          fetch_with_retry(pair, "1h", outputsize=192), now_tbilisi, 60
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
        f"| 8d_macro=({res['macro_lo']} .. {res['macro_hi']})"
    )
    if not res["selected"]:
      print("  -> სუფთა სტრუქტურული ნიშნული ვერ მოიძებნა")
      continue

    for label, z in res["selected"]:
      flip_tag = "FLIP" if z["is_flip"] else "SINGLE"
      print(
          f"  -> {label:12s} | level={z['center']} | pos={z['pos']} "
          f"| {flip_tag:6s} | imp={z['max_impulse_atr']} ATR | crosses_3h={z['crosses_3h']} "
          f"| score={z['score']} | dist={z['dist_30m_atr']}x30M_ATR"
      )


if __name__ == "__main__":
  run_level_lab()
