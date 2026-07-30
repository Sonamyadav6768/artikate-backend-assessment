"""
Seed demo data and print the before/after query counts for Section 1.

    python manage.py seed_orders --orders 300

Run this, then open http://127.0.0.1:8000/silk/ after hitting both endpoints to
see the query-count difference visually.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext

from orders.models import Customer, Order, OrderItem
from orders.views import orders_summary_fast, orders_summary_slow
from rest_framework.test import APIRequestFactory


class Command(BaseCommand):
    help = "Seed orders and print N+1 before/after query counts."

    def add_arguments(self, parser):
        parser.add_argument("--orders", type=int, default=200)

    def handle(self, *args, **opts):
        n = opts["orders"]
        Customer.objects.all().delete()
        customer = Customer.objects.create(name="Demo Customer")
        for _ in range(n):
            order = Order.objects.create(customer=customer)
            OrderItem.objects.bulk_create(
                OrderItem(order=order, product_name=f"P{i}", quantity=i + 1,
                          unit_price=Decimal("9.99"))
                for i in range(3)
            )
        self.stdout.write(self.style.SUCCESS(f"Seeded {n} orders."))

        factory = APIRequestFactory()

        reset_queries()
        with CaptureQueriesContext(connection) as slow:
            orders_summary_slow(factory.get("/api/orders/summary-slow/"))
        with CaptureQueriesContext(connection) as fast:
            orders_summary_fast(factory.get("/api/orders/summary/"))

        self.stdout.write("")
        self.stdout.write(f"  SLOW (N+1) view : {len(slow.captured_queries):>5} queries")
        self.stdout.write(f"  FAST (fixed) view: {len(fast.captured_queries):>4} queries")
        self.stdout.write(self.style.SUCCESS(
            f"  Reduction: {len(slow.captured_queries)} -> {len(fast.captured_queries)}"
        ))
