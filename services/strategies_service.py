"""Strategies manager: study/overview, live state inspection, create & register."""
from __future__ import annotations

import importlib
import inspect
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from config import BASE_DIR
from journal import load_journal, summary_stats
from services.common import get_resolver, ist_now, json_safe, to_float
from strategies import REGISTRY, get_display_name, list_strategies, load_strategy

INTRADAY_5M_STRATEGIES = frozenset(
    {
        "three_candle_bullish",
        "vwap_bullish",
        "h1_pyramid",
        "h2_confirm_extend",
        "h3_aplus_confluence",
        "h4_trend_runner",
        "h5_adaptive_master",
    }
)

PRESETS: dict[str, dict] = {
    "3-Candle Pullback (built-in engine)": {
        "desc": "Delegates to the root-level 3-candle engine: three progressive green candles → red pullback → intrabar breakout with 50% booked at 1:1.5 and a structure trail.",
        "logic": "# Delegates to the shared 5-minute 3-candle engine\nreturn _tc_signal(df)",
        "imports": "from strategies.bullish_3c import signal as _tc_signal",
        "params": "MODE = 'INTRADAY_5M'\nDIRECTION_BIAS = 'BULLISH'",
        "min_candles": 5,
    },
    "Consecutive Momentum Breakout": {
        "desc": "BUY when N consecutive green candles close higher with expanding momentum; SELL on break of low.",
        "logic": (
            "if len(df) < CONSECUTIVE_BARS + 1:\n    return None\n"
            'is_green = df["close"] > df["open"]\n'
            'higher_close = df["close"].diff() > 0\n'
            "if is_green.iloc[-CONSECUTIVE_BARS:].all() and higher_close.iloc[-CONSECUTIVE_BARS:].all():\n"
            '    return "BUY"\n'
            "return None"
        ),
        "imports": "from indicators import ema",
        "params": "CONSECUTIVE_BARS = 3",
        "min_candles": 10,
    },
    "9:30 AM VWAP Breakout": {
        "desc": "After 9:30 AM, enter on a candle close beyond VWAP followed by an extreme breakout with 1:1.5 RR.",
        "logic": (
            "if len(df) < 2:\n    return None\n"
            'typical_price = (df["high"] + df["low"] + df["close"]) / 3\n'
            'cum_vol = df["volume"].cumsum()\n'
            "if (cum_vol == 0).all():\n    return None\n"
            'vwap = (typical_price * df["volume"]).cumsum() / cum_vol\n'
            'curr_c = df["close"].iloc[-1]\n'
            'prev_c = df["close"].iloc[-2]\n'
            'curr_vwap = vwap.iloc[-1]\n'
            'prev_vwap = vwap.iloc[-2]\n'
            "if prev_c <= prev_vwap and curr_c > curr_vwap:\n"
            '    return "BUY"\n'
            "if prev_c >= prev_vwap and curr_c < curr_vwap:\n"
            '    return "SELL"\n'
            "return None"
        ),
        "imports": "import pandas as pd",
        "params": "START_TIME = '09:30'\nSTOP_LOSS_PCT = 0.01\nTAKE_PROFIT_PCT = 0.02",
        "min_candles": 15,
    },
    "SMA Crossover": {
        "desc": "BUY when fast SMA crosses above slow SMA; SELL on cross below.",
        "logic": (
            "fast = sma(close, FAST_PERIOD)\n"
            "slow = sma(close, SLOW_PERIOD)\n"
            "if len(fast) < 2:\n    return None\n"
            "if fast.iloc[-2] <= slow.iloc[-2] and fast.iloc[-1] > slow.iloc[-1]:\n"
            '    return "BUY"\n'
            "if fast.iloc[-2] >= slow.iloc[-2] and fast.iloc[-1] < slow.iloc[-1]:\n"
            '    return "SELL"\n'
            "return None"
        ),
        "imports": "from indicators import sma",
        "params": "FAST_PERIOD = 10\nSLOW_PERIOD = 30",
        "min_candles": 35,
    },
    "EMA + RSI": {
        "desc": "BUY when price closes above EMA and RSI is not overbought; SELL on reversal.",
        "logic": (
            "ema_vals = ema(close, EMA_PERIOD)\n"
            "rsi_vals = rsi(close, RSI_PERIOD)\n"
            "curr_close = close.iloc[-1]\n"
            "curr_ema = ema_vals.iloc[-1]\n"
            "curr_rsi = rsi_vals.iloc[-1]\n"
            "if curr_close > curr_ema and curr_rsi < RSI_OVERBOUGHT:\n"
            '    return "BUY"\n'
            "if curr_close < curr_ema and curr_rsi > RSI_OVERBOUGHT:\n"
            '    return "SELL"\n'
            "return None"
        ),
        "imports": "from indicators import ema, rsi",
        "params": "EMA_PERIOD = 20\nRSI_PERIOD = 14\nRSI_OVERBOUGHT = 70",
        "min_candles": 50,
    },
    "RSI Reversal": {
        "desc": "BUY when RSI crosses above oversold; SELL when RSI crosses below overbought.",
        "logic": (
            "rsi_vals = rsi(close, RSI_PERIOD)\n"
            "if len(rsi_vals) < 2:\n    return None\n"
            "prev_rsi = rsi_vals.iloc[-2]\n"
            "curr_rsi = rsi_vals.iloc[-1]\n"
            "if prev_rsi <= RSI_OVERSOLD and curr_rsi > RSI_OVERSOLD:\n"
            '    return "BUY"\n'
            "if prev_rsi >= RSI_OVERBOUGHT and curr_rsi < RSI_OVERBOUGHT:\n"
            '    return "SELL"\n'
            "return None"
        ),
        "imports": "from indicators import rsi",
        "params": "RSI_PERIOD = 14\nRSI_OVERSOLD = 30\nRSI_OVERBOUGHT = 70",
        "min_candles": 20,
    },
    "Blank (Custom)": {
        "desc": "Write your own signal logic from scratch.",
        "logic": "# Write your signal logic here\nreturn None",
        "imports": "from indicators import sma, ema, rsi",
        "params": "",
        "min_candles": 50,
    },
}


