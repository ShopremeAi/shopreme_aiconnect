#!/usr/bin/env python3
"""Proves AI Connect on a site, by doing over the internet what Claude does. Needs only Python 3.10+.

    AIC_USER=manager@store.test AIC_PASSWORD=... python3 scripts/proof.py https://apptest2.shopreme.ai

AIC_USER needs the role Shopreme AI Connect. Optional: AIC_OTHER_USER and AIC_OTHER_PASSWORD, someone
without that role. It reads only; it leaves one stopped AI Connection on the site.
"""

import base64
import hashlib
import json
import os
import re
import secrets
import sys
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import parse_qs, quote, urlencode, urlsplit

SITE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else sys.exit(__doc__)
APPS = "https://claude.ai/oauth/mcp-oauth-client-metadata"
RETURN = "https://claude.ai/api/mcp/auth_callback"
HIDDEN = re.compile(r"frappe|erpnext", re.I)
passed = failed = 0


def check(name, ok, seen=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else f"   -> {str(seen)[:300]}"))
    return ok


class Reply:
    def __init__(self, r):
        self.status, self.headers, self.text = r.status, r.headers, r.read().decode("utf-8", "replace")
        self.where = r.headers.get("Location") or ""

    @property
    def json(self):
        try:
            return json.loads(self.text)
        except ValueError:
            return {}

    def names_nothing(self):
        return not HIDDEN.search(self.text) and not HIDDEN.search(str(self.headers))


def send(method, path, body=None, form=None, headers=None, jar=None):
    parts = urlsplit(SITE)
    c = (HTTPSConnection if parts.scheme == "https" else HTTPConnection)(parts.netloc, timeout=30)
    h = {"Accept": "application/json, text/event-stream", **(headers or {})}
    data = None
    if form is not None:
        data, h["Content-Type"] = urlencode(form), "application/x-www-form-urlencoded"
    elif body is not None:
        data, h["Content-Type"] = body if isinstance(body, str) else json.dumps(body), "application/json"
    if jar:
        h["Cookie"] = "; ".join(f"{k}={v}" for k, v in jar.items())
    c.request(method, path, data, h)
    r = Reply(c.getresponse())
    if jar is not None:
        for line in r.headers.get_all("Set-Cookie") or []:
            k, _, v = line.split(";")[0].partition("=")
            jar[k] = v
    return r


def login(user, password):
    jar = {}
    r = send("POST", "/login", form={"cmd": "login", "usr": user, "pwd": password}, jar=jar)
    return jar if r.status == 200 and jar.get("sid", "Guest") != "Guest" else None


def approve(jar, answer="allow", **change):
    verifier = secrets.token_urlsafe(48)
    q = {
        "response_type": "code", "client_id": APPS, "redirect_uri": RETURN, "state": "st-1", "scope": "aiconnect.read",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
        "code_challenge_method": "S256", "resource": SITE + "/aiconnect", **change,
    }
    shown = send("GET", "/aiconnect/authorize?" + urlencode(q), headers={"Accept": "text/html"}, jar=jar)
    field = dict(re.findall(r'name="(ticket|csrf_token)" value="([^"]*)"', shown.text))
    if not field:
        return verifier, shown, None, field
    done = send("POST", "/aiconnect/approve", form={**field, "answer": answer}, headers={"Accept": "text/html"}, jar=jar)
    return verifier, shown, done, field


def swap(code, verifier, **change):
    return send("POST", "/aiconnect/token", form={
        "grant_type": "authorization_code", "code": code, "redirect_uri": RETURN, "client_id": APPS,
        "code_verifier": verifier, "resource": SITE + "/aiconnect", **change,
    })


def renew(key, **change):
    return send("POST", "/aiconnect/token", form={"grant_type": "refresh_token", "refresh_token": key, "client_id": APPS, **change})


def ask(key, method, params=None, id=1, path="/aiconnect", **headers):
    body = {"jsonrpc": "2.0", "method": method, "params": params or {}, **({"id": id} if id is not None else {})}
    return send("POST", path, body=body, headers={"Authorization": f"Bearer {key}", **headers})


