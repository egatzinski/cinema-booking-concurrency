"""Seat inventories: one deliberately unsafe, one thread-safe, one for asyncio.

All three expose the same operations:

* ``available()``: seats that are neither held nor sold.
* ``hold(seat, customer)``: reserve a free seat for ``hold_seconds`` while the customer pays.
* ``confirm(seat, customer)``: turn the customer's live hold into a sale.
* ``release(seat, customer)``: give the hold back (payment failed).

The core correctness property is: **a seat is sold at most once.** ``hold`` is a
check-then-act operation ("is it free? then take it"), so the check and the act must happen
atomically with respect to other customers.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class _Hold:
    customer: int
    expires_at: float


@dataclass
class Ledger:
    """Every confirmed sale, in order. A correct system never lists a seat twice."""

    sales: list[tuple[int, int]] = field(default_factory=list)  # (seat, customer)

    def double_booked(self) -> dict[int, list[int]]:
        """Seats sold to more than one customer, mapped to those customers."""
        owners: dict[int, list[int]] = {}
        for seat, customer in self.sales:
            owners.setdefault(seat, []).append(customer)
        return {s: c for s, c in owners.items() if len(c) > 1}


class _Inventory:
    """State and logic shared by all implementations (not synchronised itself)."""

    def __init__(
        self, seats: int, hold_seconds: float = 1.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if seats <= 0:
            raise ValueError("seats must be positive")
        self.seats = tuple(range(1, seats + 1))
        self.hold_seconds = hold_seconds
        self.clock = clock
        self.ledger = Ledger()
        self._holds: dict[int, _Hold] = {}
        self._sold: dict[int, int] = {}

    def _expire(self) -> None:
        now = self.clock()
        for seat in [s for s, h in self._holds.items() if h.expires_at <= now]:
            del self._holds[seat]

    def _is_free(self, seat: int) -> bool:
        return seat not in self._sold and seat not in self._holds

    def _available(self) -> list[int]:
        self._expire()
        return [s for s in self.seats if self._is_free(s)]

    def _take_hold(self, seat: int, customer: int) -> None:
        self._holds[seat] = _Hold(customer, self.clock() + self.hold_seconds)

    def _confirm(self, seat: int, customer: int) -> bool:
        self._expire()
        hold = self._holds.get(seat)
        if hold is None or hold.customer != customer:
            return False  # never held, or the hold expired and may now belong to someone else
        del self._holds[seat]
        self._sold[seat] = customer
        self.ledger.sales.append((seat, customer))
        return True

    def _release(self, seat: int, customer: int) -> None:
        hold = self._holds.get(seat)
        if hold is not None and hold.customer == customer:
            del self._holds[seat]

    @property
    def sold(self) -> dict[int, int]:
        """Seat -> customer for every confirmed sale."""
        return dict(self._sold)

    @property
    def sold_out(self) -> bool:
        """True once every seat has been sold."""
        return len(self._sold) == len(self.seats)


class UnsafeBookingSystem(_Inventory):
    """No synchronisation. Concurrent ``hold`` calls can both see a seat as free and both take it.

    ``between_check_and_act`` is a hook called after the availability check and before the
    hold is recorded. Tests use it to force the race deterministically. In production code
    that window is just a thread switch, which happens rarely and unpredictably.
    """

    def __init__(
        self,
        seats: int,
        hold_seconds: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        between_check_and_act: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(seats, hold_seconds, clock)
        self._hook = between_check_and_act or (lambda: time.sleep(0))  # yield the GIL

    def available(self) -> list[int]:
        """Seats that are neither held nor sold."""
        return self._available()

    def hold(self, seat: int, customer: int) -> bool:
        """Reserve ``seat`` if it looks free (racy check-then-act)."""
        self._expire()
        if not self._is_free(seat):
            return False
        self._hook()
        self._take_hold(seat, customer)
        return True

    def confirm(self, seat: int, customer: int) -> bool:
        """Sell the seat. The racy version trusts that the caller holds it."""
        self._holds.pop(seat, None)
        self._sold[seat] = customer
        self.ledger.sales.append((seat, customer))
        return True

    def release(self, seat: int, customer: int) -> None:
        """Give the hold back."""
        self._release(seat, customer)


class ThreadSafeBookingSystem(_Inventory):
    """Every operation runs under one ``threading.Lock``, so check-then-act is atomic.

    The lock is held only for in-memory bookkeeping, never while a customer "pays", so it
    stays uncontended and customers still run concurrently.
    """

    def __init__(
        self, seats: int, hold_seconds: float = 1.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        super().__init__(seats, hold_seconds, clock)
        self._lock = threading.Lock()

    def available(self) -> list[int]:
        """Seats that are neither held nor sold."""
        with self._lock:
            return self._available()

    def hold(self, seat: int, customer: int) -> bool:
        """Atomically reserve ``seat`` if it is free."""
        with self._lock:
            self._expire()
            if not self._is_free(seat):
                return False
            self._take_hold(seat, customer)
            return True

    def confirm(self, seat: int, customer: int) -> bool:
        """Sell the seat if ``customer`` still holds it."""
        with self._lock:
            return self._confirm(seat, customer)

    def release(self, seat: int, customer: int) -> None:
        """Give the hold back."""
        with self._lock:
            self._release(seat, customer)


class AsyncBookingSystem(_Inventory):
    """Inventory for ``asyncio`` customers.

    Coroutines only switch at ``await`` points, so a method without an ``await`` between the
    check and the act is already atomic on a single event loop. An ``asyncio.Lock`` is used
    anyway, with a ``yield_point`` inside the critical section, to show the pattern that stays
    correct once real I/O (e.g. a database call) sits between check and act.
    """

    def __init__(
        self, seats: int, hold_seconds: float = 1.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        super().__init__(seats, hold_seconds, clock)
        self._lock = asyncio.Lock()

    async def available(self) -> list[int]:
        """Seats that are neither held nor sold."""
        async with self._lock:
            return self._available()

    async def hold(self, seat: int, customer: int) -> bool:
        """Atomically reserve ``seat`` if it is free."""
        async with self._lock:
            self._expire()
            if not self._is_free(seat):
                return False
            await asyncio.sleep(0)  # stand-in for I/O inside the critical section
            self._take_hold(seat, customer)
            return True

    async def confirm(self, seat: int, customer: int) -> bool:
        """Sell the seat if ``customer`` still holds it."""
        async with self._lock:
            return self._confirm(seat, customer)

    async def release(self, seat: int, customer: int) -> None:
        """Give the hold back."""
        async with self._lock:
            self._release(seat, customer)
