"""
Section 3 - request middleware that binds the tenant for the whole request.

Resolution order:
  1. ``X-Tenant`` header carrying a tenant subdomain (stands in for a JWT claim;
     in production you would decode the JWT and read e.g. ``claims["tenant"]``).
  2. Subdomain of the Host header, e.g. ``acme.example.com`` -> ``acme``.

The token from ``set_current_tenant`` is reset in a ``finally`` block so the
context never leaks to the next request served by the same worker thread -
critical because workers are reused across requests.
"""
from django.utils.deprecation import MiddlewareMixin

from .context import reset_current_tenant, set_current_tenant


def _resolve_tenant(request):
    from .models import Tenant

    subdomain = request.headers.get("X-Tenant")
    if not subdomain:
        host = request.get_host().split(":")[0]
        parts = host.split(".")
        if len(parts) > 2:  # sub.domain.tld
            subdomain = parts[0]
    if not subdomain:
        return None
    return Tenant.objects.filter(subdomain=subdomain).first()


class TenantMiddleware(MiddlewareMixin):
    def process_request(self, request):
        tenant = _resolve_tenant(request)
        request.tenant = tenant
        request._tenant_token = set_current_tenant(tenant)

    def _cleanup(self, request):
        # Reset exactly once: a ContextVar token may only be reset a single
        # time, and both process_exception and process_response can fire.
        token = getattr(request, "_tenant_token", None)
        if token is not None:
            reset_current_tenant(token)
            request._tenant_token = None

    def process_response(self, request, response):
        self._cleanup(request)
        return response

    def process_exception(self, request, exception):
        # Make sure the context is cleaned up even when the view raises.
        self._cleanup(request)
        return None
