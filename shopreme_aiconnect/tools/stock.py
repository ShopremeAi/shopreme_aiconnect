from frappe.utils import add_days, date_diff, flt, nowdate

from shopreme_aiconnect.errors import Refused
from shopreme_aiconnect.platform_layer import stock
from shopreme_aiconnect.tools import given, tool
from shopreme_aiconnect.tools.sales import NUMBER, TEXT, WHOLE, answers, table

SHOW = ("all", "low", "out", "below_zero")
SALES = {"Sales Invoice", "Delivery Note", "POS Invoice"}
RECEIPTS = {"Purchase Receipt", "Purchase Invoice"}
TRANSFERS = {"Material Transfer", "Send to Warehouse", "Receive at Warehouse"}
COUNT = "Stock Reconciliation"


def _quantity(value):
    return flt(value, 3) or 0


@tool(
    name="get_stock",
    title="Stock",
    description=(
        "Stock on hand per item and store. Use it to find an item, to see what is low, out of stock or below zero, and to say what to reorder. "
        "show=low lists items at or below the reorder level set in Shopreme, emptiest first, with the usual order and what is already on order: "
        "check on_order before suggesting an order. An item without a reorder level is never low. "
        "On hand already takes off till sales of shifts that are not closed yet; sales a till has not sent yet are not known. Costs are not included."
    ),
    takes={
        "stores": given.STORES,
        "search": {"type": "string", "description": "Words in the item's name or ID. All of them must match."},
        "barcode": {"type": "string", "description": "One exact barcode."},
        "show": {"type": "string", "enum": list(SHOW), "description": "Default: all, highest stock first."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "Most rows to return. Default: 50."},
    },
    returns=answers(rows=table({
        "item": TEXT, "item_name": TEXT, "store": TEXT, "store_name": TEXT, "unit": TEXT, "on_hand": NUMBER, "available": NUMBER,
        "on_order": NUMBER, "reorder_level": NUMBER, "usual_order": NUMBER,
    }, required=("item", "item_name", "store", "on_hand")), more_rows=WHOLE, reorder_levels_set=WHOLE),
)
def get_stock(stores=None, search=None, barcode=None, show="all", limit=50):
    limit = given.number(limit, 500)
    given.one_of(show, SHOW, "show")
    search, barcode = given.text(search, "search"), given.text(barcode, "barcode")
    mine = given.stores(stores)
    levels = stock.reorder_levels(mine)
    wanted = stock.find_items(search, barcode) if search or barcode else None
    if show == "low":
        wanted = sorted({i for i, _ in levels} & set(wanted if wanted is not None else {i for i, _ in levels}))
    found = stock.figures(mine, wanted)
    if wanted is not None and show != "below_zero":  # an item the store never had has no record: it has none
        for pair in ((i, s) for i in wanted for s in mine):
            if show != "low" or pair in levels:
                found.setdefault(pair, {"on_hand": 0, "available": 0, "on_order": 0})
    keep = {
        "all": lambda pair, f: wanted is not None or f["on_hand"],
        "low": lambda pair, f: pair in levels and f["on_hand"] <= levels[pair][0],
        "out": lambda pair, f: f["on_hand"] <= 0,
        "below_zero": lambda pair, f: f["on_hand"] < 0,
    }[show]
    chosen = {pair: f for pair, f in found.items() if keep(pair, f)}
    about = stock.details({i for i, _ in chosen})
    orderable = show in ("low", "out")
    rows = []
    for (item, store), f in chosen.items():
        d = about.get(item)
        if not d or not d["stocked"] or (orderable and not d["current"]):
            continue
        row = {"item": item, "item_name": d["name"], "store": store, "store_name": mine[store]["name"], "unit": d["unit"],
               "on_hand": _quantity(f["on_hand"]), "available": _quantity(f["available"]), "on_order": _quantity(f["on_order"])}
        if (item, store) in levels:
            row["reorder_level"], row["usual_order"] = (_quantity(v) for v in levels[(item, store)])
        rows.append(row)
    order = {
        "all": lambda r: -r["on_hand"], "low": lambda r: r["on_hand"] / r["reorder_level"],
        "out": lambda r: r["on_hand"], "below_zero": lambda r: r["on_hand"],
    }[show]
    rows.sort(key=lambda r: (order(r), r["item_name"], r["store_name"]))
    return {"rows": rows[:limit], "more_rows": max(len(rows) - limit, 0), "reorder_levels_set": len(levels)}


