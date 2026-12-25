"""What stops a connection. Needs a test site: bench --site <test site> run-tests --app shopreme_aiconnect"""

from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime
from frappe.utils.password import update_password

from shopreme_aiconnect import limits, mcp
from shopreme_aiconnect.platform_layer import people
from shopreme_aiconnect.signin import keys

CLIENT = "https://claude.ai/oauth/mcp-oauth-client-metadata"
PERSON = "aiconnect-test@shopreme.invalid"


class Connections(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        if not frappe.db.exists("User", PERSON):
            frappe.get_doc({"doctype": "User", "email": PERSON, "first_name": "Test", "send_welcome_email": 0}).insert()
        self.user = frappe.get_doc("User", PERSON)
        self.user.enabled = 1
        self.user.add_roles(people.ROLE)
        update_password(PERSON, "Correct-Horse-9")
        self.name = keys.connect(PERSON, CLIENT, "Claude", people.password_mark(PERSON))
        self.access, self.refresh = keys.issue(self.name)
        self.assertEqual(keys.connection_of(self.access).person, PERSON)

    def assertStopped(self):
        self.assertIsNone(keys.connection_of(self.access))
        self.assertIsNone(keys.renew(self.refresh, CLIENT))

    def test_only_fingerprints_are_stored(self):
        rows = frappe.get_all(keys.KEY, {"connection": self.name}, ["*"])
        self.assertEqual(len(rows), 2)
        self.assertNotIn(self.access, str(rows))
        self.assertNotIn(self.refresh, str(rows))

    def test_role_removed(self):
        self.user.remove_roles(people.ROLE)
        self.assertStopped()

    def test_person_disabled(self):
        frappe.db.set_value("User", PERSON, "enabled", 0)
        self.assertStopped()

    def test_password_changed(self):
        update_password(PERSON, "Another-Horse-9")
        self.assertStopped()

    def test_plan(self):
        with patch.dict(frappe.conf, {"shopreme_plan": "Single"}):
            self.assertStopped()
        with patch.dict(frappe.conf, {"shopreme_plan": "Pro"}):
            self.assertTrue(keys.connection_of(self.access))

    def test_unticked_on_desk_by_the_person(self):
        frappe.set_user(PERSON)
        doc = frappe.get_doc(keys.CONNECTION, self.name)
        doc.enabled = 0
        doc.save()
        frappe.set_user("Administrator")
        self.assertStopped()
        doc.reload()
        doc.enabled = 1
        self.assertRaises(frappe.ValidationError, doc.save)

    def test_others_do_not_see_it(self):
        frappe.set_user("Administrator")
        other = "aiconnect-other@shopreme.invalid"
        if not frappe.db.exists("User", other):
            frappe.get_doc({"doctype": "User", "email": other, "first_name": "Other", "send_welcome_email": 0}).insert().add_roles(people.ROLE)
        frappe.set_user(other)
        self.assertEqual(frappe.get_list(keys.CONNECTION, {"name": self.name}), [])
        self.assertFalse(frappe.has_permission(keys.CONNECTION, "read", self.name))
        self.assertFalse(frappe.has_permission(keys.KEY, "read"))
        frappe.set_user("Administrator")

    def test_access_key_runs_out_and_is_no_refresh_key(self):
        self.assertIsNone(keys.renew(self.access, CLIENT))
        self.assertIsNone(keys.connection_of(self.refresh))
        with patch.object(keys, "now_datetime", return_value=now_datetime() + timedelta(minutes=61)):
            self.assertIsNone(keys.connection_of(self.access))

    def test_lost_reply_is_forgiven_then_reuse_stops_everything(self):
        first = keys.renew(self.refresh, CLIENT)
        again = keys.renew(self.refresh, CLIENT)  # the reply was lost, or two renewals at once
        self.assertTrue(first and again)
        with patch.object(keys, "now_datetime", return_value=now_datetime() + timedelta(minutes=5)):
            self.assertIsNone(keys.renew(self.refresh, CLIENT))
        self.assertIsNone(keys.connection_of(again[0]))
        self.assertIsNone(keys.renew(again[1], CLIENT))

    def test_ends_after_six_months_however_much_it_is_used(self):
        start, refresh = now_datetime(), self.refresh
        for day in (25, 50, 75, 100, 125, 150, 175):
            with patch.object(keys, "now_datetime", return_value=start + timedelta(days=day)):
                access, refresh = keys.renew(refresh, CLIENT)
        with patch.object(keys, "now_datetime", return_value=start + timedelta(days=190)):
            self.assertIsNone(keys.renew(refresh, CLIENT))
            keys.remove_expired()
        self.assertFalse(frappe.db.get_value(keys.CONNECTION, self.name, "enabled"))

    def test_only_from_the_networks_of_the_person(self):
        frappe.db.set_value("User", PERSON, "restrict_ip", "10.1.0.7")
        self.addCleanup(setattr, frappe.local, "request_ip", getattr(frappe.local, "request_ip", None))
        frappe.local.request_ip = "10.1.0.7"
        self.assertTrue(keys.connection_of(self.access))
        self.assertTrue(people.is_kept_to_networks(PERSON))
        self.assertEqual(frappe.local.request_ip, "10.1.0.7")
        frappe.local.request_ip = "203.0.113.9"
        self.assertStopped()
        frappe.db.set_value("User", PERSON, "restrict_ip", "")
        self.assertTrue(keys.connection_of(self.access))
        self.assertFalse(people.is_kept_to_networks(PERSON))

    def test_the_person_can_only_stop_it(self):
        kept = ("program", "client_id", "password_mark", "connected_on", "last_used")
        before = frappe.db.get_value(keys.CONNECTION, self.name, kept)
        frappe.set_user(PERSON)
        doc = frappe.get_doc(keys.CONNECTION, self.name)
        doc.update({"program": "Other", "client_id": "x", "password_mark": "x", "connected_on": "2030-01-01", "last_used": "2030-01-01"})
        doc.enabled = 0
        doc.save()
        frappe.set_user("Administrator")
        self.assertEqual(frappe.db.get_value(keys.CONNECTION, self.name, kept), before)
        self.assertStopped()

    def test_administrator_is_refused(self):
        self.assertEqual(people.why_not("Administrator"), "shared_account")


class ReadOnly(FrappeTestCase):
    def call(self, run):
        fake = {"run": run, "about": {"title": "Fake", "inputSchema": {"properties": {}}}}
        with patch.dict(mcp.TOOLS, {"fake": fake}):
            return mcp.call({"name": "fake"})

    def test_the_database_refuses_changes(self):
        before = frappe.db.get_value("User", "Guest", "first_name")
        said = self.call(lambda: frappe.db.sql("update `tabUser` set first_name='Changed' where name='Guest'"))
        self.assertTrue(said["isError"])
        self.assertEqual(frappe.db.get_value("User", "Guest", "first_name"), before)

    def test_errors_keep_their_details_inside(self):
        def broken():
            raise ValueError("frappe.exceptions secret detail")
        said = self.call(broken)
        text = said["content"][0]["text"]
        self.assertNotIn("secret", text)
        number = text.split(":")[-1].strip()
        self.assertTrue(frappe.db.exists("Error Log", {"method": ["like", f"%{number}%"]}))

    def test_two_questions_at_a_time(self):
        me = frappe.session.user
        with limits.a_place(me) as first, limits.a_place(me) as second:
            self.assertTrue(first and second)
            self.assertTrue(self.call(lambda: {"a": 1})["isError"])
            with limits.a_place("someone else") as other:
                self.assertTrue(other)
        self.assertFalse(self.call(lambda: {"a": 1})["isError"])
        self.assertTrue(self.call(lambda: 1 / 0)["isError"])
        with limits.a_place(me) as first, limits.a_place(me) as second:  # a failed question gave its place back
            self.assertTrue(first and second)
