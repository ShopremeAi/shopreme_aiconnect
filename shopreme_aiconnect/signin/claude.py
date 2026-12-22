"""The programs that may ask a person to sign in: Claude's apps and Claude Code, and no others.

Claude identifies itself with the address of a document it publishes. These are copies of the two
documents, read on 2026-12-22. Keeping copies means no registration that is open to anyone, and no
requests from this server to an address a stranger chose. If Claude changes them, change them here.
"""

from urllib.parse import urlsplit

PROGRAMS = {
    "https://claude.ai/oauth/mcp-oauth-client-metadata": {
        "name": "Claude", "returns_to": ("https://claude.ai/api/mcp/auth_callback",),
    },
    "https://claude.ai/oauth/claude-code-client-metadata": {
        "name": "Claude Code", "returns_to": ("http://localhost/callback", "http://127.0.0.1/callback"),
    },
}


def program(client_id):
    return PROGRAMS.get(client_id or "")


def may_return_to(client_id, uri):
    """Exact match, except for the port of a program on the person's own computer (RFC 8252, 7.3)."""
    known = program(client_id)
    if not known or not uri:
        return False
    return uri in known["returns_to"] or _without_port(uri) in known["returns_to"]


def _without_port(uri):
    try:
        parts = urlsplit(uri)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname not in ("localhost", "127.0.0.1") or port is None:
        return None
    # Compared as text, so a user name, query or fragment in the address never matches.
    return uri.replace(f":{port}", "", 1)