def _round(value: Any, digits: int = 2):
    number = to_float(value)
    return round(number, digits) if number is not None else None


def overview_rows() -> list[dict]:
    journal = load_journal()
    rows = []
    for sid, (module_path, display_name) in REGISTRY.items():
        entries = [e for e in journal if e.get("strategy") == sid]
        stats = summary_stats(entries)
        try:
            module = importlib.import_module(module_path)
            sl = getattr(module, "STOP_LOSS_PCT", None)
            tp = getattr(module, "TAKE_PROFIT_PCT", None)
            mc = getattr(module, "MIN_CANDLES", None)
            has_state = hasattr(module, "get_strategy_state")
        except Exception:
            sl = tp = mc = None
            has_state = False
        rows.append(
            {
                "id": sid,
                "name": display_name,
                "module": module_path,
                "setups": stats["count"],
                "targets": stats["targets"],
                "stops": stats["stops"],
                "win_rate": round(stats["win_rate"], 1),
                "net": round(stats["net"], 2),
                "sl_pct": round(sl * 100, 2) if sl else None,
                "tp_pct": round(tp * 100, 2) if tp else None,
                "min_candles": mc,
                "intraday": sid in INTRADAY_5M_STRATEGIES,
                "has_state": has_state,
            }
        )
    return rows


