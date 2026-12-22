"""People: who may use AI Connect, and whether that is still so."""

import hashlib

import frappe
from frappe.permissions import get_user_permissions

ROLE = "Shopreme AI Connect"
# Plans in rising order, as in shopreme_desk/nav.json. A site that does not say its plan is not limited.
PLANS = ("Single", "Essential", "Pro", "Enterprise")
FROM_PLAN = "Essential"


def why_not(person):
    """None when this person may use AI Connect, else a short code."""
    plan = frappe.conf.get("shopreme_plan")
    if plan and (plan not in PLANS or PLANS.index(plan) < PLANS.index(FROM_PLAN)):
        return "plan"
    if person == "Administrator":
        return "shared_account"  # belongs to no one person, and no store limit applies to it
    if not frappe.db.get_value("User", person, "enabled"):
        return "disabled"
    if ROLE not in frappe.get_roles(person):
        return "role"
    return None


def password_mark(person):
    """Changes when the person's password does. Says nothing about the password itself."""
    auth = frappe.qb.DocType("__Auth")
    rows = (
        frappe.qb.from_(auth).select(auth.password)
        .where((auth.doctype == "User") & (auth.name == person) & (auth.fieldname == "password") & (auth.encrypted == 0))
    ).run()
    return hashlib.sha256(rows[0][0].encode()).hexdigest() if rows else ""


def full_name(person):
    return frappe.db.get_value("User", person, "full_name") or person


def is_limited(person):
    """Is this person kept to some stores or companies?"""
    limits = get_user_permissions(person)
    return bool(limits.get("Warehouse") or limits.get("Company"))
