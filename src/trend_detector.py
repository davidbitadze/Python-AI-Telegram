from statistics import mean


def _avg_range(candles: list[dict], lookback: int = 20) -> float:
  if not candles:
    return 0.0
  subset = candles[-lookback:]
  ranges = [max(0.0, float(c["high"]) - float(c["low"])) for c in subset]
  return mean(ranges) if ranges else 0.0


def _ema(values: list[float], period: int) -> list[float]:
  """ითვლის Exponential Moving Average-ს მნიშვნელობების სიაზე."""
  if not values or period <= 1:
    return list(values)
  k = 2.0 / (period + 1.0)
  ema_vals = [values[0]]
  for v in values[1:]:
    ema_vals.append(v * k + ema_vals[-1] * (1.0 - k))
  return ema_vals


def analyze_3h_trend(candles_3h: list[dict], lookback: int = 32) -> dict:
  """
    3H ტაიმფრეიმის მაკრო-ტრენდის შეფასება (~4-5 დღის ფანჯარაში, მაქს. 32 სანთელი).
    აბრუნებს {'bias': 'BULLISH' | 'BEARISH' | 'RANGE', 'net_move': float, 'slope': float}.
    """
  if not candles_3h or len(candles_3h) < 4:
    return {"bias": "RANGE", "net_move": 0.0, "slope": 0.0}

  eff_len = min(len(candles_3h), lookback)
  recent = candles_3h[-eff_len:]
  closes = [float(c["close"]) for c in recent]
  avg_rng = _avg_range(recent, lookback=min(len(recent), 16))

  mid = max(1, eff_len // 2)
  avg_first = mean(closes[:mid])
  avg_second = mean(closes[mid:])
  net_move = closes[-1] - float(recent[0]["open"])
  slope = avg_second - avg_first

  min_shift = max(avg_rng * 2.0, 1e-9)
  if slope >= min_shift and closes[-1] >= avg_first:
    bias = "BULLISH"
  elif slope <= -min_shift and closes[-1] <= avg_first:
    bias = "BEARISH"
  else:
    bias = "RANGE"

  return {
      "bias": bias,
      "net_move": round(net_move, 6),
      "slope": round(slope, 6),
  }


def analyze_30m_trend(candles_30m: list[dict], lookback: int = 240) -> dict:
  """
    30M ტრენდის ფილტრი 1-კვირიან ფანჯარაში (~240 სანთელი): BULLISH / BEARISH / RANGE.
    აერთიანებს:
    1) EMA(20) / EMA(50) მიმართულებას, დახრას და დაშორებას;
    2) სტრუქტურის სიმყარეს: კვირის მე-2 ნახევარში და ბოლო 2 დღეში (96 სანთელი)
       არ უნდა განახლდეს საპირისპირო ექსტრემუმი (BEARISH-ზე HH, BULLISH-ზე LL).
    """
  eff_lookback = min(len(candles_30m), lookback)
  if eff_lookback < 96:
    return {"bias": "RANGE", "reason": "INSUFFICIENT_BARS"}

  recent = candles_30m[-eff_lookback:]
  closes = [float(c["close"]) for c in recent]
  avg_rng = _avg_range(recent, lookback=min(len(recent), 60))
  if avg_rng <= 0:
    return {"bias": "RANGE", "reason": "ZERO_RANGE"}

  # 1. EMA(20) / EMA(50) და დახრა
  fast_ema = _ema(closes, period=20)
  slow_ema = _ema(closes, period=50)

  last_close = closes[-1]
  last_fast = fast_ema[-1]
  last_slow = slow_ema[-1]

  slope_bars = min(12, len(slow_ema) - 1)
  slow_slope = last_slow - slow_ema[-1 - slope_bars]
  min_slope = avg_rng * 1.2
  spread = abs(last_fast - last_slow)
  min_spread = avg_rng * 0.8

  # 2. სტრუქტურის სიმყარე (კვირის 1-ლი ნახევარი vs მე-2 ნახევარი + ბოლო 2 დღე)
  mid = eff_lookback // 2
  first_half = recent[:mid]
  second_half = recent[mid:]
  last_2days = recent[-min(len(recent), 96) :]

  first_high = max(float(c["high"]) for c in first_half)
  first_low = min(float(c["low"]) for c in first_half)

  second_high = max(float(c["high"]) for c in second_half)
  second_low = min(float(c["low"]) for c in second_half)

  last2d_high = max(float(c["high"]) for c in last_2days)
  last2d_low = min(float(c["low"]) for c in last_2days)

  bull_ema = (
      last_close > last_slow
      and last_fast > last_slow
      and slow_slope >= min_slope
      and spread >= min_spread
  )
  bull_structure = (
      second_low >= first_low
      and last2d_low >= first_low
      and second_high > first_high
  )
  if bull_ema and bull_structure:
    return {"bias": "BULLISH", "reason": "EMA_BULL_AND_HH_PROTECTED"}

  bear_ema = (
      last_close < last_slow
      and last_fast < last_slow
      and slow_slope <= -min_slope
      and spread >= min_spread
  )
  bear_structure = (
      second_high <= first_high
      and last2d_high <= first_high
      and second_low < first_low
  )
  if bear_ema and bear_structure:
    return {"bias": "BEARISH", "reason": "EMA_BEAR_AND_LL_PROTECTED"}

  return {"bias": "RANGE", "reason": "RANGE_OR_STRUCTURE_BROKEN"}


def analyze_5m_trend(candles_5m: list[dict], lookback: int = 48) -> dict:
  """
    5M მიკრო-ტრენდი / ბოლო 4 საათის (48 სანთელი) მიმართულება.
    """
  if not candles_5m or len(candles_5m) < 10:
    return {"bias": "RANGE", "net_move": 0.0}

  recent = candles_5m[-min(len(candles_5m), lookback) :]
  closes = [float(c["close"]) for c in recent]
  avg_rng = _avg_range(recent, lookback=min(len(recent), 20))
  net_move = closes[-1] - float(recent[0]["open"])
  min_move = max(avg_rng * 2.5, 1e-9)

  if net_move >= min_move:
    bias = "BULLISH"
  elif net_move <= -min_move:
    bias = "BEARISH"
  else:
    bias = "RANGE"

  return {"bias": bias, "net_move": round(net_move, 6)}


def evaluate_mtf_context(
    candles_30m: list[dict],
    candles_3h: list[dict] | None = None,
    candles_5m: list[dict] | None = None,
) -> dict:
  """
    აერთიანებს 30M, 3H და 5M ანალიზს და განსაზღვრავს:
    - bias_30m: 'BULLISH' | 'BEARISH' | 'RANGE'
    - aligned_3h: bool
    - allowed_directions: set[str]
    """
  t30 = analyze_30m_trend(candles_30m)
  bias_30m = t30["bias"]

  t3h = (
      analyze_3h_trend(candles_3h)
      if candles_3h
      else {"bias": "RANGE", "net_move": 0.0, "slope": 0.0}
  )
  t5m = (
      analyze_5m_trend(candles_5m)
      if candles_5m is not None
      else {"bias": "RANGE", "net_move": 0.0}
  )

  if bias_30m == "BULLISH" and t3h["bias"] == "BEARISH":
    return {
        "bias_30m": bias_30m,
        "aligned_3h": False,
        "allowed_directions": set(),
        "reason": "CONFLICT_30M_BULL_VS_3H_BEAR",
        "trend_30m": t30,
        "trend_3h": t3h,
        "trend_5m": t5m,
    }

  if bias_30m == "BEARISH" and t3h["bias"] == "BULLISH":
    return {
        "bias_30m": bias_30m,
        "aligned_3h": False,
        "allowed_directions": set(),
        "reason": "CONFLICT_30M_BEAR_VS_3H_BULL",
        "trend_30m": t30,
        "trend_3h": t3h,
        "trend_5m": t5m,
    }

  if bias_30m == "BULLISH":
    allowed = {"LONG"}
  elif bias_30m == "BEARISH":
    allowed = {"SHORT"}
  else:
    if t3h["bias"] == "BULLISH":
      allowed = {"LONG"}
    elif t3h["bias"] == "BEARISH":
      allowed = {"SHORT"}
    else:
      allowed = {"LONG", "SHORT"}

  return {
      "bias_30m": bias_30m,
      "aligned_3h": True,
      "allowed_directions": allowed,
      "reason": t30["reason"],
      "trend_30m": t30,
      "trend_3h": t3h,
      "trend_5m": t5m,
  }


def infer_30m_bias(candles_30m: list[dict], lookback: int = 240) -> str:
  """თავსებადობის wrapper `technical_filter.py`-სა და `main.py`-სთვის."""
  return analyze_30m_trend(candles_30m, lookback=lookback)["bias"]


def confirm_3h_alignment(candles_3h: list[dict], bias_30m: str) -> bool:
  """
    ამოწმებს, რომ 3H ტრენდი მკვეთრად არ ეწინააღმდეგებოდეს 30M-ის მიმართულებას.
    """
  if bias_30m == "RANGE" or not candles_3h:
    return True
  t3h = analyze_3h_trend(candles_3h)
  if bias_30m == "BULLISH":
    return t3h["bias"] != "BEARISH"
  if bias_30m == "BEARISH":
    return t3h["bias"] != "BULLISH"
  return True
