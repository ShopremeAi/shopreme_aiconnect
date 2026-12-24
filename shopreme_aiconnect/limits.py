"""How often something may be asked. Counted in the cache, per minute."""

import secrets
import time
from contextlib import contextmanager

import frappe

AT_ONCE = 2  # questions of one person, over all their connections: the tills need the server too
LONGEST_REQUEST = 120  # seconds; a place left behind by a request that was cut off frees itself


def over(what, limit):
    key = frappe.cache.make_key(f"aiconnect:rate:{what}:{int(time.time() // 60)}")
    count = frappe.cache.incr(key)
    if count == 1:
        frappe.cache.expire(key, 120)
    return count > limit


@contextmanager
def a_place(person):
    """One of the person's places to ask a question from. Gives False when all are taken: waiting here would
    keep the server just as busy as asking."""
    mine, taken = secrets.token_hex(8), None
    for i in range(AT_ONCE):
        key = frappe.cache.make_key(f"aiconnect:asking:{person}:{i}")
        if frappe.cache.set(key, mine, nx=True, ex=LONGEST_REQUEST):
            taken = key
            break
    try:
        yield bool(taken)
    finally:
        # It can have freed itself and gone to another question since.
        if taken and frappe.cache.get(taken) == mine.encode():
            frappe.cache.delete(taken)
