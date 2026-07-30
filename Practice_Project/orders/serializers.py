from rest_framework import serializers

from .models import Order


class OrderSummarySerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name")
    total = serializers.DecimalField(
        max_digits=12, decimal_places=2, read_only=True, source="total_amount"
    )
    item_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Order
        fields = ["id", "status", "created_at", "customer_name", "total", "item_count"]
