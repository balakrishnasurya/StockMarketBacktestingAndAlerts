"""
run_nifty_scenarios.py — scenario simulation for the NIFTY 3-Phase strategy.
============================================================================

Uses live data wherever it exists:

* 2.7 years of live NIFTY 50 5-minute candles (cached from Upstox)
* live India VIX daily closes for the volatility regime split
* the current live option chain for the ATM OI scale and ATM IV

Uses clearly-labelled synthetic data where history does not exist:

* synthetic bull / bear / range / gap / expiry-pin paths, calibrated from the
  live 5-minute volatility profile
* synthetic OI shapes centred on each historical signal level
* Black-Scholes option premiums under expiry and IV-shock scenarios

Examples
--------
    python run_nifty_scenarios.py
    python run_nifty_scenarios.py --seeds 5 --synth-days 30
    python run_nifty_scenarios.py --synthetic

Outputs live under ``results/NIFTY50_scenarios_*``. Research only.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import pandas as pd

from config import DATA_DIR, RESULTS_DIR
from data_loader import fetch_historical
from nifty_oi import (
    NIFTY50_INSTRUMENT,
    OptionChain,
    fetch_expiries,
    fetch_option_chain,
    nearest_expiry,
)
from nifty_scenarios import (
    atm_iv_from_chain,
    generate_synthetic_path,
    intraday_vol_profile,
    oi_gate_stress,
    option_scenario_table,
    regime_metrics,
    run_synthetic_scenarios,
    scenario_catalog,
    session_table,
    synthetic_oi_rows,
)
from nifty_three_phase import (
    OI_MODE_LADDER,
    OI_MODE_OFF,
    Nifty3PConfig,
    OIRow,
    prepare_candles,
    run_nifty_three_phase,
)

LIVE_LONG = DATA_DIR / "NIFTY50_LONG_minutes5.csv"
LIVE_SHORT = DATA_DIR / "NIFTY50_minutes5.csv"
VIX_CACHE = DATA_DIR / "INDIAVIX_days1.csv"


def _load_csv(path: Path) -> pd.DataFrame:
    if not path.exists():
        return prepare_candles(pd.DataFrame())
    try:
        return prepare_candles(pd.read_csv(path))
    except Exception:
        return prepare_candles(pd.DataFrame())


def load_live_candles(use_synthetic: bool = False) -> pd.DataFrame:
    if not use_synthetic:
        for path in (LIVE_LONG, LIVE_SHORT):
            frame = _load_csv(path)
            if len(frame) > 5000:
                print(f"Loaded live candles: {path.name} · {len(frame):,} bars")
                return frame
        print("No local NIFTY 5m cache found; fetching 1000 days…")
        end = date.today()
        frame = fetch_historical(
            NIFTY50_INSTRUMENT,
            "NIFTY50_LONG",
            "minutes",
            5,
            end - timedelta(days=1000),
            end,
        )
        if len(frame):
            return prepare_candles(frame)
        print("Live fetch failed; falling back to synthetic.")
    # Synthetic fallback: a 160-session range path with live-like volatility.
    spec = scenario_catalog()[4]  # range · low vol
    return generate_synthetic_path(
        spec, days=160, seed=7, start_price=25_000.0
    )


def load_vix() -> pd.DataFrame:
    frame = _load_csv(VIX_CACHE)
    if len(frame) > 100:
        print(f"Loaded India VIX: {len(frame):,} sessions")
        return frame
    end = date.today()
    try:
        frame = fetch_historical(
            "NSE_INDEX|India VIX", "INDIAVIX", "days", 1, end - timedelta(days=1500), end
        )
        return prepare_candles(frame)
    except Exception as exc:  # noqa: BLE001
        print(f"VIX unavailable ({exc}); using realised range for vol regimes.")
        return prepare_candles(pd.DataFrame())


def load_chain() -> OptionChain | None:
    try:
        expiries = fetch_expiries()
        expiry = nearest_expiry(expiries)
        if not expiry:
            return None
        chain = fetch_option_chain(expiry)
        print(
            f"Live chain: {chain.expiry} · spot {chain.spot:.2f} · "
            f"{len(chain.rows)} strikes"
        )
        return chain
    except Exception as exc:  # noqa: BLE001
        print(f"Live OI unavailable ({exc}); OI stress will use a synthetic surface.")
        return None


def _sanitize(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


def _print_table(title: str, frame: pd.DataFrame, max_rows: int = 20) -> None:
    print(f"\n{title}")
    print("-" * len(title))
    if frame is None or frame.empty:
        print("  (no rows)")
        return
    print(frame.head(max_rows).to_string(index=False))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", action="store_true", help="Force synthetic candles")
    parser.add_argument("--seeds", type=int, default=3, help="Seeds per synthetic scenario")
    parser.add_argument("--synth-days", type=int, default=24, help="Sessions per synthetic path")
    parser.add_argument("--oi-threshold", type=float, default=7.0)
    parser.add_argument(
        "--oi-band",
        type=float,
        default=100.0,
        help="Deprecated; Phase 3 now resolves the nearest strike from oi_strike_step",
    )
    parser.add_argument("--oi-offset", type=int, default=0)
    parser.add_argument("--lot-size", type=int, default=75)
    parser.add_argument("--base-iv", type=float, default=None, help="Override ATM IV decimal")
    parser.add_argument("--no-live-oi", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    frame = load_live_candles(args.synthetic)
    vix = load_vix()
    sessions = session_table(frame, vix)
    config = Nifty3PConfig(oi_mode=OI_MODE_OFF)
    gate_config = replace(
        config,
        oi_mode=OI_MODE_LADDER,
        oi_threshold=float(args.oi_threshold),
        oi_strike_band=float(args.oi_band),
        oi_strike_offset=int(args.oi_offset),
    )

    print("\nRunning live replay…")
    live = run_nifty_three_phase(frame, config)
    print(
        f"Live: {live.bars:,} bars · {len(live.ladders):,} sessions · "
        f"{live.metrics['trades']} trades · win {live.metrics['win_rate_pct']:.1f}% · "
        f"total {live.metrics['total_r']:+.2f}R · PF {live.metrics['profit_factor']}"
    )

    regimes = regime_metrics(live.trades, sessions)
    _print_table("LIVE PERFORMANCE BY TREND / VOL REGIME", regimes)

    chain = None if args.no_live_oi else load_chain()
    base_iv = (
        float(args.base_iv)
        if args.base_iv is not None
        else (atm_iv_from_chain(chain, fallback=0.15) if chain else 0.15)
    )
    print(f"Base ATM IV used for option simulation: {base_iv:.2%}")

    oi_rows: list[OIRow] = []
    spot = float(frame["close"].iloc[-1]) if len(frame) else 25_000.0
    if chain is not None:
        spot = float(chain.spot)
        oi_rows = [
            OIRow(
                strike=float(row["strike"]),
                put_oi=float(row["put_oi"]),
                call_oi=float(row["call_oi"]),
            )
            for _, row in chain.rows.iterrows()
        ]
    else:
        oi_rows = synthetic_oi_rows(spot)
    oi_stress = oi_gate_stress(live.signals, live.trades, oi_rows, spot, gate_config)
    _print_table("PHASE-3 OI GATE STRESS (synthetic shapes, live signal levels)", oi_stress)

    options = option_scenario_table(
        live.trades, base_iv=base_iv, lot_size=int(args.lot_size)
    )
    _print_table("OPTION-PREMIUM SIMULATION (per lot, BS, live ATM IV)", options)

    print("\nRunning synthetic regime paths…")
    profile = intraday_vol_profile(frame)
    from nifty_scenarios import _live_sessions  # local import keeps the CLI lean

    synth_summary, synth_raw = run_synthetic_scenarios(
        config,
        seeds=int(args.seeds),
        days=int(args.synth_days),
        start_price=spot,
        profile=profile,
        live_sessions=_live_sessions(frame),
    )
    _print_table("SYNTHETIC REGIME PATHS", synth_summary)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    regimes.to_csv(RESULTS_DIR / "NIFTY50_scenarios_regimes.csv", index=False)
    synth_summary.to_csv(RESULTS_DIR / "NIFTY50_scenarios_synthetic.csv", index=False)
    synth_raw.to_csv(RESULTS_DIR / "NIFTY50_scenarios_synthetic_raw.csv", index=False)
    oi_stress.to_csv(RESULTS_DIR / "NIFTY50_scenarios_oi_gate.csv", index=False)
    options.to_csv(RESULTS_DIR / "NIFTY50_scenarios_option_pnl.csv", index=False)

    payload = {
        "generated_at": date.today().isoformat(),
        "live_bars": int(live.bars),
        "live_sessions": int(len(live.ladders)),
        "live_metrics": live.metrics,
        "config": asdict(config),
        "gate_config": asdict(gate_config),
        "base_iv": base_iv,
        "base_iv_source": "live option chain" if chain is not None else "fallback",
        "chain_expiry": chain.expiry if chain is not None else None,
        "live_spot": spot,
        "regimes": regimes.to_dict(orient="records"),
        "synthetic": synth_summary.to_dict(orient="records"),
        "oi_stress": oi_stress.to_dict(orient="records"),
        "option_premium": options.to_dict(orient="records"),
        "caveats": [
            "Historical option-chain OI is unavailable; OI stress uses synthetic shapes scaled by live ATM OI.",
            "Option premiums use a constant IV per trade from the live chain (or fallback); historical IV paths are unavailable.",
            "Synthetic paths are simulations, not forecasts.",
            "P&L in the index replay is R multiples, not option rupees.",
        ],
    }
    out = RESULTS_DIR / "NIFTY50_scenarios_summary.json"
    out.write_text(
        json.dumps(_sanitize(payload), indent=2, default=str), encoding="utf-8"
    )
    print(f"\nSaved: {out}")
    print("Saved CSVs under results/NIFTY50_scenarios_*.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
