# --- levels.py ---
from statistics import mean


def _avg_range(candles: list[dict], lookback: int = 30) -> float:
  if not candles:
    return 0.0
  subset = candles[-lookback:]
  ranges = [max(0.0, float(c["high"]) - float(c["low"])) for c in subset]
  return mean(ranges) if ranges else 0.0


def _find_swings(
    candles: list[dict], left: int = 3, right: int = 3
) -> tuple[list[dict], list[dict]]:
  highs: list[dict] = []
  lows: list[dict] = []
  n = len(candles)
  if n < left + right + 1:
    return highs, lows

  for i in range(left, n - right):
    h = float(candles[i]["high"])
    l = float(candles[i]["low"])

    is_high = all(
        h >= float(candles[j]["high"])
        for j in range(i - left, i + right + 1)
        if j != i
    )
    is_low = all(
        l <= float(candles[j]["low"])
        for j in range(i - left, i + right + 1)
        if j != i
    )

    if is_high:
      highs.append({
          "index": i,
          "price": h,
          "datetime": candles[i].get("datetime"),
      })
    if is_low:
      lows.append({
          "index": i,
          "price": l,
          "datetime": candles[i].get("datetime"),
      })

  return highs, lows


def _cluster_swings(
    swings: list[dict],
    zone_half_width: float,
    min_touches: int = 2,
) -> list[dict]:
  if not swings:
    return []

  sorted_swings = sorted(swings, key=lambda s: s["price"])
  clusters: list[list[dict]] = []
  current: list[dict] = [sorted_swings[0]]

  for s in sorted_swings[1:]:
    cluster_center = mean(item["price"] for item in current)
    if abs(s["price"] - cluster_center) <= zone_half_width * 2.0:
      current.append(s)
    else:
      clusters.append(current)
      current = [s]
  clusters.append(current)

  zones: list[dict] = []
  for cl in clusters:
    if len(cl) < min_touches:
      continue
    prices = [x["price"] for x in cl]
    raw_low = min(prices)
    raw_high = max(prices)
    center = mean(prices)
    low = min(raw_low, center - zone_half_width * 0.5)
    high = max(raw_high, center + zone_half_width * 0.5)
    first_idx = min(x["index"] for x in cl)
    last_idx = max(x["index"] for x in cl)
    zones.append({
        "low": round(low, 5),
        "high": round(high, 5),
        "center": round(center, 5),
        "touches": len(cl),
        "first_idx": first_idx,
        "last_idx": last_idx,
        "span_bars": last_idx - first_idx,
    })

  return zones


def _measure_zone_chew(
    candles: list[dict],
    zone_low: float,
    zone_high: float,
    start_idx: int = 0,
) -> tuple[int, int]:
  touches = 0
  body_crosses = 0
  in_touch = False

  for c in candles[start_idx:]:
    h = float(c["high"])
    l = float(c["low"])
    o = float(c["open"])
    cl = float(c["close"])
    body_low = min(o, cl)
    body_high = max(o, cl)

    overlaps = h >= zone_low and l <= zone_high
    if overlaps:
      if not in_touch:
        touches += 1
        in_touch = True
    else:
      in_touch = False

    if body_low < zone_low and body_high > zone_high:
      body_crosses += 1

  return touches, body_crosses


def _pullback_wave_ended(
    candles_after_break: list[dict], direction: str, avg_rng: float
) -> bool:
  if len(candles_after_break) < 2:
    return False

  last = candles_after_break[-1]
  prev = candles_after_break[-2]
  last_o, last_c = float(last["open"]), float(last["close"])
  last_h, last_l = float(last["high"]), float(last["low"])
  prev_l, prev_h = float(prev["low"]), float(prev["high"])

  if direction == "LONG":
    had_pullback = any(
        float(c["close"]) < float(c["open"]) for c in candles_after_break[:-1]
    )
    turn_green = last_c > last_o
    not_making_lower_low = last_l >= prev_l - avg_rng * 0.25
    return had_pullback and turn_green and not_making_lower_low

  if direction == "SHORT":
    had_pullback = any(
        float(c["close"]) > float(c["open"]) for c in candles_after_break[:-1]
    )
    turn_red = last_c < last_o
    not_making_higher_high = last_h <= prev_h + avg_rng * 0.25
    return had_pullback and turn_red and not_making_higher_high

  return False


