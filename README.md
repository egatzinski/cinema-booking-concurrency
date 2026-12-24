# cinema-booking-concurrency

[![CI](https://github.com/egatzinski/cinema-booking-concurrency/actions/workflows/ci.yml/badge.svg)](https://github.com/egatzinski/cinema-booking-concurrency/actions/workflows/ci.yml)

A cinema ticket-booking simulation that shows a real **race condition** and two correct fixes.
Customers run concurrently: they pick a free seat, hold it while they "pay", and then confirm
or release it. The one property that must never break is **a seat is sold at most once.**

| Implementation | Concurrency model | Correct? |
|---|---|---|
| `UnsafeBookingSystem` | OS threads, no synchronisation | **No.** Check-then-act race |
| `ThreadSafeBookingSystem` | OS threads, one `threading.Lock` | Yes |
| `AsyncBookingSystem` | `asyncio` coroutines, `asyncio.Lock` | Yes |

Standard library only, Python 3.11+.

## The bug

Holding a seat is a *check-then-act* operation:

```python
if seat is free:        # check
    mark seat as held   # act
```

If two threads both run the check before either runs the act, both see the seat as free and
both take it. Nothing crashes; the system just sells the same seat twice. The original
version of this project had exactly this bug: shared globals were mutated from several
threads with no lock.

The fix is to make the check and the act **atomic** with respect to other customers:

```python
with self._lock:
    if not self._is_free(seat):
        return False
    self._take_hold(seat, customer)
```

The lock covers only the in-memory bookkeeping, never the slow "payment" step, so customers
still run concurrently and the lock stays uncontended.

With `asyncio`, coroutines only switch at `await`, so the check-then-act above would already
be atomic on one event loop. `AsyncBookingSystem` still uses an `asyncio.Lock` and has an
`await` inside the critical section. That is the version that stays correct once a real
database call sits between the check and the act.

Holds expire after `hold_seconds`. A late `confirm` from a customer whose hold has lapsed is
rejected, so it cannot take a seat that has since been held by someone else.

## Quick start

```bash
pip install -e ".[dev]"

python -m cinema_booking                       # one run of each mode
python -m cinema_booking --repeat 200          # how often does each mode double-book?
python -m cinema_booking --mode unsafe -v      # watch every customer action
pytest
```

## Results

From `python -m cinema_booking --repeat 200` on my machine (50 customers, 20 seats, 70% of payments
succeed, seeds 0–199):

```
mode=threads: double booking in 0 of 200 runs
mode=asyncio: double booking in 0 of 200 runs
mode=unsafe: double booking in 23 of 200 runs
```

An example failing run (`--mode unsafe --seed 1`):

```
mode=unsafe: 21 tickets sold for 20 seats, 21 customers served in 0.016s
double-booked seats: {5: [12, 13]}
```

The 23 is one sample. Ten more batches of 200 gave between 14 and 37 double bookings (263 of 2,000
runs, 13%), and none in the two fixed versions.

How often the unsafe version fails depends on the OS scheduler, the Python version and the
machine. That is what makes races dangerous: the code passes most runs. A specific seed
does **not** reproduce a failure, because thread interleaving is not seeded.

## Tests

The tests check invariants rather than exact outcomes, because thread scheduling is
non-deterministic:

- **The race, forced deterministically.** A `threading.Barrier` is injected between the
  check and the act of the unsafe version, so both threads pass the check before either acts.
  The test asserts that the seat is sold twice.
- **Atomicity under contention.** 32 threads released at the same instant race for one seat
  in the locked version; exactly one wins. The `asyncio` version gets the same test with
  20 coroutines.
- **Simulation invariants.** For 10 seeds per safe mode: no seat sold twice, sales ≤ seats,
  and every sale belongs to a distinct customer. With certain payment, all seats sell out.
- **Hold expiry.** Uses a fake clock: an expired hold frees the seat, and the old holder's
  late `confirm` is rejected.

CI runs ruff and pytest on Python 3.11–3.13. It also runs 20 simulations per safe mode and
fails on any double booking.

## Layout

```
src/cinema_booking/
  booking.py      the three inventories (unsafe, threading.Lock, asyncio.Lock)
  simulation.py   seeded customers; run_threads / run_asyncio
  cli.py          python -m cinema_booking
tests/            race, atomicity, invariant and expiry tests
```

## License

MIT. See [LICENSE](LICENSE).
