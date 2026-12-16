from datetime import datetime
import json
import os
import time
import urllib.request

from config import TBILISI_TZ
from runtime_config import load_runtime_config, save_runtime_config

POLL_CYCLES = int(os.environ.get("BOT_LISTENER_CYCLES") or 2)
POLL_INTERVAL_SEC = float(os.environ.get("BOT_LISTENER_INTERVAL_SEC") or 4.0)


def _send_telegram_text(token: str, chat_id: str, text: str) -> None:
  url = f"https://api.telegram.org/bot{token}/sendMessage"
  payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
  req = urllib.request.Request(
      url, data=payload, headers={"Content-Type": "application/json"}
  )
  with urllib.request.urlopen(req, timeout=10) as resp:
    resp.read()


def _format_score_label(val: int) -> str:
  return "ყველა (0+)" if val == 0 else f"{val} ქულა და მეტი"


def poll_once() -> int:
  cfg = load_runtime_config()
  cfg.setdefault("last_replied_update_id", 0)
  last_replied_id = int(cfg.get("last_replied_update_id") or 0)

  token = os.environ.get("TELEGRAM_BOT_TOKEN")
  allowed_chat_id = str(os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
  if not token or not allowed_chat_id:
    return int(cfg["min_score"])

  offset = int(cfg.get("update_offset") or 0)
  url = (
      f"https://api.telegram.org/bot{token}/getUpdates"
      f"?offset={offset}&timeout=0&allowed_updates=%5B%22message%22%5D"
  )
  try:
    with urllib.request.urlopen(url, timeout=10) as resp:
      data = json.loads(resp.read().decode("utf-8"))
  except Exception as exc:
    print(f"[WARN] Could not poll Telegram updates: {exc}")
    return int(cfg["min_score"])

  if not data.get("ok"):
    return int(cfg["min_score"])

  changed = False
  max_update_id = offset - 1

  for upd in data.get("result") or []:
    upd_id = int(upd.get("update_id", 0))
    if upd_id >= max_update_id:
      max_update_id = upd_id + 1

    if upd_id <= last_replied_id:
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
        prev_val = int(cfg["min_score"])
        cfg["min_score"] = val
        cfg["last_replied_update_id"] = upd_id
        last_replied_id = upd_id
        changed = True
        reply_txt = (
            f"✅ ფილტრი განახლდა: {_format_score_label(val)}"
            if val != prev_val
            else f"ℹ️ ფილტრი უკვე არის: {_format_score_label(val)}"
        )
        try:
          _send_telegram_text(token, allowed_chat_id, reply_txt)
        except Exception as exc:
          print(f"[WARN] Could not send reply: {exc}")
    elif text.lower() in {"status", "სტატუსი"}:
      val = int(cfg["min_score"])
      cfg["last_replied_update_id"] = upd_id
      last_replied_id = upd_id
      changed = True
      try:
        _send_telegram_text(
            token,
            allowed_chat_id,
            f"ℹ️ აქტიური ფილტრი: {_format_score_label(val)}",
        )
      except Exception as exc:
        print(f"[WARN] Could not send status reply: {exc}")

  if max_update_id > offset:
    cfg["update_offset"] = max_update_id
    changed = True

  if changed:
    save_runtime_config(cfg)

  return int(cfg["min_score"])


def main() -> None:
  now_str = datetime.now(TBILISI_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")
  print(
      f"=== BOT LISTENER START | {now_str} "
      f"(cycles={POLL_CYCLES}, interval={POLL_INTERVAL_SEC}s) ==="
  )

  last_score: int | None = None
  for idx in range(POLL_CYCLES):
    active_score = poll_once()
    if active_score != last_score:
      print(f"[cycle {idx + 1}/{POLL_CYCLES}] active min_score={active_score}")
      last_score = active_score

    if idx < POLL_CYCLES - 1 and POLL_INTERVAL_SEC > 0:
      time.sleep(POLL_INTERVAL_SEC)

  print("=== BOT LISTENER END ===")


if __name__ == "__main__":
  main()