PACE = ("running_out", "slow", "not_selling")


@tool(
    name="get_stock_pace",
    title="Running out, slow and not selling",
    description=(
        "How fast each item sells in each store beside the stock left. show=running_out: items that sell and will last at most within_days, or are out already, "
        "soonest first; check on_order before suggesting an order. show=slow: items that sell, longest-lasting stock first. "
        "show=not_selling: stock with no sales in the period after refunds, most units first; last_sold is missing when it never sold there. "
        "days_left carries on the average per day, counting today: a simple estimate that ignores seasons and offers, so say it is one. "
        "slow and not_selling leave out stock that had none when the period began, so that new deliveries are not blamed: arrived_since says how many were left out. "
        "In running_out such an item has new_in_period true, and its average counts only the days since it arrived: days_counted. With few days the estimate is rough: say so. "
        "An item can be slow in one store and run out in another: suggest a transfer when it helps. "
        "Quantities are in each item's own unit and include items sold inside bundles and back-office sales; sales a till has not sent yet are not known. "
        "Costs are not included. For best sellers use get_sales."
    ),
    takes={
        "show": {"type": "string", "enum": list(PACE)}, "stores": given.STORES,
        "days": {"type": "integer", "minimum": 7, "maximum": 365, "description": "Length of the period, ending today. Default: 28 for running_out, 60 for the others."},
        "within_days": {"type": "integer", "minimum": 1, "maximum": 90, "description": "Only for running_out. Default: 14."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 300, "description": "Most rows to return. Default: 50."},
    },
    needs=["show"],
    returns=answers(from_date=TEXT, to_date=TEXT, days=WHOLE, rows=table({
        "item": TEXT, "item_name": TEXT, "store": TEXT, "store_name": TEXT, "unit": TEXT, "on_hand": NUMBER, "on_order": NUMBER, "sold": NUMBER,
        "per_day": NUMBER, "days_counted": WHOLE, "days_left": NUMBER, "last_sold": TEXT, "new_in_period": {"type": "boolean"}, "discontinued": {"type": "boolean"},
    }, required=("item", "item_name", "store", "on_hand", "sold")), more_rows=WHOLE, arrived_since=WHOLE),
)
def get_stock_pace(show, stores=None, days=None, within_days=None, limit=50):
    given.one_of(show, PACE, "show")
    days = given.number(days if days is not None else 28 if show == "running_out" else 60, 365, "days", 7)
    if within_days is not None and show != "running_out":
        raise Refused("within_days is only for show=running_out.")
    within = given.number(within_days if within_days is not None else 14, 90, "within_days")
    limit = given.number(limit, 300)
    mine = given.stores(stores)
    first = add_days(nowdate(), 1 - days)
    found = stock.figures(mine)  # also checks that this person may see stock
    sold = stock.sold(mine, first)
    before = stock.had_stock(mine, first)
    moved = stock.first_moved(mine, first) if show == "running_out" else {}
    chosen = {}
    for pair, f in found.items():
        on_hand, out = _quantity(f["on_hand"]), _quantity(sold.get(pair, 0))
        # An item that came in last week is judged by that week, not by the weeks it wasn't there.
        counted = days if pair in before or pair not in moved else max(date_diff(nowdate(), moved[pair]) + 1, 1)
        left = max(on_hand, 0) / (out / counted) if out > 0 else None
        if {"running_out": left is not None and left <= within, "slow": left is not None and on_hand > 0, "not_selling": left is None and on_hand > 0}[show]:
            chosen[pair] = {"on_hand": on_hand, "on_order": _quantity(f["on_order"]), "sold": out, "left": left, "counted": counted}
    about = stock.details({i for i, _ in chosen})
    chosen = {p: f for p, f in chosen.items() if p[0] in about and about[p[0]]["stocked"] and (show != "running_out" or about[p[0]]["current"])}
    arrived = 0
    if show != "running_out":
        arrived = len(chosen.keys() - before)
        chosen = {p: f for p, f in chosen.items() if p in before}
    order = {
        "running_out": lambda f: (f["left"], -f["sold"]), "slow": lambda f: (-f["left"], -f["on_hand"]), "not_selling": lambda f: (-f["on_hand"],),
    }[show]
    ranked = sorted(chosen.items(), key=lambda c: (*order(c[1]), about[c[0][0]]["name"], c[0]))
    last = stock.last_sold([p for p, _ in ranked[:limit]]) if show == "not_selling" else {}
    rows = []
    for (item, store), f in ranked[:limit]:
        d = about[item]
        row = {"item": item, "item_name": d["name"], "store": store, "store_name": mine[store]["name"], "unit": d["unit"] or "",
               "on_hand": f["on_hand"], "on_order": f["on_order"], "sold": f["sold"]}
        if f["left"] is not None:
            row.update(per_day=_quantity(f["sold"] / f["counted"]), days_counted=f["counted"], days_left=flt(f["left"], 1))
        if (item, store) in last:
            row["last_sold"] = last[(item, store)]
        if show == "running_out" and (item, store) not in before:
            row["new_in_period"] = True
        if not d["current"]:
            row["discontinued"] = True
        rows.append(row)
    return {"from_date": str(first), "to_date": nowdate(), "days": days, "rows": rows, "more_rows": len(ranked) - len(rows), "arrived_since": arrived}


