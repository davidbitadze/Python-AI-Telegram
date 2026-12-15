from datetime import datetime, timedelta
import json
from pathlib import Path

HISTORY_FILE = Path("state/signal_history.json")
HISTORY_RETENTION_DAYS = 7


def load_history() -> list[dict]:
  if not HISTORY_FILE.exists():
    return []
  raw = HISTORY_FILE.read_text(encoding="utf-8").strip()
  if not raw:
    return []
  try:
    data = json.loads(raw)
    return data if isinstance(data, list) else []
  except Exception:
    return []


def save_history(entries: list[dict]) -> None:
  HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
  HISTORY_FILE.write_text(
      json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8"
  )


def prune_old_history(
    entries: list[dict], now: datetime, days: int = HISTORY_RETENTION_DAYS
) -> tuple[list[dict], bool]:
  cutoff = now - timedelta(days=days)
  kept: list[dict] = []
  for item in entries:
    if not isinstance(item, dict):
      continue
    raw_ts = item.get("recorded_at")
    if raw_ts:
      try:
        dt = datetime.fromisoformat(raw_ts)
        if dt.tzinfo is not None and now.tzinfo is None:
          dt = dt.replace(tzinfo=None)
        elif dt.tzinfo is None and now.tzinfo is not None:
          dt = dt.replace(tzinfo=now.tzinfo)
        if dt < cutoff:
          continue
      except ValueError:
        pass
    kept.append(item)
  return kept, (len(kept) != len(entries))


def append_signal_history(
    entries: list[dict],
    *,
    pair: str,
    candidate: dict,
    bias_30m: str,
    score: int,
    min_score: int,
    sent: bool,
    status: str,
    evaluation: dict,
    now_tbilisi: datetime,
) -> list[dict]:
  last_candle = candidate.get("last_candle") or {}
  record = {
      "recorded_at": now_tbilisi.isoformat(),
      "pair": pair,
      "pattern": candidate.get("pattern"),
      "direction": candidate.get("direction"),
      "level": candidate.get("level"),
      "bias_30m": bias_30m,
      "candle_dt": last_candle.get("datetime"),
      "score": int(score),
      "min_score": int(min_score),
      "sent": bool(sent),
      "status": status,
      "summary": evaluation.get("setup_summary", ""),
      "risk": evaluation.get("risk_and_caution", ""),
  }
  entries.append(record)
  return entries
