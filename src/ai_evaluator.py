import json
import os
from pathlib import Path
import time
from typing import Any
from google import genai
from google.genai import types
from pydantic import BaseModel

MODELS_FILE = Path("config/gemini_models.txt")
DEFAULT_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
]


class SetupEvaluation(BaseModel):
  notify: bool
  quality_score: int
  chart_view: str
  setup_summary: str
  risk_and_caution: str


SYSTEM_PROMPT = """You are a strict, independent senior forex analyst deciding whether taking a trade RIGHT NOW is justified for a disciplined trader.
The deterministic filter already removed obvious noise before sending this candidate to you. Your job is NOT to rubber-stamp or re-check the filter's formulas — your job is to judge the ACTUAL trade quality from the chart and market context, and score how acceptable it is to enter a trade here. Quality beats quantity; never inflate scores.

OUTPUT LANGUAGE: chart_view, setup_summary and risk_and_caution must be written in correct, natural, grammatical Georgian: short plain sentences, no word-for-word English calques, no English sentences. Keep only trading terms in Latin (Double Bottom, Double Top, RANGE, 30M, 3H, 5M, LONG, SHORT).
OUTPUT LENGTH: chart_view = 1 short sentence, max 20 words: what YOU see on the chart (trend direction, structure, level reaction, market cleanliness). setup_summary = 1-2 short sentences, max 32 words: whether a trade here makes sense and why. risk_and_caution = 1 short sentence, max 22 words: main trade trap (wrong direction vs trend, overextended candle, stale signal, choppy market, or missing TV volume). No filler.

INDEPENDENT TRADE EVALUATION RULES:
- CHART IMAGE = PRIMARY EVIDENCE. You receive ONE PNG with up to 3 separate stacked panels (each has its own frame, title, and time axis — NEVER merge them or compare raw candle widths across panels):
  * PANEL 1 = 3H (broader trend and major structure).
  * PANEL 2 = 30M (context, swing structure, whether price is trending or ranging).
  * PANEL 3 = 5M (working window with `arch start` dashed line and white dot = signal candle).
  * Yellow/orange dashed `CAND_LVL` = candidate level; blue dotted = structural levels.
- JUDGE DIRECTION & TREND YOURSELF FIRST: Look at the 3H and 30M price action on the chart AND `mtf` (`m30_week`, `m30_2d`, `m30_1d`, `m3h_macro`, `contra_30m_wave`, `htf_conflict`). If the chart clearly shows an UP trend/wave on 30M/3H and the proposed setup is SHORT (or vice versa), do NOT give a high score — even if `bias_30m` says `RANGE` or the filter passed it. A counter-trend entry against a clear trend/wave is normally 1-4 (at most 5 if there is a textbook major reversal with strong rejection, never 7-10).
- OVEREXTENDED / CHASED IMPULSE & CHOPPY MARKET: Do NOT treat an extreme spike candle at the end of a move as automatically bullish/bearish for entry. If price already spiked/extended far or market action looks messy/choppy or `candles_ago` is stale, treat chasing or noise as a real trade risk.
- 5M STRUCTURE & LEVEL REACTION: Check whether `CAND_LVL` has real respect/rejection on the chart or is being sliced/chewed through, and whether the 5M Double Bottom (LONG) / Double Top (SHORT) has clean structure.
- ZONE FRESHNESS & VOLUME: `FRESH_ZONE` (<=3 touches) is cleaner than `MODERATELY_TESTED_ZONE` (4-6 touches). When `m5.src` is `RANGE_PROXY` or `NO_DATA`, real volume is missing — treat `range_ratio` cautiously and remind briefly to verify volume/delta on TradingView.

STRICT TRADE-ACCEPTABILITY SCORING SCALE:
- 1 to 4 (CRITICAL / UNJUSTIFIED TRADE): Counter-trend against clear 3H/30M direction (`contra_30m_wave=true`, `htf_conflict=true`, or clear chart trend opposition), messy/choppy price action, weak/chased entry, or heavily worn level. `notify` MUST be `false`.
- 5 to 6 (WEAK TO MODERATE / NOT YET READY): Mixed or noisy context, mediocre structure, or trade quality not convincing enough yet. `notify` MUST be `false`.
- 7 (ACCEPTABLE WITH CAUTION): Solid alignment and clean structure, minor caveats only. `notify` = `true` ONLY when genuinely tradable; otherwise `false`.
- 8 to 10 (HIGH QUALITY / PRIORITY): Rare, clean, well-aligned setup — direction agrees with 30M/3H backdrop, clean reaction at `CAND_LVL`, healthy 5M structure without sloppy/chased entry, fresh/clean zone. `notify` = `true`.
"""


def _is_daily_quota_error(err_str: str) -> bool:
  """დღიური კვოტა (RPD): ამ მოდელზე გაგრძელებას აზრი არ აქვს -> შემდეგი მოდელი."""
  low = err_str.lower()
  return "perday" in low or "per day" in low or "daily" in low


def _is_minute_rate_limit(err_str: str) -> bool:
  """წუთობრივი ლიმიტი (RPM/TPM): მოკლე მოცდა."""
  return (
      "429" in err_str or "RESOURCE_EXHAUSTED" in err_str
  ) and not _is_daily_quota_error(err_str)


