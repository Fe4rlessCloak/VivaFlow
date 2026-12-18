# Hybrid ripple recalculation engine

Status: accepted

Each Lane recalculates downstream Estimated Starts with one deterministic, parameter-configured engine: students who have not checked in keep their booked start as a floor, scheduled breaks absorb small drift, checked-in students may be pulled forward when the lane is free, a live break blocks new starts until it ends, and a first no-show is re-queued three positions back once before becoming terminal. This balances predictability (nobody is promised earlier than booked unless already present) with live overrun absorption, without maintaining three separate policy engines. Explored interactively on branch `prototype/ripple-policy` (`prototype/ripple-policy.html`, commit 22f9d4a).

## Considered Options

- **Strict FIFO shift** — every overrun shifts all downstream slots by the same amount; early finishes pull everyone earlier. Simpler, but penalises punctual students later in the day and ignores booked-time certainty.
- **Fixed slots with buffer absorption** — booked time is always a hard floor with periodic buffers. Predictable, but never uses free time when a present student is waiting and has no answer for no-shows.
- **Hybrid (chosen)** — fixed floor for not-yet-present students, buffer absorption, pull-forward only for checked-in students, and one bounded re-queue for a first no-show.
