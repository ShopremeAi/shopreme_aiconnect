"""How often something may be asked. Counted in the cache, per minute."""

import time

import frappe


def over(what, limit):
    key = frappe.cache.make_key(f"aiconnect:rate:{what}:{int(time.time() // 60)}")
    count = frappe.cache.incr(key)
    if count == 1:
        frappe.cache.expire(key, 120)
    return count > limit
