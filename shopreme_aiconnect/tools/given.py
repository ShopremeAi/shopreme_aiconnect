"""Checks what Claude sends, and says in plain words what to change."""

from datetime import date

from shopreme_aiconnect.errors import Refused
from shopreme_aiconnect.platform_layer import stores as stores_

LONGEST = 400  # days in one question: a year and a little more

DATE = {"type": "string", "format": "date"}
STORES = {"type": "array", "items": {"type": "string"}, "description": "Store IDs from get_my_access. Leave out for every store the person can see."}


def days(first, last):
    first, last = _day(first), _day(last)
    if first > last:
        raise Refused("The first date must not be after the last date.")
    if (last - first).days >= LONGEST:
        raise Refused(f"Ask for at most {LONGEST} days at a time.")
    return first, last


def _day(value):
    try:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        raise Refused("Write dates as YYYY-MM-DD.") from None


def stores(wanted):
    """{id: store} of the stores asked for. Says the same for a store that does not exist and one the person may not see."""
    mine = {s["id"]: s for s in stores_.mine()}
    if not mine:
        raise Refused("This person can't see any store. get_my_access says why.")
    if wanted is None:
        return mine
    if not isinstance(wanted, list) or not wanted or not all(isinstance(w, str) for w in wanted):
        raise Refused("Give stores as a list of store IDs, or leave it out for all of them.")
    if any(w not in mine for w in wanted):
        raise Refused("This person can't see one of those stores. Use the store IDs from get_my_access.")
    return {w: mine[w] for w in wanted}


def number(value, most, name="limit", least=1):
    if type(value) is not int or not least <= value <= most:
        raise Refused(f"{name} must be a whole number from {least} to {most}.")
    return value


def text(value, name):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 140:
        raise Refused(f"{name} must be a short text.")
    return value.strip()


def one_of(value, choices, name):
    if not isinstance(value, str) or value not in choices:
        raise Refused(f"{name} must be one of: {', '.join(choices)}.")
    return value
