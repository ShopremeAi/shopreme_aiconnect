"""Replies to Claude, as opposed to pages for a person."""

import json

import frappe
from werkzeug.wrappers import Response

from shopreme_aiconnect.http.address import ABOUT_RESOURCE, CONNECT, SCOPE, site


def as_json(body, status=200, **headers):
    if manager := getattr(frappe.local, "cookie_manager", None):
        manager.cookies.clear()  # Claude is not a browser: no session cookies
    response = Response(
        json.dumps(body, ensure_ascii=False, default=str) if body is not None else b"", status=status, mimetype="application/json",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    for name, value in headers.items():
        response.headers[name.replace("_", "-")] = value
    return ours(response)


def ours(response):
    """Marks a reply this app wrote itself, so that tidy_errors leaves it alone."""
    response.from_aiconnect = True
    return response


def sign_in_needed(had_key):
    """The 401 that tells Claude where to send the person to sign in."""
    about = f'Bearer resource_metadata="{site()}{ABOUT_RESOURCE}{CONNECT}", scope="{SCOPE}"'
    if had_key:
        about += ', error="invalid_token"'
    return as_json(
        {"error": "invalid_token" if had_key else "unauthorized", "error_description": "Sign in to Shopreme to continue."},
        401, WWW_Authenticate=about,
    )
