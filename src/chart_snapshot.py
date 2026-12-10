# --- chart_snapshot.py ---
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


def _fmt_price(y_val: float, pair: str = "") -> str:
  """ფასის ფორმატირება წყვილის ტიპის მიხედვით (JPY -> 3 ნიშანი, სხვა -> 5)."""
  if "JPY" in pair.upper() or y_val >= 20.0:
    return f"{y_val:.3f}"
  return f"{y_val:.5f}"


def _draw_candles(
    ax: Any,
    candles: list[dict[str, Any]],
    bull_color: str = "#22c55e",
    bear_color: str = "#ef4444",
    wick_color: str = "#94a3b8",
    bg: str = "#0f172a",
    frame: str = "#334155",
) -> None:
  """ხატავს OHLC სანთლებს მოცემულ ღერძზე (`ax`)."""
  if not candles:
    return

  n = len(candles)
  ax.cla()
  ax.set_facecolor(bg)
  ax.grid(True, color="#1e293b", linestyle="--", linewidth=0.5, alpha=0.7)
  ax.tick_params(colors="#cbd5e1", labelsize=8)
  for spine in ax.spines.values():
    spine.set_color(frame)
    spine.set_linewidth(1.6)

  # მეტი სანთლისას სვეტის სიგანეს ვაბალანსებთ, რომ გრაფიკი არ გადაიტვირთოს
  body_w = 0.62 if n <= 140 else (0.55 if n <= 220 else 0.44)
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
  step = max(1, n // 8)
  tick_idxs = list(range(0, n, step))
  if tick_idxs and tick_idxs[-1] != n - 1:
    tick_idxs.append(n - 1)
  labels: list[str] = []
  for i in tick_idxs:
    dt_raw = str(candles[i].get("datetime") or "")
    labels.append(dt_raw[5:16] if len(dt_raw) >= 16 else str(i))
  ax.set_xticks(tick_idxs)
  ax.set_xticklabels(labels, rotation=0, fontsize=7.5, color="#94a3b8")


def _draw_panel_levels(
    ax: Any,
    levels: list[dict[str, Any]],
    pair: str = "",
    min_gap_ratio: float = 0.085,
) -> None:
  """
  ხატავს პანელის ყველა ჰორიზონტალურ დონეს და ალაგებს იარლიყებს ისე,
  რომ ერთმანეთს და მარჯვენა Y-ღერძის ციფრებს არ გადაეფაროს.
  """
  y_min, y_max = ax.get_ylim()
  y_span = max(y_max - y_min, 1e-9)

  visible: list[dict[str, Any]] = []
  for item in levels:
    y_val = float(item.get("price") or 0.0)
    if y_min <= y_val <= y_max:
      visible.append(item)
      ax.axhline(
          y=y_val,
          color=item.get("color", "#38bdf8"),
          linestyle=item.get("linestyle", ":"),
          linewidth=float(item.get("linewidth", 0.9)),
          alpha=float(item.get("alpha", 0.75)),
          zorder=int(item.get("zorder", 4)),
      )

  if not visible:
    return

  # ვალაგებთ ქვემოდან ზემოთ ფასის მიხედვით
  sorted_items = sorted(visible, key=lambda d: float(d["price"]))
  min_gap = y_span * min_gap_ratio
  top_limit = y_max - min_gap * 0.45
  bot_limit = y_min + min_gap * 0.45

  # თუ ძალიან ბევრი დონეა ერთ პანელში, ვამცირებთ ბიჯს, რომ ჩარჩოში ჩაეტიოს
  if len(sorted_items) > 1:
    max_possible_gap = (top_limit - bot_limit) / (len(sorted_items) - 1)
    min_gap = min(min_gap, max(max_possible_gap, y_span * 0.035))

  adjusted_y: list[float] = []
  for item in sorted_items:
    target_y = float(item["price"])
    if not adjusted_y:
      adj_y = max(target_y, bot_limit)
    else:
      adj_y = max(target_y, adjusted_y[-1] + min_gap)
    adj_y = min(adj_y, top_limit)
    adjusted_y.append(adj_y)

  # უკუღმა გავლა, თუ ზედა ზღვართან მიბჯენის გამო ქვედა იარლიყები შეიკუმშა
  for idx in range(len(adjusted_y) - 2, -1, -1):
    next_y = adjusted_y[idx + 1]
    if adjusted_y[idx] > next_y - min_gap:
      adjusted_y[idx] = max(bot_limit, next_y - min_gap)

  x_min, x_max = ax.get_xlim()
  x_span = max(x_max - x_min, 1.0)
  # ვტოვებთ ადგილს მარჯვენა Y-ღერძის რიცხვებისთვის, რომ იარლიყმა არ დაფაროს
  x_anchor = x_max
  x_label = x_max + x_span * 0.085

  for item, label_y in zip(sorted_items, adjusted_y):
    real_y = float(item["price"])
    color = str(item.get("color", "#38bdf8"))
    raw_label = str(item.get("label") or "LVL")
    zorder = int(item.get("zorder", 5)) + 1
    text = f"{raw_label} ({_fmt_price(real_y, pair)})"

    bbox_style = dict(
        boxstyle="round,pad=0.18",
        facecolor="#0f172a",
        edgecolor=color,
        alpha=0.92,
        lw=0.75 if item.get("is_primary") else 0.6,
    )

    # თუ იარლიყი რეალური ხაზისგან გადაიწია, ვაჩვენებთ დამაკავშირებელ ხაზს
    if abs(label_y - real_y) > (y_span * 0.012):
      ax.annotate(
          text,
          xy=(x_anchor, real_y),
          xytext=(x_label, label_y),
          textcoords="data",
          ha="left",
          va="center",
          fontsize=7.2,
          fontweight="bold" if item.get("is_primary") else "normal",
          color=color,
          bbox=bbox_style,
          arrowprops=dict(
              arrowstyle="-",
              color=color,
              lw=0.7,
              alpha=0.8,
              shrinkA=0,
              shrinkB=0,
          ),
          zorder=zorder,
          clip_on=False,
      )
    else:
      ax.text(
          x_label,
          label_y,
          text,
          color=color,
          fontsize=7.2,
          fontweight="bold" if item.get("is_primary") else "normal",
          va="center",
          ha="left",
          bbox=bbox_style,
          zorder=zorder,
          clip_on=False,
      )


def _find_idx(candles: list[dict[str, Any]], dt: str | None) -> int | None:
  if not dt:
    return None
  for i, c in enumerate(candles):
    if c.get("datetime") == dt:
      return i
  return None


def build_candidate_chart_png(
    pair: str,
    candidate: dict[str, Any],
    candles_30m: list[dict[str, Any]],
    candles_5m: list[dict[str, Any]],
    candles_3h: list[dict[str, Any]] | None = None,
    out_dir: str = "/tmp/traderslab_charts",
) -> bytes | None:
  """
  სამპანელიანი სურათი AI-სთვის (ზემოდან ქვემოთ): 3H (ფართო ტრენდი და სტრუქტურა)
  -> 30M კონტექსტი (~6 დღემდე) -> 5M სამუშაო ფანჯარა.
  პანელები ერთმანეთისგან მკვეთრად გამიჯნულია (სხვადასხვა ფონი/ჩარჩო/სათაური),
  რომ AI-მ სამი ტაიმფრეიმი ერთ ზოლად არ აღიქვას.
  """
  if not candles_5m or not candles_30m:
    return None

  try:
    # 3H 3-ჯერ მეტი (40 -> 120 სანთელი), 30M 2-ჯერ მეტი (150 -> 300 სანთელი)
    sub_3h = (candles_3h or [])[-120:]
    sub_30m = candles_30m[-min(len(candles_30m), 300) :]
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

    panels = []
    if sub_3h:
      panels.append(("3H", sub_3h, "#0b1424", "#7c3aed", 0.62))
    panels.append(("30M", sub_30m, "#0f172a", "#0ea5e9", 1.0))
    panels.append(("5M", sub_5m, "#101a14", "#22c55e", 1.15))

    fig, axes = plt.subplots(
        len(panels),
        1,
        figsize=(11.4, 3.1 * len(panels)),
        dpi=100,
        gridspec_kw={"height_ratios": [p[4] for p in panels]},
    )
    if len(panels) == 1:
      axes = [axes]
    fig.patch.set_facecolor("#0b1120")
    plt.subplots_adjust(
        left=0.04, right=0.80, top=0.95, bottom=0.05, hspace=0.50
    )

    titles = {
        "3H": f"[PANEL 1/3] {pair} 3H — each candle = 3 hours (up to ~15d) | trend & structure check",
        "30M": f"[PANEL {len(panels) - 1}/{len(panels)}] {pair} 30M — each candle = 30 min (up to ~6d) | context, bias={bias_30m}",
        "5M": f"[PANEL {len(panels)}/{len(panels)}] {pair} 5M — each candle = 5 min | {pattern} ({direction}) working window",
    }

    s8d = candidate.get("structural_8d") or {}
    pool = s8d.get("structural_pool") or s8d.get("levels") or []
    lz = candidate.get("level_zone") or {}
    lvl_color = "#facc15" if direction == "LONG" else "#fb923c"

    gap_ratio_by_tf = {"3H": 0.135, "30M": 0.088, "5M": 0.078}

    axes_by_tf = {}
    for ax, (tf, cs, bg, frame, _) in zip(axes, panels):
      _draw_candles(ax, cs, bg=bg, frame=frame)
      ax.set_title(titles[tf], color="#f8fafc", fontsize=9.5, loc="left", pad=6)
      axes_by_tf[tf] = ax

      panel_levels: list[dict[str, Any]] = []
      for item in pool[:6]:
        lv = float(item.get("level") or 0.0)
        if lv > 0:
          panel_levels.append({
              "price": lv,
              "label": str(item.get("role") or "LVL"),
              "color": "#38bdf8",
              "linestyle": ":",
              "linewidth": 0.9,
              "alpha": 0.75,
              "zorder": 4,
              "is_primary": False,
          })
      if level > 0:
        panel_levels.append({
            "price": level,
            "label": "CAND_LVL",
            "color": lvl_color,
            "linestyle": "--",
            "linewidth": 1.25,
            "alpha": 0.95,
            "zorder": 6,
            "is_primary": True,
        })

      _draw_panel_levels(
          ax,
          panel_levels,
          pair=pair,
          min_gap_ratio=gap_ratio_by_tf.get(tf, 0.085),
      )

    # ზონის ზოლი 30M და 5M პანელზე
    zl, zh = lz.get("zone_low"), lz.get("zone_high")
    if zl is not None and zh is not None and float(zh) > float(zl):
      for tf in ("30M", "5M"):
        axes_by_tf[tf].axhspan(float(zl), float(zh), color="#facc15", alpha=0.08)

    # 5M: არკის დასაწყისი + სიგნალის სანთელი
    ax5 = axes_by_tf["5M"]
    a_idx = _find_idx(sub_5m, candidate.get("arch_start_dt"))
    if a_idx is not None:
      ax5.axvline(a_idx, color="#38bdf8", linestyle="--", linewidth=1.0, alpha=0.9)
      ax5.text(
          a_idx, ax5.get_ylim()[1], " arch start", color="#38bdf8",
          fontsize=7.5, va="top", ha="left",
      )
    sig_idx = len(sub_5m) - 1
    ax5.scatter(
        [sig_idx], [float(sub_5m[sig_idx]["high"])], color="#f8fafc", s=22, zorder=6
    )

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    safe_pair = "".join(ch for ch in pair if ch.isalnum())
    file_path = out_path / f"{safe_pair}_candidate.png"
    fig.savefig(file_path, format="png", dpi=100)
    png_bytes = file_path.read_bytes()
    plt.close(fig)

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
