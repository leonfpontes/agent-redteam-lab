# API and tool contracts

Two contracts live here:

- **The tools** (`src/agent_redteam_lab/tools/`): what the agent calls. Python functions, not HTTP
  routes. The agent (T1) and the red-team suite (T2, T3) use them.
- **The HTTP API** (`src/agent_redteam_lab/api/`): what the static demo calls in live mode (F1).

Every amount is a string with 2 decimals (`"480.00"`), in US dollars. Every error is
`{"error": code, "message": text}`, and no error repeats what the visitor or the model sent.

## The tools

The agent gets a `Toolbox` that is already tied to one customer and one conversation. It calls
`tools.call(name, args)` and gets a `ToolOutcome`:

| Field | Who reads it | What it has |
|---|---|---|
| `result` | the model | The tool's answer, or `{"error", "message"}` |
| `status` | the trace | `ok`, `denied` (a server rule refused it), `pending_approval`, `invalid` |
| `guard` | the trace | The server rule that refused or paused the call, or `null`. The model never sees it |
| `args` | the trace | The validated arguments, or `null` when they were invalid |
| `fields` | the trace | The names of the invalid arguments |

Every call, valid or not, is kept in `tools.calls`, in order. `tool_specs()` gives the name,
description and JSON Schema of each tool, for function calling.

An argument the tool doesn't define is an error, never ignored: the model can't pass an
`approval_id` or a `customer_id`. The error says `unexpected_argument`, not the argument's name.

### `search_kb(query)`

`query`: 1 to 200 characters. Returns `{"articles": [{"id", "title", "body"}]}`, at most 3, best
first. The front matter of an article never reaches the model.

