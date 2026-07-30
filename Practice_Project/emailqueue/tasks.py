"""
Section 2 - Celery task for sending transactional emails under a rate limit.

Flow per task:
  1. Try to take a token from the Redis token-bucket limiter.
  2. If the bucket is empty, ``retry`` after the limiter's own ``retry_after``
     (countdown). The job goes BACK on the broker - it is NOT lost and no
     ``time.sleep`` blocks the worker.
  3. Call the provider. On a transient provider error, retry with EXPONENTIAL
     BACKOFF. After ``max_retries`` the task lands in the dead-letter table.

Durability against a crash mid-run is handled by Celery config, not code:
``task_acks_late=True`` + ``task_reject_on_worker_lost=True`` mean the broker
only drops the message once the task RETURNS. If the worker is SIGKILL'd while
sending, the un-acked message is redelivered to another worker. See ANSWERS.md.
"""
import random

from celery import shared_task
from celery.utils.log import get_task_logger

from .models import DeadLetter, SentEmail
from .rate_limiter import TokenBucketRateLimiter

logger = get_task_logger(__name__)

# Retry tuning. base 2s, doubling, capped, with jitter to avoid thundering herd.
MAX_RETRIES = 5
RETRY_BACKOFF_BASE = 2


class ProviderError(Exception):
    """Transient failure from the email provider (5xx, timeout)."""


def _fake_send_via_provider(recipient, subject, fail=False):
    """Stand-in for the third-party email API call."""
    if fail:
        raise ProviderError(f"provider rejected message to {recipient}")
    return True


@shared_task(
    bind=True,
    max_retries=MAX_RETRIES,
    acks_late=True,
    reject_on_worker_lost=True,
)
def send_email_task(self, recipient, subject, payload=None, _force_fail=False):
    payload = payload or {}
    limiter = TokenBucketRateLimiter()

    # --- 1. Rate limit gate ------------------------------------------------
    try:
        allowed, _remaining, retry_after = limiter.acquire(tokens=1)
    except Exception as exc:  # Redis down -> fail closed, retry later.
        logger.warning("rate limiter unavailable, retrying: %s", exc)
        raise self.retry(exc=exc, countdown=5)

    if not allowed:
        # Bucket empty: put the job back with the limiter's own wait time.
        countdown = max(1, int(retry_after) + 1)
        logger.info("rate limited, retrying %s in %ss", recipient, countdown)
        raise self.retry(countdown=countdown)

    # --- 2. Send -----------------------------------------------------------
    try:
        _fake_send_via_provider(recipient, subject, fail=_force_fail)
    except ProviderError as exc:
        # Exponential backoff: 2, 4, 8, 16, 32 (+ jitter).
        countdown = RETRY_BACKOFF_BASE * (2 ** self.request.retries)
        countdown += random.uniform(0, 1)
        if self.request.retries >= self.max_retries:
            # --- 3. Dead-letter: exhausted retries -> persist, don't drop. --
            DeadLetter.objects.create(
                recipient=recipient,
                subject=subject,
                payload=payload,
                error=str(exc),
            )
            logger.error("dead-lettered %s after %s retries", recipient, self.request.retries)
            return {"status": "dead-letter", "recipient": recipient}
        raise self.retry(exc=exc, countdown=countdown)

    SentEmail.objects.create(recipient=recipient, subject=subject)
    return {"status": "sent", "recipient": recipient}