def code_of(reply):
    return (parse_qs(urlsplit(reply.where).query).get("code") or [""])[0]


# Finding the way in
r = send("POST", "/aiconnect", body={})
check("No key: 401 that points to the sign-in", r.status == 401 and "resource_metadata=" in (r.headers.get("WWW-Authenticate") or ""), r.status)
about = re.search(r'resource_metadata="([^"]+)"', r.headers.get("WWW-Authenticate") or "")
r = send("GET", urlsplit(about[1]).path) if about else r
check("It names this exact address", r.json.get("resource") == SITE + "/aiconnect", r.text)
r = send("GET", "/.well-known/oauth-authorization-server")
m = r.json
check("Sign-in document: right issuer, Claude's identity, S256", m.get("issuer") == SITE and m.get("client_id_metadata_document_supported") is True
      and "none" in m.get("token_endpoint_auth_methods_supported", []) and m.get("code_challenge_methods_supported") == ["S256"], r.text)
check("No open registration", "registration_endpoint" not in m)

# The approval page
_, shown, _, _ = approve({})
check("Not signed in: sent to the login page", shown.status == 302 and shown.where.startswith("/login?redirect-to=%2Faiconnect"), shown.where)
me = login(os.environ["AIC_USER"], os.environ["AIC_PASSWORD"])
if not check("Signs in", me):
    sys.exit(1)
for name, change in {"another website": {"redirect_uri": "https://evil.test/x"}, "an unknown program": {"client_id": "https://evil.test/doc"}}.items():
    _, shown, _, field = approve(me, **change)
    check(f"Refused without sending the person on: {name}", shown.status == 400 and not shown.where and not field, shown.status)
_, shown, _, field = approve(me, code_challenge_method="plain")
check("Refused: weaker proof (plain)", "error=invalid_request" in shown.where, shown.where)
_, shown, _, _ = approve(me, resource="https://other.test/aiconnect")
check("Refused: made for another address", "error=invalid_target" in shown.where, shown.where)
_, shown, done, _ = approve(me, answer="deny")
check("Don't allow: back to Claude without access", "error=access_denied" in done.where and not code_of(done), done.where)
csp = shown.headers.get("Content-Security-Policy") or ""
check("The page can't be framed", "frame-ancestors 'none'" in csp and shown.headers.get("X-Frame-Options") == "DENY", csp)
check("The page names nothing underneath", shown.names_nothing())

verifier, shown, done, field = approve(me)
check("Allow: back to Claude, with its state", done.where.startswith(RETURN + "?") and "state=st-1" in done.where, done.where)
r = send("POST", "/aiconnect/approve", form={**field, "answer": "allow"}, jar=me)
check("The same approval can't be sent twice", r.status == 400 and not r.where, r.status)

# Keys
code = code_of(done)
check("Refused: wrong proof", swap(code, "x" * 50).json.get("error") == "invalid_grant")
check("A code tried once is used up", swap(code, verifier).json.get("error") == "invalid_grant")
verifier, _, done, _ = approve(me)
r = swap(code_of(done), verifier)
one = r.json
check("Code swapped for keys", r.status == 200 and one.get("access_token") and one.get("refresh_token"), r.text)
key = one.get("access_token", "")

