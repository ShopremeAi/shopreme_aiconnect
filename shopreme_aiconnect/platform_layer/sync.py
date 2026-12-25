"""What the tills sent, what was refused, and shifts whose sales are not filed yet.

The records about tills come from shopreme_core. A site can run without them, so check ready() first.
"""

import json

import frappe
from frappe.utils import convert_utc_to_system_timezone, flt, now_datetime

from shopreme_aiconnect.platform_layer.records import allowed

TILL, SENT = "Shopreme Till", "Shopreme Sync Batch"
NUMBER, SHIFT_ON_TILL = "custom_shopreme_offline_pos_transaction_id", "custom_shopreme_offline_pos_session_id"
SALE, LINE, PAID = "`tabPOS Invoice`", "`tabPOS Invoice Item`", "`tabSales Invoice Payment`"
KINDS = {"Sales Invoice": "sale", "Sales Invoice Return": "refund", "POS Opening Entry": "shift opening", "Customer": "customer"}
MOST = 3000  # refused deliveries read for one question


def ready():
    return bool(frappe.db.table_exists(TILL) and frappe.db.table_exists(SENT) and frappe.get_meta("POS Invoice").has_field(SHIFT_ON_TILL))


def profiles(stores):
    """{till setup: its store and company}. Only for stores the person may see."""
    rows = frappe.get_all("POS Profile", filters={"warehouse": ["in", list(stores)]}, fields=["name", "warehouse", "company"], limit_page_length=0)
    return {r.name: r for r in rows}


def tills(setups):
    """Every till of these setups, as the person may see them."""
    allowed(TILL)
    return frappe.get_list(TILL, filters={"pos_profile": ["in", list(setups)]}, order_by="pos_profile asc", limit_page_length=0, fields=[
        "name", "pos_profile", "enabled", "device_name", "last_contact", "pending", "failed", "oldest_unsent", "app_version"]) if setups else []


def last_contacts(setups):
    """{till setup: when its till last reached Shopreme}. Check access to shifts first."""
    rows = frappe.get_all(TILL, filters={"pos_profile": ["in", list(setups)], "enabled": 1}, fields=["pos_profile", "last_contact"], limit_page_length=0) if setups else []
    return {r.pos_profile: r.last_contact for r in rows}


# Shifts not filed

def _not_filed():
    return f"""{SALE}.docstatus = 1 AND IFNULL({SALE}.consolidated_invoice, '') = ''
        AND {SALE}.pos_profile IN %(setups)s AND {allowed("POS Invoice")}"""


KEY = f"{SALE}.pos_profile, {SALE}.owner, IFNULL({SALE}.{SHIFT_ON_TILL}, '')"


def unfiled_sales(setups):
    """{(till setup, cashier, shift on the till): its sales that are not filed}"""
    rows = frappe.db.sql(
        f"""SELECT {KEY}, MIN(TIMESTAMP({SALE}.posting_date, {SALE}.posting_time)), MAX(TIMESTAMP({SALE}.posting_date, {SALE}.posting_time)),
            SUM({SALE}.is_return = 0), SUM({SALE}.is_return = 1), SUM({SALE}.base_grand_total)
        FROM {SALE} WHERE {_not_filed()} GROUP BY {KEY}""", {"setups": tuple(setups)})
    return {tuple(r[:3]): {"first": r[3], "last": r[4], "sales": int(r[5]), "refunds": int(r[6]), "amount": flt(r[7])} for r in rows}


def unfiled_payments(setups):
    """{shift key: payment types its unfiled sales used}"""
    out = {}
    for *key, how in frappe.db.sql(
        f"""SELECT {KEY}, {PAID}.mode_of_payment FROM {SALE} JOIN {PAID} ON {PAID}.parent = {SALE}.name AND {PAID}.parenttype = 'POS Invoice'
        WHERE {_not_filed()} AND {PAID}.amount != 0 GROUP BY {KEY}, {PAID}.mode_of_payment""", {"setups": tuple(setups)}):
        out.setdefault(tuple(key), set()).add(how)
    return out


