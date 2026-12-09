import os
from statistics import mean

from levels import _avg_range, compute_8d_structural_levels, detect_active_levels
from patterns import filter_last_hours, find_double_pattern
from trend_detector import confirm_3h_alignment, evaluate_mtf_context, infer_30m_bias

ARCH_MIN_AVG_MULT = float(os.environ.get("ARCH_MIN_AVG_MULT") or 4.0)
# სტრუქტურულ დონესთან დაშორების დასაშვები ზღვარი (30M საშუალო დიაპაზონის ჯერადი)
LEVEL_MATCH_PAD_30M = float(os.environ.get("LEVEL_MATCH_PAD_30M") or 1.05)
USE_LEVEL_ZONES = os.environ.get("USE_LEVEL_ZONES", "true").lower() == "true"

# „ნახმარი“ დონის ზღვარი: ჯგუფური შეხებების (კლასტერების) მაქსიმუმი 30M და 3H ჭრილში.
ZONE_MAX_30M_TOUCHES = int(os.environ.get("ZONE_MAX_30M_TOUCHES") or 6)
ZONE_MAX_3H_TOUCHES = int(os.environ.get("ZONE_MAX_3H_TOUCHES") or 3)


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
  tol_30m = max(avg_30m_rng * 0.45, level * 0.0004)
  touches_30m = _count_touch_clusters(
      candles_30m[-140:], level, tol_30m, max_gap_bars=4
  )

  touches_3h = 0
  if candles_3h:
    avg_3h_rng = _avg_range(candles_3h, lookback=16)
    tol_3h = max(avg_3h_rng * 0.40, level * 0.0007)
    touches_3h = _count_touch_clusters(
        candles_3h[-40:], level, tol_3h, max_gap_bars=2
    )

  fresh_enough = (touches_30m <= max_30m_touches) and (
      touches_3h <= max_3h_touches
  )
  if not fresh_enough:
    zone_status = "OVER_TESTED_ZONE"
  elif touches_30m >= max(4, max_30m_touches - 1) or touches_3h >= max(
      2, max_3h_touches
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


def _wave_direction(candles: list[dict], bars: int) -> dict:
  """მოკლე შეჯამება კონკრეტული ფანჯრის მოძრაობაზე (დაზიპული ტალღა)."""
  if not candles:
    return {"dir": "FLAT", "move_x_atr": 0.0, "from": 0.0, "to": 0.0}
  sub = candles[-min(len(candles), bars) :]
  avg_rng = max(_avg_range(sub, lookback=min(len(sub), 20)), 1e-9)
  start_p = float(sub[0]["open"])
  end_p = float(sub[-1]["close"])
  move = end_p - start_p
  move_x = round(move / avg_rng, 2)
  if move_x >= 2.0:
    wdir = "UP"
  elif move_x <= -2.0:
    wdir = "DOWN"
  else:
    wdir = "FLAT"
  return {
      "dir": wdir,
      "move_x_atr": move_x,
      "from": round(start_p, 5),
      "to": round(end_p, 5),
  }


def build_compressed_mtf_summary(
    candles_30m: list[dict],
    candles_3h: list[dict] | None,
    candles_5m: list[dict],
    direction: str,
    level: float,
    mtf: dict,
) -> dict:
  """
  240 სანთლის ნედლი მასივის ნაცვლად აგებს „დაზიპულ“ MTF პასპორტს AI-სთვის:
  - 30M 1-კვირიანი, 2-დღიანი (48 ბარი) და 1-დღიანი (24 ბარი) ტალღები
  - სად დგას ფასი კვირის დიაპაზონში (0.0 = კვირის ფსკერი, 1.0 = კვირის წვერი)
  - 3H მაკრო-ფონი და კონფლიქტი 30M ტალღასთან
  - კონტრტრენდის პირდაპირი ნიშნები
  """
  w30_week = _wave_direction(candles_30m, 240)
  w30_2d = _wave_direction(candles_30m, 48)
  w30_1d = _wave_direction(candles_30m, 24)
  w3h_macro = _wave_direction(candles_3h or [], 32)
  w5_4h = _wave_direction(candles_5m, 48)

  sub30 = candles_30m[-min(len(candles_30m), 240) :] if candles_30m else []
  if sub30:
    wk_hi = max(float(c["high"]) for c in sub30)
    wk_lo = min(float(c["low"]) for c in sub30)
    wk_span = max(wk_hi - wk_lo, 1e-9)
    pos_in_week = round((level - wk_lo) / wk_span, 2)
  else:
    wk_hi, wk_lo, pos_in_week = level, level, 0.5

  contra_30m_wave = (
      direction == "LONG"
      and (w30_2d["dir"] == "DOWN" or w30_week["dir"] == "DOWN")
  ) or (
      direction == "SHORT"
      and (w30_2d["dir"] == "UP" or w30_week["dir"] == "UP")
  )

  t3h_bias = (mtf.get("trend_3h") or {}).get("bias", "RANGE")
  htf_conflict = (
      (
          w30_2d["dir"] == "DOWN"
          and (t3h_bias == "BULLISH" or w3h_macro["dir"] == "UP")
      )
      or (
          w30_2d["dir"] == "UP"
          and (t3h_bias == "BEARISH" or w3h_macro["dir"] == "DOWN")
      )
      or not bool(mtf.get("aligned_3h", True))
  )

  return {
      "bias_30m_label": mtf.get("bias_30m", "RANGE"),
      "bias_3h_label": t3h_bias,
      "m30_week": w30_week,
      "m30_2d": w30_2d,
      "m30_1d": w30_1d,
      "m30_week_hi": round(wk_hi, 5),
      "m30_week_lo": round(wk_lo, 5),
      "level_pos_in_week": pos_in_week,
      "m3h_macro": w3h_macro,
      "m5_4h": w5_4h,
      "contra_30m_wave": contra_30m_wave,
      "htf_conflict": htf_conflict,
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
  avg_rng = _avg_range(
      candles[:-1] if len(candles) > 1 else candles, lookback=20
  )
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


def _match_8d_structural_level(
    structural_8d: dict,
    direction: str,
    level: float,
    avg_rng_30m: float,
    avg_rng_5m: float,
) -> dict | None:
  """
  პოულობს მიმართულების შესაბამის სტრუქტურულ ნიშნულს (TOP / MID / BOT / STRUCT):
  - LONG-ისთვის დასაშვებია BOT, MID ან STRUCT ნიშნული,
  - SHORT-ისთვის დასაშვებია TOP, MID ან STRUCT ნიშნული.
  """
  levels = structural_8d.get("structural_pool") or structural_8d.get("levels") or []
  if not levels:
    return None

  allowed_roles = (
      {"BOT", "MID", "STRUCT"} if direction == "LONG" else {"TOP", "MID", "STRUCT"}
  )
  pad = max(avg_rng_30m * LEVEL_MATCH_PAD_30M, avg_rng_5m * 3.5)

  best_match: dict | None = None
  best_dist = float("inf")
  for item in levels:
    if item.get("role") not in allowed_roles:
      continue
    target_lvl = float(item["level"])
    dist = abs(level - target_lvl)
    if dist <= pad and dist < best_dist:
      best_dist = dist
      best_match = item

  return best_match


def _match_active_zone(
    active_zones: list[dict],
    direction: str,
    level: float,
    avg_rng: float,
) -> dict | None:
  """პოულობს მიმართულების შესაბამის აქტიურ 30M/3H ზონას, რომელთანაც პატერნის დონე დგას."""
  for z in active_zones:
    if z.get("direction") != direction:
      continue
    z_low = float(z["zone_low"])
    z_high = float(z["zone_high"])
    pad = max((z_high - z_low) * 0.75, avg_rng * 2.2)
    if (z_low - pad) <= level <= (z_high + pad):
      return z
  return None


_STAGES = {
    "NOT_ALIGNED_OR_FEW_BARS": 0,
    "NO_ALLOWED_DIRECTION": 1,
    "NO_PATTERN": 2,
    "LAST_CANDLE_COLOR": 3,
    "NO_LEVEL_MATCH": 4,
    "PASSED": 5,
}


def _note(diag: dict | None, stage: str, text: str = "") -> None:
  """ინახავს ყველაზე შორს მიღწეულ ფილტრის ეტაპს (რატომ გაჩერდა კანდიდატი)."""
  if diag is None:
    return
  if _STAGES[stage] >= _STAGES.get(diag.get("stage", ""), -1):
    diag["stage"] = stage
    diag["text"] = text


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
    diag: dict | None = None,
) -> dict | None:
  """
  5M ეტაპი: იყენებს trend_detector-ის MTF კონტექსტს, გაფართოებულ სტრუქტურულ
  ნიშნულებს/აქტიურ ზონებს და patterns.py-ის Double Bottom / Double Top ძებნას.
  """
  recent_5m = filter_last_hours(candles_5m, hours=max_age_hours)
  if not aligned_3h or len(recent_5m) < max(20, min_pattern_candles + 2):
    _note(diag, "NOT_ALIGNED_OR_FEW_BARS", f"aligned_3h={aligned_3h}, bars={len(recent_5m)}")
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
    _note(diag, "NO_ALLOWED_DIRECTION", f"bias gating -> no direction (bias={mtf.get('bias_30m')})")
    return None

  eff_bias = bias_30m or mtf["bias_30m"]
  avg_rng_30m = _avg_range(candles_30m[-120:], lookback=40)
  avg_rng = _avg_range(recent_5m, lookback=20)
  if avg_rng <= 0:
    return None

  structural_8d = compute_8d_structural_levels(candles_30m, candles_3h)
  active_zones = (
      detect_active_levels(
          candles_30m=candles_30m,
          candles_3h=candles_3h,
          bias_30m=eff_bias,
      )
      if USE_LEVEL_ZONES
      else []
  )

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
    candle_color_ok = (
        (last_close > last_open) if bullish else (last_close < last_open)
    )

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
      _note(diag, "NO_PATTERN", f"{direction}: Double {'Bottom' if bullish else 'Top'} ვერ მოიძებნა 5M-ზე (arch>={arch_min_avg_mult}x avg)")
      continue
    if not candle_color_ok:
      _note(
          diag,
          "LAST_CANDLE_COLOR",
          f"{direction}: პატერნი არის (lvl={pat['level']}), მაგრამ ბოლო 5M სანთლის ფერი საწინააღმდეგოა",
      )
      continue

    matched_8d = _match_8d_structural_level(
        structural_8d=structural_8d,
        direction=direction,
        level=float(pat["level"]),
        avg_rng_30m=avg_rng_30m,
        avg_rng_5m=avg_rng,
    )
    matched_zone = _match_active_zone(
        active_zones=active_zones,
        direction=direction,
        level=float(pat["level"]),
        avg_rng=avg_rng,
    )

    if matched_8d is None and matched_zone is None:
      pool = structural_8d.get("structural_pool") or structural_8d.get("levels") or []
      near_txt = "no_levels"
      if pool:
        nearest = min(pool, key=lambda it: abs(float(it["level"]) - float(pat["level"])))
        d_atr = abs(float(nearest["level"]) - float(pat["level"])) / max(avg_rng_30m, 1e-9)
        near_txt = (
            f"nearest={nearest.get('role')} {nearest['level']} dist={d_atr:.2f}x30M_ATR "
            f"(limit {LEVEL_MATCH_PAD_30M})"
        )
      _note(diag, "NO_LEVEL_MATCH", f"{direction}: {pat['pattern']} lvl={pat['level']} | {near_txt}")
      continue

    if matched_8d is None and matched_zone is not None:
      matched_8d = {
          "role": "STRUCT",
          "label": f"აქტიური ზონა ({matched_zone.get('source_tf', '30M')})",
          "level": float(matched_zone["level"]),
          "pos": (matched_zone.get("meta") or {}).get("pos_in_range", 0.5),
          "is_flip": matched_zone.get("setup_type") == "MID_PIVOT_RETEST",
          "impulse_atr": 0.0,
          "crosses_3h": matched_zone.get("body_crosses", 0),
          "score": 0.0,
          "dist_30m_atr": round(
              abs(float(last["close"]) - float(matched_zone["level"]))
              / max(avg_rng_30m, 1e-9),
              2,
          ),
      }

    if USE_LEVEL_ZONES and matched_zone is None:
      matched_zone = {
          "level": matched_8d["level"],
          "zone_low": matched_8d["level"],
          "zone_high": matched_8d["level"],
          "direction": direction,
          "setup_type": f"8D_3H_{matched_8d['role']}",
          "boundary_type": "MACRO_8D_3H",
          "source_tf": "3H",
          "touches": 1,
          "body_crosses": matched_8d["crosses_3h"],
          "quality": "CLEAN" if matched_8d["crosses_3h"] <= 1 else "MODERATE",
          "meta": {
              "state": f"AT_8D_{matched_8d['role']}",
              "pullback_ended": True,
              "structural_8d": structural_8d,
          },
      }

    found = {
        **pat,
        "bias_30m": eff_bias,
        "structural_8d_level": matched_8d,
        "structural_8d": structural_8d,
        "level_zone": matched_zone,
        "zone_freshness": evaluate_zone_freshness(
            matched_8d["level"], candles_30m, candles_3h
        ),
        "max_age_hours": max_age_hours,
        "last_candle": last,
        "impulse_ratio": round(last_body / last_range, 2),
        "mtf_context": mtf,
        "mtf_summary": build_compressed_mtf_summary(
            candles_30m=candles_30m,
            candles_3h=candles_3h,
            candles_5m=recent_5m,
            direction=direction,
            level=matched_8d["level"],
            mtf=mtf,
        ),
    }
    break

  if not found:
    return None
  _note(diag, "PASSED", "")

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
    diag: dict | None = None,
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
        diag=diag,
        **extra,
    )
    if found:
      found["candles_ago"] = k
      return found
  return None


__all__ = [
    "ARCH_MIN_AVG_MULT",
    "LEVEL_MATCH_PAD_30M",
    "USE_LEVEL_ZONES",
    "ZONE_MAX_30M_TOUCHES",
    "ZONE_MAX_3H_TOUCHES",
    "build_compressed_mtf_summary",
    "confirm_3h_alignment",
    "detect_5m_candidate",
    "evaluate_volume_matrix",
    "evaluate_zone_freshness",
    "infer_30m_bias",
]
