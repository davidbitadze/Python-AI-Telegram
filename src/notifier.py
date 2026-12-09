import json
import os
import urllib.error
import urllib.request


def send_telegram_message(text: str, parse_mode: str | None = "HTML") -> None:
  token = os.environ["TELEGRAM_BOT_TOKEN"]
  chat_id = os.environ["TELEGRAM_CHAT_ID"]
  url = f"https://api.telegram.org/bot{token}/sendMessage"
  body = {"chat_id": chat_id, "text": text}
  if parse_mode:
    body["parse_mode"] = parse_mode
  req = urllib.request.Request(
      url,
      data=json.dumps(body).encode("utf-8"),
      headers={"Content-Type": "application/json"},
  )
  try:
    with urllib.request.urlopen(req, timeout=15) as resp:
      resp.read()
  except urllib.error.HTTPError as exc:
    # Telegram-ის რეალური მიზეზი (მაგ. "chat not found", "can't parse entities")
    detail = exc.read().decode("utf-8", "replace")
    raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from None


def send_telegram_photo(png: bytes, caption: str | None = None) -> None:
  """აგზავნის PNG სურათს (multipart, დამატებითი ბიბლიოთეკის გარეშე)."""
  token = os.environ["TELEGRAM_BOT_TOKEN"]
  chat_id = os.environ["TELEGRAM_CHAT_ID"]
  boundary = "----scannerboundary7d9f"
  parts: list[bytes] = []

  def field(name: str, value: str) -> None:
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
    )

  field("chat_id", chat_id)
  if caption:
    field("caption", caption[:1000])
  parts.append(
      (
          f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
          f"filename=\"chart.png\"\r\nContent-Type: image/png\r\n\r\n"
      ).encode("utf-8")
  )
  parts.append(png)
  parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
  req = urllib.request.Request(
      f"https://api.telegram.org/bot{token}/sendPhoto",
      data=b"".join(parts),
      headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
  )
  try:
    with urllib.request.urlopen(req, timeout=30) as resp:
      resp.read()
  except urllib.error.HTTPError as exc:
    detail = exc.read().decode("utf-8", "replace")
    raise RuntimeError(f"Telegram photo HTTP {exc.code}: {detail}") from None