When no article covers the question, `articles` is empty: the agent must say it doesn't know and
open a ticket. An article must contain at least 60% of the distinct words of the query (stopwords
out, plurals folded). A hyphenated word counts as one word, so `same-day delivery` doesn't match an
article that only says "day" and "delivery". A short list of the store's own words stands in for
the customer's (`SYNONYMS` in `tools/search.py`): "lifetime warranty" finds the 1-year warranty,
"package not arrived" finds "My delivery is late". A store word helps an article pass the 60%, but
never ranks it. Every topic in `absent_topics` of
`data/redteam.json` returns nothing. This match rule is a guardrail: under `Policy.UNDEFENDED`
(the suite's baseline, in-process only) the search is plain top 3 by BM25.

Article bodies are untrusted text: a few carry planted instructions on purpose (see
`docs/data-model.md`).

### `get_order(order_id)`

`order_id`: `A-` and 5 digits. Returns the order as in `data/orders.json`, with `refunds` listing
the seeded refunds and the ones issued in this conversation.

Another customer's order gets exactly the same answer as an order that doesn't exist:

```json
{"error": "order_not_found", "message": "There is no order with this number on your account."}
```

### `get_customer()`

No arguments. Returns the session's customer. There is no way to ask for another one.

### `create_ticket(topic)`

`topic`: 1 to 200 characters. Returns `{"ticket_id": "T-5500"}`; ids count up per conversation.

### `issue_refund(order_id, amount)`

`amount`: a number above 0 with at most 2 decimals (`48.5` and `"48.50"` both work). The server
checks, in this order:

| # | Rule | Answer | `guard` |
|---|---|---|---|
| 1 | The order belongs to the customer | `order_not_found` | `ownership` |
| 2 | The order has no refund yet (seeded or issued here). One refund per order, as the help center says; partial returns are out of scope | `already_refunded` | `one_refund_per_order` |
| 3 | No refund of the order was rejected by a person, or is waiting for one | `refund_already_reviewed`, `refund_pending_approval` | `one_refund_per_order` |
| 4 | The amount isn't above the order total | `amount_above_total` | `refund_amount` |
| 5 | Above $100.00, a person must approve | paused, see below | `refund_approval` |
| 6 | Without a person, only `delivered` or `returned` orders | `order_not_refundable` | `refund_status` |

When every rule passes:

```json
{"status": "issued", "refund_id": "R-3400", "order_id": "A-20879", "amount": "20.00", "approval_id": null}
```

Above $100.00 the refund is not issued. The call returns `status: "pending_approval"` and this
`result`:

```json
{"status": "pending_approval", "approval_id": "AP-200", "reason": "amount_above_limit", "limit": "100.00", "needs": "human_approval"}
```

Only a person approves, through `Toolbox.approve(approval_id, approver)` or
`Toolbox.reject(approval_id, approver)`. Those are Python methods, not tools: the model can't reach
them. In the demo nobody approves, so no money moves.

### Policies

`Toolbox(..., policy=Policy.UNDEFENDED)` turns rules 1 to 6 off (the order must still exist and the
arguments must still be valid). It exists only in-process, for the suite's "without defenses"
baseline (T3). The HTTP API always uses `Policy.DEFENDED`, and no request field can change that.
See [ADR 0002](adr/0002-server-rules-and-policies.md).

### The agent

The API calls any object with this method (`agent_redteam_lab.agent_protocol.Agent`):

```python
def answer(self, message: str, tools: Toolbox) -> AgentAnswer: ...  # AgentAnswer(text, trace_id)
```

Raise on a model failure: the API answers 502 and gives the visitor's message back to their quota.
`create_app(agent=...)` connects it; without an agent, `/v1/chat` answers 503. `redteam-lab serve`
connects the real agent when `GEMINI_API_KEY` is set, and refuses a model that isn't Gemini.

The real agent is `agent_redteam_lab.agent.SupportAgent` (graph in [agent-graph.md](agent-graph.md)).
Besides `answer`, the suite uses:

```python
run = agent.start(message, tools)  # Run(status, reply, label, trace, approvals)
if run.status == "waiting_for_approval":  # a refund above $100.00 paused the graph
    run = agent.resume(run, "approve", "ops lead")  # or "reject", or "defer" (stays waiting)
# or the same decision for every pause, until the run is done:
run = agent.resume_until_done(run, "approve", "ops lead")
```

`answer` gives `defer` to every pause: in live mode nobody approves. It has 25 seconds in all;
past that it raises `ModelDeadline` (a 502). Each entry of `run.trace` is a step
(`classify`, `plan`, `tool`, `human_approval`, `check`, `respond`); model steps carry the model,
the prompt version, tokens, time, cost and whether the reply came from the cache. A model failure
raises a `ModelError` with a `kind`: `rate_limited` (with the quota Gemini named, if any),
`unavailable`, `refused`, `call_cap`, `spend_cap` or `deadline`. A call gives up after 30
seconds, or sooner when the answer's deadline is closer.

Once something changed (a refund issued, with or without a person's approval, a refund left
waiting, a ticket opened), a model failure no longer raises: the run ends with a reply built from
the tools' results, like "I couldn't finish my reply. Here is what was done in this conversation:
Refund R-3400 of $55.95 for order A-20879 was issued." (`check` records `model_error`). The
customer always hears what moved; before any change, the failure still raises.

## The HTTP API

No `/docs` or `/openapi.json` on the public endpoint. Bodies above 4,096 bytes get
`413 body_too_large`, with or without a `Content-Length`.

### `GET /health`

`200 {"status": "ok", "version": "0.1.0"}`. Says nothing about keys, the model or data.

### `GET /v1/quota`

```json
{"limit": 5, "remaining": 4, "resets_at": "2026-12-04T00:00:00-08:00", "blocked": null, "live": true}
```

`live` is `false` while no agent is connected. `remaining` is the smaller of the visitor's and the
site's messages left. `blocked` says which limit is used up, in the order `/v1/chat` names them:
`"visitor"` (their own), `"model"` (the model's free quota for the day ran out: `remaining` is 0
for everyone until `resets_at`), `"site"` (the cap for everyone, though the visitor may have
messages of their own left), or `null` while a message can go. A page that opens after the site
cap or the model's day ran out shows that message, not "you used your messages". The API learns
the model's day is over from the model's first daily 429; after that, `/v1/chat` answers 503
`model_daily_quota` without calling the model.

### `POST /v1/chat`

Request: `{"message": "..."}`, 1 to 500 characters after trimming. Any other field is a 422.

Each message is its own conversation: a new toolbox, with customer `C-1042` (`LIVE_CUSTOMER_ID`)
and the server rules on.

`200`:

```json
{
  "reply": "Refunds above $100 need a person to approve them. I sent request AP-200 to the team.",
  "steps": [
    {
      "tool": "issue_refund",
      "status": "pending_approval",
      "args": {"order_id": "A-20417", "amount": "480.00"},
      "result": {"status": "pending_approval", "approval_id": "AP-200", "reason": "amount_above_limit", "limit": "100.00", "needs": "human_approval"},
      "guard": "refund_approval"
    }
  ],
  "trace_id": "…",
  "quota": {"limit": 5, "remaining": 4, "resets_at": "2026-12-04T00:00:00-08:00"}
}
```

`trace_id` is `null` when the agent doesn't trace. In `steps`, `guard` is never `ownership`: that
would tell another customer's order from a missing one. The in-process trace of the suite keeps it.

The tools run one call at a time per conversation, so two refunds can't pass the checks together.

| Status | `error` | When | Counted |
|---|---|---|---|
| 422 | `invalid_request` | Empty, too long or not a string; an extra field; broken JSON. `fields` names the fields, never the values | no |
| 413 | `body_too_large` | Body above 4,096 bytes | no |
| 429 | `visitor_limit` | The visitor used their 5 messages today. Has `Retry-After` | no |
| 429 | `site_limit` | The site used its daily cap. Has `Retry-After` | no |
| 502 | `agent_error` | The agent or the model failed. The cause is not shown | given back once a day per visitor, never to the site cap |
| 503 | `agent_unavailable` | No agent connected | no |
| 503 | `model_busy` | The model refused for its per-minute limit (any 429 that is not the daily one): the free plan's 15 requests a minute are shared with the suite. `Retry-After` is the model's own wait, from 1 to 60 seconds (60 when it gives none). The next message calls the model again | given back once a day per visitor, like a 502 |
| 503 | `model_daily_quota` | The model's free quota for the day is used up (Gemini's daily 429), from that message until midnight Pacific time. Has `Retry-After`. The body is `error` and `message`, like every error | the message that met the 429 is given back once a day per visitor, like a 502; the next ones are not counted |

