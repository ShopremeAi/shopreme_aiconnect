"""The page where a person lets Claude in."""

import re
import secrets
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import frappe
from frappe import _
from jinja2 import Environment
from werkzeug.wrappers import Response

from shopreme_aiconnect.http.address import APPROVE, CONNECT, site
from shopreme_aiconnect.log import DAYS
from shopreme_aiconnect.platform_layer import people, stores
from shopreme_aiconnect.signin import claude, exchange, keys

ASKED = "aiconnect:asked:"
ASKED_LASTS = 600
CHALLENGE = re.compile(r"[A-Za-z0-9\-_]{43}")
SHOWN_STORES = 8
RTL = ("ar", "he", "fa", "ur")


def ask():
    q = frappe.local.request.args
    client_id, returns_to = q.get("client_id"), q.get("redirect_uri")
    if not claude.may_return_to(client_id, returns_to):
        # Never send a person on to an address we do not know.
        return page(400, title=_("This link did not come from Claude"), text=_("Start again from the connectors page in Claude."))
    asked = {"client_id": client_id, "redirect_uri": returns_to, "state": q.get("state"), "challenge": q.get("code_challenge") or ""}
    if q.get("response_type") != "code":
        return back(asked, error="unsupported_response_type")
    if q.get("code_challenge_method") != "S256" or not CHALLENGE.fullmatch(asked["challenge"]):
        return back(asked, error="invalid_request")
    if q.get("resource") and q["resource"].rstrip("/") != site() + CONNECT:
        return back(asked, error="invalid_target")

    person = frappe.session.user
    if person == "Guest":
        request = frappe.local.request
        here = f"{request.path}?{request.query_string.decode()}"
        return redirect("/login?redirect-to=" + quote(here, safe=""))

    program, host = claude.program(client_id)["name"], urlsplit(returns_to).hostname
    if reason := people.why_not(person):
        return page(403, title=_("You can't connect Claude yet"), text=refusal(reason), person=person, leave=back_url(asked, error="access_denied"))

    ticket = secrets.token_urlsafe(32)
    frappe.cache.set_value(ASKED + ticket, {**asked, "person": person}, expires_in_sec=ASKED_LASTS)
    mine = stores.mine()
    return page(
        200, title=_("Let {0} see your Shopreme data?").format(program), person=person, ticket=ticket, program=program, host=host, days=DAYS, months=keys.MONTHS,
        kept=people.is_kept_to_networks(person),
        stores=[s["name"] for s in mine[:SHOWN_STORES]], more=max(len(mine) - SHOWN_STORES, 0), returns_to=returns_to,
        csrf=frappe.sessions.get_csrf_token(),
    )


def decide():
    form = frappe.local.request.form
    ticket = form.get("ticket") or ""
    asked = frappe.cache.get_value(ASKED + ticket, expires=True) if ticket else None
    # The ticket is secret, works once, and only for the person the page was shown to.
    if not asked or asked["person"] != frappe.session.user:
        return page(400, title=_("This page is out of date"), text=_("Start again from the connectors page in Claude."))
    frappe.cache.delete_value(ASKED + ticket)
    person = asked["person"]
    if form.get("answer") != "allow" or people.why_not(person):
        return back(asked, error="access_denied")
    code = secrets.token_urlsafe(32)
    frappe.cache.set_value(
        exchange.CODE + keys.fingerprint(code), {**asked, "password_mark": people.password_mark(person)},
        expires_in_sec=exchange.CODE_LASTS,
    )
    return back(asked, code=code)


def refusal(reason):
    return {
        "role": _("Ask your Shopreme administrator to give you the role {0}.").format(people.ROLE),
        "plan": _("AI Connect is not part of your Shopreme plan."),
        "shared_account": _("Sign in with your own account. The Administrator account can't be connected."),
        "disabled": _("This account is turned off."),
    }[reason]


def back_url(asked, **answer):
    if asked.get("state"):
        answer["state"] = asked["state"]
    return asked["redirect_uri"] + "?" + urlencode({**answer, "iss": site()})


def back(asked, **answer):
    return redirect(back_url(asked, **answer))


def redirect(url):
    response = Response(status=302)
    response.headers["Location"] = url
    response.autocorrect_location_header = False
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def page(status, title, returns_to=None, person=None, **values):
    nonce = secrets.token_urlsafe(16)
    source = (Path(__file__).parent.parent / "templates" / "approval.html").read_text(encoding="utf-8")
    lang = (frappe.local.lang or "en").split("-")[0]
    html = Environment(autoescape=True).from_string(source).render(
        _=_, title=title, nonce=nonce, lang=lang, dir="rtl" if lang in RTL else "ltr", action=APPROVE,
        name=people.full_name(person) if person else None, person=person, **values,
    )
    response = Response(html, status=status, mimetype="text/html")
    # The browser also checks where a form's answer leads, so Claude's address is listed.
    to = urlsplit(returns_to) if returns_to else None
    form_action = f"'self' {to.scheme}://{to.netloc}" if to else "'none'"
    response.headers["Content-Security-Policy"] = (
        f"default-src 'none'; img-src 'self'; style-src 'nonce-{nonce}'; form-action {form_action}; frame-ancestors 'none'; base-uri 'none'"
    )
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
