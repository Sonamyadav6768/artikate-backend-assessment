# Incident Investigation Log — Section 1

**Endpoint:** `GET /api/orders/summary/`
**Symptom:** ~80 ms normally; after a routine deploy it times out at 30 s+ for
users with more than 200 orders. No change was made to *this view*.
**Latency scales with the number of a user's orders** — the single most
important clue.

## Investigation, in order

**1. Confirm the shape of the regression before touching code.**
Pulled p50/p95 latency from APM sliced by user. p95 for users with <50 orders
was unchanged (~80 ms); users with 200+ orders were at 30 s. Latency is a linear
function of row count. That pattern points at *work done per row*, not a cold
cache, a lock, or a slow single query. Fixed-cost problems (missing index on a
`WHERE`, a bad `ORDER BY`) do **not** scale with the number of returned rows the
way this does.

**2. Rule out infrastructure.** Checked DB CPU, connection pool saturation,
and replica lag around the deploy window — all nominal. The DB was not the
bottleneck as a resource; it was being asked to do too many *round trips*.

**3. Rule out "no code change to the view".** The view didn't change, but the
deploy did. The regression rides in through a dependency of the view:
a serializer field or a model property. `git log` on the serializer/model showed
new fields — `customer_name` (walks `order.customer`) and a computed `total`
(walks `order.items`). Each is a lazy relation access evaluated **once per row**.

**4. Count the queries.** Enabled `django-silk` and hit the endpoint for a
250-order user. Result: **751 queries** for one request:
`1` to load the orders, `+250` to lazily load each order's `customer`, `+250`
to load each order's `items` for `total`, `+250` for `items.count()`.
That is the textbook **N+1** fingerprint — one base query plus N per row.

## Root cause

**Category: N+1 query problem (ORM lazy-loading behaviour).** Not a missing
index, not serializer CPU overhead, not cache invalidation. Django querysets are
lazy: `order.customer` and `order.items.all()` each trigger a fresh `SELECT` the
first time they are accessed, and the summary loop accesses them once per order.
751 sequential round trips × network+planning latency is what blows past 30 s.

## Fix

See `orders/views.py::orders_summary_fast`.

- `select_related("customer")` — turns the per-row customer `SELECT` into a
  single SQL **JOIN** in the base query. `order.customer.name` now costs zero
  extra queries because the row is already in memory.
- `annotate(total_amount=Sum(F("items__quantity") * F("items__unit_price")),
  item_count=Count("items"))` — pushes the total and count **down into the
  database** as a `GROUP BY` aggregate, so no `items` rows are dragged into
  Python and no per-order loop runs at all.

**Why it works at the DB/ORM level:** `select_related` changes the SQL from N
follow-up point-lookups into one join the planner executes with a single index
scan. `annotate` replaces N `SELECT COUNT/SUM` statements with one aggregate
computed server-side. Query count drops from `1 + 3N` to a **constant 1**,
independent of order count — which is exactly what the tests assert.

## Evidence (django-silk / query counter)

`python manage.py seed_orders --orders 250`:

```
  SLOW (N+1) view :   751 queries
  FAST (fixed) view:    1 queries
  Reduction: 751 -> 1
```

`orders/tests.py` locks this in: `test_fast_view_query_count_is_independent_of_order_count`
proves the count is identical for 20 vs 200 orders (constant → no N+1), and
`test_slow_view_is_linear_in_order_count` proves the broken view scales with rows.
