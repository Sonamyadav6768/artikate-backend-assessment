"""
Section 3 - automatic tenant scoping at the ORM layer.

The scoping lives in ``get_queryset`` on a custom Manager, backed by a custom
QuerySet. Because Django routes *every* default query - ``.all()``,
``.filter()``, ``.get()``, related lookups on the default manager - through
``get_queryset``, a developer physically cannot issue an unscoped query through
``Order.objects`` without going out of their way. That is the design goal: the
filter is not something anyone has to remember to add.
"""
from django.db import models

from .context import get_current_tenant


class TenantQuerySet(models.QuerySet):
    def unscoped(self):
        """Explicit, greppable escape hatch for admin/superuser/cross-tenant
        jobs. Returning to the base manager's queryset with NO tenant filter.
        Naming it loudly means an auditor can grep for `.unscoped(` to find
        every place isolation is deliberately bypassed."""
        return self.__class__(self.model, using=self._db)


class TenantManager(models.Manager):
    """Manager whose default queryset is always filtered to the current tenant.

    If no tenant is bound (e.g. a management command that forgot to set one),
    we FAIL CLOSED: return an empty queryset rather than leaking every tenant's
    rows. A silent full-table result is the exact accident this class exists to
    prevent.
    """

    def get_queryset(self):
        qs = TenantQuerySet(self.model, using=self._db)
        tenant = get_current_tenant()
        if tenant is None:
            return qs.none()
        return qs.filter(tenant=tenant)

    def unscoped(self):
        """Bypass scoping deliberately. Not chained off the scoped queryset so
        it truly returns everything."""
        return TenantQuerySet(self.model, using=self._db)
