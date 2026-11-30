import json
import os
from pathlib import Path
import time
from google import genai
from google.genai import types
from pydantic import BaseModel

MODELS_FILE = Path("config/gemini_models.txt")
DEFAULT_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash-lite",
]


class SetupEvaluation(BaseModel):
  notify: bool
  quality_score: int
  setup_summary: str
  risk_and_caution: str


SYSTEM_PROMPT = """You are a strict, objective analyst for a forex trader's alert system. Quality beats quantity; the trader makes the final decision.

OUTPUT LANGUAGE: setup_summary and risk_and_caution must be written in correct, natural, grammatical Georgian: short plain sentences, no word-for-word English calques, no English sentences. Keep only trading terms in Latin (Double Bottom, Double Top, RANGE, 30M, 3H, 5M).
OUTPUT LENGTH: setup_summary = 1-2 short sentences, max 30 words. risk_and_caution = 1 short sentence, max 20 words. No filler; repeat input numbers only if essential.

CONTEXT (already verified by code, do not re-check):
- bias_30m = ~1 week background on 30M, confirmed by 3H. Code allows only that direction (RANGE allows both).
- 5M is the working timeframe: Double Bottom (LONG) / Double Top (SHORT).
- Arch rule: at least 14 candles and arch depth at least 2.5x the first candle. These are MINIMUMS: a deeper arch is normal and is NOT a weakness.
- Trading window (Tbilisi): 12:30-21:30.

INPUT KEYS: zone = how many 30M/3H candles touched the level (FRESH_ZONE = clean, MODERATELY_TESTED_ZONE = weakens the setup). candles_ago = how many 5M candles ago the pattern completed (0 = latest). impulse_ratio = body/range of the signal candle.
VOLUME: m5/m30 hold volume-based data (src=VOL_SMA means real volume, vol_above = above threshold; src=RANGE_PROXY means no real volume, a candle-range proxy; src=NO_DATA or null means unavailable). With real volume (VOL_SMA) use it normally: confirmation strengthens the setup, its absence weakens it. With RANGE_PROXY / NO_DATA / missing data the information is incomplete: do NOT lower the score and do NOT reject the setup because of it; judge it on the rest, treat the proxy only as a soft hint, and add a short warning in risk_and_caution that volume is unverified (the trader checks TradingView). The final verdict is always the trader's.

SCORING: use the full 1-10 scale; typical average setups deserve 4-6. Give 8+ only to rare clean setups: fresh zone, clear background direction, clean arch, strong signal candle (plus volume confirmation when real volume is available).
notify=true only if quality_score >= 7, otherwise notify=false (the trader still sees the message and your short reason).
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
    if line and line not in models:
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
    if m and m not in chain:
      chain.append(m)
  return chain


def evaluate_candidate(pair: str, candidate: dict, tbilisi_now_str: str) -> dict:
  api_key = os.environ.get("GEMINI_API_KEY")
  if not api_key:
    raise RuntimeError("GEMINI_API_KEY არ არის დაყენებული გარემოში.")

  models_to_try = _build_model_chain()
  client = genai.Client(api_key=api_key)
  prompt = (
      f"Time (Tbilisi): {tbilisi_now_str}\n"
      f"Pair: {pair}\n"
      f"Candidate: {json.dumps(_compact_candidate(candidate), ensure_ascii=False, separators=(',', ':'))}\n"
      "Evaluate and return the structured answer. Georgian text fields, short."
  )

  last_exc = None
  for model_name in models_to_try:
    max_retries = 2
    for attempt in range(max_retries + 1):
      try:
        response = _generate(client, model_name, prompt)
        if not response.text:
          raise ValueError(f"მოდელმა ({model_name}) ცარიელი პასუხი დააბრუნა.")
        return json.loads(response.text)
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


def _generate(client, model_name: str, prompt: str):
  return client.models.generate_content(
      model=model_name,
      contents=prompt,
      config=types.GenerateContentConfig(
          system_instruction=SYSTEM_PROMPT,
          response_mime_type="application/json",
          response_schema=SetupEvaluation,
          temperature=0.2,
      ),
  )