def _evaluate_trend_zone_state(
    candles_30m: list[dict],
    zone: dict,
    bias: str,
    avg_rng: float,
) -> dict | None:
  n = len(candles_30m)
  last_close = float(candles_30m[-1]["close"])
  z_low = zone["low"]
  z_high = zone["high"]
  buffer = avg_rng * 0.85

  search_start = max(zone["first_idx"] + 1, n - 72)
  if search_start >= n - 2:
    return None

  if bias == "BULLISH":
    breakout_idx = None
    min_break = z_high + avg_rng * 0.4
    for i in range(search_start, n - 1):
      if float(candles_30m[i]["close"]) >= min_break:
        breakout_idx = i
        break

    if breakout_idx is None:
      return None

    after_break = candles_30m[breakout_idx + 1 :]
    if len(after_break) < 2:
      return None

    min_pullback_low = min(float(c["low"]) for c in after_break)
    if last_close < z_low - buffer:
      return None

    recent_low = min(float(c["low"]) for c in after_break[-6:])
    dist_to_zone = last_close - z_high
    touched_retest = min_pullback_low <= z_high + buffer
    currently_near = -buffer <= dist_to_zone <= avg_rng * 1.6
    pullback_ended = _pullback_wave_ended(after_break, "LONG", avg_rng)

    if touched_retest and currently_near and pullback_ended:
      return {
          "setup_type": "TREND_RETEST_CONTINUATION",
          "direction": "LONG",
          "state": "PULLBACK_ENDED_AT_ZONE",
          "pullback_ended": True,
          "breakout_bars_ago": n - 1 - breakout_idx,
          "retest_extreme": round(recent_low, 5),
      }

  elif bias == "BEARISH":
    breakout_idx = None
    max_break = z_low - avg_rng * 0.4
    for i in range(search_start, n - 1):
      if float(candles_30m[i]["close"]) <= max_break:
        breakout_idx = i
        break

    if breakout_idx is None:
      return None

    after_break = candles_30m[breakout_idx + 1 :]
    if len(after_break) < 2:
      return None

    max_pullback_high = max(float(c["high"]) for c in after_break)
    if last_close > z_high + buffer:
      return None

    recent_high = max(float(c["high"]) for c in after_break[-6:])
    dist_to_zone = z_low - last_close
    touched_retest = max_pullback_high >= z_low - buffer
    currently_near = -buffer <= dist_to_zone <= avg_rng * 1.6
    pullback_ended = _pullback_wave_ended(after_break, "SHORT", avg_rng)

    if touched_retest and currently_near and pullback_ended:
      return {
          "setup_type": "TREND_RETEST_CONTINUATION",
          "direction": "SHORT",
          "state": "PULLBACK_ENDED_AT_ZONE",
          "pullback_ended": True,
          "breakout_bars_ago": n - 1 - breakout_idx,
          "retest_extreme": round(recent_high, 5),
      }

  return None


def _compute_macro_envelope(candles_30m: list[dict], avg_rng: float) -> dict:
  all_highs = [float(c["high"]) for c in candles_30m]
  all_lows = [float(c["low"]) for c in candles_30m]
  abs_hi = max(all_highs)
  abs_lo = min(all_lows)
  span = max(abs_hi - abs_lo, avg_rng)
  mid = (abs_hi + abs_lo) / 2.0
  return {
      "range_high": round(abs_hi, 5),
      "range_mid": round(mid, 5),
      "range_low": round(abs_lo, 5),
      "range_span": round(span, 5),
      "span_x_atr": round(span / max(avg_rng, 1e-9), 2),
  }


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


def _score_structural_level(z: dict, role: str) -> float:
  """
  აფასებს სტრუქტურული ნიშნულის ხარისხს:
  - მკვეთრი ასხლეტა (max_impulse_atr),
  - შუა დონისთვის (MID / STRUCT) Support<->Resistance Flip-ის ბონუსი,
  - სხეულით გადაკვეთების (crosses_3h) ჯარიმა.
  """
  score = z["max_impulse_atr"] * 2.2 + min(z["touches_3h"], 4) * 1.1
  if role in ("MID", "STRUCT") and z["is_flip"]:
    score += 3.5
  elif z["is_flip"]:
    score += 1.0
  score -= z["crosses_3h"] * 3.0
  return round(score, 2)


