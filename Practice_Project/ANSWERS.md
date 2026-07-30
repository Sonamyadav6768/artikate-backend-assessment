# ANSWERS.md — Written Reasoning per Section

---

## Section 1 — Diagnose a Broken System

Full narrative in [`INCIDENT_LOG.md`](INCIDENT_LOG.md). Summary:

- **Root cause category: N+1 query (ORM lazy-loading).** Latency scaled linearly
  with a user's order count — the N+1 fingerprint, not a fixed-cost missing index.
- The regression entered via new serializer/model fields (`customer_name`,
  computed `total`) that lazily walk `order.customer` and `order.items` once per
  row, even though the view itself was untouched.
- **Fix:** `select_related("customer")` (JOIN instead of per-row lookup) +
  `annotate(Sum(...), Count(...))` (DB-side aggregate instead of a per-order
  Python loop). Query count goes from `1 + 3N` to a constant `1`.
- **Evidence:** `seed_orders --orders 250` → **751 → 1 queries**; django-silk at
  `/silk/`; tests assert the fast view's query count is independent of N.

---

## Section 2 — Rate-Limited Async Job Queue

Full design in [`DESIGN.md`](DESIGN.md). Key written answer — **SIGKILL of a
Celery worker mid-run:**

`SIGKILL` can't be trapped, so no in-process cleanup happens. Durability is
handled at the broker-ack layer, not in code: `task_acks_late=True` means the
message is acknowledged only *after* the task returns, so a task killed mid-send
is never acked and Redis redelivers it once the visibility timeout lapses.
`task_reject_on_worker_lost=True` re-queues a task whose worker vanished, and
`worker_prefetch_multiplier=1` caps exposure to one unacked message per worker.
The accepted trade-off is at-least-once delivery (a possible duplicate send),
which I prefer over losing an OTP; production would add an idempotency key.

---

## Section 3 — Multi-Tenant Data Isolation

**Written answer — failure modes of thread-local tenant scoping in async Django,
and the fix:**

A `threading.local` binds the tenant to an OS thread. Under Django's classic
sync model that's fine — one request occupies one thread start to finish. Under
**async views** it breaks, for two reasons:

1. **Many coroutines share one thread.** `asyncio` multiplexes thousands of
   coroutines onto a single event-loop thread. A thread-local is one slot per
   thread, so tenant A's request and tenant B's request — both running on the
   event-loop thread — read and write the *same* slot. At an `await` point the
   loop suspends A and resumes B; whatever B set is now what A sees when it
   resumes. That is a silent **cross-tenant data leak** — the exact catastrophe
   this system exists to prevent.

2. **`sync_to_async` thread-pool hopping.** Async views run blocking ORM calls in
   a thread pool via `sync_to_async`. The tenant set on the request's thread is
   *not* present on the pool thread that actually runs the query, so scoping
   silently falls back to "no tenant" — which, because I fail closed, yields
   empty results (a correctness bug) rather than a leak, but still wrong.