def study_context(args: dict | None = None) -> dict:
    args = args or {}
    ids = [sid for sid, _ in list_strategies()]
    selected = str(args.get("strategy") or (ids[0] if ids else ""))
    if selected not in REGISTRY:
        selected = ids[0] if ids else ""

    detail: dict[str, Any] = {"id": selected, "ok": False}
    if selected:
        module = load_strategy(selected)
        module_path = Path(module.__file__)
        try:
            source = module_path.read_text(encoding="utf-8")
        except OSError:
            source = ""
        sl = getattr(module, "STOP_LOSS_PCT", None)
        tp = getattr(module, "TAKE_PROFIT_PCT", None)
        mc = getattr(module, "MIN_CANDLES", None)
        custom = {
            key: value
            for key, value in vars(module).items()
            if not key.startswith("_")
            and key
            not in (
                "signal",
                "STOP_LOSS_PCT",
                "TAKE_PROFIT_PCT",
                "MIN_CANDLES",
                "pd",
                "np",
                "annotations",
                "StrategyApi",
            )
            and isinstance(value, (int, float, str, bool))
            and not isinstance(value, type)
        }
        detail = {
            "ok": True,
            "id": selected,
            "name": REGISTRY[selected][1],
            "module": REGISTRY[selected][0],
            "file": str(module_path.relative_to(BASE_DIR)) if module_path.is_relative_to(BASE_DIR) else str(module_path),
            "source": source,
            "docstring": inspect.getdoc(module) or "",
            "signal_doc": inspect.getdoc(module.signal) or "",
            "stop_loss_pct": round(sl * 100, 2) if sl else None,
            "take_profit_pct": round(tp * 100, 2) if tp else None,
            "min_candles": mc,
            "custom_params": [
                {"key": key, "label": key.replace("_", " ").title(), "value": str(value)}
                for key, value in custom.items()
            ],
            "is_state_machine": selected in INTRADAY_5M_STRATEGIES
            or hasattr(module, "get_strategy_state"),
            "intraday": selected in INTRADAY_5M_STRATEGIES,
        }

    return {
        "strategies": [{"id": sid, "name": name} for sid, name in list_strategies()],
        "selected": selected,
        "detail": detail,
        "overview": overview_rows(),
        "presets": [
            {
                "name": name,
                "desc": preset["desc"],
                "logic": preset["logic"],
                "imports": preset["imports"],
                "params": preset["params"],
                "min_candles": preset["min_candles"],
            }
            for name, preset in PRESETS.items()
        ],
        "rules": [
            {"parameter": "Applies to", "rule": "Bullish NSE stocks, 5-minute intraday candles"},
            {"parameter": "Initial stop loss", "rule": "Structural pullback / setup low ± 0.1% buffer; skip if risk > 2%"},
            {"parameter": "Entry trigger", "rule": "Intrabar break of the red candle high (3C) or setup candle high (VWAP)"},
            {"parameter": "Target 1", "rule": "1 : 1.5 R:R → book 50%; stop moves to entry + 0.25R"},
            {"parameter": "Target 2 / runner", "rule": "A+ plans: 1/3 at 3R; H2–H5 extend T2 and loosen the trail"},
            {"parameter": "Trailing logic", "rule": "Only after a swing high breaks; trail under the pullback low"},
            {"parameter": "Pyramid", "rule": "H1/H5 only, once risk-free (T1 booked + stop ≥ every entry)"},
            {"parameter": "VWAP floor", "rule": "H2–H5 close the runner on a candle close back below VWAP"},
            {"parameter": "Time exit", "rule": "Mandatory flat by 14:55 IST"},
            {"parameter": "Risk discipline", "rule": "Full exit on initial stop; never average down"},
        ],
    }