def compute_8d_structural_levels(
    candles_30m: list[dict],
    candles_3h: list[dict] | None,
) -> dict:
  """
  აბრუნებს ბოლო ~8-12 სავაჭრო დღის (96-მდე 3H სანთელი) ძირითად სტრუქტურულ
  ნიშნულებს (TOP / MID / BOT), გაფართოებულ სტრუქტურულ პულს (`structural_pool`)
  და ფასთან უახლოეს ნიშნულს.
  """
  if not candles_3h or len(candles_3h) < 16 or not candles_30m:
    return {"levels": [], "structural_pool": [], "nearest": None}

  extended_3h = candles_3h[-min(len(candles_3h), 96) :]
  recent_64_3h = candles_3h[-min(len(candles_3h), 64) :]
  avg_rng_3h = _avg_range(recent_64_3h, lookback=24)
  avg_rng_30m = _avg_range(candles_30m[-120:], lookback=40)
  if avg_rng_3h <= 0 or avg_rng_30m <= 0:
    return {"levels": [], "structural_pool": [], "nearest": None}

  last_close = float(candles_30m[-1]["close"])
  pivots = _extract_3h_pivots(extended_3h, avg_rng_3h)
  zones = _cluster_structural_pivots(
      pivots,
      merge_tol=avg_rng_3h * 0.55,
      half_width=avg_rng_30m * 0.35,
  )

  abs_hi = max(float(c["high"]) for c in recent_64_3h)
  abs_lo = min(float(c["low"]) for c in recent_64_3h)
  span = max(abs_hi - abs_lo, avg_rng_3h)

  clean_zones: list[dict] = []
  for z in zones:
    touches_3h, crosses_3h = _measure_zone_chew(
        recent_64_3h, z["low"], z["high"], start_idx=0
    )
    if crosses_3h > 2:
      continue
    pos = round((z["center"] - abs_lo) / span, 3)
    dist_atr = round(abs(last_close - z["center"]) / avg_rng_30m, 2)
    clean_zones.append({
        **z,
        "pos": pos,
        "touches_3h_all": touches_3h,
        "crosses_3h": crosses_3h,
        "dist_30m_atr": dist_atr,
    })

  top_pool = [z for z in clean_zones if z["pos"] >= 0.72]
  bot_pool = [z for z in clean_zones if z["pos"] <= 0.28]
  mid_pool = [z for z in clean_zones if 0.30 <= z["pos"] <= 0.70]

  selected: list[dict] = []
  selected_levels: list[float] = []
  for role, label, pool in (
      ("TOP", "ზედა (TOP)", top_pool),
      ("MID", "შუა (MID)", mid_pool),
      ("BOT", "ქვედა (BOT)", bot_pool),
  ):
    if not pool:
      continue
    best = max(pool, key=lambda item: _score_structural_level(item, role))
    selected.append({
        "role": role,
        "label": label,
        "level": best["center"],
        "pos": best["pos"],
        "is_flip": best["is_flip"],
        "impulse_atr": best["max_impulse_atr"],
        "crosses_3h": best["crosses_3h"],
        "score": _score_structural_level(best, role),
        "dist_30m_atr": best["dist_30m_atr"],
    })
    selected_levels.append(best["center"])

  # დამატებითი სუფთა სტრუქტურული დონეები (შუალედური/ისტორიული "თაროები"),
  # რათა ფილტრმა არ დაკარგოს რეალური სტრუქტურული დონეები AI-მდე.
  extra_candidates: list[dict] = []
  min_distinct_gap = max(avg_rng_30m * 1.15, avg_rng_3h * 0.65)
  for z in sorted(
      clean_zones,
      key=lambda item: _score_structural_level(item, "STRUCT"),
      reverse=True,
  ):
    if z["max_impulse_atr"] < 1.5 and z["touches_3h"] < 2:
      continue
    if any(abs(z["center"] - lvl) < min_distinct_gap for lvl in selected_levels):
      continue
    extra_candidates.append({
        "role": "STRUCT",
        "label": "სტრუქტურული (STRUCT)",
        "level": z["center"],
        "pos": z["pos"],
        "is_flip": z["is_flip"],
        "impulse_atr": z["max_impulse_atr"],
        "crosses_3h": z["crosses_3h"],
        "score": _score_structural_level(z, "STRUCT"),
        "dist_30m_atr": z["dist_30m_atr"],
    })
    selected_levels.append(z["center"])
    if len(extra_candidates) >= 3:
      break

  structural_pool = sorted(
      selected + extra_candidates,
      key=lambda item: item["score"],
      reverse=True,
  )[:5]

  nearest = (
      min(structural_pool, key=lambda item: item["dist_30m_atr"])
      if structural_pool
      else None
  )
  return {
      "macro_low": round(abs_lo, 5),
      "macro_high": round(abs_hi, 5),
      "levels": selected,
      "structural_pool": structural_pool,
      "nearest": nearest,
  }


