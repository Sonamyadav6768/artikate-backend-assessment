# Artikate Studio — Backend Developer Assessment

A Django project answering all four required sections of the assessment.
Everything runs locally in under 5 minutes against SQLite — no external
services are required to run the test suite (`fakeredis` stands in for Redis).

| Section | Topic | Where |
|---|---|---|
| 1 | Diagnose a broken system (N+1) | `orders/`, [`INCIDENT_LOG.md`](INCIDENT_LOG.md) |
| 2 | Rate-limited async job queue | `emailqueue/`, [`DESIGN.md`](DESIGN.md) |
| 3 | Multi-tenant data isolation | `tenancy/` |
| 4 | Written architecture review | [`ANSWERS.md`](ANSWERS.md) |
| 5 | *(optional)* screen recording | see below |

Per-section written reasoning lives in [`ANSWERS.md`](ANSWERS.md).

## Setup (≈2 minutes)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
```

## Run the test suite (all sections)

```bash
python manage.py test
```

Expected: **14 tests, OK**. The suite needs no Redis, Celery worker, or broker.

## Section 1 — see the N+1 fix with your own eyes

Print the before/after query counts:

```bash
python manage.py seed_orders --orders 250
```

Sample output:

```
  SLOW (N+1) view :   751 queries
  FAST (fixed) view:    1 queries
  Reduction: 751 -> 1
```

For the visual django-silk profiler evidence:

```bash
python manage.py runserver
```

Then hit both endpoints and open the profiler:

- Broken:  http://127.0.0.1:8000/api/orders/summary-slow/
- Fixed:   http://127.0.0.1:8000/api/orders/summary/
- Profiler: http://127.0.0.1:8000/silk/  (compare the query counts per request)

> **Note:** the primary, machine-independent evidence is the `seed_orders`
> output above (it uses Django's own query counter). The `django-silk`
> middleware is integrated and records every request, but its **dashboard UI**
> currently raises a template error under **Python 3.14** (an upstream silk vs.
> CPython 3.14 incompatibility, unrelated to this project's code). On Python
> 3.11–3.13 the `/silk/` dashboard renders normally. The API endpoints
> themselves work on all versions.

## Section 2 — run the real queue (needs Redis + Celery)

The test suite proves the behaviour without Redis. To watch it live:

```bash
# terminal 1: a real Redis
redis-server
# terminal 2: the worker (acks_late so nothing is lost on crash)
celery -A config worker -l info --concurrency=4
# terminal 3: enqueue a burst
python manage.py shell -c "from emailqueue.tasks import send_email_task; [send_email_task.delay(f'u{i}@ex.com','Order') for i in range(500)]"
```

The rate limiter caps delivery at 200/min regardless of burst size.

## Section 5 (optional) — screen recording

Not included. If recorded, the Loom link would go here.

## Layout

```
config/       Django project + Celery app (config/celery.py)
orders/       Section 1: buggy vs fixed /api/orders/summary/ + query-count tests
emailqueue/   Section 2: Celery task, Redis token-bucket limiter, dead-letter
tenancy/      Section 3: auto-scoping Manager + middleware + isolation tests
```
