from datetime import datetime, timedelta
from statistics import mean


def _parse_dt(dt_str: str | None) -> datetime | None:
  if not dt_str:
    return None
  for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
    try:
      return datetime.strptime(dt_str[:19], fmt)
    except ValueError:
      continue
  return None


def filter_last_hours(candles: list[dict], hours: float = 36.0) -> list[dict]:
  """ტოვებს მხოლოდ ბოლო `hours` (ნაგულისხმებად 36 საათის) სანთლებს."""
  if not candles:
    return []
  parsed = [(c, _parse_dt(c.get("datetime"))) for c in candles]
  valid_dts = [dt for _, dt in parsed if dt is not None]
  if not valid_dts:
    max_bars = int(hours * 12)
    return candles[-max_bars:]
  latest_dt = max(valid_dts)
  cutoff = latest_dt - timedelta(hours=hours)
  return [c for c, dt in parsed if dt is not None and dt >= cutoff]


def _avg_range(candles: list[dict], lookback: int = 20) -> float:
  if not candles:
    return 0.0
  subset = candles[-lookback:]
  ranges = [max(0.0, float(c["high"]) - float(c["low"])) for c in subset]
  return mean(ranges) if ranges else 0.0


def _has_early_impulse_and_closeback(
    arch_slice: list[dict], avg_rng: float, direction: str
) -> bool:
  """
    ამოწმებს, იყო თუ არა არკის დასაწყის 1-3 სანთელში იმპულსური გასროლა
    და შემდეგ უკან ჩახურვა/კორექცია.
    """
  early = arch_slice[:3]
  for c in early:
    rng = max(float(c["high"]) - float(c["low"]), 1e-9)
    body = abs(float(c["close"]) - float(c["open"]))
    is_impulse = rng >= avg_rng * 1.15 and (body / rng) >= 0.45
    if not is_impulse:
      continue
    if direction == "LONG" and float(c["close"]) <= float(c["open"]) + rng * 0.35:
      return True
    if direction == "SHORT" and float(c["close"]) >= float(c["open"]) - rng * 0.35:
      return True
  return False


def find_double_pattern(
    window: list[dict],
    avg_rng: float,
    direction: str,
    last: dict,
    min_pattern_candles: int = 14,
    arch_mult_vs_first: float = 2.5,
    arch_min_avg_mult: float = 4.0,
    max_pierce_mult: float = 0.35,
    retest_recent: int = 2,
    pre_bars: int = 4,
) -> dict | None:
  """
    ეძებს Double Bottom (LONG) ან Double Top (SHORT) პატერნს 5M ფანჯარაში.
    აბრუნებს დეტალურ dict-ს ან None-ს.
    """
  n = len(window)
  if n < min_pattern_candles + pre_bars:
    return None

  if direction == "LONG":
    ext = [float(c["low"]) for c in window]
    opp = [float(c["high"]) for c in window]
    last_ext = float(last["low"])
    sign = 1.0
    pattern_name = "DOUBLE_BOTTOM"
  else:
    ext = [-float(c["high"]) for c in window]
    opp = [-float(c["low"]) for c in window]
    last_ext = -float(last["high"])
    sign = -1.0
    pattern_name = "DOUBLE_TOP"

  best = None
  first_retest_floor = max(0, n - retest_recent)
  for start_idx in range(pre_bars, n - min_pattern_candles + 1):
    first_c = window[start_idx]
    first_rng = max(float(first_c["high"]) - float(first_c["low"]), 1e-9)
    base_level = ext[start_idx]
    max_pierce = max(first_rng * max_pierce_mult, avg_rng * max_pierce_mult)

    if base_level > min(ext[start_idx - pre_bars : start_idx]):
      continue
    if last_ext < base_level - max_pierce:
      continue

    min_span = max(first_rng * arch_mult_vs_first, avg_rng * arch_min_avg_mult)
    for retest_idx in range(
        max(start_idx + min_pattern_candles - 1, first_retest_floor), n
    ):
      arch_slice_opp = opp[start_idx + 1 : retest_idx]
      if not arch_slice_opp:
        continue
      arch_span = max(arch_slice_opp) - base_level
      if arch_span < min_span:
        continue
      if any(
          ext[i] < base_level - max_pierce
          for i in range(start_idx + 1, retest_idx + 1)
      ):
        continue
      retest_dist = abs(ext[retest_idx] - base_level)
      if retest_dist > max(first_rng * 0.5, avg_rng * 0.5):
        continue

      arch_slice = window[start_idx + 1 : retest_idx]
      early = _has_early_impulse_and_closeback(arch_slice, avg_rng, direction)
      score = (arch_span / first_rng) + (0.25 if early else 0.0)
      if best is None or score > best[0]:
        best = (
            score,
            sign * base_level,
            sign * ext[retest_idx],
            retest_idx - start_idx + 1,
            round(arch_span / first_rng, 2),
            first_c.get("datetime"),
            early,
            round(arch_span / avg_rng, 2),
        )

  if best is None:
    return None

  _, base_lvl, retest_lvl, total_len, arch_mult_actual, start_dt, early, arch_vs_avg = best
  return {
      "pattern": pattern_name,
      "direction": direction,
      "level": round(mean([base_lvl, retest_lvl]), 5),
      "arch_start_dt": start_dt,
      "pattern_candles": total_len,
      "arch_vs_first_mult": arch_mult_actual,
      "arch_vs_avg_mult": arch_vs_avg,
      "early_impulse_closeback": early,
  }