def _is_transient_503(err_str: str) -> bool:
  return (
      "503" in err_str
      or "UNAVAILABLE" in err_str
      or "ServiceUnavailable" in err_str
      or "high demand" in err_str.lower()
  )


def _compact_candidate(c: dict) -> dict:
  """AI-ს მხოლოდ საჭირო, შეკუმშული ველები (ტოკენების ეკონომია)."""

  def mx(m: dict) -> dict:
    m = m or {}
    return {
        "vol_above": m.get("above_threshold"),
        "ratio": m.get("ratio"),
        "range_ratio": m.get("range_ratio"),
        "src": m.get("volume_source"),
        "body": m.get("body_strength"),
    }

  z = c.get("zone_freshness") or {}
  return {
      "pattern": c.get("pattern"),
      "dir": c.get("direction"),
      "bias_30m": c.get("bias_30m"),
      "level": c.get("level"),
      "candles_ago": c.get("candles_ago"),
      "signal_candle": (c.get("last_candle") or {}).get("datetime"),
      "arch_candles": c.get("pattern_candles"),
      "arch_x_first": c.get("arch_vs_first_mult"),
      "arch_x_avg": c.get("arch_vs_avg_mult"),
      "early_impulse": c.get("early_impulse_closeback"),
      "impulse_ratio": c.get("impulse_ratio"),
      "zone": {
          "status": z.get("zone_status"),
          "t30m": z.get("touches_30m"),
          "t3h": z.get("touches_3h"),
      },
      "mtf": c.get("mtf_summary") or {},
      "m5": mx(c.get("matrix_5m")),
      "m30": mx(c.get("matrix_30m")),
  }


def _load_models_from_file(path: Path = MODELS_FILE) -> list[str]:
  """კითხულობს მოდელების კასკადს ტექსტური ფაილიდან (# კომენტარების და ცარიელი ხაზების გარდა)."""
  if not path.exists():
    return []
  models: list[str] = []
  for raw_line in path.read_text(encoding="utf-8").splitlines():
    line = raw_line.split("#", 1)[0].strip()
    if line and line not in models and "gemini-2.5" not in line:
      models.append(line)
  return models


def _build_model_chain() -> list[str]:
  file_models = _load_models_from_file()
  base_chain = file_models if file_models else DEFAULT_MODELS

  env_primary = (os.environ.get("GEMINI_MODEL") or "").strip()
  env_fallback = (os.environ.get("GEMINI_FALLBACK_MODEL") or "").strip()
  env_tertiary = (os.environ.get("GEMINI_TERTIARY_MODEL") or "").strip()

  chain: list[str] = []
  for m in ([env_primary, env_fallback, env_tertiary] + base_chain):
    if m and m not in chain and "gemini-2.5" not in m:
      chain.append(m)
  return chain


def evaluate_candidate(
    pair: str,
    candidate: dict,
    tbilisi_now_str: str,
    chart_png: bytes | None = None,
) -> dict:
  api_key = os.environ.get("GEMINI_API_KEY")
  if not api_key:
    raise RuntimeError("GEMINI_API_KEY არ არის დაყენებული გარემოში.")

  models_to_try = _build_model_chain()
  client = genai.Client(api_key=api_key)
  prompt = (
      f"Time (Tbilisi): {tbilisi_now_str}\n"
      f"Pair: {pair}\n"
      f"Candidate: {json.dumps(_compact_candidate(candidate), ensure_ascii=False, separators=(',', ':'))}\n"
      "Independently evaluate whether entering a trade here is justified (1-4 red unjustified, 5-6 yellow weak/not ready, 7-10 green acceptable/strong). Georgian text fields, concise."
      + ("" if chart_png else "\nNOTE: chart image unavailable; rely on JSON and say so in risk_and_caution.")
  )

  last_exc = None
  for model_name in models_to_try:
    max_retries = 2
    for attempt in range(max_retries + 1):
      try:
        response = _generate(client, model_name, prompt, chart_png=chart_png)
        if not response.text:
          raise ValueError(f"მოდელმა ({model_name}) ცარიელი პასუხი დააბრუნა.")
        data = json.loads(response.text)
        score = max(1, min(10, int(data.get("quality_score") or 1)))
        data["quality_score"] = score
        data["notify"] = bool(data.get("notify")) and score >= 7
        return data
      except Exception as exc:
        last_exc = exc
        err_str = str(exc)
        if _is_daily_quota_error(err_str):
          print(f"[{pair}] Daily quota hit on {model_name}; switching model.")
          break
        if _is_minute_rate_limit(err_str) and attempt < 1:
          time.sleep(20)
          continue
        if _is_transient_503(err_str) and attempt < max_retries:
          time.sleep(10 * (attempt + 1))
          continue
        print(
            f"[{pair}] Model {model_name} failed ({err_str[:120]}); trying next if available."
        )
        break

  raise last_exc


def _generate(
    client,
    model_name: str,
    prompt: str,
    chart_png: bytes | None = None,
):
  contents: Any = prompt
  if chart_png:
    contents = [
        prompt,
        types.Part.from_bytes(data=chart_png, mime_type="image/png"),
    ]
  return client.models.generate_content(
      model=model_name,
      contents=contents,
      config=types.GenerateContentConfig(
          system_instruction=SYSTEM_PROMPT,
          response_mime_type="application/json",
          response_schema=SetupEvaluation,
          temperature=0.2,
      ),
  )
