# DESIGN.md — Section 2: Rate-Limited Async Job Queue

## Problem

Send transactional email (order confirmations, OTP, alerts) through a provider
capped at **200 emails/minute**, while the platform produces bursts of **2,000
requests in <10 s** during flash sales. Requirements: respect the limit, retry
on failure, and **lose no job if a worker is SIGKILL'd mid-run**.

## Architecture choice: Celery + Redis

I evaluated three options.

| Option | Pros | Cons | Verdict |
|---|---|---|---|
| **Celery + Redis** | Mature retry/backoff, `acks_late` redelivery, huge ecosystem, Redis already needed for the rate limiter | Extra moving parts (broker + worker); at-least-once → tasks must be idempotent | **Chosen** |
| **Django-Q** | Simple, Django-native, DB broker option | Smaller community, weaker backoff/dead-letter story, DB-as-broker adds write load | Rejected |
| **Custom (Redis list + worker loop)** | Full control, minimal deps | I'd be re-implementing acks, visibility timeout, retries, and scheduling — exactly the parts that are easy to get subtly wrong around crashes | Rejected — over-engineering |

**Why Celery + Redis:** the hard requirement is *no job loss on crash*. Celery
already solves this with `task_acks_late` + `task_reject_on_worker_lost`, and I
need Redis anyway for the atomic rate limiter, so it adds no new infrastructure.
The main trade-off I accept: Redis-broker delivery is **at-least-once**, so a
redelivered task can send a duplicate email. In production I'd dedupe on an
idempotency key (e.g. `order_id + template`) stored in Redis with a TTL.

## Rate limiter: Redis token bucket (Option A), Lua-atomic

Implemented in `emailqueue/rate_limiter.py`.

**1. Why token bucket over the others.** The workload is *bursty but
average-bounded*: 2,000 in 10 s, but only 200/min may leave. A **token bucket**
enforces the average rate while absorbing a bounded burst (drain a capped
bucket), and it refills smoothly so throughput recovers continuously. A
**fixed-window** (`INCR`+`EXPIRE`) allows a 2× spike across the window boundary
(200 at 0:59 and 200 at 1:00 = 400 in two seconds) — unacceptable against a hard
provider cap. A **sliding-window** (sorted set + `ZREMRANGEBYSCORE`) is exact but
stores one member per request and is O(log N) per call; token bucket is O(1) on
two integer fields (`tokens`, `ts`). We don't need per-request audit precision,
so the cheaper structure wins.

**2. How atomicity is guaranteed — Lua script.** Refill-then-consume is a
read-modify-write: read current tokens + timestamp, add `elapsed × rate`, and
decrement only if ≥1 remains. If two workers interleave, both could read "1
left" and both spend it → limit exceeded. I run the whole sequence as a single
**`EVAL` Lua script**. Redis executes a script to completion with no other
command interleaved, so check-and-decrement is atomic. `MULTI/EXEC` is
insufficient here because the decrement is *conditional on a value read inside
the transaction*, and you cannot branch on a read result within `MULTI/EXEC`.

**3. Redis failure → fail OPEN or CLOSED?** This limiter **fails closed**. If
Redis is unreachable, `acquire()` raises and the Celery task retries later rather
than sending unmetered. For a provider that rate-limits and bills us, briefly
delaying email is far safer than a flood that gets us throttled or blocked. The
trade-off: a Redis outage stalls all email until Redis returns — acceptable for
transactional mail, and mitigable with a Redis replica/Sentinel.

## Retry & dead-letter

`emailqueue/tasks.py`:

- **Rate-limit miss:** `self.retry(countdown=retry_after)` using the limiter's
  own computed wait. The job goes back on the broker — never dropped, and
  **no `time.sleep`** blocks the worker (that would pin a worker process idle and
  starve the pool).
- **Provider error:** exponential backoff `2 × 2^retries` seconds (2, 4, 8, 16,
  32) plus jitter to avoid a thundering herd of synchronized retries.
- **Exhausted retries:** the job is written to the `DeadLetter` table with its
  payload and last error, so an operator can inspect and replay it instead of it
  vanishing.

## SIGKILL: what happens to in-flight tasks?

`SIGKILL` cannot be caught — no cleanup runs. The safety comes from broker
acknowledgement timing, configured in `config/settings.py`:

- `task_acks_late = True` — the worker acks a message **only after the task
  returns**. If it's killed mid-send, the message was never acked, so Redis's
  visibility timeout expires and the broker **redelivers** it to another worker.
  (Default `acks_early` would ack on receipt → the task would be lost on crash.)
- `task_reject_on_worker_lost = True` — explicitly re-queues a task whose worker
  died, rather than marking it failed.
- `worker_prefetch_multiplier = 1` — a worker holds at most one unacked task, so
  a crash can lose/redeliver at most one message, not a prefetched batch.

**Consequence — at-least-once delivery:** the killed task *may* have already
called the provider before dying, so redelivery can send a duplicate. That's the
deliberate trade-off of "never lose a job": I favour a possible duplicate over a
lost OTP. Production hardening = idempotency key checked before send.
