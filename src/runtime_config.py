import json
import os
from pathlib import Path
import urllib.request

RUNTIME_FILE = Path("state/runtime_config.json")
DEFAULT_MIN_SCORE = int(os.environ.get("MIN_NOTIFY_SCORE") or 0)


def load_runtime_config() -> dict:
  cfg = {
      "min_score": DEFAULT_MIN_SCORE,
      "update_offset": 0,
      "last_processed_update_id": 0,
  }
  if RUNTIME_FILE.exists():
    try:
      data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
      if isinstance(data, dict):
        cfg.update(data)
    except Exception:
      pass
  cfg["min_score"] = max(0, min(10, int(cfg.get("min_score") or 0)))
  cfg["update_offset"] = int(cfg.get("update_offset") or 0)
  cfg["last_processed_update_id"] = int(
      cfg.get("last_processed_update_id") or 0
  )
  return cfg


def save_runtime_config(cfg: dict) -> None:
  RUNTIME_FILE.parent.mkdir(parents=True, exist_ok=True)
  RUNTIME_FILE.write_text(
      json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
  )


def sync_telegram_score_filter() -> int:
  """კითხულობს ახალ ციფრულ ბრძანებას (0..10) ჩატიდან და აბრუნებს აქტიურ min_score-ს."""
  cfg = load_runtime_config()
  token = os.environ.get("TELEGRAM_BOT_TOKEN")
  allowed_chat_id = str(os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
  if not token or not allowed_chat_id:
    return cfg["min_score"]

  offset = cfg["update_offset"]
  url = (
      f"https://api.telegram.org/bot{token}/getUpdates"
      f"?offset={offset}&timeout=0&allowed_updates=%5B%22message%22%5D"
  )
  try:
    with urllib.request.urlopen(url, timeout=10) as resp:
      data = json.loads(resp.read().decode("utf-8"))
  except Exception as exc:
    print(f"[WARN] Could not poll Telegram updates: {exc}")
    return cfg["min_score"]

  if not data.get("ok"):
    return cfg["min_score"]

  changed = False
  max_update_id = offset - 1
  for upd in data.get("result") or []:
    upd_id = int(upd.get("update_id", 0))
    if upd_id >= max_update_id:
      max_update_id = upd_id + 1

    if upd_id <= cfg["last_processed_update_id"]:
      continue

    msg = upd.get("message") or {}
    chat = msg.get("chat") or {}
    if str(chat.get("id", "")) != allowed_chat_id:
      continue

    text = (msg.get("text") or "").strip()
    if not text:
      continue

    if text.isdigit():
      val = int(text)
      if 0 <= val <= 10:
        cfg["min_score"] = val
        cfg["last_processed_update_id"] = upd_id
        changed = True
        print(f"[INFO] Updated min_score={val} from Telegram update {upd_id}")
    elif text.lower() in {"status", "სტატუსი"}:
      cfg["last_processed_update_id"] = upd_id
      changed = True
      print(f"[INFO] Status requested at min_score={cfg['min_score']}")

  if max_update_id > offset:
    cfg["update_offset"] = max_update_id
    changed = True

  if changed:
    save_runtime_config(cfg)

  return cfg["min_score"]
