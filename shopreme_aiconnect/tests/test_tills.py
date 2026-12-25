"""Silent tills, shifts that are not filed, and records Shopreme refused. Needs a test site with shopreme_core.

Records are written straight to the database, as in test_figures. Everything is undone afterwards.
"""

import json
import re
import unittest
from datetime import datetime, timedelta

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime

from shopreme_aiconnect.errors import Refused
from shopreme_aiconnect.platform_layer import people, sync
from shopreme_aiconnect.tests.test_figures import ask, put
from shopreme_aiconnect.tools.tills import OTHER, REASONS, reason

A, B = "AIT One - T", "AIT Two - T"
OWNER, SHIFTS, SELLER = (f"ait-{n}@shopreme.invalid" for n in ("owner", "shifts", "seller"))
SARA, OMAR = "ait-sara@shopreme.invalid", "ait-omar@shopreme.invalid"


def ago(**time):
    return (now_datetime() - timedelta(**time)).replace(microsecond=0)


@unittest.skipUnless(sync.ready(), "needs shopreme_core")
class Tills(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        frappe.db.set_single_value("Stock Settings", "allow_negative_stock", 0)
        put("Company", "AIT Test", company_name="AIT Test", default_currency="EGP")
        for store in (A, B):
            put("Warehouse", store, warehouse_name=store[:-4], company="AIT Test", custom_shopreme_retail_store=1)
        for store, setup in ((A, "AIT Till 1"), (B, "AIT Till 2"), (A, "AIT Till 0")):
            put("POS Profile", setup, warehouse=store, company="AIT Test")
        put("Item", "AIT-COLA", item_code="AIT-COLA", item_name="Cola", stock_uom="Nos", is_stock_item=1)
        put("Bin", "ait-bin", item_code="AIT-COLA", warehouse=A, actual_qty=100)
        for account, kind in (("AIT Cash - T", "Cash"), ("AIT Debtors - T", "Receivable")):
            put("Account", account, account_name=account, company="AIT Test", account_type=kind)
        for how, account in (("AIT Cash", "AIT Cash - T"), ("AIT Insta", "AIT Debtors - T")):
            put("Mode of Payment", how, mode_of_payment=how)
            put("Mode of Payment Account", f"{how}-a", ("Mode of Payment", how, "accounts"), company="AIT Test", default_account=account)
        put("Mode of Payment", "AIT Voucher", mode_of_payment="AIT Voucher")
        for name, setup, on, seen in (("AIT-T1", "AIT Till 1", 1, ago(minutes=5)), ("AIT-T2", "AIT Till 2", 1, ago(hours=30)), ("AIT-T0", "AIT Till 0", 0, ago(days=9))):
            put("Shopreme Till", name, pos_profile=setup, enabled=on, last_contact=seen, device_name=name)
        for person, roles in ((OWNER, ["Stock User", "Sales Manager", "Sales User", "Shopreme Till Manager"]), (SHIFTS, ["Stock User", "Sales Manager", "Sales User"]), (SELLER, ["Stock User", "Sales User"])):
            frappe.get_doc({"doctype": "User", "email": person, "first_name": person[4:9], "send_welcome_email": 0,
                            "roles": [{"role": r} for r in [people.ROLE, *roles]]}).insert()
            for store in (A, B) if person == OWNER else (A,):
                put("User Permission", f"ait-{person}-{store}", user=person, allow="Warehouse", for_value=store, apply_to_all_doctypes=1)
        for person in (SARA, OMAR):
            put("User", person, email=person, full_name=person[4:8].title(), enabled=1, custom_shopreme_pos_user=1)
        frappe.clear_cache()

    def setUp(self):
        frappe.db.savepoint("ait")

    def tearDown(self):
        frappe.db.rollback(save_point="ait")

    @staticmethod
    def shift(name, started, person=SARA, setup="AIT Till 1", status="Open"):
        put("POS Opening Entry", name, docstatus=1, status=status, pos_profile=setup, user=person, period_start_date=started, company="AIT Test")

    @staticmethod
    def sale(number, at, on_till, person=SARA, how="AIT Cash", quantity=1, back=0, filed=None, setup="AIT Till 1", store=A):
        put("POS Invoice", number, docstatus=1, company="AIT Test", pos_profile=setup, posting_date=at.date(), posting_time=str(at.time()), set_warehouse=store,
            is_return=back, base_grand_total=10 * quantity, consolidated_invoice=filed, custom_shopreme_offline_pos_session_id=on_till, custom_shopreme_offline_pos_transaction_id=number)
        frappe.db.set_value("POS Invoice", number, "owner", person, update_modified=False)  # saving sets the signed-in person
        put("POS Invoice Item", f"{number}-1", ("POS Invoice", number, "items"), docstatus=1, idx=1, item_code="AIT-COLA", warehouse=store, stock_qty=quantity)
        put("Sales Invoice Payment", f"{number}-p", ("POS Invoice", number, "payments"), docstatus=1, idx=1, mode_of_payment=how, amount=10 * quantity)

    @staticmethod
    def sent(name, kind, results, till="AIT-T1", hours=1):
        """What a till sent, as the receiver keeps it: in UTC."""
        good = sum(1 for _, error in results if not error)
        put("Shopreme Sync Batch", name, terminal_id=till, doc_type=kind, processed_at=datetime.utcnow() - timedelta(hours=hours), success_count=good,
            error_count=len(results) - good, conflict_count=0,
            details=json.dumps({"operations": [{"localId": n, "result": {"success": not e, **({"error": e} if e else {})}} for n, e in results]}))

    def shifts(self, person=SHIFTS):
        return ask(person, "get_unfiled_shifts", stores=[A])

    # Tills

    def test_silent_tills_first(self):
        rows = ask(OWNER, "get_tills")["rows"]
        self.assertEqual([(r["till"], r["linked"], round(r["hours_silent"])) for r in rows], [("AIT Till 2", True, 30), ("AIT Till 1", True, 0), ("AIT Till 0", False, 216)])

    def test_nothing_reported_is_unknown_and_not_zero(self):
        self.assertFalse({"waiting", "failed", "oldest_waiting"} & {k for r in ask(OWNER, "get_tills")["rows"] for k in r})
        frappe.db.set_value("Shopreme Till", "AIT-T1", {"pending": 3, "failed": 1})
        row = next(r for r in ask(OWNER, "get_tills", stores=[A])["rows"] if r["linked"])
        self.assertEqual((row["waiting"], row["failed"]), (3, 1))

    def test_who_may_ask(self):
        for tool in ("get_tills", "get_refused_records"):
            with self.assertRaises(frappe.PermissionError):
                ask(SHIFTS, tool)
        with self.assertRaises(frappe.PermissionError):
            ask(SELLER, "get_unfiled_shifts")
        for tool in ("get_tills", "get_refused_records", "get_unfiled_shifts"):
            with self.assertRaisesRegex(Refused, "can't see one of those stores"):
                ask(SELLER, tool, stores=[B])

    def test_only_their_stores(self):
        self.shift("AIT-O9", ago(hours=40), setup="AIT Till 2")
        self.sale("AIT-9", ago(hours=39), "s9", setup="AIT Till 2", store=B)
        self.sent("ait-b9", "Sales Invoice", [("AIT-X9", "Item GONE not found")], till="AIT-T2")
        self.assertEqual(ask(SHIFTS, "get_unfiled_shifts")["rows"], [])
        self.assertEqual({r["store"] for r in ask(OWNER, "get_unfiled_shifts")["rows"]}, {B})
        self.assertEqual(ask(OWNER, "get_refused_records", stores=[A])["rows"], [])
        self.assertEqual(len(ask(OWNER, "get_refused_records")["rows"]), 1)

    # Shifts

    def test_a_shift_of_today_is_not_stuck(self):
        self.shift("AIT-O1", ago(hours=3))
        self.sale("AIT-1", ago(hours=2), "s1")
        self.sale("AIT-2", ago(hours=1), "s1", quantity=-1, back=1)
        self.sale("AIT-0", ago(hours=20), "s0", filed="AIT-FILED")
        found = self.shifts()
        row = found["rows"][0]
        self.assertEqual((found["stuck"], len(found["rows"]), row["state"], row["cashier"], row["sales"], row["refunds"], row["amount"], row["problems"]), (0, 1, "open", "Sara", 1, 1, 0, []))

    def test_the_stuck_shift_and_its_payment_type(self):
        """As it happened on 25 December 2026: a payment type set to receivables, and a newer shift opened and closed."""
        self.shift("AIT-O1", ago(hours=17))
        self.sale("AIT-1", ago(hours=16), "s1")
        self.sale("AIT-2", ago(hours=15), "s1", how="AIT Insta")
        self.shift("AIT-O2", ago(hours=2), status="Closed")
        self.sale("AIT-3", ago(hours=1), "s2", filed="AIT-FILED")
        found = self.shifts()
        row = found["rows"][0]
        self.assertEqual((found["stuck"], len(found["rows"]), row["shift"], row["sales"], row["amount"]), (1, 1, "AIT-O1", 2, 20))
        self.assertIn("newer shift started", row["signs"][0])
        self.assertEqual(len(row["problems"]), 1)
        self.assertIn("AIT Insta is set to an account of customers", row["problems"][0])
        frappe.db.set_value("Mode of Payment Account", "AIT Insta-a", "default_account", "AIT Cash - T")
        self.assertEqual(self.shifts()["rows"][0]["problems"], [])

    def test_no_account_no_stock_and_no_longer_a_cashier(self):
        self.shift("AIT-O1", ago(hours=30))
        self.sale("AIT-1", ago(hours=29), "s1", how="AIT Voucher", quantity=60)
        self.assertEqual(len(self.shifts()["rows"][0]["problems"]), 1)
        self.sale("AIT-2", ago(hours=28), "s1", quantity=60)
        frappe.db.set_value("User", SARA, "custom_shopreme_pos_user", 0)
        told = " | ".join(self.shifts()["rows"][0]["problems"])
        for part in ("AIT Voucher has no account", "sold 120, the records have 100", "Sara is no longer a POS user"):
            self.assertIn(part, told)
        frappe.db.set_single_value("Stock Settings", "allow_negative_stock", 1)
        self.assertNotIn("Not enough stock", " ".join(self.shifts()["rows"][0]["problems"]))

    def test_two_shifts_of_one_cashier(self):
        self.shift("AIT-O1", ago(hours=10))
        self.sale("AIT-1", ago(hours=9), "s1")
        self.shift("AIT-O2", ago(hours=5))
        self.sale("AIT-2", ago(hours=4), "s2")
        self.sale("AIT-3", ago(hours=3), "s2")
        self.shift("AIT-O3", ago(hours=2), person=OMAR)
        rows = {r["shift"]: r for r in self.shifts()["rows"]}
        self.assertEqual({k: (r["cashier"], r["sales"], r["stuck"]) for k, r in rows.items()}, {"AIT-O1": ("Sara", 1, True), "AIT-O2": ("Sara", 2, True), "AIT-O3": ("Omar", 0, False)})
        self.assertIn("must be closed first", rows["AIT-O1"]["problems"][0])
        self.assertEqual(rows["AIT-O2"]["problems"], [])

    def test_closed_but_not_filed(self):
        self.shift("AIT-O1", ago(hours=5), status="Closed")
        self.sale("AIT-1", ago(hours=4), "s1")
        put("POS Closing Entry", "AIT-C1", docstatus=1, status="Submitted", pos_profile="AIT Till 1", creation=ago(minutes=3))
        put("POS Invoice Reference", "ait-ref", ("POS Closing Entry", "AIT-C1", "pos_transactions"), docstatus=1, pos_invoice="AIT-1")
        row = self.shifts()["rows"][0]
        self.assertEqual((row["state"], row["closing"], row["stuck"]), ("closed", "AIT-C1", False))
        frappe.db.set_value("POS Closing Entry", "AIT-C1", "creation", ago(hours=1), update_modified=False)
        self.assertTrue(self.shifts()["rows"][0]["stuck"])
        frappe.db.set_value("POS Closing Entry", "AIT-C1", "status", "Failed")
        row = self.shifts()["rows"][0]
        self.assertIn("failed", row["signs"][0])
        self.assertIn("press Retry", row["problems"][0])

    def test_sales_without_a_shift(self):
        self.sale("AIT-1", ago(hours=4), "s1")
        row = self.shifts()["rows"][0]
        self.assertEqual((row["state"], row["stuck"]), ("no_shift", True))

    def test_released_till(self):
        self.shift("AIT-O1", ago(hours=1))
        frappe.db.set_value("Shopreme Till", "AIT-T1", "enabled", 0)
        self.assertIn("No linked till", self.shifts()["rows"][0]["problems"][0])

    # Refused records

    def test_one_row_per_record_until_it_is_saved(self):
        for i, hours in enumerate((3, 2, 1)):
            self.sent(f"ait-b{i}", "Sales Invoice", [("AIT-X1", "Item <strong>GONE-7</strong> not found"), (f"AIT-ok{i}", None)], hours=hours)
        self.sent("ait-b8", "Sales Invoice Return", [("AIT-X2", "Row # 1: Cannot return more than 1.0 for Item AIT-COLA")])
        self.sent("ait-b9", "Sales Invoice", [("AIT-X3", "Duplicate offline transaction ID: AIT-X3. Already synced as Z")])
        rows = {r["number"]: r for r in ask(OWNER, "get_refused_records")["rows"]}
        self.assertEqual({n: (r["kind"], r["tries"]) for n, r in rows.items()}, {"AIT-X1": ("sale", 3), "AIT-X2": ("refund", 1)})
        self.assertEqual(rows["AIT-X1"]["about"], "GONE-7")
        minutes = (now_datetime() - datetime.fromisoformat(rows["AIT-X1"]["last_refused"])).total_seconds() / 60
        self.assertAlmostEqual(minutes, 60, delta=2)  # in the business's time, not UTC
        self.sale("AIT-X1", ago(minutes=5), "s1")
        self.sale("AIT-X2-1a2b3c4d", ago(minutes=5), "s1", back=1)
        self.assertEqual(ask(OWNER, "get_refused_records")["rows"], [])

    def test_a_customer_saved_later(self):
        self.sent("ait-b1", "Customer", [("AIT-CUST", "Could not find Territory: Mars")], hours=5)
        self.assertEqual([r["kind"] for r in ask(OWNER, "get_refused_records")["rows"]], ["customer"])
        self.sent("ait-b2", "Customer", [("AIT-CUST", None)])
        self.assertEqual(ask(OWNER, "get_refused_records")["rows"], [])

    def test_days_and_cut_records(self):
        self.sent("ait-b1", "Sales Invoice", [("AIT-X1", "Item GONE not found")], hours=24 * 5)
        self.assertEqual(ask(OWNER, "get_refused_records", days=4)["rows"], [])
        self.assertEqual(len(ask(OWNER, "get_refused_records", days=6)["rows"]), 1)
        frappe.db.set_value("Shopreme Sync Batch", "ait-b1", "details", '{"operations": [{"loc', update_modified=False)
        found = ask(OWNER, "get_refused_records", days=6)
        self.assertEqual((found["rows"], found["complete"]), ([], False))
        for days in (0, 31, "7"):
            with self.assertRaises(Refused):
                ask(OWNER, "get_refused_records", days=days)

    def test_the_original_text_is_never_passed_on(self):
        said = "frappe.exceptions.ValidationError: something new at /home/x"
        self.assertEqual(reason(said), (*OTHER, None))
        self.sent("ait-b1", "Sales Invoice", [("AIT-X1", said)])
        self.assertNotRegex(json.dumps(ask(OWNER, "get_refused_records")), re.compile("frappe|/home|something new", re.I))

    def test_reasons(self):
        cases = {
            "(1213, 'Deadlock found when trying to get lock')": 0, "Row # 1: Cannot return more than 1.0 for Item COLA": 1, "Item GONE not found": 2,
            "Item X has reached its end of life on 2026-01-01": 3, "Row #1: Item A in warehouse B: Available 0, Needed 2.": 4, "Row #1: Item A has no stock in warehouse B.": 4,
            "sara@x.com is not a POS user. Tick POS User on the user.": 5, "Unknown cashier x@y.com.": 6, "This till is linked to POS Profile A, not B.": 7,
            "On Account needs a named customer, not the store's cash customer.": 8, "No open POS Opening Entry found for POS Profile X.": 10,
            "Please set default Cash or Bank account in Mode of Payment Insta": 11, "Partial Payment in POS Invoice is not allowed.": 12,
            "Date 2025-01-01 is not in any active Fiscal Year": 14, "UOM Conversion factor is required in row 1": 15, "Could not find Customer: Ali": 17,
        }
        for said, expected in cases.items():
            self.assertEqual(reason(said)[0], REASONS[expected][1], said)
