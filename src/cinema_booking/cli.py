"""Command-line interface: ``python -m cinema_booking``."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from dataclasses import replace

from cinema_booking.simulation import SimulationConfig, simulate


def build_parser() -> argparse.ArgumentParser:
    """Construct the argument parser."""
    p = argparse.ArgumentParser(
        prog="python -m cinema_booking",
        description="Simulate concurrent customers buying cinema tickets.",
    )
    p.add_argument("--mode", choices=["threads", "asyncio", "unsafe", "all"], default="all")
    p.add_argument("--customers", type=int, default=SimulationConfig.customers)
    p.add_argument("--seats", type=int, default=SimulationConfig.seats)
    p.add_argument("--seed", type=int, default=SimulationConfig.seed)
    p.add_argument("--pay-success", type=float, default=SimulationConfig.pay_success)
    p.add_argument("--repeat", type=int, default=1, help="run each mode this many times")
    p.add_argument("-v", "--verbose", action="store_true", help="log every customer action")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point. Returns 1 if any run double-booked a seat."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    try:
        base = SimulationConfig(
            customers=args.customers,
            seats=args.seats,
            seed=args.seed,
            pay_success=args.pay_success,
        )
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(threadName)s %(message)s",
    )
    modes = ["threads", "asyncio", "unsafe"] if args.mode == "all" else [args.mode]
    any_double = False
    for mode in modes:
        doubles = 0
        for r in range(args.repeat):
            result = simulate(mode, replace(base, seed=base.seed + r))
            doubles += bool(result.double_booked)
            if args.repeat == 1:
                print(result.summary())
        if args.repeat > 1:
            print(f"mode={mode}: double booking in {doubles} of {args.repeat} runs")
        any_double |= doubles > 0
    return 1 if any_double else 0


if __name__ == "__main__":
    raise SystemExit(main())