**The fix — `contextvars.ContextVar` (already used in `tenancy/context.py`).**
A `ContextVar` is bound to the logical execution *context*, not the thread. Each
`asyncio` task gets its own copy of the context, so two coroutines on the same
event-loop thread have independent tenant values and cannot clobber each other.
`asgiref.sync.sync_to_async` (Django's own bridge) explicitly *copies the current
context into the pool thread*, so the tenant survives the hop into the ORM
thread. That's why the implementation uses `ContextVar` from the start: it is
correct under sync threads *and* async tasks, whereas `threading.local` is only
correct under the former. The middleware still resets the var in a `finally`-style
cleanup so context never leaks to the next request served by a reused worker.

**Why the Manager can't be bypassed:** scoping lives in `TenantManager.get_queryset`,
which Django routes *every* default-manager query through — `.all()`, `.filter()`,
`.get()`, related lookups. There is no unscoped code path unless a developer types
the loud, greppable `.unscoped()` / `all_objects` escape hatch. With no tenant
bound, the manager returns `.none()` (fail closed), never the full table. Tests in
`tenancy/tests.py` prove the negative: tenant A gets `DoesNotExist` fetching B's
row by PK, and `.filter(tenant=B)` under A's context returns zero rows.

---

## Section 4 — Written Architecture Review

*(Answering Question A and Question C.)*

### Question A — Django Admin slow at 500,000+ rows (PK already indexed)

Three root causes beyond the PK index, each with the exact mechanism I'd change:

**1. `SELECT COUNT(*)` for the paginator on every changelist load.** Django's
default `Paginator` runs a full `COUNT(*)` to render "Page 1 of N". On 500k+ rows
that count is a full scan/expensive index scan on every page view. Fix: set a
custom paginator via `ModelAdmin.paginator` / `show_full_count = False`, or
subclass `Paginator` to return an approximate count from
`pg_class.reltuples` (Postgres). This removes the per-request full count.

**2. N+1 on the changelist from `list_display` following relations.** Any
`list_display` entry that walks a ForeignKey (e.g. `order.customer`) fires one
query per row → 100 queries for a 100-row page. Fix: add
`list_select_related = ("customer",)` on the `ModelAdmin` so the FK is JOINed,
and for reverse/M2M use `get_queryset()` with `prefetch_related`. (Done in
`orders/admin.py`.)

**3. Unindexed `list_filter` / `search_fields` / default ordering.** A
`list_filter` on a non-indexed column or a `search_fields` `LIKE '%term%'` forces
a sequential scan on 500k rows; a default `ordering` on an unindexed column makes
every page sort the whole table. Fix: add `db_index=True` (or a composite
`Meta.indexes`) on the filtered/ordered columns, restrict `list_filter` to
indexed low-cardinality fields, and prefer `search_fields` prefixes (`^field`) so
the index is usable. Also cap `list_per_page` so each page renders fewer rows.

### Question C — File Upload Security (Django app layer only)

Five distinct attack vectors and their Django-layer mitigations:

**1. Malicious executable / disguised file type.** A user uploads `shell.php`
renamed `photo.jpg`, or a real polyglot. Mitigation: validate the *actual*
content, not the extension — inspect magic bytes (`python-magic` on
`file.read(2048)`) in a custom form/serializer `validate_<field>`, allowlist
content types, and store uploads with a server-generated random filename so the
original name is never used on disk.

**2. Path traversal via the filename.** An `upload.name` of `../../settings.py`
can escape the media dir. Mitigation: never trust `upload.name` — Django's
`Storage.get_valid_name`/`get_available_name` sanitises it, but I'd go further and
generate the stored name myself (`uuid4()`), keeping the original only as a DB
label. Set a controlled `upload_to` callable on the `FileField`.

**3. Denial of service by huge / zip-bomb uploads.** A multi-GB file exhausts
disk/memory. Mitigation: enforce `DATA_UPLOAD_MAX_MEMORY_SIZE` and
`FILE_UPLOAD_MAX_MEMORY_SIZE`, plus an explicit size check in the form
(`if file.size > MAX: raise ValidationError`). For images, cap dimensions before
processing to stop decompression bombs (`Pillow` `Image.MAX_IMAGE_PIXELS`).

**4. Stored XSS / HTML served from the upload domain.** An uploaded `.svg` or
`.html` with `<script>` executes in the user's browser when served. Mitigation:
serve user files with `Content-Disposition: attachment` and a fixed
`Content-Type` (not user-supplied) via a Django view, set
`X-Content-Type-Options: nosniff`, and strip/blocklist SVG/HTML types. Serve
media from a **separate domain/`MEDIA_URL` host** so any executed script can't
touch app-session cookies.

**5. Overwriting existing files / IDOR on stored files.** A predictable path lets
a user overwrite another's file or fetch it by guessing the URL. Mitigation: use
random unguessable storage keys (`uuid4`), and gate downloads through a Django
view that checks `request.user`/tenant ownership before streaming
(`FileResponse`), rather than exposing `MEDIA_ROOT` directly. Combined with the
Section 3 tenant scoping, this enforces per-tenant file isolation at the ORM
layer too.
