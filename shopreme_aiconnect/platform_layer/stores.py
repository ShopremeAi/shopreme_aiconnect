"""Stores the signed-in person may see: warehouses marked as retail stores, as for the tills."""

import frappe

RETAIL = "custom_shopreme_retail_store"


def ready():
    return frappe.get_meta("Warehouse").has_field(RETAIL)


def may_see():
    return bool(frappe.has_permission("Warehouse", "read"))


def mine():
    """get_list, never get_all: only get_list applies the person's roles and store limits."""
    if not (ready() and may_see()):
        return []
    return [
        {"id": w.name, "name": w.warehouse_name or w.name, "company": w.company}
        for w in frappe.get_list(
            "Warehouse", filters={"is_group": 0, "disabled": 0, RETAIL: 1},
            fields=["name", "warehouse_name", "company"], order_by="warehouse_name asc", limit_page_length=0,
        )
    ]


def currency(company):
    return frappe.get_cached_value("Company", company, "default_currency")
