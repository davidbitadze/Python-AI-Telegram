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


SYSTEM_PROMPT = """You are a strict, independent senior forex analyst evaluating raw technical setups for a disciplined trader. Quality beats quantity; never sugarcoat weak or counter-trend setups.

OUTPUT LANGUAGE: chart_view, setup_summary and risk_and_caution must be written in correct, natural, grammatical Georgian: short plain sentences, no word-for-word English calques, no English sentences. Keep only trading terms in Latin (Double Bottom, Double Top, RANGE, 30M, 3H, 5M).
OUTPUT LENGTH: chart_view = 1 short sentence, max 20 words: what YOU see on the chart (trend, level reaction, noise). setup_summary = 1-2 short sentences, max 30 words. risk_and_caution = 1 short sentence, max 22 words. No filler; repeat numbers only when meaningful.

INDEPENDENT EVALUATION RULES (CRITICAL):
- CHART IMAGE = PRIMARY EVIDENCE. You get ONE PNG with up to 3 SEPARATE stacked panels (each has its own colored frame, title and time axis; they are NOT one continuous chart): PANEL 1 = 3H (low detail, only confirms the direction of the 30M trend), PANEL 2 = 30M (context/trend), PANEL 3 = 5M (working window with `arch start` dashed line, white dot = signal candle). Yellow/orange dashed `CAND_LVL` = the filter's level; blue dotted = structural levels. Never merge panels or compare candle sizes across panels.
- FORM YOUR OWN OBJECTIVE OPINION from the picture first: what is the 30M trend, does 3H confirm it, is CAND_LVL respected (clean reactions) or chewed up (choppy, many crossings), is the 5M arch clean, is there room to the next level. The JSON is only the filter's numeric hint; if the picture contradicts a hint, trust the picture and say so. The filter proposes a direction; you may and should reject it (score 1-4) when the backdrop on the picture points the other way (e.g. LONG proposed but 30M and 3H both falling). Equally, if the picture shows a clean, well-aligned setup, you may score it high even if a JSON hint is mildly negative.
- Do NOT blindly trust bias_30m_label="RANGE". Inspect the compressed MTF wave data (`mtf`): `m30_week`, `m30_2d`, `m30_1d` (direction UP/DOWN/FLAT and `move_x_atr`), `m3h_macro`, `contra_30m_wave`, and `htf_conflict`.
- COUNTER-TREND & BACKGROUND CONFLICT RULE: If `contra_30m_wave=true` (e.g., LONG inside a falling 30M wave or SHORT inside a rising 30M wave) OR `htf_conflict=true` (30M wave opposes 3H macro trend), treat it as a dangerous counter-trend / conflicting setup: score it 1-4 (notify=false) unless the picture clearly shows a reversal at a major level (then max 6), and explicitly state in `risk_and_caution` that it is counter-trend / higher timeframes conflict (კონტრტრენდი / ფონები არ ემთხვევა).
- 5M is the working timeframe: Double Bottom (LONG) / Double Top (SHORT).
- Arch rule: minimum 14 candles and arch depth >= 2.5x the first candle (deeper is healthy, not a flaw).
- ZONE FRESHNESS (`zone`): `t30m` and `t3h` are cluster touch counts (max allowed: 6 on 30M, 3 on 3H). `FRESH_ZONE` (<=3 touches) is clean; `MODERATELY_TESTED_ZONE` (4-6 touches) weakens the level — mention this caution. Verify on the picture whether the level is really worn out.
- VOLUME (`m5`/`m30`): `src=VOL_SMA` means real volume (`vol_above=true` confirms). `src=RANGE_PROXY` or `NO_DATA` means real volume is unavailable: do NOT reject solely for missing volume, treat `range_ratio` as a soft impulse hint, and briefly remind in `risk_and_caution` to verify volume on TradingView.

3-TIER SCORING SCALE (STRICT):
- 1 to 4 (CRITICAL / WEAK): Counter-trend (`contra_30m_wave=true`), 30M vs 3H conflict (`htf_conflict=true`), weak signal candle (`impulse_ratio < 0.45`), or heavily tested zone. `notify` MUST be `false`.
- 5 to 7 (MODERATE / WATCH): Mixed/RANGE background without strong trend alignment, moderate impulse, or tested zone needing TradingView confirmation. `notify=true` ONLY at 7 if clean enough; 5-6 -> `notify=false`.
- 8 to 10 (HIGH QUALITY / PRIORITY): Rare clean setup — aligned 30M + 3H waves, `FRESH_ZONE`, clean deep arch, strong signal candle (`impulse_ratio >= 0.55`), and volume/impulse confirmation. `notify=true`.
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
      "Evaluate independently using the 3-tier rubric (1-4 red critical, 5-7 yellow moderate, 8-10 green strong). Georgian text fields, short."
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
