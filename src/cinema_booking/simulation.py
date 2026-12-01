"""Customers who try to buy one ticket each, run concurrently with threads or asyncio.

Each customer repeatedly picks a random free seat, holds it, "pays" (a short delay that
succeeds with probability ``pay_success``), then confirms the sale or releases the seat.
They give up when the show is sold out or after ``max_attempts`` failed attempts.
Every customer has its own seeded RNG, so its choices are reproducible. Thread scheduling
is not, which is why the tests check invariants rather than exact outcomes.
"""

from __future__ import annotations

import asyncio
import logging
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Literal

from cinema_booking.booking import (
    AsyncBookingSystem,
    Ledger,
    ThreadSafeBookingSystem,
    UnsafeBookingSystem,
)

log = logging.getLogger(__name__)

Mode = Literal["threads", "asyncio", "unsafe"]


@dataclass(frozen=True)
class SimulationConfig:
    """Parameters of one simulated sale."""

    customers: int = 50
    seats: int = 20
    seed: int = 0
    pay_success: float = 0.7
    pay_seconds: float = 0.002
    hold_seconds: float = 1.0
    max_attempts: int = 20

    def __post_init__(self) -> None:
        if self.customers <= 0 or self.seats <= 0:
            raise ValueError("customers and seats must be positive")
        if not 0.0 <= self.pay_success <= 1.0:
            raise ValueError("pay_success must be a probability")


@dataclass
class SimulationResult:
    """Outcome of a simulated sale."""

    mode: str
    seats: int
    ledger: Ledger
    bought: dict[int, int] = field(default_factory=dict)  # customer -> seat
    elapsed_seconds: float = 0.0

    @property
    def tickets_sold(self) -> int:
        """Number of confirmed sales (counts duplicates in the unsafe mode)."""
        return len(self.ledger.sales)

    @property
    def double_booked(self) -> dict[int, list[int]]:
        """Seats sold more than once."""
        return self.ledger.double_booked()

    def summary(self) -> str:
        """One-paragraph human-readable summary."""
        dup = self.double_booked
        lines = [
            f"mode={self.mode}: {self.tickets_sold} tickets sold for {self.seats} seats, "
            f"{len(self.bought)} customers served in {self.elapsed_seconds:.3f}s",
            f"double-booked seats: {dup if dup else 'none'}",
        ]
        return "\n".join(lines)


def _customer_thread(
    cid: int,
    system: ThreadSafeBookingSystem | UnsafeBookingSystem,
    cfg: SimulationConfig,
    bought: dict[int, int],
    bought_lock: threading.Lock,
) -> None:
    rng = random.Random(cfg.seed * 1_000_003 + cid)
    for _ in range(cfg.max_attempts):
        free = system.available()
        if not free:
            log.info("customer %d: sold out", cid)
            return
        seat = rng.choice(free)
        if not system.hold(seat, cid):
            log.info("customer %d: seat %d taken first", cid, seat)
            continue
        time.sleep(cfg.pay_seconds)
        if rng.random() < cfg.pay_success and system.confirm(seat, cid):
            with bought_lock:
                bought[cid] = seat
            log.info("customer %d: bought seat %d", cid, seat)
            return
        system.release(seat, cid)
        log.info("customer %d: payment failed for seat %d", cid, seat)


def run_threads(cfg: SimulationConfig, safe: bool = True) -> SimulationResult:
    """One OS thread per customer, against the locked or the unsafe inventory."""
    system: ThreadSafeBookingSystem | UnsafeBookingSystem = (
        ThreadSafeBookingSystem(cfg.seats, cfg.hold_seconds)
        if safe
        else UnsafeBookingSystem(cfg.seats, cfg.hold_seconds)
    )
    bought: dict[int, int] = {}
    bought_lock = threading.Lock()
    threads = [
        threading.Thread(
            target=_customer_thread,
            args=(cid, system, cfg, bought, bought_lock),
            name=f"customer-{cid}",
        )
        for cid in range(1, cfg.customers + 1)
    ]
    start = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return SimulationResult(
        mode="threads" if safe else "unsafe",
        seats=cfg.seats,
        ledger=system.ledger,
        bought=bought,
        elapsed_seconds=time.perf_counter() - start,
    )


async def _customer_task(
    cid: int, system: AsyncBookingSystem, cfg: SimulationConfig, bought: dict[int, int]
) -> None:
    rng = random.Random(cfg.seed * 1_000_003 + cid)
    for _ in range(cfg.max_attempts):
        free = await system.available()
        if not free:
            return
        seat = rng.choice(free)
        if not await system.hold(seat, cid):
            continue
        await asyncio.sleep(cfg.pay_seconds)
        if rng.random() < cfg.pay_success and await system.confirm(seat, cid):
            bought[cid] = seat  # single event loop: no lock needed for this dict
            return
        await system.release(seat, cid)


async def _run_async(cfg: SimulationConfig) -> SimulationResult:
    system = AsyncBookingSystem(cfg.seats, cfg.hold_seconds)
    bought: dict[int, int] = {}
    start = time.perf_counter()
    async with asyncio.TaskGroup() as tg:
        for cid in range(1, cfg.customers + 1):
            tg.create_task(_customer_task(cid, system, cfg, bought))
    return SimulationResult(
        mode="asyncio",
        seats=cfg.seats,
        ledger=system.ledger,
        bought=bought,
        elapsed_seconds=time.perf_counter() - start,
    )


def run_asyncio(cfg: SimulationConfig) -> SimulationResult:
    """All customers as coroutines on one event loop."""
    return asyncio.run(_run_async(cfg))


def simulate(mode: Mode, cfg: SimulationConfig) -> SimulationResult:
    """Dispatch to the requested concurrency model."""
    if mode == "threads":
        return run_threads(cfg, safe=True)
    if mode == "unsafe":
        return run_threads(cfg, safe=False)
    if mode == "asyncio":
        return run_asyncio(cfg)
    raise ValueError(f"unknown mode {mode!r}")
