"""How AI Connect says no. Every message here is ours, in Shopreme's words.

A message from the software underneath is never passed on: it can name that software,
and it can carry details that do not belong outside.
"""

import secrets

import frappe


class Refused(Exception):
    """Something the caller can fix. The message is shown to them."""

    http_status_code = 400


def keep(where):
    """Save the current exception in the Error Log and return the number a person can quote."""
    number = secrets.token_hex(4).upper()
    trace = frappe.get_traceback()
    frappe.db.rollback()
    frappe.log_error(title=f"AI Connect {number}: {where}", message=trace)
    frappe.db.commit()  # the request fails after this, and would undo it
    return number
