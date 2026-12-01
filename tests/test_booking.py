from __future__ import annotations

import asyncio
import threading

import pytest

from cinema_booking.booking import AsyncBookingSystem, ThreadSafeBookingSystem, UnsafeBookingSystem
from cinema_booking.simulation import SimulationConfig, run_asyncio, run_threads, simulate


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


@pytest.mark.parametrize("cls", [ThreadSafeBookingSystem, UnsafeBookingSystem])
def test_hold_confirm_release_sequence(cls):
    s = cls(3)
    assert s.available() == [1, 2, 3]
    assert s.hold(2, customer=7)
    assert not s.hold(2, customer=8)
    assert s.available() == [1, 3]
    s.release(2, customer=7)
    assert s.available() == [1, 2, 3]
    assert s.hold(1, 7) and s.confirm(1, 7)
    assert s.sold == {1: 7} and not s.sold_out


def test_holds_expire_and_stale_confirm_is_rejected():
    clock = FakeClock()
    s = ThreadSafeBookingSystem(1, hold_seconds=5, clock=clock)
    assert s.hold(1, customer=1)
    clock.t = 6.0  # customer 1 took too long to pay
    assert s.available() == [1]
    assert s.hold(1, customer=2)
    assert not s.confirm(1, customer=1)  # must not steal customer 2's hold
    assert s.confirm(1, customer=2)
    assert s.sold == {1: 2}


def test_release_by_wrong_customer_is_ignored():
    s = ThreadSafeBookingSystem(1)
    s.hold(1, customer=1)
    s.release(1, customer=2)
    assert s.available() == []


def test_invalid_seat_count():
    with pytest.raises(ValueError):
        ThreadSafeBookingSystem(0)


def test_unsafe_system_double_books_when_threads_interleave():
    """Force the classic race: both threads pass the availability check before either acts."""
    barrier = threading.Barrier(2, timeout=5)
    s = UnsafeBookingSystem(1, between_check_and_act=barrier.wait)
    results = {}

    def buy(cid: int) -> None:
        results[cid] = s.hold(1, cid) and s.confirm(1, cid)

    threads = [threading.Thread(target=buy, args=(c,)) for c in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == {1: True, 2: True}
    assert sorted(s.ledger.double_booked()[1]) == [1, 2]


def test_thread_safe_hold_is_atomic_under_contention():
    """Many threads race for one seat at the same instant: exactly one wins."""
    n = 32
    s = ThreadSafeBookingSystem(1)
    barrier = threading.Barrier(n, timeout=5)
    wins = []
    lock = threading.Lock()

    def buy(cid: int) -> None:
        barrier.wait()
        if s.hold(1, cid):
            with lock:
                wins.append(cid)

    threads = [threading.Thread(target=buy, args=(c,)) for c in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(wins) == 1


def test_async_system_hold_is_atomic():
    async def main():
        s = AsyncBookingSystem(1)
        results = await asyncio.gather(*(s.hold(1, c) for c in range(20)))
        return results

    results = asyncio.run(main())
    assert sum(results) == 1


@pytest.mark.parametrize("seed", range(10))
@pytest.mark.parametrize(
    "runner", [lambda c: run_threads(c, safe=True), run_asyncio], ids=["threads", "asyncio"]
)
def test_safe_simulations_never_double_book(runner, seed):
    cfg = SimulationConfig(customers=40, seats=15, seed=seed, pay_success=0.6, pay_seconds=0.001)
    r = runner(cfg)
    assert not r.double_booked
    assert r.tickets_sold == len(r.bought) <= cfg.seats
    assert len(set(r.bought.values())) == len(r.bought)  # each seat to one customer


def test_all_seats_sell_when_demand_exceeds_supply():
    cfg = SimulationConfig(customers=30, seats=10, pay_success=1.0, pay_seconds=0.0)
    for mode in ("threads", "asyncio"):
        assert simulate(mode, cfg).tickets_sold == 10


def test_config_validation_and_unknown_mode():
    with pytest.raises(ValueError):
        SimulationConfig(pay_success=1.5)
    with pytest.raises(ValueError):
        simulate("processes", SimulationConfig())  # type: ignore[arg-type]