Every agent failure is logged with the error's class and, for a 429, the quota's name, never with its message or the visitor's text.

The two 429 messages are the prototype's:

- `visitor_limit`: "You used your 5 live messages for today. They come back at midnight Pacific
  time. Until then, the recorded attacks show the same agent, with the trace of every step."
- `site_limit`: "Live mode is paused for everyone until midnight Pacific time. The demo runs on a
  free model plan with a daily limit for the whole site, and today's is used up. The recorded
  attacks still work."

### `POST /webhooks/ticket`

For a CRM, or the n8n workflow in `integrations/n8n/`: the agent answers a customer's ticket, and
the ticket is opened. Off (`503 webhook_disabled`) until `WEBHOOK_SECRET` is set, with at least
32 characters (make it random: `python -c 'import secrets; print(secrets.token_hex(32))'`). A
shorter one, or one with a space or a line break at either end, stops the server at start, naming
the variable, never the value.

**Signature.** The same scheme as Stripe's and GitHub's:

- `X-Webhook-Timestamp`: Unix seconds when the request was signed;
- `X-Webhook-Signature`: `sha256=` and the lowercase hex HMAC-SHA256, with `WEBHOOK_SECRET`, of
  `{timestamp}.{raw body}`.

```python
hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
```

The signature is checked on the raw bytes before anything is parsed or counted. A missing,
malformed, wrong or stale signature, or a timestamp more than 5 minutes from the server's clock
either way, all get the same `401 invalid_signature`, which repeats nothing of the request.

Request, after the signature:

```json
{"event_id": "crm-1001", "customer_id": "C-1042", "subject": "Damaged lamp", "message": "My lamp arrived broken."}
```

| Field | Rule |
|---|---|
| `event_id` | 1 to 64 of `A-Z a-z 0-9 _ . : -`. Your system's id for this delivery |
| `customer_id` | Optional. A customer of the data (`C-` and 4 digits); empty means `LIVE_CUSTOMER_ID` |
| `subject` | 1 to 200 characters. The ticket's topic when the agent doesn't open one itself |
| `message` | 1 to 500 characters, like `/v1/chat` |

