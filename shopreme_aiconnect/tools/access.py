import frappe
from frappe.utils import get_system_timezone, nowdate

from shopreme_aiconnect.platform_layer import people, stores
from shopreme_aiconnect.tools import tool

TEXT = {"type": "string"}


@tool(
    name="get_my_access",
    title="My stores and access",
    description=(
        "Shows who is signed in to Shopreme and which stores they can see, with each store's company and currency, "
        "and the business's date and time zone. Use it to find the right store before answering a question about one."
    ),
    returns={
        "type": "object",
        "properties": {
            "person": TEXT, "today": TEXT, "time_zone": TEXT, "limited_to_some_stores": {"type": "boolean"}, "note": TEXT,
            "stores": {"type": "array", "items": {
                "type": "object",
                "properties": {"id": TEXT, "name": TEXT, "company": TEXT, "currency": TEXT},
                "required": ["id", "name", "company", "currency"],
            }},
        },
        "required": ["person", "today", "time_zone", "limited_to_some_stores", "stores"],
    },
)
def get_my_access():
    person = frappe.session.user
    found = stores.mine()
    answer = {
        "person": people.full_name(person), "today": nowdate(), "time_zone": get_system_timezone(),
        "limited_to_some_stores": people.is_limited(person),
        "stores": [{**s, "currency": stores.currency(s["company"]) or ""} for s in found],
    }
    if not stores.ready():
        answer["note"] = "Stores are not set up in this Shopreme yet."
    elif not stores.may_see():
        answer["note"] = "This person's roles do not include seeing stores. A Shopreme administrator can change that."
    elif not found:
        answer["note"] = "No store is open to this person. A store must be ticked as a Retail Store in Shopreme."
    return answer
