"""What Claude can ask. Each tool reads, as the signed-in person, and changes nothing."""

TOOLS = {}


def tool(name, title, description, returns, takes=None, needs=()):
    def add(fn):
        TOOLS[name] = {"run": fn, "about": {
            "name": name, "title": title, "description": description,
            "inputSchema": {"type": "object", "properties": takes or {}, "required": list(needs), "additionalProperties": False},
            "outputSchema": returns,
            "annotations": {"title": title, "readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        }}
        return fn
    return add


from shopreme_aiconnect.tools import access, sales, stock, tills  # noqa: E402, F401
