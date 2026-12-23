"""Keeps what Claude looked up: who, which tool, which stores and dates, and how it went. Never the answer."""

from datetime import date, timedelta

import frappe
from frappe.utils import now_datetime

LOG = "Shopreme AI Log"
DAYS = 90
ANSWERED, REFUSED, FAILED = "Answered", "Refused", "Failed"


def add(tool, given, result, seconds, reference=None):
    """Saves at once. If this fails, so does the request: nothing is told that is not logged."""
    given = dict(given)
    stores = given.pop("stores", None) or given.pop("store", None) or "All"
    days = {f: given.pop(f) for f in ("from_date", "to_date") if _is_day(given.get(f))}
    connection = frappe.local.aiconnect if hasattr(frappe.local, "aiconnect") else None
    frappe.get_doc({
        "doctype": LOG, "asked_on": now_datetime(), "person": frappe.session.user, "program": connection and connection.program,
        "tool": tool, "stores": _text(stores), **days, "choices": "\n".join(f"{k}: {_text(v)}" for k, v in given.items()),
        "result": result, "seconds": seconds, "reference": reference,
    }).insert(ignore_permissions=True)
    frappe.db.commit()


def _text(value):
    return (", ".join(map(str, value)) if isinstance(value, list) else str(value))[:500]


def _is_day(value):
    try:
        return bool(date.fromisoformat(value))
    except (TypeError, ValueError):
        return False


def remove_old():
    """Daily."""
    frappe.db.delete(LOG, {"asked_on": ["<", now_datetime() - timedelta(days=DAYS)]})