def unfiled_items(setups):
    """{shift key: {(item, store): quantity to take out of stock when it is filed}}"""
    out = {}
    for *key, item, store, quantity in frappe.db.sql(
        f"""SELECT {KEY}, {LINE}.item_code, {LINE}.warehouse, SUM({LINE}.stock_qty)
        FROM {SALE} JOIN {LINE} ON {LINE}.parent = {SALE}.name AND {LINE}.parenttype = 'POS Invoice'
        WHERE {_not_filed()} GROUP BY {KEY}, {LINE}.item_code, {LINE}.warehouse""", {"setups": tuple(setups)}):
        out.setdefault(tuple(key), {})[(item, store)] = flt(quantity)
    return out


def closings(setups):
    """{shift key: (closing, its status, when it was saved)} for shifts closed in Shopreme whose sales are still not filed."""
    rows = frappe.db.sql(
        f"""SELECT {KEY}, closing.name, closing.status, closing.creation
        FROM {SALE} JOIN `tabPOS Invoice Reference` part ON part.pos_invoice = {SALE}.name AND part.parenttype = 'POS Closing Entry'
        JOIN `tabPOS Closing Entry` closing ON closing.name = part.parent AND closing.docstatus = 1
        WHERE {_not_filed()} GROUP BY {KEY}, closing.name ORDER BY closing.creation""", {"setups": tuple(setups)})
    return {tuple(r[:3]): r[3:] for r in rows}


def openings(setups):
    """Shifts of these tills that are open in Shopreme, and the start of every later one: ([shift], [(till setup, cashier, start)])"""
    values = {"setups": tuple(setups)}
    opened = frappe.db.sql(
        f"""SELECT name, pos_profile, user, period_start_date AS started FROM `tabPOS Opening Entry`
        WHERE docstatus = 1 AND status = 'Open' AND pos_profile IN %(setups)s AND {allowed("POS Opening Entry")}
        ORDER BY period_start_date""", values, as_dict=True)
    if not opened:
        return [], []
    return opened, frappe.db.sql(
        """SELECT pos_profile, user, period_start_date FROM `tabPOS Opening Entry`
        WHERE docstatus = 1 AND pos_profile IN %(setups)s AND period_start_date > %(first)s""", {**values, "first": opened[0].started})


def payment_accounts(pairs):
    """{(payment type, company): the kind of its account, "" when it has no special kind}. None when no account is set."""
    pairs = set(pairs)
    if not pairs:
        return {}
    rows = frappe.db.sql(
        """SELECT row.parent, row.company, row.default_account, account.account_type
        FROM `tabMode of Payment Account` row LEFT JOIN `tabAccount` account ON account.name = row.default_account
        WHERE row.parenttype = 'Mode of Payment' AND row.parent IN %(how)s""", {"how": tuple({h for h, _ in pairs})})
    found = {(how, company): kind or "" for how, company, account, kind in rows if account}
    return {p: found.get(p) for p in pairs}


def short(needs):
    """{(item, store): (needed, in the stock records)} for stock that filing would take below zero, where that is not allowed."""
    if not needs or frappe.db.get_single_value("Stock Settings", "allow_negative_stock"):
        return {}
    items = {i for i, _ in needs}
    kept = set(frappe.get_all("Item", filters={"name": ["in", list(items)], "is_stock_item": 1, "allow_negative_stock": 0}, pluck="name", limit_page_length=0))
    bins = {(b.item_code, b.warehouse): flt(b.actual_qty) for b in frappe.get_all(
        "Bin", filters={"item_code": ["in", list(items)], "warehouse": ["in", list({s for _, s in needs})]}, fields=["item_code", "warehouse", "actual_qty"], limit_page_length=0)}
    return {pair: (needed, bins.get(pair, 0)) for pair, needed in needs.items()
            if pair[0] in kept and needed > 0 and flt(bins.get(pair, 0) - needed, 6) < 0}


def item_names(items):
    return dict(frappe.get_all("Item", filters={"name": ["in", list(items)]}, fields=["name", "item_name"], as_list=True, limit_page_length=0)) if items else {}


