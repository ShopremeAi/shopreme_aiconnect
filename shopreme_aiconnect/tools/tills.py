import re

from datetime import timedelta

from frappe.utils import cint, flt, now_datetime

from shopreme_aiconnect.errors import Refused
from shopreme_aiconnect.platform_layer import sync
from shopreme_aiconnect.platform_layer.stores import currency
from shopreme_aiconnect.tools import given, tool
from shopreme_aiconnect.tools.sales import NUMBER, TEXT, WHOLE, answers, table

YES = {"type": "boolean"}
TEXTS = {"type": "array", "items": TEXT}
A_DAY = 24  # hours a shift may stay open before it looks stuck
FILING = timedelta(minutes=15)  # filing takes seconds, a big shift a few minutes


def _setups(stores):
    if not sync.ready():
        raise Refused("This Shopreme does not keep records about its tills yet. A Shopreme administrator can update it.")
    mine = given.stores(stores)
    return mine, sync.profiles(mine)


def _at(value):
    return str(value).split(".")[0] if value else ""


def _hours(since):
    return flt((now_datetime() - since).total_seconds() / 3600, 1)


@tool(
    name="get_tills",
    title="Tills and their last contact",
    description=(
        "Every till of the stores, and when it last reached Shopreme, quietest first. Use it when sales look too low or missing: a till that is offline keeps its sales until it is back. "
        "hours_silent counts since the last contact; a till that is switched off at night is silent too, so compare with the store's opening hours. "
        "Shopreme does not know how many sales a silent till holds. waiting, failed and oldest_waiting are given only when the till reported some: when they are missing, that is unknown, never zero. "
        "linked false means the till was released and can't send anything. For what was refused use get_refused_records, for shifts get_unfiled_shifts."
    ),
    takes={"stores": given.STORES},
    returns=answers(now=TEXT, rows=table({
        "till": TEXT, "store": TEXT, "store_name": TEXT, "device": TEXT, "linked": YES, "last_contact": TEXT, "hours_silent": NUMBER,
        "waiting": WHOLE, "failed": WHOLE, "oldest_waiting": TEXT, "app_version": TEXT,
    }, required=("till", "store", "linked"))),
)
def get_tills(stores=None):
    mine, setups = _setups(stores)
    rows = []
    for t in sync.tills(setups):
        store = setups[t.pos_profile].warehouse
        row = {"till": t.pos_profile, "store": store, "store_name": mine[store]["name"], "device": t.device_name or t.name, "linked": bool(t.enabled)}
        if t.last_contact:
            row.update(last_contact=_at(t.last_contact), hours_silent=max(_hours(t.last_contact), 0))
        if cint(t.pending) or cint(t.failed) or t.oldest_unsent:
            row.update(waiting=cint(t.pending), failed=cint(t.failed))
            if t.oldest_unsent:
                row["oldest_waiting"] = _at(t.oldest_unsent)
        if t.app_version:
            row["app_version"] = t.app_version
        rows.append(row)
    rows.sort(key=lambda r: (not r["linked"], r.get("last_contact", ""), r["till"]))
    return {"now": _at(now_datetime()), "rows": rows}


