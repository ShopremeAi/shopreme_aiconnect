"""What the sales and stock tools count, and for whom. Needs a test site.

Records are written straight to the database, so the tests need no shift or accounts. Everything is undone afterwards.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, nowdate

from shopreme_aiconnect import mcp
from shopreme_aiconnect.errors import Refused
from shopreme_aiconnect.platform_layer import people
from shopreme_aiconnect.tools import TOOLS

A, B, OTHER = "AIC One - T", "AIC Two - T", "AIC Closed - T"
OWNER, MANAGER, NO_SALES = (f"aic-{n}@shopreme.invalid" for n in ("owner", "manager", "nosales"))
TODAY, BEFORE = nowdate(), add_days(nowdate(), -1)
BOTH = {"from_date": BEFORE, "to_date": TODAY}


def put(doctype, name, parent=None, **values):
    doc = frappe.get_doc({"doctype": doctype, "name": name, **values})
    if parent:
        doc.update({"parent": parent[1], "parenttype": parent[0], "parentfield": parent[2]})
    doc.name, doc.flags.name_set = name, True
    doc.db_insert()


def ask(person, tool, **given):
    frappe.set_user(person)
    try:
        found = TOOLS[tool]["run"](**given)
    finally:
        frappe.set_user("Administrator")
    checked(found, TOOLS[tool]["about"]["outputSchema"], tool)
    return found


def checked(value, schema, where):
    """The answer is what the tool promised."""
    kinds = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool}
    assert isinstance(value, kinds[schema["type"]]), f"{where}: {value!r} is not {schema['type']}"
    if schema["type"] == "object":
        assert set(schema["required"]) <= set(value) <= set(schema["properties"]), f"{where}: {sorted(value)}"
        for key, part in value.items():
            checked(part, schema["properties"][key], f"{where}.{key}")
    if schema["type"] == "array":
        for part in value:
            checked(part, schema["items"], where)


class Figures(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        for company, currency in (("AIC Test", "EGP"), ("AIC Test 2", "EGP"), ("AIC Test 3", "USD")):
            put("Company", company, company_name=company, default_currency=currency)
        for store, company, on in ((A, "AIC Test", 1), (B, "AIC Test 2", 1), ("AIC Three - T", "AIC Test 3", 1), (OTHER, "AIC Test", 0)):
            put("Warehouse", store, warehouse_name=store[:-4], company=company, custom_shopreme_retail_store=on, custom_shopreme_store_target=3000)
        for item, level in (("AIC-COLA", 10), ("AIC-CHIPS", 0)):
            put("Item", item, item_code=item, item_name=item.title(), item_group="Drinks", stock_uom="Nos", is_stock_item=1)
            if level:
                put("Item Reorder", f"{item}-r", ("Item", item, "reorder_levels"), warehouse=A, warehouse_reorder_level=level, warehouse_reorder_qty=40)
        put("Bin", "aic-bin-a", item_code="AIC-COLA", warehouse=A, actual_qty=20, ordered_qty=5)
        put("Bin", "aic-bin-b", item_code="AIC-COLA", warehouse=B, actual_qty=7)
        cls.sale("AIC-1", A, BEFORE, [("AIC-COLA", 10, 100)], filed=1, cash=150, change=36)
        cls.sale("AIC-2", A, TODAY, [("AIC-COLA", 12, 120), ("AIC-CHIPS", 1, 20)], cash=100, card=60)
        cls.sale("AIC-3", A, TODAY, [("AIC-COLA", -1, -10)], back=1, cash=-11)
        cls.sale("AIC-4", B, TODAY, [("AIC-COLA", 2, 24)], cash=27, company="AIC Test 2")
        cls.sale("AIC-5", "AIC Three - T", TODAY, [("AIC-COLA", 1, 5)], cash=5, company="AIC Test 3")
        cls.sale("AIC-draft", A, TODAY, [("AIC-COLA", 1, 999)], docstatus=0)
        cls.sale("AIC-cancelled", A, TODAY, [("AIC-COLA", 1, 999)], docstatus=2)
        cls.sale("AIC-hidden", OTHER, TODAY, [("AIC-COLA", 1, 999)])
        for person, roles in ((OWNER, ["Stock User", "Sales User"]), (MANAGER, ["Stock User", "Sales User"]), (NO_SALES, ["Stock User"])):
            frappe.get_doc({"doctype": "User", "email": person, "first_name": person[4:9], "send_welcome_email": 0,
                            "roles": [{"role": r} for r in [people.ROLE, *roles]]}).insert()
        for store in (A, B, "AIC Three - T"):  # the site may have stores of its own
            put("User Permission", f"aic-{store}", user=OWNER, allow="Warehouse", for_value=store, apply_to_all_doctypes=1)
        put("User Permission", "aic-manager", user=MANAGER, allow="Warehouse", for_value=A, apply_to_all_doctypes=1)
        frappe.clear_cache()

    @staticmethod
    def sale(name, store, day, lines, back=0, filed=0, cash=0, card=0, change=0, company="AIC Test", docstatus=1):
        put("POS Invoice", name, docstatus=docstatus, company=company, posting_date=day, posting_time="10:30:00", is_return=back, set_warehouse=store,
            consolidated_invoice="AIC-FILED" if filed else None, base_change_amount=change, account_for_change_amount="Cash - T")
        for i, (item, quantity, money) in enumerate(lines, 1):
            put("POS Invoice Item", f"{name}-{i}", ("POS Invoice", name, "items"), docstatus=docstatus, idx=i, item_code=item, item_name=item.title(),
                item_group="Drinks", warehouse=store, stock_qty=quantity, stock_uom="Nos", base_net_amount=money)
        # Card and cash can share an account: change must still come out of the cash.
        for i, (how, kind, money) in enumerate((("AIC Card", "Bank", card), ("AIC Cash", "Cash", cash)), 1):
            put("Sales Invoice Payment", f"{name}-p{i}", ("POS Invoice", name, "payments"), docstatus=docstatus, idx=i, mode_of_payment=how, type=kind, base_amount=money, account="Cash - T")

    def test_totals_per_currency(self):
        totals = {t["currency"]: t for t in ask(OWNER, "get_sales", **BOTH)["totals"]}
        self.assertEqual({c: t["net_sales"] for c, t in totals.items()}, {"EGP": 254, "USD": 5})
        self.assertEqual([totals["EGP"][f] for f in ("sales", "refunds", "tickets", "refund_tickets")], [264, 10, 3, 1])

    def test_a_manager_gets_only_their_store_in_every_tool(self):
        self.assertEqual(ask(MANAGER, "get_sales", **BOTH)["totals"][0]["net_sales"], 230)
        same = {"before_from_date": BEFORE, "before_to_date": BEFORE}
        self.assertEqual(ask(MANAGER, "compare_sales", from_date=TODAY, to_date=TODAY, **same)["totals"][0]["net_sales"], 130)
        for tool, given in (("get_sales", {**BOTH, "split_by": ["store"]}), ("get_payments", BOTH), ("get_sales_against_target", BOTH), ("get_stock", {})):
            self.assertEqual({r["store"] for r in ask(MANAGER, tool, **given)["rows"]}, {A}, tool)
            for store in (B, OTHER, "No such store"):
                with self.assertRaisesRegex(Refused, "can't see one of those stores"):
                    ask(MANAGER, tool, **{**given, "stores": [A, store]})
        with self.assertRaises(Refused):
            ask(MANAGER, "get_stock_movements", item="AIC-COLA", store=B, **BOTH)

    def test_no_sales_role(self):
        for tool in ("get_sales", "get_payments", "get_sales_against_target"):
            with self.assertRaises(frappe.PermissionError):
                ask(NO_SALES, tool, **BOTH)

    def test_one_shared_sale_opens_nothing(self):
        put("DocShare", "aic-share", user=NO_SALES, share_doctype="POS Invoice", share_name="AIC-1", read=1)
        with self.assertRaises(frappe.PermissionError):
            ask(NO_SALES, "get_sales", **BOTH)

    def test_splits(self):
        rows = ask(OWNER, "get_sales", **BOTH, split_by=["item"])["rows"]
        self.assertEqual([(r["item"], r["currency"], r["net_sales"], r["quantity"]) for r in rows],
                         [("AIC-COLA", "EGP", 234, 23), ("AIC-CHIPS", "EGP", 20, 1), ("AIC-COLA", "USD", 5, 1)])
        rows = ask(MANAGER, "get_sales", **BOTH, split_by=["day", "store"])["rows"]
        self.assertEqual([(r["day"], r["net_sales"]) for r in rows], [(BEFORE, 100), (TODAY, 130)])
        for part in ("month", "hour", "cashier", "item_group"):
            rows = ask(MANAGER, "get_sales", **BOTH, split_by=[part])["rows"]
            self.assertEqual(sum(r["net_sales"] for r in rows), 230, part)
        cut = ask(OWNER, "get_sales", **BOTH, split_by=["item"], order="lowest", limit=1)
        self.assertEqual((cut["rows"][0]["net_sales"], cut["more_rows"]), (5, 2))

    def test_compare(self):
        rows = ask(MANAGER, "compare_sales", from_date=TODAY, to_date=TODAY, before_from_date=BEFORE, before_to_date=BEFORE, split_by="item")["rows"]
        self.assertEqual([(r["item"], r["change"], r.get("change_percent")) for r in rows], [("AIC-CHIPS", 20, None), ("AIC-COLA", 10, 10)])

    def test_payments_less_change(self):
        rows = ask(MANAGER, "get_payments", **BOTH)["rows"]
        self.assertEqual({r["payment_type"]: r["amount"] for r in rows}, {"AIC Cash": 203, "AIC Card": 60})

    def test_target(self):
        end = add_days(BEFORE, 2)
        row = ask(MANAGER, "get_sales_against_target", from_date=BEFORE, to_date=end)["rows"][0]
        self.assertEqual((row["target"], row["net_sales"], row["expected_at_this_pace"]), (300, 230, 300))

    def test_stock_takes_off_open_shifts_only(self):
        stock = {(r["item"], r["store"]): r for r in ask(OWNER, "get_stock", search="aic")["rows"]}
        self.assertEqual(stock[("AIC-COLA", A)]["on_hand"], 9)  # 20, less 12 sold and 1 back
        self.assertEqual(stock[("AIC-COLA", B)]["on_hand"], 5)
        self.assertEqual(stock[("AIC-CHIPS", A)]["on_hand"], -1)
        low = ask(OWNER, "get_stock", show="low")["rows"]
        self.assertEqual([(r["item"], r["store"], r["on_order"], r["usual_order"]) for r in low], [("AIC-COLA", A, 5, 40)])
        below = [(r["item"], r["store"]) for r in ask(OWNER, "get_stock", show="below_zero")["rows"]]
        self.assertEqual(below, [("AIC-CHIPS", A), ("AIC-COLA", "AIC Three - T")])  # the third store sold what it had no record of

    def test_movements(self):
        def moved(name, day, by, change, after, **more):
            put("Stock Ledger Entry", name, item_code="AIC-COLA", warehouse=A, posting_date=day, posting_time="09:00:00", voucher_type=by, voucher_no=name,
                actual_qty=change, qty_after_transaction=after, is_cancelled=0, owner=OWNER, **more)
        moved("AIC-M1", add_days(TODAY, -5), "Purchase Receipt", 40, 40)
        moved("AIC-M2", add_days(TODAY, -3), "Stock Reconciliation", 0, 30)
        moved("AIC-M3", BEFORE, "Sales Invoice", -10, 20)
        found = ask(MANAGER, "get_stock_movements", item="AIC-COLA", store=A, from_date=add_days(TODAY, -4), to_date=TODAY)
        self.assertEqual([(m["kind"], m["change"]) for m in found["movements"]], [("sale", -10), ("count", -10)])
        self.assertEqual((found["on_hand_now"], found["sold_not_filed"], found["more_movements"]), (9, 11, False))
        self.assertTrue(ask(MANAGER, "get_stock_movements", item="AIC-COLA", store=A, from_date=BEFORE, to_date=TODAY, limit=1)["movements"])

    def test_wrong_questions_get_plain_answers(self):
        for given in ({"from_date": "yesterday", "to_date": TODAY}, {"from_date": TODAY, "to_date": BEFORE}, {"from_date": "2020-01-01", "to_date": TODAY},
                      {**BOTH, "split_by": ["name; drop"]}, {**BOTH, "split_by": ["item", "item"]}, {**BOTH, "split_by": [{}]}, {**BOTH, "limit": 0},
                      {**BOTH, "limit": True}, {**BOTH, "stores": "x"}, {**BOTH, "item": "x" * 200}, {**BOTH, "order": []}):
            with self.assertRaises(Refused, msg=str(given)):
                ask(MANAGER, "get_sales", **given)
        self.assertEqual(ask(MANAGER, "get_sales", **BOTH, item="' OR 1=1 -- %s")["totals"], [])
        self.assertEqual(ask(MANAGER, "get_stock", search="100% '_ %(x)s")["rows"], [])


class Limits(FrappeTestCase):
    def test_a_slow_lookup_is_stopped(self):
        slow = {"run": lambda: frappe.db.sql("SELECT SLEEP(3)"), "about": {"title": "Fake", "inputSchema": {"properties": {}}}}
        mcp.TOOLS["slow"], longest = slow, mcp.LONGEST_LOOKUP
        mcp.LONGEST_LOOKUP = 1
        try:
            said = mcp.call({"name": "slow"})
        finally:
            del mcp.TOOLS["slow"]
            mcp.LONGEST_LOOKUP = longest
        self.assertIn("too long", said["content"][0]["text"])
        self.assertEqual(frappe.db.sql("SELECT @@SESSION.max_statement_time")[0][0], 0)

    def test_missing_dates(self):
        self.assertIn("from_date", mcp.call({"name": "get_sales", "arguments": {"to_date": TODAY}})["content"][0]["text"])
