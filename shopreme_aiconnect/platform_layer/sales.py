"""Till sales, before tax. Beside a target they are counted with tax, as in the Store Wise Sales Target report,
so both show the same figures. shopreme_manager counts sales with tax the same way.

A till sale is a POS Invoice. Closing a shift makes a second invoice for the same sales,
which is never read here: that would count them twice.
"""

import frappe
from frappe.utils import flt

from shopreme_aiconnect.platform_layer.records import allowed

SALE, LINE = "`tabPOS Invoice`", "`tabPOS Invoice Item`"
CASHIER = "custom_shopreme_cashier"
TIMES = {
    "day": f"DATE_FORMAT({SALE}.posting_date, '%%Y-%%m-%%d')",
    "month": f"DATE_FORMAT({SALE}.posting_date, '%%Y-%%m')",
    "hour": f"HOUR({SALE}.posting_time)",
}
# A till puts the same taxes on every line of a ticket, so each line has its share of what was paid.
WITH_TAX = f"({LINE}.base_net_amount * IFNULL({SALE}.base_grand_total / NULLIF({SALE}.base_net_total, 0), 1))"
MONEY = f"""
    SUM(GREATEST({LINE}.base_net_amount, 0)) AS sales,
    SUM(GREATEST(-{LINE}.base_net_amount, 0)) AS refunds,
    SUM({LINE}.base_net_amount) AS net_sales,
    SUM({WITH_TAX}) AS net_sales_with_tax,
    COUNT(DISTINCT IF({SALE}.is_return = 0, {SALE}.name, NULL)) AS tickets,
    COUNT(DISTINCT IF({SALE}.is_return = 1, {SALE}.name, NULL)) AS refund_tickets"""


def _cashier():
    """The name the till sent, or else who saved the sale."""
    saved_by = f"IFNULL((SELECT full_name FROM `tabUser` WHERE `tabUser`.name = {SALE}.owner), {SALE}.owner)"
    if frappe.get_meta("POS Invoice").has_field(CASHIER):
        return f"IFNULL(NULLIF({SALE}.{CASHIER}, ''), {saved_by})"
    return saved_by


def _column(part):
    if part in TIMES:
        return TIMES[part]
    return {"store": f"{LINE}.warehouse", "item": f"{LINE}.item_code", "item_group": f"{LINE}.item_group", "cashier": _cashier()}[part]


def totals(stores, first, last, parts=(), item=None):
    """One row per company and per combination of the parts. No parts: one row per company."""
    if not stores:
        return []
    columns = [f"{_column(p)} AS `{p}`" for p in parts]
    if "item" in parts:
        columns += [f"MAX({LINE}.item_name) AS item_name", f"SUM({LINE}.stock_qty) AS quantity", f"MAX({LINE}.stock_uom) AS unit"]
    groups = ", ".join([f"{SALE}.company", *(f"`{p}`" for p in parts)])
    return frappe.db.sql(
        f"""SELECT {SALE}.company, {", ".join([*columns, MONEY])}
        FROM {SALE} JOIN {LINE} ON {LINE}.parent = {SALE}.name AND {LINE}.parenttype = 'POS Invoice'
        WHERE {SALE}.docstatus = 1 AND {SALE}.posting_date BETWEEN %(first)s AND %(last)s
          AND {LINE}.warehouse IN %(stores)s {f"AND {LINE}.item_code = %(item)s" if item else ""}
          AND {allowed("POS Invoice")}
        GROUP BY {groups}""",
        {"first": first, "last": last, "stores": tuple(stores), "item": item}, as_dict=True,
    )


def payments(stores, first, last):
    """Money taken by payment type, tax included, less refunds and less the change given back.

    Payments belong to the whole ticket, so a ticket counts for the store of its first line.
    """
    if not stores:
        return []
    values = {"first": first, "last": last, "stores": tuple(stores)}
    tickets = f"""
        (SELECT {SALE}.name, {SALE}.company, {SALE}.base_change_amount, {SALE}.account_for_change_amount,
            (SELECT {LINE}.warehouse FROM {LINE} WHERE {LINE}.parent = {SALE}.name
                AND {LINE}.parenttype = 'POS Invoice' ORDER BY {LINE}.idx LIMIT 1) AS store
        FROM {SALE} WHERE {SALE}.docstatus = 1 AND {SALE}.posting_date BETWEEN %(first)s AND %(last)s
            AND {allowed("POS Invoice")}
        HAVING store IN %(stores)s) ticket"""
    paid = "`tabSales Invoice Payment`"
    taken = frappe.db.sql(
        f"""SELECT ticket.company, ticket.store, paid.mode_of_payment AS payment_type,
            SUM(paid.base_amount) AS amount, COUNT(DISTINCT IF(paid.base_amount != 0, ticket.name, NULL)) AS tickets
        FROM {tickets} JOIN {paid} paid ON paid.parent = ticket.name AND paid.parenttype = 'POS Invoice'
        GROUP BY ticket.company, ticket.store, paid.mode_of_payment""", values, as_dict=True)
    # Change comes out of the same payment the shift closing takes it from: cash first.
    change = frappe.db.sql(
        f"""SELECT ticket.store, (SELECT paid.mode_of_payment FROM {paid} paid
                WHERE paid.parent = ticket.name AND paid.parenttype = 'POS Invoice' AND paid.account = ticket.account_for_change_amount
                ORDER BY paid.type = 'Cash' DESC, paid.idx LIMIT 1) AS payment_type, SUM(ticket.base_change_amount) AS amount
        FROM {tickets} WHERE ticket.base_change_amount != 0 GROUP BY ticket.store, payment_type""", values, as_dict=True)
    given = {(c.store, c.payment_type): flt(c.amount) for c in change}
    for row in taken:
        row.amount = flt(row.amount) - given.get((row.store, row.payment_type), 0)
    return [row for row in taken if row.tickets]


def targets(stores):
    """{store: its target for one month, tax included}"""
    field = "custom_shopreme_store_target"
    if not stores or not frappe.get_meta("Warehouse").has_field(field):
        return {}
    rows = frappe.get_list("Warehouse", filters={"name": ["in", list(stores)]}, fields=["name", field], limit_page_length=0)
    return {r.name: flt(r[field]) for r in rows}
