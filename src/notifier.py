import html
import json
import os
import re
import time
import urllib.error
import urllib.request

_MAX_PHOTO_CAPTION_LEN = 1000
_SAFE_CAPTION_SPLIT_LEN = 940


def _strip_html_tags(text: str) -> str:
  """სუფთა ტექსტად გარდაქმნა, თუ HTML entity-ების პარსინგი ჩაიშალა."""
  no_tags = re.sub(r"<[^>]+>", "", text)
  return html.unescape(no_tags)


def _is_html_parse_error(detail: str) -> bool:
  low = detail.lower()
  return "can't parse entities" in low or "parse entities" in low


def _is_retryable_http(code: int) -> bool:
  return code == 429 or code >= 500


def _post_json(url: str, body: dict, timeout: int = 15, retries: int = 2) -> None:
  data = json.dumps(body).encode("utf-8")
  last_error: str | None = None

  for attempt in range(retries + 1):
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
      with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()
      return
    except urllib.error.HTTPError as exc:
      detail = exc.read().decode("utf-8", "replace")
      last_error = f"Telegram HTTP {exc.code}: {detail}"
      if _is_retryable_http(exc.code) and attempt < retries:
        time.sleep(1.5 * (attempt + 1))
        continue
      raise RuntimeError(last_error) from None
    except (urllib.error.URLError, TimeoutError) as exc:
      last_error = f"Telegram network error: {exc}"
      if attempt < retries:
        time.sleep(1.5 * (attempt + 1))
        continue
      raise RuntimeError(last_error) from None

  if last_error:
    raise RuntimeError(last_error)


def _post_photo_multipart(
    url: str,
    chat_id: str,
    png: bytes,
    caption: str | None = None,
    parse_mode: str | None = "HTML",
    timeout: int = 30,
    retries: int = 2,
) -> None:
  boundary = "----scannerboundary7d9f"
  parts: list[bytes] = []

  def field(name: str, value: str) -> None:
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode(
            "utf-8"
        )
    )

  field("chat_id", chat_id)
  if caption:
    field("caption", caption)
    if parse_mode:
      field("parse_mode", parse_mode)

  parts.append(
      (
          f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; '
          f'filename="chart.png"\r\nContent-Type: image/png\r\n\r\n'
      ).encode("utf-8")
  )
  parts.append(png)
  parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
  payload = b"".join(parts)

  last_error: str | None = None
  for attempt in range(retries + 1):
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
      with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()
      return
    except urllib.error.HTTPError as exc:
      detail = exc.read().decode("utf-8", "replace")
      last_error = f"Telegram photo HTTP {exc.code}: {detail}"
      if _is_retryable_http(exc.code) and attempt < retries:
        time.sleep(1.5 * (attempt + 1))
        continue
      raise RuntimeError(last_error) from None
    except (urllib.error.URLError, TimeoutError) as exc:
      last_error = f"Telegram photo network error: {exc}"
      if attempt < retries:
        time.sleep(1.5 * (attempt + 1))
        continue
      raise RuntimeError(last_error) from None

  if last_error:
    raise RuntimeError(last_error)


def send_telegram_message(text: str, parse_mode: str | None = "HTML") -> None:
  token = os.environ["TELEGRAM_BOT_TOKEN"]
  chat_id = os.environ["TELEGRAM_CHAT_ID"]
  url = f"https://api.telegram.org/bot{token}/sendMessage"
  body: dict = {"chat_id": chat_id, "text": text}
  if parse_mode:
    body["parse_mode"] = parse_mode

  try:
    _post_json(url, body, timeout=15, retries=2)
  except RuntimeError as exc:
    if parse_mode == "HTML" and _is_html_parse_error(str(exc)):
      plain_body = {"chat_id": chat_id, "text": _strip_html_tags(text)}
      _post_json(url, plain_body, timeout=15, retries=1)
      return
    raise


def send_telegram_photo(png: bytes, caption: str | None = None) -> None:
  """აგზავნის PNG სურათს (multipart, დამატებითი ბიბლიოთეკის გარეშე)."""
  token = os.environ["TELEGRAM_BOT_TOKEN"]
  chat_id = os.environ["TELEGRAM_CHAT_ID"]
  url = f"https://api.telegram.org/bot{token}/sendPhoto"

  photo_caption = caption
  overflow_text: str | None = None

  if caption and len(caption) > _MAX_PHOTO_CAPTION_LEN:
    cut_idx = caption.rfind("\n", 0, _SAFE_CAPTION_SPLIT_LEN)
    if cut_idx < 300:
      cut_idx = _SAFE_CAPTION_SPLIT_LEN
    photo_caption = caption[:cut_idx].rstrip()
    overflow_text = caption[cut_idx:].lstrip()

  try:
    _post_photo_multipart(
        url=url,
        chat_id=chat_id,
        png=png,
        caption=photo_caption,
        parse_mode="HTML" if photo_caption else None,
        timeout=30,
        retries=2,
    )
  except RuntimeError as exc:
    if photo_caption and _is_html_parse_error(str(exc)):
      _post_photo_multipart(
          url=url,
          chat_id=chat_id,
          png=png,
          caption=_strip_html_tags(photo_caption),
          parse_mode=None,
          timeout=30,
          retries=1,
      )
    else:
      raise

  if overflow_text:
    send_telegram_message(overflow_text, parse_mode="HTML")
