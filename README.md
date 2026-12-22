# Shopreme AI Connect

Lets a person ask Claude about their Shopreme data. Each business connects Claude to its own site, at `/aiconnect`.
Claude sees what the signed-in person may see, and can't change anything.

**Built so far: the sign-in proof.** One tool, `get_my_access`: who I am and which stores I can see.

## Folders, in `shopreme_aiconnect/`

| Folder or file | What it holds |
|---|---|
| `http/` | Our addresses, who gets in, and what a refusal looks like |
| `signin/` | The approval page, and Claude's keys |
| `mcp.py` | The conversation with Claude |
| `tools/` | What Claude can ask, one file per area |
| `platform_layer/` | The only part that reads the platform's records |

## Rules

- **Shopreme's words only.** The software underneath is never named in anything that leaves the server: tools, pages, errors. `tests/test_names.py` checks it. Never pass on a message from the platform; write our own.
- **Read as the person.** Use `get_list`, never `get_all`, for anything a tool returns: only `get_list` applies roles and store limits.
- **Tools change nothing.** While a tool runs, the database itself refuses changes.
- **Claude's keys open `/aiconnect` and nothing else.** They are not the platform's own sign-in keys, which open the whole site.

## Access

| Who | Needs | Can |
|---|---|---|
| A person | The role `Shopreme AI Connect`, and roles that let them see stores | Connect Claude, and see and stop their own connections |
| An administrator | `System Manager` | See and stop everyone's connections |

- The Administrator account can't be connected: it belongs to no one person.
- Only Claude's apps and Claude Code can connect (`signin/claude.py`).
- A connection stops when it is unticked under AI Connections, when the person is disabled, loses the role or changes their password, after 30 days without use, or when a key is used twice.
- Plan: from Essential up, when the site says its plan (`shopreme_plan`).

## Put it on the test site

```bash
bench get-app https://github.com/ShopremeAi/shopreme_aiconnect
```
```bash
bench --site apptest2.shopreme.ai install-app shopreme_aiconnect
```
```bash
bench restart
```

Take a backup first. Give a store manager the role `Shopreme AI Connect`, then prove it from any computer. This reads only, and leaves stopped connections behind:

```bash
AIC_USER=manager@example.com AIC_PASSWORD='...' python3 scripts/proof.py https://apptest2.shopreme.ai
```

Then in Claude: Settings > Connectors > Add custom connector, with the address `https://apptest2.shopreme.ai/aiconnect`.

The web server in front must pass `/.well-known/oauth-authorization-server` and `/.well-known/oauth-protected-resource` on to the site, and send `X-Forwarded-Proto`.

## Check

Without a site:

```bash
python3 -m unittest shopreme_aiconnect.tests.test_names shopreme_aiconnect.tests.test_return_address
```

With one:

```bash
bench --site <test site> run-tests --app shopreme_aiconnect
```
