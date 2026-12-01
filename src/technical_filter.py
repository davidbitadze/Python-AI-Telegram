import os
from statistics import mean

from patterns import filter_last_hours, find_double_pattern
from trend_detector import confirm_3h_alignment, evaluate_mtf_context, infer_30m_bias

ARCH_MIN_AVG_MULT = float(os.environ.get("ARCH_MIN_AVG_MULT") or 4.0)

# „ნახმარი“ დონის ზღვარი: ჯგუფური შეხებების (კლასტერების) მაქსიმუმი 30M და 3H ჭრილში.
ZONE_MAX_30M_TOUCHES = int(os.environ.get("ZONE_MAX_30M_TOUCHES") or 12)
ZONE_MAX_3H_TOUCHES = int(os.environ.get("ZONE_MAX_3H_TOUCHES") or 6)


def _avg_range(candles: list[dict], lookback: int = 20) -> float:
  if not candles:
    return 0.0
  subset = candles[-lookback:]
  ranges = [max(0.0, float(c["high"]) - float(c["low"])) for c in subset]
  return mean(ranges) if ranges else 0.0


def _count_touch_clusters(
    candles: list[dict], level: float, tol: float, max_gap_bars: int = 4
) -> int:
  """
    ითვლის დონესთან შეხების „ჯგუფებს“ (კლასტერებს): ახლო/თანმიმდევრულ შეხებებს
    (როცა მათ შორის გამოტოვებული სანთლების რაოდენობა <= max_gap_bars) ერთ ჯგუფად აერთიანებს.
    """
  touch_indices = [
      idx
      for idx, c in enumerate(candles)
      if (float(c["low"]) - tol) <= level <= (float(c["high"]) + tol)
  ]
  if not touch_indices:
    return 0

  clusters = 1
  prev_idx = touch_indices[0]
  for idx in touch_indices[1:]:
    if (idx - prev_idx - 1) > max_gap_bars:
      clusters += 1
    prev_idx = idx
  return clusters


def evaluate_zone_freshness(
    level: float,
    candles_30m: list[dict],
    candles_3h: list[dict] | None = None,
    max_30m_touches: int = ZONE_MAX_30M_TOUCHES,
    max_3h_touches: int = ZONE_MAX_3H_TOUCHES,
) -> dict:
  """დონის სიმტკიცის ტესტი ჯგუფური შეხებების მიხედვით 30M და 3H სანთლებზე."""
  if not candles_30m:
    return {
        "zone_status": "UNKNOWN",
        "fresh_enough": True,
        "touches_30m": 0,
        "touches_3h": 0,
    }

  avg_30m_rng = _avg_range(candles_30m, lookback=30)
  tol_30m = max(avg_30m_rng * 0.35, level * 0.0003)
  touches_30m = _count_touch_clusters(
      candles_30m[-120:], level, tol_30m, max_gap_bars=4
  )

  touches_3h = 0
  if candles_3h:
    avg_3h_rng = _avg_range(candles_3h, lookback=16)
    tol_3h = max(avg_3h_rng * 0.35, level * 0.0006)
    touches_3h = _count_touch_clusters(
        candles_3h[-40:], level, tol_3h, max_gap_bars=2
    )

  fresh_enough = (touches_30m <= max_30m_touches) and (
      touches_3h <= max_3h_touches
  )
  if not fresh_enough:
    zone_status = "OVER_TESTED_ZONE"
  elif touches_30m >= max(4, max_30m_touches - 2) or touches_3h >= max(
      2, max_3h_touches - 1
  ):
    zone_status = "MODERATELY_TESTED_ZONE"
  else:
    zone_status = "FRESH_ZONE"

  return {
      "zone_status": zone_status,
      "fresh_enough": fresh_enough,
      "touches_30m": touches_30m,
      "touches_3h": touches_3h,
  }


