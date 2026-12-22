"""Runs after installing and after every migrate."""

import frappe

from shopreme_aiconnect.platform_layer.people import ROLE


def create_role():
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 0}).insert(ignore_permissions=True)
