"""Who gets in, on every request.

A key made here opens one address, /aiconnect, and nothing else on the site. The platform's
own sign-in keys would open everything the person can do, changes included, so AI Connect
does not use them.
"""

import frappe
from werkzeug.exceptions import HTTPException

from shopreme_aiconnect.http import address, reply
from shopreme_aiconnect.signin import keys


def check_key():
    """auth_hooks: runs on every request of the site, so it leaves at once when it is not ours."""
    request = getattr(frappe.local, "request", None)
    if request is None or request.path != address.CONNECT or request.method == "OPTIONS":
        return
    # The platform runs a command named in the body or the address before it looks at the path. Without this
    # line, a key for /aiconnect could run any function the person may use.
    if "cmd" in (frappe.local.form_dict or {}) or "cmd" in request.args:
        raise HTTPException(response=reply.as_json({"error": "invalid_request"}, 400))

    kind, _, key = (request.headers.get("Authorization") or "").partition(" ")
    connection = keys.connection_of(key.strip()) if kind.lower() == "bearer" and key else None
    if not connection:
        # A Desk session in the same browser is no key either.
        raise HTTPException(response=reply.sign_in_needed(had_key=bool(key)))
    form = frappe.local.form_dict
    frappe.set_user(connection.person)
    frappe.local.form_dict = form
    frappe.local.aiconnect = connection


def tidy_errors(response=None, request=None):
    """after_request: an error the platform answered on one of our addresses can show its name and its
    code. Put a plain Shopreme answer in its place."""
    if response is None or request is None or not address.is_ours(request.path):
        return
    if getattr(response, "from_aiconnect", False) or response.status_code < 400:
        return
    status = response.status_code
    plain = reply.sign_in_needed(had_key=True) if status == 401 else reply.as_json(
        {"error": "not_available", "error_description": "Shopreme could not handle this request."}, status,
    )
    response.headers.clear()
    response.headers.extend(plain.headers)
    response.set_data(plain.get_data())
