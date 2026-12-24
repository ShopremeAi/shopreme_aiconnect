"""Connections and their keys.

A connection is one approval by one person. It has short-lived access keys and a longer-lived refresh
key that is replaced each time it is used. Only fingerprints are stored, so a copy of the database
opens nothing.
"""

import hashlib
import secrets
from datetime import timedelta

import frappe
from frappe.utils import add_months, get_datetime, now_datetime

from shopreme_aiconnect.platform_layer import people

CONNECTION, KEY = "Shopreme AI Connection", "Shopreme AI Key"
ACCESS, REFRESH = "Access", "Refresh"
LASTS = {ACCESS: timedelta(hours=1), REFRESH: timedelta(days=30)}
MONTHS = 6  # then the person is asked again, however often it is used
# A reply can get lost, and Claude can renew twice at once. After this long, a used refresh key is a stolen one.
GRACE = timedelta(seconds=30)


def fingerprint(key):
    return hashlib.sha256(key.encode()).hexdigest()


def connect(person, client_id, program_name, mark):
    doc = frappe.get_doc({
        "doctype": CONNECTION, "enabled": 1, "person": person, "program": program_name, "client_id": client_id,
        "password_mark": mark, "connected_on": now_datetime(),
    }).insert(ignore_permissions=True)
    # The person owns it, so they see it on Desk and can stop it.
    doc.db_set("owner", person, update_modified=False)
    return doc.name


def issue(connection):
    """(access key, refresh key). Shown once, to Claude."""
    made = []
    for kind in (ACCESS, REFRESH):
        key = secrets.token_urlsafe(32)
        frappe.get_doc({
            "doctype": KEY, "connection": connection, "kind": kind, "fingerprint": fingerprint(key),
            "expires": now_datetime() + LASTS[kind],
        }).insert(ignore_permissions=True)
        made.append(key)
    return tuple(made)


def _find(key, kind):
    if not key or len(key) > 200:
        return None
    return frappe.db.get_value(
        KEY, {"fingerprint": fingerprint(key), "kind": kind}, ["name", "connection", "expires", "used_on"], as_dict=True,
    )


def _open(name):
    """The connection, if it may still be used. Checked on every request, so a change on Desk counts at once."""
    c = frappe.db.get_value(CONNECTION, name, ["name", "enabled", "person", "program", "client_id", "password_mark", "last_used", "connected_on"], as_dict=True)
    if not c or not c.enabled or people.why_not(c.person) or c.password_mark != people.password_mark(c.person):
        return None
    if get_datetime(c.connected_on) < _oldest() or not people.may_use_from_here(c.person):
        return None
    return c


def _oldest():
    return add_months(now_datetime(), -MONTHS)


def connection_of(access_key):
    row = _find(access_key, ACCESS)
    if not row or get_datetime(row.expires) < now_datetime():
        return None
    return _open(row.connection)


def renew(refresh_key, client_id):
    """New keys for a refresh key, or None. A key used again after the grace time stops the whole connection."""
    row = _find(refresh_key, REFRESH)
    if not row:
        return None
    # Two renewals at the same moment wait for each other here.
    used_on = frappe.db.get_value(KEY, row.name, "used_on", for_update=True)
    now = now_datetime()
    if used_on and get_datetime(used_on) + GRACE < now:
        stop(row.connection)
        return None
    connection = _open(row.connection)
    if not connection or connection.client_id != client_id or get_datetime(row.expires) < now:
        return None
    if not used_on:
        frappe.db.set_value(KEY, row.name, "used_on", now, update_modified=False)
    return issue(row.connection)


def stop(connection):
    frappe.db.set_value(CONNECTION, connection, "enabled", 0)
    frappe.db.delete(KEY, {"connection": connection, "kind": ACCESS})


def stop_by_key(key):
    row = _find(key, REFRESH) or _find(key, ACCESS)
    if row:
        stop(row.connection)


def touch(connection):
    """When it was last used, written once a minute at most."""
    now = now_datetime()
    if not connection.last_used or get_datetime(connection.last_used) + timedelta(minutes=1) < now:
        frappe.db.set_value(CONNECTION, connection.name, "last_used", now, update_modified=False)


def remove_expired():
    """Daily. Used refresh keys stay until they expire, so that using one again is still noticed."""
    frappe.db.delete(KEY, {"expires": ["<", now_datetime()]})
    for name in frappe.get_all(CONNECTION, {"enabled": 1, "connected_on": ["<", _oldest()]}, pluck="name"):
        stop(name)