def _find_mid_pivot_zones(
    candles_30m: list[dict],
    sh_30m: list[dict],
    sl_30m: list[dict],
    sh_3h: list[dict],
    sl_3h: list[dict],
    envelope: dict,
    avg_rng_30m: float,
    zone_half_width: float,
    bias_30m: str,
) -> list[dict]:
  r_lo = envelope["range_low"]
  r_span = max(envelope["range_span"], avg_rng_30m)
  last_close = float(candles_30m[-1]["close"])
  recent_tail = candles_30m[-10:]
  proximity = avg_rng_30m * 1.4

  all_swings = sh_30m + sl_30m
  mid_candidates = _cluster_swings(
      all_swings, zone_half_width=zone_half_width, min_touches=2
  )
  all_htf_swings = sh_3h + sl_3h

  results: list[dict] = []
  for z in mid_candidates:
    pos = (z["center"] - r_lo) / r_span
    if not (0.35 <= pos <= 0.72):
      continue

    htf_match = any(
        abs(s["price"] - z["center"]) <= avg_rng_30m * 1.3
        for s in all_htf_swings
    )
    if z.get("span_bars", 0) < 36 and not htf_match:
      continue

    touches, crosses = _measure_zone_chew(
        candles_30m, z["low"], z["high"], start_idx=z["first_idx"]
    )
    if crosses > 2:
      continue

    if not (z["low"] - proximity <= last_close <= z["high"] + proximity):
      continue

    wave_start = float(candles_30m[-min(len(candles_30m), 14)]["open"])
    direction = "SHORT" if last_close >= wave_start else "LONG"

    if bias_30m == "BEARISH" and direction != "SHORT":
      continue
    if bias_30m == "BULLISH" and direction != "LONG":
      continue

    pb_ended = _pullback_wave_ended(recent_tail, direction, avg_rng_30m)
    results.append({
        "level": z["center"],
        "zone_low": z["low"],
        "zone_high": z["high"],
        "direction": direction,
        "setup_type": "MID_PIVOT_RETEST",
        "boundary_type": "MACRO_MID_PIVOT",
        "source_tf": "3H+30M" if htf_match else "30M",
        "touches": touches,
        "body_crosses": crosses,
        "quality": "CLEAN" if crosses <= 1 else "MODERATE",
        "meta": {
            "state": "AT_MACRO_MID_PIVOT",
            "boundary_type": "MACRO_MID_PIVOT",
            "pullback_ended": pb_ended,
            "pos_in_range": round(pos, 3),
            "span_bars_30m": z.get("span_bars", 0),
            **envelope,
        },
    })

  return results


