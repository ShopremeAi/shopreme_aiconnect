from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from frappe.utils import flt, getdate, nowdate

from shopreme_aiconnect.errors import Refused
from shopreme_aiconnect.platform_layer import sales
from shopreme_aiconnect.platform_layer.stores import currency
from shopreme_aiconnect.tools import given, tool

TEXT, NUMBER, WHOLE = {"type": "string"}, {"type": "number"}, {"type": "integer"}
PARTS = ("store", "day", "month", "hour", "cashier", "item", "item_group")
FIGURES = ("sales", "refunds", "net_sales")
ONCE = (
    " on the day of the sale, in each company's currency. Each sale counts once. "
    "Back-office invoices, and sales a till has not sent yet, are not included: say so when it matters."
)
COUNTED = "Net sales are till sales minus refunds, before tax," + ONCE
MONEY = {"currency": TEXT, "sales": NUMBER, "refunds": NUMBER, "net_sales": NUMBER, "tickets": WHOLE, "refund_tickets": WHOLE}
LABELS = {"store": TEXT, "store_name": TEXT, "day": TEXT, "month": TEXT, "hour": WHOLE, "cashier": TEXT, "item": TEXT, "item_name": TEXT, "quantity": NUMBER, "unit": TEXT, "item_group": TEXT}
ITEM = {"type": "string", "description": "Only this item: an item ID from get_stock or get_sales."}


def table(properties, required=("currency",)):
    return {"type": "array", "items": {"type": "object", "properties": properties, "required": list(required)}}


def answers(**properties):
    return {"type": "object", "properties": properties, "required": list(properties)}


def _money(value):
    return flt(value, 3) or 0  # no "-0"


def _row(found, parts, stores):
    row = {p: found[p] if found[p] is not None else "" for p in parts}
    if "store" in parts:
        row["store_name"] = stores[found["store"]]["name"]
    if "item" in parts:
        row.update(item_name=found["item_name"] or found["item"], quantity=_money(found["quantity"]), unit=found["unit"] or "")
    return {**row, "currency": currency(found["company"]) or "", **{f: _money(found[f]) for f in FIGURES},
            "tickets": int(found["tickets"]), "refund_tickets": int(found["refund_tickets"])}


def _split(stores, period, parts, item):
    """Rows per combination of the parts. Two companies with the same currency can sell the same item: one row for both."""
    out = {}
    for found in sales.totals(stores, *period, parts, item):
        row = _row(found, parts, stores)
        key = (*(row[p] for p in parts), row["currency"])
        if key in out:
            for f in (*FIGURES, "tickets", "refund_tickets", *(["quantity"] if "item" in parts else [])):
                out[key][f] = out[key][f] + row[f] if "tickets" in f else _money(out[key][f] + row[f])
        else:
            out[key] = row
    return list(out.values())


def _together(rows):
    """One total per currency: amounts in different currencies are never added up."""
    out = {}
    for row in rows:
        total = out.setdefault(row["currency"], {"currency": row["currency"], **dict.fromkeys(MONEY.keys() - {"currency"}, 0)})
        for f in total.keys() - {"currency"}:
            total[f] = total[f] + row[f] if "tickets" in f else _money(total[f] + row[f])
    return list(out.values())