def inspect_state(payload: dict) -> dict:
    """Live state-machine inspector for one symbol."""
    strategy_id = str(payload.get("strategy") or "")
    symbol = str(payload.get("symbol") or "").strip().upper()
    unit = str(payload.get("unit") or "minutes")
    try:
        interval = max(1, int(payload.get("interval") or 5))
    except (TypeError, ValueError):
        interval = 5
    if strategy_id not in REGISTRY:
        return {"ok": False, "error": "Pick a registered strategy."}
    if not symbol:
        return {"ok": False, "error": "Enter a symbol."}
    module = load_strategy(strategy_id)
    if not hasattr(module, "get_strategy_state"):
        return {"ok": False, "error": f"{REGISTRY[strategy_id][1]} has no state inspector."}
    key = get_resolver().resolve(symbol)
    if not key:
        return {"ok": False, "error": f"Symbol '{symbol}' not found in the instrument master."}

    from data_loader import fetch_historical, fetch_intraday

    now = ist_now()
    try:
        if unit == "days":
            start = now.date() - timedelta(days=120)
            df = fetch_historical(key, symbol, unit, interval, start, now.date())
        else:
            start = now.date() - timedelta(days=15)
            hist = fetch_historical(key, symbol, unit, interval, start, now.date() - timedelta(days=1))
            intra = fetch_intraday(key, symbol, unit, interval)
            frames = [f for f in (hist, intra) if f is not None and not f.empty]
            df = (
                pd.concat(frames)
                .drop_duplicates(subset=["timestamp"])
                .sort_values("timestamp")
                .reset_index(drop=True)
                if frames
                else pd.DataFrame()
            )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    if df is None or df.empty:
        return {"ok": False, "error": "No candle data available."}

    state = module.get_strategy_state(df)
    recent = []
    for _, row in df.tail(5).iterrows():
        recent.append(
            {
                "timestamp": str(row["timestamp"])[:19],
                "open": _round(row["open"]),
                "high": _round(row["high"]),
                "low": _round(row["low"]),
                "close": _round(row["close"]),
                "volume": int(row.get("volume") or 0),
                "colour": "green" if row["close"] > row["open"] else ("red" if row["close"] < row["open"] else "doji"),
            }
        )
    return {
        "ok": True,
        "symbol": symbol,
        "strategy": strategy_id,
        "strategy_name": REGISTRY[strategy_id][1],
        "candles": len(df),
        "state": state.get("state"),
        "trigger_price": _round(state.get("trigger_price")),
        "pullback_extreme": _round(state.get("pullback_extreme")),
        "signal": state.get("signal"),
        "message": state.get("message"),
        "recent": recent,
    }


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def generate_source(payload: dict) -> tuple[str, str]:
    """Validate the create form and return ``(strategy_id, source)``."""
    name = str(payload.get("name") or "").strip()
    sid = _slug(payload.get("id") or name)
    logic = str(payload.get("logic") or "").strip()
    description = str(payload.get("description") or "").strip() or "Custom strategy."
    imports = str(payload.get("imports") or "").strip()
    params = str(payload.get("params") or "").strip()
    try:
        stop_loss = max(0.1, min(50.0, float(payload.get("stop_loss") or 3.0))) / 100
        take_profit = max(0.1, min(100.0, float(payload.get("take_profit") or 8.0))) / 100
        min_candles = max(1, int(payload.get("min_candles") or 50))
    except (TypeError, ValueError):
        raise ValueError("Stop loss, take profit and min candles must be numbers.")

    errors = []
    if not name:
        errors.append("Strategy display name is required.")
    if not sid:
        errors.append("Strategy ID is required (letters/numbers only).")
    elif not re.match(r"^[a-z][a-z0-9_]*$", sid):
        errors.append("Strategy ID must start with a letter and contain only lowercase letters, numbers and underscores.")
    if not logic:
        errors.append("Signal logic cannot be empty.")
    file_path = BASE_DIR / "strategies" / f"{sid}.py"
    if sid in REGISTRY and file_path.exists():
        errors.append(f"Strategy ID '{sid}' already exists. Choose a different ID.")
    if errors:
        raise ValueError(" ".join(errors))

    indented = "\n".join(
        line if line.startswith("    ") else "    " + line for line in logic.splitlines()
    )
    source = (
        f'"""{name}\n{description}\n"""\n'
        f"{imports}\n\n"
        f"STOP_LOSS_PCT   = {stop_loss:.4f}   # {stop_loss * 100:.1f}%\n"
        f"TAKE_PROFIT_PCT = {take_profit:.4f}  # {take_profit * 100:.1f}%\n"
        f"MIN_CANDLES     = {min_candles}\n"
        + (f"{params}\n" if params else "")
        + "\n\ndef signal(df):\n"
        + '    """Evaluate the last row of df. Returns \'BUY\', \'SELL\', or None."""\n'
        + "    if len(df) < MIN_CANDLES:\n        return None\n"
        + '    close = df["close"]\n\n'
        + f"{indented}\n"
    )
    return sid, source


def create_strategy(payload: dict) -> dict:
    sid, source = generate_source(payload)
    name = str(payload.get("name") or "").strip()
    file_path = BASE_DIR / "strategies" / f"{sid}.py"
    file_path.write_text(source, encoding="utf-8")

    init_path = BASE_DIR / "strategies" / "__init__.py"
    init_source = init_path.read_text(encoding="utf-8")
    entry = f'    "{sid}": ("strategies.{sid}", "{name}"),\n'
    updated = re.sub(
        r"(REGISTRY[^}]*)(})",
        lambda match: match.group(1) + entry + match.group(2),
        init_source,
        count=1,
        flags=re.DOTALL,
    )
    init_path.write_text(updated, encoding="utf-8")

    import strategies

    importlib.reload(strategies)
    try:
        importlib.invalidate_caches()
        importlib.import_module(f"strategies.{sid}")
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"The file was written but the strategy failed to import: {exc}",
            "source": source,
            "id": sid,
        }
    return {
        "ok": True,
        "id": sid,
        "name": name,
        "file": str(file_path.relative_to(BASE_DIR)),
        "source": source,
        "message": f"Strategy “{name}” saved as strategies/{sid}.py and registered.",
    }


__all__ = [
    "INTRADAY_5M_STRATEGIES",
    "PRESETS",
    "study_context",
    "inspect_state",
    "create_strategy",
    "overview_rows",
]