def _classify_range_zone(
    zone: dict,
    side: str,
    envelope: dict,
    avg_rng: float,
    htf_match: bool,
) -> tuple[str, str, float]:
  r_lo = envelope["range_low"]
  r_hi = envelope["range_high"]
  r_span = max(envelope["range_span"], avg_rng)
  pos_in_range = round((zone["center"] - r_lo) / r_span, 3)

  structural_span = zone.get("span_bars", 0) >= 48 or htf_match

  if side == "TOP":
    dist_from_top = r_hi - zone["center"]
    near_macro_edge = dist_from_top <= avg_rng * 1.8 or pos_in_range >= 0.86
    if near_macro_edge and structural_span:
      return "MACRO_BOUNDARY", "RANGE_BOUNDARY", pos_in_range
    return "LOCAL_SWING", "LOCAL_SWING_LEVEL", pos_in_range

  dist_from_bot = zone["center"] - r_lo
  near_macro_edge = dist_from_bot <= avg_rng * 1.8 or pos_in_range <= 0.14
  if near_macro_edge and structural_span:
    return "MACRO_BOUNDARY", "RANGE_BOUNDARY", pos_in_range
  return "LOCAL_SWING", "LOCAL_SWING_LEVEL", pos_in_range


def detect_active_levels(
    candles_30m: list[dict],
    candles_3h: list[dict] | None = None,
    bias_30m: str = "RANGE",
    lookback_30m: int = 240,
    max_body_crosses: int = 2,
    allow_local_in_range: bool = False,
) -> list[dict]:
  if not candles_30m or len(candles_30m) < 60:
    return []

  recent_30m = candles_30m[-min(len(candles_30m), lookback_30m) :]
  avg_rng_30m = _avg_range(recent_30m, lookback=40)
  if avg_rng_30m <= 0:
    return []

  last_close = float(recent_30m[-1]["close"])
  zone_half_width = avg_rng_30m * 0.45
  envelope = _compute_macro_envelope(recent_30m, avg_rng_30m)
  structural_8d = compute_8d_structural_levels(recent_30m, candles_3h)

  sh_30m, sl_30m = _find_swings(recent_30m, left=3, right=3)
  sh_3h, sl_3h = ([], [])
  if candles_3h and len(candles_3h) >= 10:
    sh_3h, sl_3h = _find_swings(candles_3h[-64:], left=2, right=2)

  active_zones: list[dict] = []

  mid_zones = _find_mid_pivot_zones(
      candles_30m=recent_30m,
      sh_30m=sh_30m,
      sl_30m=sl_30m,
      sh_3h=sh_3h,
      sl_3h=sl_3h,
      envelope=envelope,
      avg_rng_30m=avg_rng_30m,
      zone_half_width=zone_half_width,
      bias_30m=bias_30m,
  )
  active_zones.extend(mid_zones)

  if bias_30m in ("BULLISH", "BEARISH"):
    target_swings = sh_30m if bias_30m == "BULLISH" else sl_30m
    candidate_zones = _cluster_swings(
        target_swings, zone_half_width=zone_half_width, min_touches=1
    )

    for z in candidate_zones:
      touches, crosses = _measure_zone_chew(
          recent_30m, z["low"], z["high"], start_idx=z["first_idx"]
      )
      if crosses > max_body_crosses:
        continue

      state = _evaluate_trend_zone_state(
          recent_30m, z, bias=bias_30m, avg_rng=avg_rng_30m
      )
      if state is None:
        continue

      htf_swings = sh_3h if bias_30m == "BULLISH" else sl_3h
      htf_match = any(
          abs(s["price"] - z["center"]) <= avg_rng_30m * 1.3 for s in htf_swings
      )
      if z.get("span_bars", 0) < 36 and not htf_match:
        continue

      pos_in_range = round(
          (z["center"] - envelope["range_low"])
          / max(envelope["range_span"], avg_rng_30m),
          3,
      )
      boundary_type = (
          "MACRO_STRUCTURE"
          if (htf_match or z.get("span_bars", 0) >= 48)
          else "LOCAL_STRUCTURE"
      )

      active_zones.append({
          "level": z["center"],
          "zone_low": z["low"],
          "zone_high": z["high"],
          "direction": state["direction"],
          "setup_type": state["setup_type"],
          "boundary_type": boundary_type,
          "source_tf": "3H+30M" if htf_match else "30M",
          "touches": touches,
          "body_crosses": crosses,
          "quality": "CLEAN" if crosses <= 1 else "MODERATE",
          "meta": {
              **state,
              "boundary_type": boundary_type,
              "pos_in_range": pos_in_range,
              "span_bars_30m": z.get("span_bars", 0),
              **envelope,
              "structural_8d": structural_8d,
          },
      })

  else:
    top_zones = _cluster_swings(
        sh_30m, zone_half_width=zone_half_width, min_touches=2
    )
    bot_zones = _cluster_swings(
        sl_30m, zone_half_width=zone_half_width, min_touches=2
    )
    proximity = avg_rng_30m * 1.2
    recent_tail = recent_30m[-8:]

    for z in top_zones:
      touches, crosses = _measure_zone_chew(
          recent_30m, z["low"], z["high"], start_idx=z["first_idx"]
      )
      if crosses > 2:
        continue
      if not (z["low"] - proximity <= last_close <= z["high"] + proximity * 0.5):
        continue

      htf_match = any(
          abs(s["price"] - z["center"]) <= avg_rng_30m * 1.3 for s in sh_3h
      )
      b_type, setup_type, pos_in_range = _classify_range_zone(
          z, "TOP", envelope, avg_rng_30m, htf_match
      )
      if b_type != "MACRO_BOUNDARY" and not allow_local_in_range:
        continue

      pb_ended = _pullback_wave_ended(recent_tail, "SHORT", avg_rng_30m)
      active_zones.append({
          "level": z["center"],
          "zone_low": z["low"],
          "zone_high": z["high"],
          "direction": "SHORT",
          "setup_type": setup_type,
          "boundary_type": b_type,
          "source_tf": "3H+30M" if htf_match else "30M",
          "touches": touches,
          "body_crosses": crosses,
          "quality": "CLEAN" if crosses == 0 else "MODERATE",
          "meta": {
              "state": (
                  "AT_MACRO_RANGE_TOP"
                  if b_type == "MACRO_BOUNDARY"
                  else "AT_LOCAL_SWING_HIGH"
              ),
              "boundary_type": b_type,
              "pullback_ended": pb_ended,
              "pos_in_range": pos_in_range,
              "span_bars_30m": z.get("span_bars", 0),
              **envelope,
              "structural_8d": structural_8d,
          },
      })

    for z in bot_zones:
      touches, crosses = _measure_zone_chew(
          recent_30m, z["low"], z["high"], start_idx=z["first_idx"]
      )
      if crosses > 2:
        continue
      if not (z["low"] - proximity * 0.5 <= last_close <= z["high"] + proximity):
        continue

      htf_match = any(
          abs(s["price"] - z["center"]) <= avg_rng_30m * 1.3 for s in sl_3h
      )
      b_type, setup_type, pos_in_range = _classify_range_zone(
          z, "BOT", envelope, avg_rng_30m, htf_match
      )
      if b_type != "MACRO_BOUNDARY" and not allow_local_in_range:
        continue

      pb_ended = _pullback_wave_ended(recent_tail, "LONG", avg_rng_30m)
      active_zones.append({
          "level": z["center"],
          "zone_low": z["low"],
          "zone_high": z["high"],
          "direction": "LONG",
          "setup_type": setup_type,
          "boundary_type": b_type,
          "source_tf": "3H+30M" if htf_match else "30M",
          "touches": touches,
          "body_crosses": crosses,
          "quality": "CLEAN" if crosses == 0 else "MODERATE",
          "meta": {
              "state": (
                  "AT_MACRO_RANGE_BOTTOM"
                  if b_type == "MACRO_BOUNDARY"
                  else "AT_LOCAL_SWING_LOW"
              ),
              "boundary_type": b_type,
              "pullback_ended": pb_ended,
              "pos_in_range": pos_in_range,
              "span_bars_30m": z.get("span_bars", 0),
              **envelope,
              "structural_8d": structural_8d,
          },
      })

  priority_map = {
      "MACRO_BOUNDARY": 0,
      "MACRO_STRUCTURE": 0,
      "MACRO_MID_PIVOT": 1,
      "LOCAL_STRUCTURE": 2,
      "LOCAL_SWING": 3,
  }
  active_zones.sort(
      key=lambda item: (
          priority_map.get(item.get("boundary_type", ""), 4),
          0 if item["source_tf"] == "3H+30M" else 1,
          item["body_crosses"],
          -item["touches"],
      )
  )
  return active_zones
