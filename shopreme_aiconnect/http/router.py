"""Serves AI Connect's addresses."""

import frappe

from shopreme_aiconnect import mcp
from shopreme_aiconnect.errors import keep
from shopreme_aiconnect.http import address, reply
from shopreme_aiconnect.signin import about, approval, exchange

ROUTES = {
    address.CONNECT: {"POST": mcp.answer},
    address.AUTHORIZE: {"GET": approval.ask},
    address.APPROVE: {"POST": approval.decide},
    address.TOKEN: {"POST": exchange.token},
    address.REVOKE: {"POST": exchange.revoke},
    address.ABOUT_RESOURCE: {"GET": about.resource},
    address.ABOUT_RESOURCE + address.CONNECT: {"GET": about.resource},
    address.ABOUT_SIGN_IN: {"GET": about.sign_in},
}


class Router:
    def __init__(self, path=None, http_status_code=None):
        request = getattr(frappe.local, "request", None)
        self.request, self.path = request, request.path if request else None

    def can_render(self):
        return self.path in ROUTES

    def render(self):
        methods = ROUTES[self.path]
        handler = methods.get("GET" if self.request.method == "HEAD" else self.request.method)
        if not handler:
            return reply.as_json({"error": "method_not_allowed"}, 405, Allow=", ".join(methods))
        try:
            return reply.ours(handler())
        except Exception:
            number = keep(self.path)
            return reply.as_json({"error": "server_error", "error_description": f"Shopreme could not do this. Reference: {number}"}, 500)
