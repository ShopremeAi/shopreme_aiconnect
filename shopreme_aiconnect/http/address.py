"""AI Connect's own addresses. None of them shows the software underneath."""

import frappe

CONNECT = "/aiconnect"
AUTHORIZE = CONNECT + "/authorize"
APPROVE = CONNECT + "/approve"
TOKEN = CONNECT + "/token"
REVOKE = CONNECT + "/revoke"
ABOUT_RESOURCE = "/.well-known/oauth-protected-resource"
ABOUT_SIGN_IN = "/.well-known/oauth-authorization-server"
SCOPE = "aiconnect.read"


def site():
    """https://store.example, as the caller reached it. The web server passes the scheme on."""
    request = frappe.local.request
    scheme = (request.headers.get("X-Forwarded-Proto") or request.scheme).split(",")[0].strip()
    return f"{'https' if scheme == 'https' else 'http'}://{request.host}"


def is_ours(path):
    return path == CONNECT or path.startswith(CONNECT + "/") or path in PUBLIC


PUBLIC = (ABOUT_RESOURCE, ABOUT_RESOURCE + CONNECT, ABOUT_SIGN_IN)