@tool(
    name="get_sales",
    title="Sales",
    description=(
        "Till sales, refunds and net sales for a period, as one total or split by store, day, month, hour of the day, cashier, item or item group. "
        "Use it for best sellers, busy hours and trends: split by item, and rank_by quantity for the most units instead of the most money. "
        "Items that sold nothing have no row: get_stock_pace finds those. Split by two at once for a chart, such as day and store. " + COUNTED +
        " Days without sales have no row. more_rows says how many rows did not fit; totals always cover everything."
    ),
    takes={
        "from_date": given.DATE, "to_date": given.DATE, "stores": given.STORES, "item": ITEM,
        "split_by": {"type": "array", "items": {"type": "string", "enum": list(PARTS)}, "maxItems": 2, "description": "Up to two. Leave out for one total."},
        "order": {"type": "string", "enum": ["highest", "lowest"], "description": "By rank_by. Splits by time come in time order instead. Default: highest."},
        "rank_by": {"type": "string", "enum": ["net_sales", "quantity"], "description": "quantity needs a split by item, and counts in each item's own unit. Default: net_sales."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "Most rows to return. Default: 100."},
    },
    needs=["from_date", "to_date"],
    returns=answers(from_date=TEXT, to_date=TEXT, totals=table(MONEY), rows=table({**LABELS, **MONEY}), more_rows=WHOLE),
)
def get_sales(from_date, to_date, stores=None, split_by=None, item=None, order="highest", rank_by="net_sales", limit=100):
    first, last = given.days(from_date, to_date)
    limit, item = given.number(limit, 1000), given.text(item, "item")
    given.one_of(order, ("highest", "lowest"), "order")
    split_by = [] if split_by is None else split_by
    if not isinstance(split_by, list) or len(split_by) > 2 or len({str(p) for p in split_by}) != len(split_by):
        raise Refused("split_by takes up to two different parts.")
    parts = [given.one_of(p, PARTS, "split_by") for p in split_by]
    if given.one_of(rank_by, ("net_sales", "quantity"), "rank_by") == "quantity" and "item" not in parts:
        raise Refused("rank_by quantity needs a split by item.")
    mine = given.stores(stores)
    totals = _together(_row(r, (), mine) for r in sales.totals(mine, first, last, item=item))
    rows = _split(mine, (first, last), parts, item) if parts else []
    rows.sort(key=lambda r: r[rank_by], reverse=order == "highest")
    times = [p for p in parts if p in sales.TIMES]
    if times:
        rows.sort(key=lambda r: [r[t] for t in times])
    return {"from_date": str(first), "to_date": str(last), "totals": totals, "rows": rows[:limit], "more_rows": max(len(rows) - limit, 0)}


BOTH = {"currency": TEXT, "net_sales": NUMBER, "net_sales_before": NUMBER, "change": NUMBER, "change_percent": NUMBER, "tickets": WHOLE, "tickets_before": WHOLE}


def _side_by_side(now, before, key):
    now, before = {key(r): r for r in now}, {key(r): r for r in before}
    out = []
    for k in {**now, **before}:
        a, b = now.get(k), before.get(k)
        row = {f: v for f, v in (a or b).items() if f in LABELS and f not in ("quantity", "unit")}
        new, old = a["net_sales"] if a else 0, b["net_sales"] if b else 0
        row.update(currency=(a or b)["currency"], net_sales=new, net_sales_before=old, change=_money(new - old),
                   tickets=a["tickets"] if a else 0, tickets_before=b["tickets"] if b else 0)
        if old > 0:
            row["change_percent"] = flt((new - old) / old * 100, 1)
        out.append(row)
    return sorted(out, key=lambda r: abs(r["change"]), reverse=True)


@tool(
    name="compare_sales",
    title="Compare two periods",
    description=(
        "Net sales of one period beside an earlier one, with the biggest changes first. Use it to find why sales went up or down: "
        "split by store, item, item group, cashier or hour. Compare periods with the same weekdays and the same length; if one includes today, "
        "today is not over yet. " + COUNTED + " change_percent is missing when there was nothing to compare with."
    ),
    takes={
        "from_date": given.DATE, "to_date": given.DATE, "before_from_date": given.DATE, "before_to_date": given.DATE,
        "stores": given.STORES, "item": ITEM,
        "split_by": {"type": "string", "enum": ["store", "hour", "cashier", "item", "item_group"], "description": "Leave out for totals only."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "Most rows to return. Default: 30."},
    },
    needs=["from_date", "to_date", "before_from_date", "before_to_date"],
    returns=answers(days=WHOLE, days_before=WHOLE, totals=table(BOTH), rows=table({**LABELS, **BOTH}), more_rows=WHOLE),
)
def compare_sales(from_date, to_date, before_from_date, before_to_date, stores=None, split_by=None, item=None, limit=30):
    periods = given.days(from_date, to_date), given.days(before_from_date, before_to_date)
    limit, item = given.number(limit, 500), given.text(item, "item")
    parts = [given.one_of(split_by, ("store", "hour", "cashier", "item", "item_group"), "split_by")] if split_by is not None else []
    mine = given.stores(stores)
    totals = [_together(_row(r, (), mine) for r in sales.totals(mine, *p, item=item)) for p in periods]
    rows = []
    if parts:
        rows = _side_by_side(*(_split(mine, p, parts, item) for p in periods), key=lambda r: (r[parts[0]], r["currency"]))
    lengths = [(last - first).days + 1 for first, last in periods]
    return {"days": lengths[0], "days_before": lengths[1], "totals": _side_by_side(*totals, key=lambda r: r["currency"]),
            "rows": rows[:limit], "more_rows": max(len(rows) - limit, 0)}


