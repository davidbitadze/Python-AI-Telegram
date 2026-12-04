from __future__ import annotations

from datetime import datetime
import os
from zoneinfo import ZoneInfo

from src.levels import (
    _avg_range,
    _cluster_swings,
    _compute_macro_envelope,
    _find_swings,
    _measure_zone_chew,
)
from src.main import build_3h_from_1h, drop_forming_candle, fetch_with_retry
from src.trend_detector import analyze_30m_trend, analyze_3h_trend

try:
  from src import config as _cfg
except ImportError:
  _cfg = None

DEFAULT_PAIRS = [
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "USDCAD",
    "AUDUSD",
    "NZDUSD",
    "EURJPY",
    "GBPJPY",
    "AUDJPY",
]

PAIRS = getattr(_cfg, "PAIRS", None) or getattr(_cfg, "DEFAULT_PAIRS", None) or DEFAULT_PAIRS
TBILISI_TZ = getattr(_cfg, "TBILISI_TZ", None) or ZoneInfo("Asia/Tbilisi")