def kind(entry):
    """The movement in words staff know."""
    source, quantity = entry["voucher_type"], entry["change"]
    if entry["from_count"] or source == COUNT:
        return "count"
    if source in SALES:
        return "refund" if quantity > 0 else "sale"
    if source in RECEIPTS:
        return "return to supplier" if quantity < 0 else "received from supplier"
    if entry["purpose"] in TRANSFERS:
        return "transfer in" if quantity > 0 else "transfer out"
    return "received" if entry["purpose"] == "Material Receipt" else "adjustment"


def with_changes(entries):
    """Newest first. A count sets the stock instead of changing it, so its change is the difference with the entry before it."""
    out = []
    for i, entry in enumerate(entries):
        if entry["voucher_type"] == COUNT:
            entry = {**entry, "change": entry["after"] - (entries[i + 1]["after"] if i + 1 < len(entries) else 0)}
        out.append(entry)
    return out


@tool(
    name="get_stock_movements",
    title="Stock movements of an item",
    description=(
        "What changed the stock of one item in one store, newest first: sales, refunds, supplier deliveries, transfers, counts and adjustments, "
        "with the quantity, who saved it and the stock after it. Use it to explain missing or extra stock. "
        "Till sales appear only when their shift is closed, all under one document; sold_not_filed is what open shifts have sold since."
    ),
    takes={
        "item": {"type": "string", "description": "Item ID from get_stock."}, "store": {"type": "string", "description": "Store ID from get_my_access."},
        "from_date": given.DATE, "to_date": given.DATE,
        "limit": {"type": "integer", "minimum": 1, "maximum": 300, "description": "Most movements to return. Default: 50."},
    },
    needs=["item", "store", "from_date", "to_date"],
    returns=answers(
        item=TEXT, item_name=TEXT, store=TEXT, unit=TEXT, on_hand_now=NUMBER, sold_not_filed=NUMBER, more_movements={"type": "boolean"},
        movements=table({"date": TEXT, "time": TEXT, "kind": TEXT, "change": NUMBER, "stock_after": NUMBER, "who": TEXT, "document": TEXT, "other_place": TEXT},
                        required=("date", "kind", "change", "stock_after"))),
)
def get_stock_movements(item, store, from_date, to_date, limit=50):
    first, last = given.days(from_date, to_date)
    limit = given.number(limit, 300)
    item, store = given.text(item, "item"), given.text(store, "store")
    given.stores([store])
    found = stock.item(item)
    if not found:
        raise Refused("There is no such item, or this person can't see it. Use get_stock with search to find its ID.")
    if not found.is_stock_item:
        raise Refused("Shopreme does not keep stock of this item.")
    # One more than asked for: a count needs the entry before it.
    entries = with_changes(stock.movements(found.name, store, last, limit + 1))
    inside = [e for e in entries if e["date"] >= str(first)]
    now = stock.figures([store], [found.name]).get((found.name, store), {"on_hand": 0, "not_filed": 0})
    return {
        "item": found.name, "item_name": found.item_name or found.name, "store": store, "unit": found.stock_uom,
        "on_hand_now": _quantity(now["on_hand"]), "sold_not_filed": _quantity(now["not_filed"]), "more_movements": len(inside) > limit,
        "movements": [
            {"date": e["date"], "time": e["time"], "kind": kind(e), "change": _quantity(e["change"]), "stock_after": _quantity(e["after"]),
             "who": e["who"], "document": e["document"], **({"other_place": e["other"]} if e["other"] else {})}
            for e in inside[:limit]
        ],
    }
