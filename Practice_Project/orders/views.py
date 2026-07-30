"""
Section 1 - Diagnose a Broken System.

The two views below demonstrate the regression and the fix for
GET /api/orders/summary/.

Root-cause category: **N+1 query problem** (ORM behaviour), not a missing
index. See INCIDENT_LOG.md for the full investigation narrative.

Why it only shows up "after a routine deployment with no change to this view":
the regression rides in through a *serializer* / *model* change elsewhere -
e.g. someone added `customer_name` (which walks `order.customer`) and a
computed `total` (which walks `order.items`). Each of those attribute
accesses lazily fires its own SQL query per row. For a user with 200+ orders
that is 1 + 200 (customers) + 200 (items) round trips, which is why latency
scales with the number of orders and blows past the 30s timeout.
"""
from django.db.models import Count, F, Sum
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Order
from .serializers import OrderSummarySerializer


@api_view(["GET"])
def orders_summary_slow(request):
    """The BROKEN version. One query for the orders, then two extra queries
    per order (customer + items) => classic N+1. Do not use in production;
    kept here purely to reproduce the incident and profile it with silk."""
    customer_id = request.query_params.get("customer_id")
    orders = Order.objects.all()
    if customer_id:
        orders = orders.filter(customer_id=customer_id)

    data = []
    for order in orders:  # 1 query
        data.append(
            {
                "id": order.id,
                "status": order.status,
                "created_at": order.created_at,
                "customer_name": order.customer.name,  # +1 query per order
                "total": order.total,                   # +1 query per order
                "item_count": order.items.count(),      # +1 query per order
            }
        )
    return Response(data)


@api_view(["GET"])
def orders_summary_fast(request):
    """The FIXED version. Collapses the N+1 into a constant number of queries:

    * ``select_related("customer")`` -> the customer is fetched with a SQL JOIN
      in the SAME query, so ``order.customer.name`` costs zero extra queries.
    * ``annotate(Sum(...))`` pushes the total and item count down into the
      database as an aggregate GROUP BY, instead of pulling every OrderItem row
      into Python. No per-order ``.items.all()`` loop happens at all.

    Result: 1 query total regardless of how many orders the customer has.
    """
    customer_id = request.query_params.get("customer_id")
    orders = (
        Order.objects.select_related("customer")
        .annotate(
            total_amount=Sum(F("items__quantity") * F("items__unit_price")),
            item_count=Count("items"),
        )
        .order_by("id")
    )
    if customer_id:
        orders = orders.filter(customer_id=customer_id)

    serializer = OrderSummarySerializer(orders, many=True)
    return Response(serializer.data)
