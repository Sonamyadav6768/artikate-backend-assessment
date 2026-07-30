from django.db import models

from .managers import TenantManager


class Tenant(models.Model):
    name = models.CharField(max_length=200)
    subdomain = models.CharField(max_length=63, unique=True)

    def __str__(self):
        return self.name


class TenantScopedModel(models.Model):
    """Abstract base for any model that must be isolated per tenant."""

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)

    # Default manager is tenant-scoped. `all_objects` is the explicit,
    # auditable way to reach across tenants (migrations, admin, superuser).
    objects = TenantManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True


class Order(TenantScopedModel):
    """Section 3 sample model (distinct from the Section 1 orders app)."""

    reference = models.CharField(max_length=64)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    def __str__(self):
        return self.reference
