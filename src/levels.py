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
    zones.append({
        "low": round(low, 5),
        "high": round(high, 5),
        "center": round(center, 5),
        "touches": len(cl),
        "first_idx": min(x["index"] for x in cl),
        "last_idx": max(x["index"] for x in cl),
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
  """
    ამოწმებს, დასრულდა თუ არა კორექციის ტალღა ზონაზე:
    - LONG (BULLISH ტრენდი): გარღვევის შემდეგ იყო კორექციული ჩამოსვლა (წითელი სანთლები / დაბალი low),
      და ბოლო 1-2 სანთელში ჩნდება მწვანე შებრუნება (close > open) და ახალი ღრმა low არ ჩნდება.
    - SHORT (BEARISH ტრენდი): გარღვევის შემდეგ იყო კორექციული ასვლა (მწვანე სანთლები / მაღალი high),
      და ბოლო 1-2 სანთელში ჩნდება წითელი შებრუნება (close < open) და ახალი მაღალი high არ ჩნდება.
    """
  if len(candles_after_break) < 2:
    return False

  last = candles_after_break[-1]
  prev = candles_after_break[-2]
  last_o, last_c = float(last["open"]), float(last["close"])
  last_h, last_l = float(last["high"]), float(last["low"])
  prev_l, prev_h = float(prev["low"]), float(prev["high"])

  if direction == "LONG":
    # კორექციის ტალღაში უნდა ყოფილიყო მინიმუმ ერთი დაღმავალი/კორექციული სანთელი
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

  search_start = max(zone["first_idx"] + 1, n - 60)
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


def detect_active_levels(
    candles_30m: list[dict],
    candles_3h: list[dict] | None = None,
    bias_30m: str = "RANGE",
    lookback_30m: int = 240,
    max_body_crosses: int = 3,
) -> list[dict]:
  if not candles_30m or len(candles_30m) < 60:
    return []

  recent_30m = candles_30m[-min(len(candles_30m), lookback_30m) :]
  avg_rng_30m = _avg_range(recent_30m, lookback=40)
  if avg_rng_30m <= 0:
    return []

  last_close = float(recent_30m[-1]["close"])
  zone_half_width = avg_rng_30m * 0.45

  sh_30m, sl_30m = _find_swings(recent_30m, left=3, right=3)
  sh_3h, sl_3h = ([], [])
  if candles_3h and len(candles_3h) >= 10:
    sh_3h, sl_3h = _find_swings(candles_3h[-40:], left=2, right=2)

  active_zones: list[dict] = []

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
          abs(s["price"] - z["center"]) <= avg_rng_30m * 1.2 for s in htf_swings
      )

      active_zones.append({
          "level": z["center"],
          "zone_low": z["low"],
          "zone_high": z["high"],
          "direction": state["direction"],
          "setup_type": state["setup_type"],
          "source_tf": "3H+30M" if htf_match else "30M",
          "touches": touches,
          "body_crosses": crosses,
          "quality": "CLEAN" if crosses <= 1 else "MODERATE",
          "meta": state,
      })

  else:
    top_zones = _cluster_swings(
        sh_30m, zone_half_width=zone_half_width, min_touches=3
    )
    bot_zones = _cluster_swings(
        sl_30m, zone_half_width=zone_half_width, min_touches=3
    )
    proximity = avg_rng_30m * 1.2

    for z in top_zones:
      touches, crosses = _measure_zone_chew(
          recent_30m, z["low"], z["high"], start_idx=z["first_idx"]
      )
      if crosses > 2:
        continue
      if z["low"] - proximity <= last_close <= z["high"] + proximity * 0.5:
        active_zones.append({
            "level": z["center"],
            "zone_low": z["low"],
            "zone_high": z["high"],
            "direction": "SHORT",
            "setup_type": "RANGE_BOUNDARY",
            "source_tf": "30M",
            "touches": touches,
            "body_crosses": crosses,
            "quality": "CLEAN" if crosses == 0 else "MODERATE",
            "meta": {"state": "AT_RANGE_TOP", "pullback_ended": True},
        })

    for z in bot_zones:
      touches, crosses = _measure_zone_chew(
          recent_30m, z["low"], z["high"], start_idx=z["first_idx"]
      )
      if crosses > 2:
        continue
      if z["low"] - proximity * 0.5 <= last_close <= z["high"] + proximity:
        active_zones.append({
            "level": z["center"],
            "zone_low": z["low"],
            "zone_high": z["high"],
            "direction": "LONG",
            "setup_type": "RANGE_BOUNDARY",
            "source_tf": "30M",
            "touches": touches,
            "body_crosses": crosses,
            "quality": "CLEAN" if crosses == 0 else "MODERATE",
            "meta": {"state": "AT_RANGE_BOTTOM", "pullback_ended": True},
        })

  active_zones.sort(
      key=lambda item: (
          0 if item["source_tf"] == "3H+30M" else 1,
          item["body_crosses"],
          -item["touches"],
      )
  )
  return active_zones