def evaluate_volume_matrix(
    candles: list[dict], lookback: int, multiplier: float
) -> dict:
  """
    A.Volume SMA - Davit's Matrix v3.8 (REST API ადაპტაცია 1M lower-TF მოთხოვნების გარეშე):
    - 5M: lookback=200, multiplier=1.60
    - 30M: lookback=150, multiplier=1.50
    თუ volume მონაცემი არ მოდის (sma_vol == 0), იყენებს სანთლის დიაპაზონის/იმპულსის პროქსის.
    """
  if not candles:
    return {
        "above_threshold": False,
        "ratio": 0.0,
        "range_ratio": 0.0,
        "volume_source": "NO_DATA",
        "sma_vol": 0.0,
        "last_vol": 0.0,
        "candle_dir": "FLAT",
        "body_strength": 0.0,
        "proxy_delta_hint": "NO_DATA",
    }

  last = candles[-1]
  last_open = float(last["open"])
  last_close = float(last["close"])
  last_high = float(last["high"])
  last_low = float(last["low"])
  last_vol = float(last.get("volume") or 0.0)

  hist = candles[-(lookback + 1) : -1] if len(candles) > 1 else []
  vols = [
      float(c.get("volume") or 0.0)
      for c in hist
      if (c.get("volume") or 0.0) > 0
  ]

  if last_close > last_open:
    candle_dir = "BULLISH"
  elif last_close < last_open:
    candle_dir = "BEARISH"
  else:
    candle_dir = "FLAT"

  rng = max(last_high - last_low, 1e-9)
  body = last_close - last_open
  body_strength = round(abs(body) / rng, 2)
  avg_rng = _avg_range(candles[:-1] if len(candles) > 1 else candles, lookback=20)
  range_ratio = round(rng / avg_rng, 2) if avg_rng > 0 else 0.0

  sma_vol = mean(vols) if vols else 0.0
  if sma_vol > 0:
    threshold_vol = sma_vol * multiplier
    above_threshold = last_vol >= threshold_vol
    ratio = round(last_vol / sma_vol, 2)
    volume_source = "VOL_SMA"
    if not above_threshold:
      proxy_hint = "BELOW_THRESHOLD"
    elif candle_dir == "BULLISH" and body_strength >= 0.45:
      proxy_hint = "STRONG_BULL_IMPULSE_VERIFY_TV_CIRCLE"
    elif candle_dir == "BEARISH" and body_strength >= 0.45:
      proxy_hint = "STRONG_BEAR_IMPULSE_VERIFY_TV_CIRCLE"
    else:
      proxy_hint = "MIXED_WICK_OR_WEAK_BODY_VERIFY_TV_CIRCLE"
  else:
    above_threshold = range_ratio >= 1.35 and body_strength >= 0.50
    ratio = 0.0
    volume_source = "RANGE_PROXY"
    if candle_dir == "BULLISH" and above_threshold:
      proxy_hint = "PROXY_STRONG_BULL_RANGE_VERIFY_TV_CIRCLE"
    elif candle_dir == "BEARISH" and above_threshold:
      proxy_hint = "PROXY_STRONG_BEAR_RANGE_VERIFY_TV_CIRCLE"
    elif range_ratio >= 1.15:
      proxy_hint = "PROXY_MODERATE_RANGE_VERIFY_TV_CIRCLE"
    else:
      proxy_hint = "PROXY_LOW_RANGE_VERIFY_TV_CIRCLE"

  return {
      "above_threshold": above_threshold,
      "ratio": ratio,
      "range_ratio": range_ratio,
      "volume_source": volume_source,
      "multiplier": multiplier,
      "lookback": lookback,
      "sma_vol": round(sma_vol, 2),
      "last_vol": round(last_vol, 2),
      "candle_dir": candle_dir,
      "body_strength": body_strength,
      "proxy_delta_hint": proxy_hint,
  }


