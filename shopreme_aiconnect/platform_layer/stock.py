"""Stock on hand, reorder levels and movements, counted as on the Shopreme handheld.

Till sales leave the stock records only when their shift is closed, so until then they are
taken off here. Keep the same rule as platform_layer/stock.py in shopreme_hh.
"""

import frappe
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils import flt, nowdate

from shopreme_aiconnect.platform_layer.records import allowed, may_read

COUNT_LINE = "Shopreme Stock Count Line"  # from the handheld app, when it is installed


def find_items(words=None, barcode=None):
    """IDs of items the person may see, by every word in the name or ID, or by one exact barcode."""
    values, conditions = {}, [allowed("Item"), "`tabItem`.has_variants = 0"]
    if barcode:
        conditions.append("`tabItem`.name IN (SELECT parent FROM `tabItem Barcode` WHERE parenttype = 'Item' AND barcode = %(barcode)s)")
        values["barcode"] = barcode
    for i, word in enumerate((words or "").split()[:6]):
        conditions.append(f"(`tabItem`.item_name LIKE %(w{i})s OR `tabItem`.name LIKE %(w{i})s)")
        values[f"w{i}"] = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return [r[0] for r in frappe.db.sql(f"SELECT `tabItem`.name FROM `tabItem` WHERE {' AND '.join(conditions)} LIMIT 500", values)]


def item(name):
    """The item, or None when there is none or the person may not see it."""
    if not may_read("Item"):
        raise frappe.PermissionError
    found = frappe.get_list("Item", filters={"name": name}, fields=["name", "item_name", "stock_uom", "is_stock_item"], limit_page_length=1)
    return found[0] if found else None


def details(names):
    """{item: name, unit, and whether it can still be ordered}, only for items the person may see."""
    out = {}
    for part in _parts(names):
        for r in frappe.db.sql(
            f"""SELECT name, item_name, stock_uom, disabled, is_stock_item, end_of_life FROM `tabItem`
            WHERE name IN %(names)s AND {allowed("Item")}""", {"names": tuple(part)}, as_dict=True,
        ):
            ended = r.end_of_life and "1900-01-01" < str(r.end_of_life) <= nowdate()
            out[r.name] = {"name": r.item_name or r.name, "unit": r.stock_uom, "stocked": bool(r.is_stock_item), "current": not r.disabled and not ended}
    return out


def _parts(names, size=1000):
    names = list(names)
    return [names[i:i + size] for i in range(0, len(names), size)]


def figures(stores, items=None):
    """{(item, store): figures}. Without items: everything the stores have a record or an unfiled sale of."""
    limit = allowed("Bin")
    found = {}
    if not stores or items == []:
        return found
    reserved = "`tabBin`.reserved_stock" if frappe.get_meta("Bin").has_field("reserved_stock") else "0"
    for part in _parts(items) if items else [None]:
        for r in frappe.db.sql(
            f"""SELECT item_code, warehouse, actual_qty, {reserved} AS reserved, ordered_qty FROM `tabBin`
            WHERE warehouse IN %(stores)s {"AND item_code IN %(items)s" if part else ""} AND {limit}""",
            {"stores": tuple(stores), "items": tuple(part or ())}, as_dict=True,
        ):
            found[(r.item_code, r.warehouse)] = {"on_hand": flt(r.actual_qty), "reserved": flt(r.reserved), "on_order": flt(r.ordered_qty), "not_filed": 0}
        for pair, quantity in not_filed(stores, part).items():
            row = found.setdefault(pair, {"on_hand": 0, "reserved": 0, "on_order": 0, "not_filed": 0})
            row["not_filed"] = quantity
            row["on_hand"] -= quantity
    for row in found.values():
        row["available"] = row["on_hand"] - row["reserved"]
    return found


def not_filed(stores, items=None):
    """Till sales, less refunds, not in the stock records yet. Items inside a bundle count too.

    A stock figure must include every sale, so this does not depend on which sales the person may see.
    """
    sale = frappe.qb.DocType("POS Invoice")
    out = {}
    for doctype, column in (("POS Invoice Item", "stock_qty"), ("Packed Item", "qty")):
        line = frappe.qb.DocType(doctype)
        query = (
            frappe.qb.from_(line).inner_join(sale).on(sale.name == line.parent)
            .select(line.item_code, line.warehouse, Sum(line[column]))
            .where(line.parenttype == "POS Invoice").where(line.docstatus == 1).where(line.warehouse.isin(list(stores)))
            .where(IfNull(sale.consolidated_invoice, "") == "").groupby(line.item_code, line.warehouse)
        )
        if items:
            query = query.where(line.item_code.isin(list(items)))
        for item_code, store, quantity in query.run():
            out[(item_code, store)] = out.get((item_code, store), 0) + flt(quantity)
    return out


