from django.urls import path

from . import views

urlpatterns = [
    # The endpoint from the incident. Points at the FIXED view.
    path("orders/summary/", views.orders_summary_fast, name="orders-summary"),
    # Kept accessible so the N+1 can be profiled side-by-side in silk.
    path("orders/summary-slow/", views.orders_summary_slow, name="orders-summary-slow"),
]