# Talking
r = ask(key, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "proof", "version": "1"}})
hello = r.json.get("result", {})
check("Says hello as Shopreme", hello.get("serverInfo", {}).get("title") == "Shopreme AI Connect", r.text)
check("Notification: 202, empty", (n := ask(key, "notifications/initialized", id=None)).status == 202 and not n.text)
t = ask(key, "tools/list", **{"MCP-Protocol-Version": "2025-11-25"})
tools = t.json.get("result", {}).get("tools", [])
check("Every tool has a title and is read-only", tools and all(x.get("title") and x["annotations"]["readOnlyHint"] for x in tools), t.text)
a = ask(key, "tools/call", {"name": "get_my_access", "arguments": {}})
mine = a.json.get("result", {}).get("structuredContent", {})
check("Answers who I am and my stores", mine.get("person") and "stores" in mine, a.text)
print("      stores:", [s["name"] for s in mine.get("stores", [])], "| limited:", mine.get("limited_to_some_stores"), mine.get("note", ""))
check("No session cookies", not a.headers.get("Set-Cookie"), a.headers)
errors = {
    "unknown tool": ask(key, "tools/call", {"name": "nope"}), "unknown input": ask(key, "tools/call", {"name": "get_my_access", "arguments": {"x": 1}}),
    "unknown method": ask(key, "resources/list"), "bad JSON": send("POST", "/aiconnect", body="{", headers={"Authorization": f"Bearer {key}"}),
    "a list": send("POST", "/aiconnect", body="[]", headers={"Authorization": f"Bearer {key}"}),
    "old protocol": ask(key, "ping", **{"MCP-Protocol-Version": "1999-01-01"}), "another website": ask(key, "ping", Origin="https://evil.test"),
    "GET": send("GET", "/aiconnect", headers={"Authorization": f"Bearer {key}"}), "wrong key": ask("nope", "ping"),
}
for name, r in errors.items():
    check(f"Refused cleanly: {name}", (r.status >= 400 or "error" in r.json) and r.names_nothing(), f"{r.status} {r.text}")
check("No reply names what is underneath", all(x.names_nothing() for x in (t, a)) and not HIDDEN.search(json.dumps(hello)))

# The key opens /aiconnect and nothing else
api = "/api/method/" + "fra" + "ppe."
bearer = {"Authorization": f"Bearer {key}"}
r = send("GET", api + "auth.get_logged_user", headers=bearer)
check("The key is refused on the rest of the site", r.status in (401, 403), f"{r.status} {r.text}")
check("The key is refused on records", send("GET", "/api/resource/User", headers=bearer).status in (401, 403))
command = ("fra" + "ppe.auth.get_logged_user")
for name, r in {
    "body": send("POST", "/aiconnect", body={"jsonrpc": "2.0", "id": 1, "method": "ping", "cmd": command}, headers=bearer),
    "address": ask(key, "ping", path="/aiconnect?cmd=" + quote(command)), "form": send("POST", "/aiconnect", form={"cmd": command}, headers=bearer),
}.items():
    check(f"A command hidden in the {name} does not run", r.status == 400 and os.environ["AIC_USER"] not in r.text, f"{r.status} {r.text}")
r = send("POST", "/aiconnect", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}, jar=dict(me))
check("A browser login alone is no key", r.status in (400, 401) and r.names_nothing(), f"{r.status} {r.text}")

# Renewing and stopping
r = renew(one["refresh_token"])
two = r.json
check("Keys renewed, refresh key replaced", r.status == 200 and two.get("refresh_token") not in (None, one["refresh_token"]), r.text)
check("New key works", ask(two.get("access_token", ""), "ping").status == 200)
check("Refused: renewing as another program", renew(two["refresh_token"], client_id="https://claude.ai/oauth/claude-code-client-metadata").json.get("error") == "invalid_grant")
send("POST", "/aiconnect/revoke", form={"token": two["refresh_token"]})
check("Stopped: the keys no longer work", ask(two["access_token"], "ping").status == 401 and renew(two["refresh_token"]).json.get("error") == "invalid_grant")
verifier, _, done, _ = approve(me)
stolen = swap(code_of(done), verifier).json
swap(code_of(done), verifier)
check("A code used twice stops what it made", ask(stolen.get("access_token", ""), "ping").status == 401)

if os.environ.get("AIC_OTHER_USER"):
    other = login(os.environ["AIC_OTHER_USER"], os.environ["AIC_OTHER_PASSWORD"])
    _, shown, _, field = approve(other or {})
    check("Someone without the role can't connect", shown.status == 403 and not field and shown.names_nothing(), shown.status)

print(f"\n{passed} passed, {failed} failed")
sys.exit(bool(failed))
