"""
Current-tenant storage.

We use ``contextvars.ContextVar`` rather than ``threading.local``. A ContextVar
is correct under BOTH the classic sync/thread model AND async views: each
``asyncio`` task gets its own copy of the context, so two coroutines handling
two tenants on the SAME thread cannot clobber each other's tenant. A plain
thread-local would leak across awaits because many coroutines share one thread.
See ANSWERS.md Section 3 for the full async failure-mode discussion.
"""
from contextvars import ContextVar

_current_tenant: ContextVar = ContextVar("current_tenant", default=None)


def set_current_tenant(tenant):
    """Bind the tenant for the current context. Returns a token for reset."""
    return _current_tenant.set(tenant)


def get_current_tenant():
    return _current_tenant.get()


def reset_current_tenant(token):
    """Restore the previous value (used by middleware in a finally block)."""
    _current_tenant.reset(token)


def clear_current_tenant():
    _current_tenant.set(None)
