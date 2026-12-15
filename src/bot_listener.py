
from datetime import datetime
import os
import time

from config import TBILISI_TZ
from runtime_config import sync_telegram_score_filter

# GitHub Actions-ის 1-წუთიან job-ში რამდენჯერ გადაამოწმოს Telegram შეტყობინებები
POLL_CYCLES = int(os.environ.get("BOT_LISTENER_CYCLES") or 10)
POLL_INTERVAL_SEC = float(os.environ.get("BOT_LISTENER_INTERVAL_SEC") or 5.0)


def main() -> None:
  now_str = datetime.now(TBILISI_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")
  print(
      f"=== BOT LISTENER START | {now_str} "
      f"(cycles={POLL_CYCLES}, interval={POLL_INTERVAL_SEC}s) ==="
  )

  last_score: int | None = None
  for idx in range(POLL_CYCLES):
    active_score = sync_telegram_score_filter()
    if active_score != last_score:
      print(f"[cycle {idx + 1}/{POLL_CYCLES}] active min_score={active_score}")
      last_score = active_score

    if idx < POLL_CYCLES - 1 and POLL_INTERVAL_SEC > 0:
      time.sleep(POLL_INTERVAL_SEC)

  print("=== BOT LISTENER END ===")


if __name__ == "__main__":
  main()
