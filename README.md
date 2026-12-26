# Shopreme AI Connect

Lets a person ask Claude about their Shopreme data. Each business connects Claude to its own site, at `/aiconnect`.
Claude sees what the signed-in person may see, and can't change anything.

## What Claude can ask

| Tool | Answers | Role needed, besides seeing stores |
|---|---|---|
| `get_my_access` | Who am I, and which stores can I see? | |
| `get_sales` | Sales by store, day, month, hour, cashier, item or item group | Sales User |
| `compare_sales` | What changed since an earlier period? | Sales User |
| `get_sales_against_target` | Will a store reach its target? | Sales User |
| `get_payments` | Cash, card and other payments | Sales User |
| `get_stock` | Stock on hand, what is low, out or below zero | Stock User or Sales User |
| `get_stock_pace` | What will run out soon, what is slow, what isn't selling? | Stock User or Sales User |
| `get_stock_movements` | What changed an item's stock? | Stock User |
| `get_tills` | Which tills have gone quiet? | Shopreme Till Manager or System Manager |
| `get_unfiled_shifts` | Which shifts are stuck, and what stops them? | Sales Manager |
| `get_refused_records` | Which sales, refunds or customers did Shopreme refuse, and why? | Shopreme Till Manager or System Manager |

## How figures are counted

- **Net sales** are till sales minus refunds, before tax, on the day of the sale.
- **Against a target**, net sales include tax, because targets do. This is the same as the Store Wise Sales Target report; keep the two equal.
- **A sale counts once.** Closing a shift makes a second invoice for the same sales, which is never read.
- **Stock on hand** already takes off sales of shifts that are still open, as on the handheld.
- **Pace of sale** comes from the stock records plus sales of open shifts, so it counts items inside bundles and back-office sales. `get_sales` counts till sales only, so its quantities can differ.
- **Slow or not selling** leaves out stock that had none when the period began, so a new delivery is not called slow. Running out judges such an item by the days since it arrived.
- **Not included in sales figures:** back-office invoices, and sales a till has not sent yet.
- One question covers at most 400 days, and the database stops it after 20 seconds.
- **Two questions at a time per person,** and 120 a minute, over all their connections. One more is refused, not queued, so the tills keep the server.

## What is known about stuck records

The till tools need shopreme_core with till access. They read what it keeps, and say so when it is not there.

- **A till's last contact is known, not what it still holds.** Shopreme Till has fields for waiting and failed records (`report_status`), but no till fills them yet. Nothing there is shown as unknown, never as zero.
- **A refused closing is not kept in Shopreme:** its reason stays on the till. `get_unfiled_shifts` therefore checks for itself what would stop the filing: payment accounts, stock, the cashier, the till's link, a newer shift.
- **A refused record** counts as solved once its number is in Shopreme, also with the suffix a till adds when the number was taken.
- **Refusal reasons are translated** by the list `REASONS` in `tools/tills.py`. A text it does not know becomes "another reason", never the original. Add new ones there.
- Records of a till that another one replaced belong to no store any more, so they are not shown.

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
- **Totals carry the person's limits too.** A query that adds up records must include `records.allowed(...)` and only stores from `given.stores(...)`.
- **Tools change nothing.** While a tool runs, the database itself refuses changes.
- **Claude's keys open `/aiconnect` and nothing else.** They are not the platform's own sign-in keys, which open the whole site.

## The log

Every lookup is saved in **Shopreme AI Log** before Claude gets the answer: who, which tool, stores, dates, other choices such as search words, and whether it was answered. The answer is never saved, nor is the question the person typed, which Shopreme does not receive. Nobody can change an entry. Entries are deleted after 90 days.

## Access

| Who | Needs | Can |
|---|---|---|
| A person | The role `Shopreme AI Connect`, and roles that let them see stores | Connect Claude, and see and stop their own connections, and read their own log |
| An administrator | `System Manager` | See and stop everyone's connections, and read everyone's log |

- The Administrator account can't be connected: it belongs to no one person.
- Only Claude's apps and Claude Code can connect (`signin/claude.py`).
- A connection stops when it is unticked under AI Connections, when the person is disabled, loses the role or changes their password, after 30 days without use, 6 months after it was approved, or when a key is used twice.
- A person who may sign in from certain networks only can use Claude from those only. Claude's website and apps connect from Claude's own network, so for them that network must be allowed too. Claude Code connects from the person's computer.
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

After an update that adds or changes records, also run:

```bash
bench --site apptest2.shopreme.ai migrate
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
