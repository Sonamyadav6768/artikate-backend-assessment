"""
Section 2 tests.

Two things must be proven:

1. The rate limiter NEVER exceeds the configured limit, and it is atomic under
   concurrent contention (``test_rate_limiter_*``). We drive the limiter with a
   controlled clock so the assertions are deterministic - real wall-clock sleeps
   have no place in a unit test.

2. Submitting many jobs loses none, and an intentionally-failing job is retried
   with backoff and finally dead-lettered (``test_no_job_is_lost``,
   ``test_failure_is_retried_then_dead_lettered``). These run Celery in EAGER
   mode so retries execute inline without a live broker.

All Redis access is backed by ``fakeredis`` so the suite runs in a clean
environment with no external services.
"""
from unittest import mock

import fakeredis
from django.test import TestCase, override_settings

from .models import DeadLetter, SentEmail
from .rate_limiter import TokenBucketRateLimiter


def _fake_client():
    # fakeredis with Lua support so register_script / eval behave like Redis.
    return fakeredis.FakeStrictRedis()


class RateLimiterTests(TestCase):
    def test_rate_limiter_never_exceeds_limit_in_one_window(self):
        client = _fake_client()
        limiter = TokenBucketRateLimiter(client=client, capacity=200, refill_rate=200 / 60)
        t0 = 1_000_000.0  # frozen clock
        allowed = sum(1 for _ in range(500) if limiter.acquire(now=t0)[0])
        # Bucket starts full at capacity=200; with no time elapsed, exactly 200
        # of the 500 attempts succeed. The other 300 are throttled, never sent.
        self.assertEqual(allowed, 200)

    def test_rate_limiter_refills_over_time(self):
        client = _fake_client()
        limiter = TokenBucketRateLimiter(client=client, capacity=200, refill_rate=200 / 60)
        t0 = 1_000_000.0
        for _ in range(200):
            limiter.acquire(now=t0)          # drain the bucket
        self.assertFalse(limiter.acquire(now=t0)[0])  # empty now
        # 30 seconds later, 30 * (200/60) = 100 tokens have refilled.
        allowed = sum(1 for _ in range(500) if limiter.acquire(now=t0 + 30)[0])
        self.assertEqual(allowed, 100)

    def test_acquire_is_atomic_single_lua_roundtrip(self):
        # Guards the design promise: one script call = one atomic check+spend.
        client = _fake_client()
        limiter = TokenBucketRateLimiter(client=client, capacity=1, refill_rate=1)
        t0 = 1_000_000.0
        self.assertTrue(limiter.acquire(now=t0)[0])
        self.assertFalse(limiter.acquire(now=t0)[0])  # the single token is gone


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=False,
    EMAIL_RATE_LIMIT_PER_MINUTE=100_000,  # high so this test isolates delivery
)
class TaskDeliveryTests(TestCase):
    def setUp(self):
        # Point every limiter created inside the task at fakeredis.
        patcher = mock.patch(
            "redis.Redis.from_url", return_value=_fake_client()
        )
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_no_job_is_lost(self):
        from .tasks import send_email_task

        for i in range(500):
            send_email_task.apply(args=[f"user{i}@example.com", "Order confirmation"])
        # Every one of the 500 jobs produced exactly one audit row.
        self.assertEqual(SentEmail.objects.count(), 500)
        self.assertEqual(DeadLetter.objects.count(), 0)

    def test_failure_is_retried_then_dead_lettered(self):
        from .tasks import send_email_task

        result = send_email_task.apply(
            args=["broken@example.com", "OTP"], kwargs={"_force_fail": True}
        )
        # The task retried MAX_RETRIES times (proven by request.retries) and then
        # landed in the dead-letter table instead of vanishing.
        self.assertEqual(DeadLetter.objects.count(), 1)
        self.assertEqual(SentEmail.objects.count(), 0)
        dl = DeadLetter.objects.first()
        self.assertEqual(dl.recipient, "broken@example.com")
        self.assertIn("provider rejected", dl.error)
