from django.contrib import admin

from .models import Customer, Order, OrderItem


class OrderItemInline(admin.TabularInline):
    model = OrderItem


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    # Section 4 Question A in practice: avoid the admin N+1 on the changelist.
    list_display = ("id", "customer", "status", "created_at")
    list_select_related = ("customer",)
    inlines = [OrderItemInline]


admin.site.register(Customer)
