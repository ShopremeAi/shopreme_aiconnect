"""Claude swaps an approval for keys, renews them, and gives them up."""

import base64
import hashlib
import hmac
import re

import frappe

from shopreme_aiconnect import limits
from shopreme_aiconnect.http.address import CONNECT, SCOPE, site
from shopreme_aiconnect.http.reply import as_json
from shopreme_aiconnect.platform_layer import people
from shopreme_aiconnect.signin import claude, keys

CODE = "aiconnect:code:"
USED = "aiconnect:used:"
CODE_LASTS = 120
VERIFIER = re.compile(r"[A-Za-z0-9\-._~]{43,128}")


def no(error, description, status=400):
    return as_json({"error": error, "error_description": description}, status)


def token():
    if limits.over(f"token:{frappe.local.request_ip}", 60):
        return no("temporarily_unavailable", "Too many requests. Try again in a minute.", 429)
    form = frappe.local.request.form
    if not claude.program(form.get("client_id")):
        return no("invalid_client", "Only Claude can connect to Shopreme AI Connect.", 401)
    if form.get("resource") and form["resource"].rstrip("/") != site() + CONNECT:
        return no("invalid_target", "This sign-in is for another address.")
    kind = form.get("grant_type")
    if kind == "authorization_code":
        made = _from_code(form)
    elif kind == "refresh_token":
        made = keys.renew(form.get("refresh_token"), form["client_id"])
    else:
        return no("unsupported_grant_type", "Not supported.")
    if not made:
        return no("invalid_grant", "This sign-in is no longer valid. Connect to Shopreme again.")
    return as_json({
        "access_token": made[0], "refresh_token": made[1], "token_type": "Bearer",
        "expires_in": int(keys.LASTS[keys.ACCESS].total_seconds()), "scope": SCOPE,
    })


def _from_code(form):
    mark = keys.fingerprint(form.get("code") or "")
    # Only the first caller sets this, also when two arrive together.
    first = frappe.cache.set(frappe.cache.make_key(USED + mark), 1, nx=True, ex=3600)
    if not first:
        # Someone else has the code too: stop what the first use made.
        if made := frappe.cache.get_value(USED + mark + ":made", expires=True):
            keys.stop(made)
        return None
    code = frappe.cache.get_value(CODE + mark, expires=True)
    frappe.cache.delete_value(CODE + mark)
    if not code or code["client_id"] != form["client_id"] or code["redirect_uri"] != form.get("redirect_uri"):
        return None
    if not _matches(form.get("code_verifier"), code["challenge"]):
        return None
    if not people.may_use_from_here(code["person"]):
        return None
    if people.why_not(code["person"]) or code["password_mark"] != people.password_mark(code["person"]):
        return None
    connection = keys.connect(code["person"], code["client_id"], claude.program(code["client_id"])["name"], code["password_mark"])
    frappe.cache.set_value(USED + mark + ":made", connection, expires_in_sec=3600)
    return keys.issue(connection)


def _matches(verifier, challenge):
    """PKCE, S256: only the program that asked can use the approval."""
    if not verifier or not VERIFIER.fullmatch(verifier):
        return False
    made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return hmac.compare_digest(made, challenge)


def revoke():
    """RFC 7009: the answer is the same whether or not the key existed."""
    if limits.over(f"token:{frappe.local.request_ip}", 60):
        return no("temporarily_unavailable", "Too many requests. Try again in a minute.", 429)
    keys.stop_by_key(frappe.local.request.form.get("token"))
    return as_json({})
