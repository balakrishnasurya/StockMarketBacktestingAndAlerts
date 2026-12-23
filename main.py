"""Run the Level DNA profiler: python main.py [--offline]."""
import argparse
from src.pipeline import run_research


def main():
    parser = argparse.ArgumentParser(description="Nifty 50 5-minute Level DNA research")
    parser.add_argument("--start", help="First session date YYYY-MM-DD (default: 90 days ago)")
    parser.add_argument("--end", help="Last session date YYYY-MM-DD (default: today IST)")
    parser.add_argument("--as-of", help="Optional candle-close cutoff, ISO timestamp; naive timestamps use IST")
    parser.add_argument("--offline", action="store_true", help="Use existing project CSV caches without API calls")
    parser.add_argument("--zone-mode", choices=["fixed", "adaptive", "max"], default="max")
    parser.add_argument("--fixed-tolerance", type=float, default=8)
    parser.add_argument("--atr-multiplier", type=float, default=0.35)
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()
    try:
        result = run_research(args.start, args.end, offline=args.offline, as_of=args.as_of,
            options={"zone_mode": args.zone_mode, "fixed_tolerance": args.fixed_tolerance, "atr_multiplier": args.atr_multiplier},
            output_dir=args.output_dir, progress=lambda p, msg: print(f"{p:3.0f}% {msg}", flush=True))
    except (ValueError, RuntimeError) as exc:
        parser.exit(1, f"Level DNA: {exc}\n")
    print(f"13 levels · {result['touch_events']} touch events · best snapshot: {result['metadata']['best_detector']}")


if __name__ == "__main__":
    main()