def reorder_levels(stores):
    """{(item, store): (level, usual order)}. A variant without levels of its own has its template's."""
    if not stores:
        return {}
    level, item_ = frappe.qb.DocType("Item Reorder"), frappe.qb.DocType("Item")
    rows = (
        frappe.qb.from_(level).inner_join(item_).on(item_.name == level.parent)
        .select(item_.name, item_.has_variants, level.warehouse, level.warehouse_reorder_level, level.warehouse_reorder_qty)
        .where(level.parenttype == "Item").where(level.warehouse.isin(list(stores))).where(level.warehouse_reorder_level > 0)
    ).run()
    levels = {(name, store): (flt(at), flt(order)) for name, template, store, at, order in rows if not template}
    templates = {}
    for name, template, store, at, order in rows:
        if template:
            templates.setdefault(name, []).append((store, flt(at), flt(order)))
    if templates:
        own = frappe.qb.DocType("Item Reorder")
        variants = (
            frappe.qb.from_(item_).left_join(own).on((own.parent == item_.name) & (own.parenttype == "Item"))
            .select(item_.name, item_.variant_of).where(item_.variant_of.isin(list(templates))).where(own.name.isnull())
        ).run()
        for name, template in variants:
            levels.update({(name, store): (at, order) for store, at, order in templates[template]})
    return levels


def movements(item_code, store, last, limit):
    """Newest first, up to and including the last day."""
    rows = frappe.db.sql(
        f"""SELECT voucher_type, voucher_no, voucher_detail_no, actual_qty, qty_after_transaction, posting_date, posting_time, owner
        FROM `tabStock Ledger Entry`
        WHERE item_code = %(item)s AND warehouse = %(store)s AND is_cancelled = 0 AND posting_date <= %(last)s
          AND {allowed("Stock Ledger Entry")}
        ORDER BY posting_date DESC, posting_time DESC, creation DESC LIMIT %(limit)s""",
        {"item": item_code, "store": store, "last": last, "limit": limit}, as_dict=True)
    entries = [r.voucher_no for r in rows if r.voucher_type == "Stock Entry"]
    lines = [r.voucher_detail_no for r in rows if r.voucher_type == "Stock Entry"]
    purposes = _pairs("Stock Entry", entries, "purpose")
    places = {r.name: r for r in frappe.get_all(
        "Stock Entry Detail", filters={"name": ["in", lines]}, fields=["name", "s_warehouse", "t_warehouse"], limit_page_length=0)} if lines else {}
    others = {w for p in places.values() for w in (p.s_warehouse, p.t_warehouse) if w and w != store}
    # Only name the other end of a transfer when the person may see that place.
    visible = {w.name: w.warehouse_name for w in frappe.get_list(
        "Warehouse", filters={"name": ["in", list(others)]}, fields=["name", "warehouse_name"], limit_page_length=0)} if others else {}
    names = _pairs("User", {r.owner for r in rows}, "full_name")
    counts = set(frappe.get_all(COUNT_LINE, filters={"stock_entry": ["in", entries]}, pluck="stock_entry", limit_page_length=0)) \
        if entries and frappe.db.table_exists(COUNT_LINE) else set()
    out = []
    for r in rows:
        place = places.get(r.voucher_detail_no)
        other = next((w for w in (place.s_warehouse, place.t_warehouse) if w and w != store), None) if place else None
        out.append({
            "voucher_type": r.voucher_type, "document": r.voucher_no, "purpose": purposes.get(r.voucher_no), "from_count": r.voucher_no in counts,
            "change": flt(r.actual_qty), "after": flt(r.qty_after_transaction), "date": str(r.posting_date), "time": str(r.posting_time).split(".")[0].zfill(8),
            "who": names.get(r.owner) or r.owner, "other": visible.get(other, "another place") if other else None,
        })
    return out


def _pairs(doctype, names, field):
    names = list(names)
    return dict(frappe.get_all(doctype, filters={"name": ["in", names]}, fields=["name", field], as_list=True, limit_page_length=0)) if names else {}