@tool(
    name="get_sales_against_target",
    title="Sales against target",
    description=(
        "Each store's net sales beside its target for a period, both with tax. Give a whole month to see whether a store will reach its monthly target: "
        "expected_at_this_pace carries on the average of the days that are over. It is a simple estimate that ignores busy and quiet days, so say it is one. "
        "A store without a target has target 0. net_sales_with_tax is till sales minus refunds, tax included, so it is higher than net_sales in get_sales, "
        "which is before tax. It is counted" + ONCE
    ),
    takes={"from_date": given.DATE, "to_date": given.DATE, "stores": given.STORES},
    needs=["from_date", "to_date"],
    returns=answers(from_date=TEXT, to_date=TEXT, days=WHOLE, days_over=WHOLE, rows=table({
        "store": TEXT, "store_name": TEXT, "currency": TEXT, "target": NUMBER, "net_sales_with_tax": NUMBER, "difference": NUMBER,
        "achieved_percent": NUMBER, "expected_at_this_pace": NUMBER,
    }, required=("store", "target", "net_sales_with_tax"))),
)
def get_sales_against_target(from_date, to_date, stores=None):
    first, last = given.days(from_date, to_date)
    mine = given.stores(stores)
    months, days = months_in(first, last), (last - first).days + 1
    yesterday = getdate(nowdate()) - timedelta(days=1)
    over = max((min(last, yesterday) - first).days + 1, 0)
    sold = _by_store(mine, first, last)
    until = _by_store(mine, first, yesterday) if 0 < over < days else {}
    monthly = sales.targets(mine)
    rows = []
    for name, store in mine.items():
        target, net = _money(monthly.get(name, 0) * months), sold.get(name, 0)
        row = {"store": name, "store_name": store["name"], "currency": currency(store["company"]) or "", "target": target, "net_sales_with_tax": net, "difference": _money(net - target)}
        if target > 0:
            row["achieved_percent"] = flt(net / target * 100, 1)
        if 0 < over < days:
            row["expected_at_this_pace"] = _money(until.get(name, 0) / over * days)
        rows.append(row)
    return {"from_date": str(first), "to_date": str(last), "days": days, "days_over": over, "rows": rows}


def _by_store(mine, first, last):
    """{store: net sales with tax}, as targets include tax."""
    out = {}
    for r in sales.totals(mine, first, last, ("store",)):
        out[r["store"]] = _money(out.get(r["store"], 0) + flt(r["net_sales_with_tax"]))
    return out


def months_in(first: date, last: date):
    """Months in the period, as the Store Wise Sales Target report counts them."""
    span = relativedelta(last + timedelta(days=1), first)
    return span.years * 12 + span.months + span.days / 30.0


@tool(
    name="get_payments",
    title="Payments by type",
    description=(
        "Money taken at the tills for a period by payment type, such as cash or card, per store. Tax is included, and refunds and change are taken off, "
        "so it does not equal net sales. Sales a till has not sent yet are not included."
    ),
    takes={"from_date": given.DATE, "to_date": given.DATE, "stores": given.STORES},
    needs=["from_date", "to_date"],
    returns=answers(from_date=TEXT, to_date=TEXT, rows=table(
        {"store": TEXT, "store_name": TEXT, "payment_type": TEXT, "currency": TEXT, "amount": NUMBER, "tickets": WHOLE},
        required=("store", "payment_type", "currency", "amount"))),
)
def get_payments(from_date, to_date, stores=None):
    first, last = given.days(from_date, to_date)
    mine = given.stores(stores)
    rows = [{"store": r.store, "store_name": mine[r.store]["name"], "payment_type": r.payment_type or "", "currency": currency(r.company) or "",
             "amount": _money(r.amount), "tickets": int(r.tickets)} for r in sales.payments(mine, first, last)]
    rows.sort(key=lambda r: (r["store_name"], -r["amount"]))
    return {"from_date": str(first), "to_date": str(last), "rows": rows}