def people(names):
    """{sign-in name: (full name, may still sell on tills)}"""
    if not names:
        return {}
    seller = "custom_shopreme_pos_user" if frappe.get_meta("User").has_field("custom_shopreme_pos_user") else "1"
    rows = frappe.db.sql(f"SELECT name, full_name, {seller} FROM `tabUser` WHERE name IN %(names)s", {"names": tuple(names)})
    return {name: (full or name, bool(sells)) for name, full, sells in rows}


# Refused records

def refusals(setups, since):
    """What the tills sent since then that was refused and still is not in Shopreme, and whether everything was read.

    A till sends a refused record again, so one record can be refused many times: that is one row.
    """
    limit = allowed(SENT)
    where = {t.name: t.pos_profile for t in frappe.get_all(TILL, filters={"pos_profile": ["in", list(setups)]}, fields=["name", "pos_profile"], limit_page_length=0)} if setups else {}
    if not where:
        return [], True
    from_utc = _utc(since)
    values = {"tills": tuple(where), "since": from_utc, "most": MOST + 1}
    rows = frappe.db.sql(
        f"""SELECT terminal_id, doc_type, processed_at, details FROM `tab{SENT}`
        WHERE terminal_id IN %(tills)s AND processed_at >= %(since)s AND error_count + conflict_count > 0 AND {limit}
        ORDER BY processed_at DESC LIMIT %(most)s""", values)
    complete = len(rows) <= MOST
    found, unread = {}, False
    for till, kind, at, details in rows[:MOST]:
        results = _results(details)
        unread = unread or results is None
        for number, result in results or ():
            if result.get("success") or not number:
                continue
            key, at_here = (till, kind, number), _here(at)
            row = found.setdefault(key, {"till": till, "setup": where[till], "type": kind, "kind": KINDS.get(kind, "other record"), "number": number,
                                         "error": str(result.get("error") or ""), "last": at_here, "tries": 0})  # newest first: the newest reason stays
            row["first"], row["tries"] = at_here, row["tries"] + 1
    saved = _saved_sales({k[2] for k in found if k[1] in ("Sales Invoice", "Sales Invoice Return")})
    other = {k[1] for k in found} - {"Sales Invoice", "Sales Invoice Return"}
    later = set()
    if other:
        for till, kind, details in frappe.db.sql(
            f"""SELECT terminal_id, doc_type, details FROM `tab{SENT}`
            WHERE terminal_id IN %(tills)s AND processed_at >= %(since)s AND success_count > 0 AND doc_type IN %(kinds)s AND {limit}""",
            {**values, "kinds": tuple(other)}):
            later |= {(till, kind, number) for number, result in _results(details) or () if result.get("success")}
    return [r for key, r in found.items() if key[2] not in saved and key not in later], complete and not unread


def _results(details):
    """[(number on the till, result)], or None when the record was cut off."""
    try:
        return [(str(o.get("localId") or ""), o.get("result") or {}) for o in json.loads(details or "{}").get("operations") or []]
    except (ValueError, AttributeError):
        return None


def _saved_sales(numbers):
    """The numbers already in Shopreme. A till can save a sale as its number plus a suffix, when the number was taken."""
    numbers = list(numbers)
    out = set()
    for i in range(0, len(numbers), 500):
        part = numbers[i:i + 500]
        out |= {r[0] for r in frappe.db.sql(f"SELECT {NUMBER} FROM {SALE} WHERE {NUMBER} IN %(n)s AND docstatus < 2", {"n": tuple(part)})}
    for number in set(numbers) - out:
        start = number.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "-%"
        if frappe.db.sql(f"SELECT 1 FROM {SALE} WHERE {NUMBER} LIKE %(start)s AND docstatus < 2 LIMIT 1", {"start": start}):
            out.add(number)
    return out


def _here(at):
    """These records are kept in UTC; everything else is in the business's own time."""
    return convert_utc_to_system_timezone(at).replace(tzinfo=None)


def _utc(at):
    now = now_datetime()
    return at - (_here(now) - now)