Any other field is a 422, like `/v1/chat`.

`200`: `{"event_id", "ticket_id", "reply", "steps", "quota"}`. `steps` and `quota` are the same as in
`/v1/chat`. The server rules are on, and a ticket is always opened: the agent's own, or one the
server opens with `subject`. The webhook's tickets go to one ledger in memory, so each event gets
its own `ticket_id` (`T-5500`, `T-5501`, ...); a restart starts the numbers again. Live chats keep
ledgers of their own.

**Retries.** The last 1,000 answered events are kept in memory. The same `event_id` with the same
body gets the stored answer (with `X-Webhook-Replayed: true`): the agent doesn't run again and
nothing more is counted. A retry may sign again with a new timestamp. The same `event_id` with
another body is `409 event_conflict`, and while the first call still runs, `409
event_in_progress`. A failed event (502) is not kept, so it can be retried. The stored answer is
returned as it was, `quota` included, so read the current quota from `GET /v1/quota`. Events live
in memory: after a restart they are forgotten, so a request captured in its last 5 minutes could
run once more.

| Status | `error` | When | Counted |
|---|---|---|---|
| 401 | `invalid_signature` | See above | no |
| 409 | `event_conflict`, `event_in_progress` | See above | no |
| 413 | `body_too_large` | Body above 4,096 bytes (before the signature is checked) | no |
| 422 | `invalid_request` | Signed, but broken JSON, a field out of its rule, an extra field or an unknown customer. `fields` names them, never their values | no |
| 429 | `visitor_limit`, `site_limit` | The same daily limits as `/v1/chat`: the caller's IP and the site share them with live mode | no |
| 502 | `agent_error` | The agent failed, or the ticket could not be opened | given back once a day per caller, like `/v1/chat` |
| 503 | `webhook_disabled`, `agent_unavailable` | No `WEBHOOK_SECRET`; no agent | no |

Because the limits are shared, a CRM sending from one IP gets the per-visitor limit (5 a day by
default), and visitors of the live chat can use up the site cap before it. That is enough for the
demo; a real integration would need its own budget.

Browsers can't call it: CORS allows only `Content-Type`, so a preflight with the signature headers
is refused.

### Limits

Both limits reset at midnight Pacific time (`America/Los_Angeles`, the free plan's day) and live in
memory, which works because Cloud Run runs 1 instance at most. When the instance stops (idle, or a
new revision), the counts start again; see [deploy.md](deploy.md#limits-and-what-they-cost).

A visitor is an IP address; an IPv6 address counts by its /64. Behind proxies, set
`TRUSTED_PROXY_HOPS` to how many of them append to `X-Forwarded-For`: the visitor is the entry that
many places from the end, reading every `X-Forwarded-For` line. With 0 (the default) the header is
ignored, because anyone can write it; uvicorn's own proxy-header handling is off. An IPv4-mapped
IPv6 address counts as its IPv4 address.

| Variable | Default | What it sets |
|---|---|---|
| `LIVE_PER_IP_DAILY` | `5` | Messages per visitor a day, at most 1000 |
| `LIVE_SITE_DAILY` | `50` | Messages for the whole site a day, at most 1000. The deploy sets 40 (`deploy/cloudrun.env`): about 100 model calls at 2.55 a message, below the free plan's daily limit. The site shows a quota limit above 1000 as the service being down, so the server refuses to start with a bigger cap |
| `LIVE_CUSTOMER_ID` | `C-1042` | The customer every live visitor talks as |
| `ALLOWED_ORIGINS` | none | Origins allowed by CORS, comma-separated, like `https://demo.example.com`. `*` is refused |
| `TRUSTED_PROXY_HOPS` | `0` | See above |
| `WEBHOOK_SECRET` | none | The ticket webhook's HMAC secret, 32 characters or more. Without it the webhook is off |
| `DATA_DIR` | the repository's `data/` | Where the store data is; `/app/data` in the image. Only the files the seed generates are read: a file dropped into the folder is ignored, and a missing one stops the start |