@tool(
    name="get_unfiled_shifts",
    title="Shifts that are not filed",
    description=(
        "Shifts whose sales are not filed in the accounts and stock records yet, the ones that look stuck first. Use it for a shift that is stuck, won't close or won't sync. "
        "state: open = no closing has reached Shopreme; closed = the closing arrived but its sales are not filed; no_shift = sales that belong to no open shift. "
        "Shopreme can't see whether the cashier pressed close on the till, so stuck is a sign and not proof: signs says why. An open shift of today is normal. "
        "problems lists what Shopreme found that stops the filing, or will when the shift closes, and what to do. "
        "When a stuck shift has no problems listed, say that Shopreme found none, that the exact reason is in the till's sync status, and ask for that message. Never invent one. "
        "These sales are already counted in the sales and stock figures here: they are late, not lost. Amounts include tax. "
        "Never suggest deleting or cancelling a shift or its sales, or setting the till up again: that can lose sales and the cash count."
    ),
    takes={"stores": given.STORES, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Most shifts to return. Default: 50."}},
    returns=answers(now=TEXT, stuck=WHOLE, more_rows=WHOLE, rows=table({
        "till": TEXT, "store": TEXT, "store_name": TEXT, "cashier": TEXT, "state": {"type": "string", "enum": ["open", "closed", "no_shift"]},
        "shift": TEXT, "closing": TEXT, "started": TEXT, "first_sale": TEXT, "last_sale": TEXT, "sales": WHOLE, "refunds": WHOLE, "amount": NUMBER, "currency": TEXT,
        "stuck": YES, "signs": TEXTS, "problems": TEXTS, "till_last_contact": TEXT,
    }, required=("till", "store", "cashier", "state", "sales", "refunds", "amount", "stuck", "signs", "problems"))),
)
def get_unfiled_shifts(stores=None, limit=50):
    limit = given.number(limit, 200)
    mine, setups = _setups(stores)
    if not setups:
        return {"now": _at(now_datetime()), "stuck": 0, "more_rows": 0, "rows": []}
    opened, starts = sync.openings(setups)  # also checks that this person may see shifts
    shifts = _together(sync.unfiled_sales(setups), sync.closings(setups), opened)
    problems = _problems(shifts, setups)
    names = sync.people({s["cashier"] for s in shifts})
    contact = sync.last_contacts(setups)
    rows = []
    for i, s in enumerate(shifts):
        setup = setups[s["setup"]]
        signs = _signs(s, starts)
        full, sells = names.get(s["cashier"], (s["cashier"], True))
        if not sells:
            problems[i].append(f"{full} is no longer a POS user, so Shopreme refuses this cashier's closing. Tick POS User on this person until the shift is filed.")
        if s["state"] != "closed" and s["setup"] not in contact:
            problems[i].append("No linked till uses this till's setup now, so nothing can send the closing. Contact Shopreme support before linking another till: the shift's cash count is on the old one.")
        row = {"till": s["setup"], "store": setup.warehouse, "store_name": mine[setup.warehouse]["name"], "cashier": full, "state": s["state"],
               "sales": s["sales"], "refunds": s["refunds"], "amount": flt(s["amount"], 3) or 0, "currency": currency(setup.company) or "",
               "stuck": bool(signs), "signs": signs, "problems": problems[i]}
        for field, value in (("shift", s["shift"]), ("closing", s["closing"]), ("started", _at(s["started"])), ("first_sale", _at(s["first"])),
                             ("last_sale", _at(s["last"])), ("till_last_contact", _at(contact.get(s["setup"])))):
            if value:
                row[field] = value
        rows.append(row)
    rows.sort(key=lambda r: (not r["stuck"], not r["problems"], r.get("started") or r.get("first_sale", ""), r["till"]))
    return {"now": _at(now_datetime()), "stuck": sum(r["stuck"] for r in rows), "more_rows": max(len(rows) - limit, 0), "rows": rows[:limit]}


def _together(sales, closed, opened):
    """One entry per shift. A sale belongs to the cashier's last shift on that till that had started by then."""
    shifts, by_shift = [], {}
    for o in opened:
        by_shift[o.name] = {"setup": o.pos_profile, "cashier": o.user, "state": "open", "shift": o.name, "closing": None, "started": o.started, "keys": []}
    for key, s in sorted(sales.items(), key=lambda x: x[1]["first"]):
        setup, cashier, _ = key
        if key in closed:
            name, status, saved = closed[key]
            entry = {"setup": setup, "cashier": cashier, "state": "closed", "shift": None, "closing": name, "started": None, "keys": [], "failed": status == "Failed", "saved": saved}
            shifts.append(entry)
        else:
            own = [o for o in opened if o.pos_profile == setup and o.user == cashier and o.started <= s["first"]]
            entry = by_shift[own[-1].name] if own else {"setup": setup, "cashier": cashier, "state": "no_shift", "shift": None, "closing": None, "started": None, "keys": []}
            if not own:
                shifts.append(entry)
        entry["keys"].append(key)
        entry["first"] = min(entry.get("first") or s["first"], s["first"])
        entry["last"] = max(entry.get("last") or s["last"], s["last"])
        for f in ("sales", "refunds", "amount"):
            entry[f] = entry.get(f, 0) + s[f]
    shifts += by_shift.values()
    for s in shifts:
        for f, nothing in (("first", None), ("last", None), ("sales", 0), ("refunds", 0), ("amount", 0)):
            s.setdefault(f, nothing)
    return shifts


def _signs(s, starts):
    if s["state"] == "closed":
        if s["failed"]:
            return ["Shopreme tried to file it and failed."]
        return [f"Closed at {_at(s['saved'])} and still not filed."] if now_datetime() - s["saved"] > FILING else []
    if s["state"] == "no_shift":
        return ["These sales belong to no open shift, so no closing will file them."]
    signs = []
    later = [start for setup, _, start in starts if setup == s["setup"] and start > s["started"]]
    if later:
        signs.append(f"A newer shift started on this till at {_at(min(later))}.")
    if _hours(s["started"]) > A_DAY:
        signs.append(f"It started {round(_hours(s['started']))} hours ago.")
    return signs


def _problems(shifts, setups):
    """What would stop each shift from being filed."""
    used, needs = sync.unfiled_payments(setups), sync.unfiled_items(setups)
    accounts = sync.payment_accounts({(how, setups[key[0]].company) for key, hows in used.items() for how in hows})
    out = []
    for s in shifts:
        found = []
        if s.get("failed"):
            found.append(f"Shopreme could not file closing {s['closing']}. The reason is on that closing in Shopreme; correct it, then press Retry there.")
        for how in sorted({h for key in s["keys"] for h in used.get(key, ())}):
            company = setups[s["setup"]].company
            account = accounts.get((how, company))
            fix = "Choose a cash or bank account for it in Shopreme, then retry the closing on the till. The sales already made need no change."
            if account is None:
                found.append(f"Payment type {how} has no account for {company}. {fix}")
            elif account in ("Receivable", "Payable"):
                found.append(f"Payment type {how} is set to an account of customers or suppliers. {fix}")
        need = {}
        for key in s["keys"]:
            for pair, quantity in needs.get(key, {}).items():
                need[pair] = need.get(pair, 0) + quantity
        lacking = sync.short(need)
        labels = sync.item_names({i for i, _ in lacking})
        for (item, store), (needed, has) in sorted(lacking.items())[:5]:
            found.append(f"Not enough stock of {labels.get(item) or item} ({item}) in the stock records of {store}: the shift sold {needed:g}, the records have {has:g}. Save the missing delivery, transfer or count.")
        if len(lacking) > 5:
            found.append(f"{len(lacking) - 5} more items are short of stock in the same way.")
        out.append(found)
    for i, s in enumerate(shifts):  # the till sends a cashier's newest closing first
        newer = [n for n in shifts if n is not s and n["state"] == "open" and s["state"] == "open" and n["sales"]
                 and (n["setup"], n["cashier"]) == (s["setup"], s["cashier"]) and n["started"] > s["started"]]
        if newer:
            out[i].append(f"The same cashier has a newer shift on this till that is not filed, started {_at(newer[0]['started'])}. That one must be closed first.")
    return out


TRY_AGAIN = "Then retry it from the till's sync status."
# What the refusal says, what we say, and what to do. The original text is never passed on. A group named `about` is an item or record ID.
REASONS = (
    (r"deadlock|lock wait|timed? ?out|lost connection|gone away|modified after you have opened|too many connections",
     "Shopreme was busy.", "The till tries again by itself. Check again in a few minutes."),
    (r"cannot return more than|cannot be returned since", "The refund gives back more of an item than the sale's line had.",
     "Compare the refund with its sale and earlier refunds of it. If the refund is right, contact Shopreme support."),
    (r"\bitem:? (?P<about>\S.{0,100}?) not found|could not find .*item(?: code)?: (?P<about2>[^,<]{1,100})", "An item in it no longer exists in Shopreme under that ID.",
     f"Create the item again with the same ID, or rename it back. {TRY_AGAIN}"),
    (r"end of life", "An item in it has passed its end date.", f"Move the item's end date. {TRY_AGAIN}"),
    (r"no stock in warehouse|not available under|available .*needed|needed in warehouse|insufficient|not enough|negative stock",
     "The store's stock records have too little of an item.", f"Save the missing delivery, transfer or count. {TRY_AGAIN}"),
    (r"is not a pos user", "The cashier is no longer a POS user.", f"Tick POS User on that person. {TRY_AGAIN}"),
    (r"unknown cashier|did not say which cashier", "Shopreme does not know the cashier.", "Check that the person still exists in Shopreme, or contact Shopreme support."),
    (r"linked to pos profile|no pos profile found", "It was made under another till setup than the one this till is linked to now.", "Contact Shopreme support. Don't link the till again."),
    (r"cash customer", "It uses the store's walk-in customer for something that needs a named customer, or tries to change that customer.",
     "Correct it on the till with a named customer, or contact Shopreme support."),
    (r"already open|existing pos opening|already has an open", "The cashier or till already has another shift open in Shopreme.", "Use get_unfiled_shifts to find that shift. It must be closed first."),
    (r"no open pos opening", "Its shift is not open in Shopreme.", "Check whether the shift's opening was refused too; that comes first."),
    (r"default cash or bank account|mode of payment", "A payment type has no account, or is missing.", f"Set a cash or bank account for the payment type. {TRY_AGAIN}"),
    (r"partial payment|payments? amount|amount must be|not completed", "The payments do not match the total.", "Compare the payments with the sale on the till, then contact Shopreme support."),
    (r"serial|batch no|batch bundle", "A serial or batch number is missing or wrong.", f"Check the item's serial or batch numbers. {TRY_AGAIN}"),
    (r"fiscal year|frozen|closed? (?:accounting )?period|period clos", "The accounts are closed for its date, or there is no accounting year for it.", f"Ask the accountant to open that date. {TRY_AGAIN}"),
    (r"uom|conversion factor", "The unit an item was sold in is not set up on the item.", f"Add that unit to the item. {TRY_AGAIN}"),
    (r"permission|not permitted|may not", "The till's account may not save it.", "Contact Shopreme support."),
    (r"could not find", "It names a record that no longer exists in Shopreme.", "Check for a customer, tax or price list that was renamed or deleted recently, or contact Shopreme support."),
)
OTHER = ("Another reason, which Shopreme support can look up.", "Give support the till and the number: hello@shopreme.ai.")
SAVED = re.compile(r"duplicate offline transaction id|already synced as", re.I)


def reason(error):
    """(reason, what to do, the item or record it is about) in our own words."""
    said = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", error))
    for pattern, why, fix in REASONS:
        found = re.search(pattern, said, re.I)
        if found:
            about = next((v for v in found.groupdict().values() if v), None)
            return why, fix, about.strip() if about else None
    return (*OTHER, None)


@tool(
    name="get_refused_records",
    title="Records Shopreme refused",
    description=(
        "Sales, refunds, shift openings and customers that a till sent, that Shopreme refused, and that are still not in Shopreme: newest first, with the reason and what to do. "
        "These sales and refunds are NOT in the sales and stock figures: say so. One row is one record, however often the till tried. "
        "A refused refund or sale also holds up the closing of its shift. "
        "Refused closings are not kept here: use get_unfiled_shifts for those. Records are kept 30 days; those of a till that was replaced by another are not included. An empty list does not mean the tills sent everything: a silent till shows in get_tills. "
        "complete false means there were too many refusals to read them all: ask for fewer days or stores."
    ),
    takes={
        "stores": given.STORES,
        "days": {"type": "integer", "minimum": 1, "maximum": 30, "description": "How far back to look. Default: 7."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Most records to return. Default: 50."},
    },
    returns=answers(from_time=TEXT, complete=YES, more_rows=WHOLE, rows=table({
        "till": TEXT, "store": TEXT, "store_name": TEXT, "kind": TEXT, "number": TEXT, "reason": TEXT, "what_to_do": TEXT, "about": TEXT,
        "first_refused": TEXT, "last_refused": TEXT, "tries": WHOLE,
    }, required=("till", "store", "kind", "number", "reason", "what_to_do", "last_refused", "tries"))),
)
def get_refused_records(stores=None, days=7, limit=50):
    days, limit = given.number(days, 30, "days"), given.number(limit, 200)
    mine, setups = _setups(stores)
    since = now_datetime() - timedelta(days=days)
    found, complete = sync.refusals(setups, since)
    found = sorted((r for r in found if not SAVED.search(r["error"])), key=lambda r: r["last"], reverse=True)
    rows = []
    for r in found[:limit]:
        why, fix, about = reason(r["error"])
        store = setups[r["setup"]].warehouse
        rows.append({"till": r["setup"], "store": store, "store_name": mine[store]["name"], "kind": r["kind"], "number": r["number"], "reason": why, "what_to_do": fix,
                     "first_refused": _at(r["first"]), "last_refused": _at(r["last"]), "tries": r["tries"], **({"about": about} if about else {})})
    return {"from_time": _at(since), "complete": complete, "more_rows": len(found) - len(rows), "rows": rows}
