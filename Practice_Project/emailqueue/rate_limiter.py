"""
Section 2 - Redis token-bucket rate limiter (Option A).

We chose the TOKEN BUCKET over sliding-window / fixed-window because:

  * It enforces an average rate (200/min) *and* naturally tolerates the short
    burst the brief describes (2,000 requests in 10s) by draining a capped
    bucket, instead of hard-rejecting everything past a window edge.
  * Fixed-window (INCR + EXPIRE) allows a 2x burst across the window boundary
    (200 at 0:59 + 200 at 1:00). Token bucket does not.
  * Sliding-window (sorted set + ZREMRANGEBYSCORE) is exact but stores one
    member per request and costs O(log N) per call; token bucket is O(1) with
    two integer fields.

ATOMICITY: refill + consume must be a single atomic step, otherwise two workers
can both read "1 token left" and both spend it. We do it with a **Lua script**
(`redis.eval`). Redis runs a Lua script to completion with no interleaving from
other clients, so the check-and-decrement is atomic. MULTI/EXEC alone is not
enough here because the refill amount depends on values we must READ first, and
you cannot branch on a read result inside a transaction.

REDIS FAILURE MODE: this limiter FAILS CLOSED. If Redis is unreachable the
`acquire()` call raises and the caller (the Celery task) retries later rather
than blasting the provider past its limit. For a transactional-email provider
that bills/– and rate-limits – you, protecting the limit is safer than failing
open. This is a deliberate trade-off documented in DESIGN.md.
"""
import time

import redis
from django.conf import settings

# KEYS[1] = bucket key
# ARGV[1] = capacity (max tokens)
# ARGV[2] = refill_rate (tokens per second)
# ARGV[3] = now (unix seconds, float)
# ARGV[4] = requested tokens
# Returns {allowed(1/0), tokens_remaining, retry_after_seconds}
_TOKEN_BUCKET_LUA = """
local capacity    = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local now         = tonumber(ARGV[3])
local requested   = tonumber(ARGV[4])

local data = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts     = tonumber(data[2])

if tokens == nil then
    tokens = capacity
    ts = now
end

-- Refill based on elapsed time, capped at capacity.
local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * refill_rate)

local allowed = 0
local retry_after = 0
if tokens >= requested then
    tokens = tokens - requested
    allowed = 1
else
    local deficit = requested - tokens
    retry_after = deficit / refill_rate
end

redis.call('HMSET', KEYS[1], 'tokens', tokens, 'ts', now)
-- Expire idle buckets so keys don't accumulate; 2x the fill time is plenty.
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / refill_rate) * 2)

return {allowed, tokens, retry_after}
"""


class TokenBucketRateLimiter:
    def __init__(self, client=None, key="rl:email", capacity=None, refill_rate=None):
        self.client = client or redis.Redis.from_url(settings.REDIS_URL)
        self.key = key
        per_minute = capacity or settings.EMAIL_RATE_LIMIT_PER_MINUTE
        # capacity == burst allowance == the per-minute limit; refills smoothly.
        self.capacity = per_minute
        self.refill_rate = refill_rate if refill_rate is not None else per_minute / 60.0
        self._script = self.client.register_script(_TOKEN_BUCKET_LUA)

    def acquire(self, tokens=1, now=None):
        """Atomically try to take ``tokens`` from the bucket.

        Returns (allowed: bool, remaining: float, retry_after: float).
        Raises redis.RedisError if Redis is down (fail closed - caller retries).
        """
        now = time.time() if now is None else now
        allowed, remaining, retry_after = self._script(
            keys=[self.key],
            args=[self.capacity, self.refill_rate, now, tokens],
        )
        return bool(allowed), float(remaining), float(retry_after)
