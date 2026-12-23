"""What the log keeps, and who reads it. Needs a test site."""

import json
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime

from shopreme_aiconnect import log, mcp
from shopreme_aiconnect.platform_layer import people

ONE, TWO, BOSS = (f"aic-log-{n}@shopreme.invalid" for n in ("one", "two", "boss"))
SECRET = "an-answer-that-must-not-be-kept"


def tool(run):
    takes = {n: {} for n in ("stores", "store", "from_date", "to_date", "search", "split_by")}
    return {"run": run, "about": {"title": "Fake", "inputSchema": {"properties": takes}}}


class Log(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        for person, roles in ((ONE, [people.ROLE]), (TWO, [people.ROLE]), (BOSS, ["System Manager"])):
            if not frappe.db.exists("User", person):
                frappe.get_doc({"doctype": "User", "email": person, "first_name": person[8:11], "send_welcome_email": 0,
                                "roles": [{"role": r} for r in roles]}).insert()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.delete(log.LOG, {"person": ["in", [ONE, TWO, BOSS]]})
        frappe.db.commit()

    def look_up(self, run=lambda **given: {"rows": SECRET}, person=ONE, **given):
        frappe.set_user(person)
        with patch.dict(mcp.TOOLS, {"fake": tool(run)}):
            said = mcp.call({"name": "fake", "arguments": given})
        frappe.set_user("Administrator")
        frappe.db.rollback()  # what is left was really saved
        return said, frappe.get_all(log.LOG, {"person": person}, ["*"], order_by="creation desc", limit=1)[0]

    def test_keeps_the_question_and_not_the_answer(self):
        said, entry = self.look_up(stores=["A", "B"], from_date="2026-01-01", to_date="2026-01-31", search="cola <script>x</script>", split_by=["day", "item"])
        self.assertIn(SECRET, said["content"][0]["text"])
        self.assertEqual((entry.tool, entry.stores, str(entry.from_date), str(entry.to_date), entry.result, entry.person), ("Fake", "A, B", "2026-01-01", "2026-01-31", "Answered", ONE))
        self.assertIn("cola", entry.choices)
        self.assertIn("day, item", entry.choices)
        self.assertNotIn("<script>", entry.choices)
        self.assertNotIn(SECRET, json.dumps(entry, default=str))

    def test_odd_input_is_still_logged(self):
        _, entry = self.look_up(from_date="yesterday", store={"a": 1}, search="x" * 5000)
        self.assertEqual((entry.stores, entry.from_date), ("{'a': 1}", None))
        self.assertIn("yesterday", entry.choices)
        self.assertLess(len(entry.choices), 600)
        self.assertEqual(self.look_up()[1].stores, "All")

    def test_refusals_and_failures(self):
        def refuse(**given):
            raise frappe.PermissionError
        self.assertEqual(self.look_up(refuse)[1].result, "Refused")
        said, entry = self.look_up(lambda **given: 1 / 0)
        self.assertEqual(entry.result, "Failed")
        self.assertIn(entry.reference, said["content"][0]["text"])

    def test_nothing_is_told_when_it_cannot_be_logged(self):
        with patch.object(log, "add", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.look_up()

    def test_who_reads_it(self):
        mine, theirs = self.look_up()[1].name, self.look_up(person=TWO)[1].name
        for person, sees in ((ONE, {mine}), (TWO, {theirs}), (BOSS, {mine, theirs})):
            frappe.set_user(person)
            self.assertEqual(set(frappe.get_list(log.LOG, {"person": ["in", [ONE, TWO]]}, pluck="name")), sees)
            self.assertEqual(frappe.has_permission(log.LOG, "read", theirs), theirs in sees)
            for change in ("write", "create", "delete"):
                self.assertFalse(frappe.has_permission(log.LOG, change, mine), (person, change))
        frappe.set_user("Administrator")
        entry = frappe.get_doc(log.LOG, mine)
        entry.result = "Failed"
        self.assertRaises(frappe.ValidationError, entry.save)

    def test_old_entries_go(self):
        old, new = self.look_up()[1].name, self.look_up()[1].name
        frappe.db.set_value(log.LOG, old, "asked_on", now_datetime() - timedelta(days=log.DAYS + 1))
        log.remove_old()
        self.assertFalse(frappe.db.exists(log.LOG, old))
        self.assertTrue(frappe.db.exists(log.LOG, new))

    def test_a_person_with_entries_can_be_deleted(self):
        self.look_up(person=TWO)
        frappe.delete_doc("User", TWO)
        self.assertFalse(frappe.db.exists("User", TWO))
