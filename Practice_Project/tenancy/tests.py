"""
Section 3 tests: prove the NEGATIVE - that isolation cannot be bypassed.

The important assertions are the ones showing tenant A CANNOT see tenant B's
rows, and that a naive ``.objects.all()`` does not escape scoping.
"""
from django.test import TestCase

from .context import clear_current_tenant, set_current_tenant
from .models import Order, Tenant


class TenantIsolationTests(TestCase):
    def setUp(self):
        self.a = Tenant.objects.create(name="Tenant A", subdomain="a")
        self.b = Tenant.objects.create(name="Tenant B", subdomain="b")
        # Seed rows for both tenants via the unscoped manager.
        Order.all_objects.create(tenant=self.a, reference="A-1", amount=10)
        Order.all_objects.create(tenant=self.a, reference="A-2", amount=20)
        Order.all_objects.create(tenant=self.b, reference="B-1", amount=99)
        self.addCleanup(clear_current_tenant)

    def test_all_returns_only_current_tenant(self):
        set_current_tenant(self.a)
        refs = set(Order.objects.all().values_list("reference", flat=True))
        self.assertEqual(refs, {"A-1", "A-2"})  # B-1 must NOT appear

    def test_tenant_a_cannot_get_tenant_b_row_by_pk(self):
        b_row = Order.all_objects.get(reference="B-1")
        set_current_tenant(self.a)
        # Even a direct primary-key .get() is scoped -> DoesNotExist, not a leak.
        with self.assertRaises(Order.DoesNotExist):
            Order.objects.get(pk=b_row.pk)

    def test_filter_cannot_widen_scope(self):
        set_current_tenant(self.a)
        # Trying to explicitly ask for tenant B still returns nothing, because
        # the manager AND-s its tenant filter with the caller's.
        self.assertEqual(
            Order.objects.filter(tenant=self.b).count(), 0
        )

    def test_no_tenant_bound_fails_closed(self):
        clear_current_tenant()
        # Unbound context => empty, never "all rows".
        self.assertEqual(Order.objects.count(), 0)

    def test_switching_tenant_switches_visibility(self):
        set_current_tenant(self.b)
        refs = set(Order.objects.values_list("reference", flat=True))
        self.assertEqual(refs, {"B-1"})

    def test_unscoped_is_the_only_escape_hatch(self):
        set_current_tenant(self.a)
        # Explicit, greppable bypass returns everything on purpose.
        self.assertEqual(Order.objects.unscoped().count(), 3)
