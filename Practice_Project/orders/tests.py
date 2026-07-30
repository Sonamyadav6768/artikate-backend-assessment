"""
Section 1 tests: prove the fix collapses the N+1.

We assert on the NUMBER OF QUERIES, which is the objective evidence that the
regression is gone - independent of wall-clock timing. django-silk gives the
same numbers visually in the browser; these tests make it CI-checkable.
"""
from decimal import Decimal

from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse

from .models import Customer, Order, OrderItem


def _seed(num_orders=200, items_per_order=3):
    customer = Customer.objects.create(name="Big Spender")
    for _ in range(num_orders):
        order = Order.objects.create(customer=customer)
        OrderItem.objects.bulk_create(
            OrderItem(
                order=order,
                product_name=f"P{i}",
                quantity=i + 1,
                unit_price=Decimal("9.99"),
            )
            for i in range(items_per_order)
        )
    return customer


class OrdersSummaryQueryCountTests(TestCase):
    def test_slow_view_is_linear_in_order_count(self):
        _seed(num_orders=50)
        url = reverse("orders-summary-slow")
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        # N+1: at least 1 query per order, so far more than a handful.
        self.assertGreater(len(ctx.captured_queries), 50)

    def _count_orders_queries(self, ctx):
        # Ignore queries against unrelated infra (silk profiler, sessions);
        # count only the ones that actually hit the orders tables.
        return [
            q for q in ctx.captured_queries
            if "orders_order" in q["sql"] or "orders_customer" in q["sql"]
        ]

    def test_fast_view_query_count_is_independent_of_order_count(self):
        # The N+1 signature is that query count scales with rows. The fix makes
        # it CONSTANT: same number of DB hits for 20 orders as for 200.
        _seed(num_orders=20)
        url = reverse("orders-summary")
        with CaptureQueriesContext(connection) as ctx_small:
            self.client.get(url)
        small = len(self._count_orders_queries(ctx_small))

        _seed(num_orders=180)  # now 200 total
        with CaptureQueriesContext(connection) as ctx_big:
            resp = self.client.get(url)
        big = len(self._count_orders_queries(ctx_big))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()), 200)
        self.assertEqual(small, big)      # constant -> no N+1
        self.assertLessEqual(big, 3)      # one SELECT (silk adds an EXPLAIN)

    def test_fast_view_totals_are_correct(self):
        customer = _seed(num_orders=1, items_per_order=2)
        url = reverse("orders-summary")
        resp = self.client.get(url, {"customer_id": customer.id})
        row = resp.json()[0]
        # quantities 1 and 2 * 9.99 => 1*9.99 + 2*9.99 = 29.97
        self.assertEqual(Decimal(row["total"]), Decimal("29.97"))
        self.assertEqual(row["item_count"], 2)
