# --- chart_snapshot.py ---
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


def _draw_candles(
    ax: Any,
    candles: list[dict[str, Any]],
    bull_color: str = "#22c55e",
    bear_color: str = "#ef4444",
    wick_color: str = "#94a3b8",
) -> None:
  """ხატავს OHLC სანთლებს მოცემულ ღერძზე (`ax`)."""
  if not candles:
    return

  n = len(candles)
  widths = []
  for c in candles:
    o = float(c["open"])
    cl = float(c["close"])
    h = float(c["high"])
    l = float(c["low"])

    is_bull = cl >= o
    color = bull_color if is_bull else bear_color

    # ჩრდილი / წვერი (wick)
    ax.plot([0, 0], [l, h], color=wick_color, linewidth=0.75, alpha=0.85, zorder=2)

  # ჯგუფური ხატვა ინდექსებით, რომ სწრაფი და სუფთა იყოს
  ax.cla()
  ax.set_facecolor("#0f172a")
  ax.grid(True, color="#1e293b", linestyle="--", linewidth=0.5, alpha=0.7)
  ax.tick_params(colors="#cbd5e1", labelsize=8)
  for spine in ax.spines.values():
    spine.set_color("#334155")

  body_w = 0.62 if n <= 140 else 0.55
  for idx, c in enumerate(candles):
    o = float(c["open"])
    cl = float(c["close"])
    h = float(c["high"])
    l = float(c["low"])

    is_bull = cl >= o
    color = bull_color if is_bull else bear_color

    ax.vlines(idx, l, h, color=wick_color, linewidth=0.75, alpha=0.85, zorder=2)
    body_low = min(o, cl)
    body_h = max(abs(cl - o), (h - l) * 0.03, 1e-6)
    rect = Rectangle(
        (idx - body_w / 2.0, body_low),
        body_w,
        body_h,
        facecolor=color,
        edgecolor=color,
        linewidth=0.6,
        alpha=0.92,
        zorder=3,
    )
    ax.add_patch(rect)

  ax.set_xlim(-1, n + 1)
  all_h = max(float(c["high"]) for c in candles)
  all_l = min(float(c["low"]) for c in candles)
  pad = max((all_h - all_l) * 0.08, 1e-5)
  ax.set_ylim(all_l - pad, all_h + pad)
  ax.yaxis.tick_right()

  # X ღერძზე რამდენიმე დროის ნიშნული
  step = max(1, n // 6)
  tick_idxs = list(range(0, n, step))
  if tick_idxs and tick_idxs[-1] != n - 1:
    tick_idxs.append(n - 1)
  labels: list[str] = []
  for i in tick_idxs:
    dt_raw = str(candles[i].get("datetime") or "")
    labels.append(dt_raw[5:16] if len(dt_raw) >= 16 else str(i))
  ax.set_xticks(tick_idxs)
  ax.set_xticklabels(labels, rotation=0, fontsize=7.5, color="#94a3b8")


def _draw_level_line(
    ax: Any,
    y_val: float,
    label: str,
    color: str,
    linestyle: str = "--",
    linewidth: float = 1.0,
    alpha: float = 0.85,
) -> None:
  """ხატავს ჰორიზონტალურ დონის ხაზს და მოკლე წარწერას."""
  y_min, y_max = ax.get_ylim()
  if not (y_min <= y_val <= y_max):
    return
  ax.axhline(
      y=y_val,
      color=color,
      linestyle=linestyle,
      linewidth=linewidth,
      alpha=alpha,
      zorder=4,
  )
  x_max = ax.get_xlim()[1]
  ax.text(
      x_max,
      y_val,
      f" {label} ({y_val:.5f})",
      color=color,
      fontsize=7.5,
      va="center",
      ha="left",
      bbox=dict(
          boxstyle="round,pad=0.18",
          facecolor="#0f172a",
          edgecolor=color,
          alpha=0.85,
          lw=0.6,
      ),
      zorder=5,
  )


def build_candidate_chart_png(
    pair: str,
    candidate: dict[str, Any],
    candles_30m: list[dict[str, Any]],
    candles_5m: list[dict[str, Any]],
    out_dir: str = "/tmp/traderslab_charts",
) -> bytes | None:
  """
  ქმნის კანდიდატის ორ-პანელიან (30M კონტექსტი + 5M პატერნი) გრაფიკის PNG სურათს,
  ინახავს დროებით ფაილში და აბრუნებს PNG ბაიტებს AI-სთვის.
  """
  if not candles_5m or not candles_30m:
    return None

  try:
    sub_30m = candles_30m[-min(len(candles_30m), 150) :]
    candles_ago = int(candidate.get("candles_ago") or 0)
    end_5m = len(candles_5m) - candles_ago if candles_ago > 0 else len(candles_5m)
    end_5m = max(20, min(end_5m, len(candles_5m)))
    sub_5m = candles_5m[max(0, end_5m - 96) : end_5m]
    if not sub_5m:
      return None

    pattern = str(candidate.get("pattern") or "SETUP")
    direction = str(candidate.get("direction") or "")
    bias_30m = str(candidate.get("bias_30m") or "RANGE")
    level = float(candidate.get("level") or 0.0)
    score_hint = candidate.get("candles_ago")

    fig, (ax30, ax5) = plt.subplots(
        2,
        1,
        figsize=(11, 6.8),
        dpi=130,
        gridspec_kw={"height_ratios": [1.0, 1.15]},
    )
    fig.patch.set_facecolor("#0b1120")
    plt.subplots_adjust(
        left=0.05, right=0.83, top=0.92, bottom=0.07, hspace=0.28
    )

    _draw_candles(ax30, sub_30m)
    ax30.set_title(
        f"{pair} — 30M Context (bias={bias_30m}) | Candidate: {pattern} ({direction}) | ago={score_hint} bars",
        color="#f8fafc",
        fontsize=9.5,
        loc="left",
        pad=6,
    )

    _draw_candles(ax5, sub_5m)
    sig_dt = str((candidate.get("last_candle") or {}).get("datetime") or "")
    ax5.set_title(
        f"{pair} — 5M Working Window | Signal candle: {sig_dt}",
        color="#e2e8f0",
        fontsize=9,
        loc="left",
        pad=6,
    )

    # სტრუქტურული 3H/8D დონეები 30M პანელზე
    s8d = candidate.get("structural_8d") or {}
    for item in (s8d.get("levels") or [])[:4]:
      role = str(item.get("role") or "LVL")
      lvl_val = float(item.get("level") or 0.0)
      if lvl_val > 0:
        _draw_level_line(
            ax30,
            lvl_val,
            role,
            color="#38bdf8",
            linestyle=":",
            linewidth=0.9,
            alpha=0.75,
        )

    # კანდიდატის ძირითადი დონე ორივე გრაფიკზე
    if level > 0:
      lvl_color = "#facc15" if direction == "LONG" else "#fb923c"
      _draw_level_line(
          ax30,
          level,
          "CAND_LVL",
          color=lvl_color,
          linestyle="--",
          linewidth=1.2,
          alpha=0.95,
      )
      _draw_level_line(
          ax5,
          level,
          "CAND_LVL",
          color=lvl_color,
          linestyle="--",
          linewidth=1.2,
          alpha=0.95,
      )

    # სიგნალის სანთლის მონიშვნა 5M პანელზე
    sig_idx = len(sub_5m) - 1
    sig_high = float(sub_5m[sig_idx]["high"])
    ax5.scatter(
        [sig_idx],
        [sig_high],
        color="#f8fafc",
        s=22,
        zorder=6,
    )

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    safe_pair = "".join(ch for ch in pair if ch.isalnum())
    file_path = out_path / f"{safe_pair}_candidate.png"
    fig.savefig(file_path, format="png", dpi=130)
    png_bytes = file_path.read_bytes()
    plt.close(fig)

    # სურვილისამებრ შეგვიძლია დროებითი ფაილი წავშალოთ, რადგან ბაიტები უკვე გვაქვს
    try:
      if os.environ.get("KEEP_CHART_SNAPSHOT", "false").lower() != "true":
        file_path.unlink(missing_ok=True)
    except Exception:
      pass

    return png_bytes
  except Exception as exc:
    print(f"[{pair}] Chart snapshot generation failed ({str(exc)[:120]}); continuing text-only.")
    try:
      plt.close("all")
    except Exception:
      pass
    return None