def _detect_at(
    candles_5m: list[dict],
    candles_30m: list[dict],
    bias_30m: str,
    aligned_3h: bool,
    candles_3h: list[dict] | None = None,
    min_pattern_candles: int = 14,
    arch_mult_vs_first: float = 2.5,
    arch_min_avg_mult: float = ARCH_MIN_AVG_MULT,
    max_pierce_mult: float = 0.35,
    retest_recent: int = 2,
    pre_bars: int = 4,
    max_age_hours: float = 36.0,
    allowed_directions: set[str] | None = None,
) -> dict | None:
  """
    5M ეტაპი: იყენებს trend_detector-ის MTF კონტექსტს და patterns.py-ის
    Double Bottom / Double Top ძებნას.
    """
  recent_5m = filter_last_hours(candles_5m, hours=max_age_hours)
  if not aligned_3h or len(recent_5m) < max(20, min_pattern_candles + 2):
    return None

  mtf = evaluate_mtf_context(
      candles_30m=candles_30m, candles_3h=candles_3h, candles_5m=recent_5m
  )
  eff_allowed = (
      allowed_directions
      if allowed_directions is not None
      else mtf["allowed_directions"]
  )
  if not eff_allowed:
    return None

  avg_rng = _avg_range(recent_5m, lookback=20)
  if avg_rng <= 0:
    return None

  last = recent_5m[-1]
  last_open = float(last["open"])
  last_close = float(last["close"])
  last_body = abs(last_close - last_open)
  last_range = max(float(last["high"]) - float(last["low"]), 1e-9)

  window = recent_5m[-min(len(recent_5m), 96) :]
  found: dict | None = None

  for direction, bullish in (("LONG", True), ("SHORT", False)):
    if direction not in eff_allowed:
      continue
    # ფონის/მიმართულების შესაბამისი ფერი: LONG -> მწვანე, SHORT -> წითელი
    candle_color_ok = (last_close > last_open) if bullish else (last_close < last_open)
    if not candle_color_ok:
      continue

    pat = find_double_pattern(
        window=window,
        avg_rng=avg_rng,
        direction=direction,
        last=last,
        min_pattern_candles=min_pattern_candles,
        arch_mult_vs_first=arch_mult_vs_first,
        arch_min_avg_mult=arch_min_avg_mult,
        max_pierce_mult=max_pierce_mult,
        retest_recent=retest_recent,
        pre_bars=pre_bars,
    )
    if pat is None:
      continue

    found = {
        **pat,
        "bias_30m": bias_30m or mtf["bias_30m"],
        "zone_freshness": evaluate_zone_freshness(
            pat["level"], candles_30m, candles_3h
        ),
        "max_age_hours": max_age_hours,
        "last_candle": last,
        "impulse_ratio": round(last_body / last_range, 2),
        "mtf_context": mtf,
    }
    break

  if not found:
    return None

  found["matrix_5m"] = evaluate_volume_matrix(
      candles_5m, lookback=200, multiplier=1.60
  )
  found["matrix_30m"] = evaluate_volume_matrix(
      candles_30m, lookback=150, multiplier=1.50
  )
  return found


def detect_5m_candidate(
    candles_5m: list[dict],
    candles_30m: list[dict],
    bias_30m: str,
    aligned_3h: bool,
    lookback_candles: int = 6,
    candles_3h: list[dict] | None = None,
    arch_min_avg_mult: float | None = None,
) -> dict | None:
  """
    ამოწმებს ბოლო `lookback_candles` ხუთწუთიან სანთელს (6 = 30 წუთი), რადგან
    სკანირება ყოველ 30 წუთში ერთხელ ხდება. აბრუნებს ყველაზე ახალ პატერნს.
    """
  for k in range(lookback_candles):
    subset = candles_5m[: len(candles_5m) - k]
    extra = (
        {}
        if arch_min_avg_mult is None
        else {"arch_min_avg_mult": arch_min_avg_mult}
    )
    found = _detect_at(
        subset,
        candles_30m,
        bias_30m,
        aligned_3h,
        candles_3h=candles_3h,
        **extra,
    )
    if found:
      found["candles_ago"] = k
      return found
  return None


__all__ = [
    "ARCH_MIN_AVG_MULT",
    "ZONE_MAX_30M_TOUCHES",
    "ZONE_MAX_3H_TOUCHES",
    "confirm_3h_alignment",
    "detect_5m_candidate",
    "evaluate_volume_matrix",
    "evaluate_zone_freshness",
    "infer_30m_bias",
]
