"""Applies the person's own limits to a total.

get_list does that for lists, but totals need a query of their own. Every such query on
sales or stock must carry the condition from here.
"""

import frappe
from frappe.desk.reportview import build_match_conditions
from frappe.permissions import get_role_permissions


def may_read(doctype):
    """By role only. The general check also says yes for one shared record, which is not enough for a total."""
    return bool(get_role_permissions(frappe.get_meta(doctype), user=frappe.session.user).get("read"))


def allowed(doctype):
    """SQL condition on `tab<doctype>`: the records this person may see. Refuses when their roles have no access."""
    if not may_read(doctype):
        raise frappe.PermissionError
    return build_match_conditions(doctype) or "1=1"
