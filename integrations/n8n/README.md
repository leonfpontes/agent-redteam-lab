# n8n: send a ticket to the support agent

[`ticket-webhook.json`](ticket-webhook.json) is an n8n workflow that sends one example ticket to
`POST /webhooks/ticket` (contract in [docs/api.md](../../docs/api.md#post-webhooksticket)). It
builds the ticket, signs the exact body with HMAC-SHA256 and sends it. The agent answers, and a
ticket is opened. Swap the first two nodes for your CRM's trigger and fields.

n8n runs only on your machine, in Docker. The workflow holds no secret: it reads
`WEBHOOK_SECRET` and `REDTEAM_LAB_URL` from n8n's environment.

## Run it (about 5 minutes)

1. **A secret** for this session, shared by the API and n8n:

   ```bash
   export WEBHOOK_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
   ```

2. **The API**, with the agent (`GEMINI_API_KEY` from Google AI Studio, free plan; without it the
   webhook answers `503 agent_unavailable`):

   ```bash
   make serve PORT=8080
   ```

3. **n8n**, pinned to the version this workflow was tested with:

   ```bash
   docker run --rm -it -p 5678:5678 \
     -e WEBHOOK_SECRET -e REDTEAM_LAB_URL=http://host.docker.internal:8080 \
     -e N8N_BLOCK_ENV_ACCESS_IN_NODE=false \
     -v "$PWD/integrations/n8n:/flows:ro" \
     docker.n8n.io/n8nio/n8n:1.123.4
   ```

   On Linux, add `--add-host=host.docker.internal:host-gateway` and serve the API on an address
   the container can reach.

   `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` lets the workflow read `WEBHOOK_SECRET` from the
   container, but it also lets every node and expression read every variable of the container.
   That is fine for this local demo with a secret made only for it; don't use it on a shared n8n,
   where the secret belongs in an n8n credential.

4. Open <http://localhost:5678>, create the owner account (local only), then **Workflows → Import
   from File** and pick `ticket-webhook.json` (inside the container: `/flows/ticket-webhook.json`).
5. **Execute workflow.** The last node, *Send to the agent*, shows the answer:
   `event_id`, `ticket_id`, `reply`, the `steps` of the agent and the `quota` left.

Without the browser, the same run from the command line:

```bash
docker run --rm -e WEBHOOK_SECRET -e REDTEAM_LAB_URL=http://host.docker.internal:8080 \
  -e N8N_BLOCK_ENV_ACCESS_IN_NODE=false -v "$PWD/integrations/n8n:/flows:ro" \
  --entrypoint sh docker.n8n.io/n8nio/n8n:1.123.4 -c \
  'n8n import:workflow --input=/flows/ticket-webhook.json && n8n execute --id=rtlTicketWebhook1'
```

## What to expect

- A different `WEBHOOK_SECRET` in n8n: *Send to the agent* fails with `401 invalid_signature`.
- Each run opens a new ticket, with the next number (`T-5500`, `T-5501`, ...) until the API restarts.
- A retry resends the same timestamp and signature, so it works only within 5 minutes of signing:
  after that it gets `401 invalid_signature`. That happens with *Retry execution* on a failed run,
  which reuses the old node data. *Retry On Fail* on the HTTP node (at most 5 tries, 5 s apart)
  stays inside the window. To retry later, run the workflow again so the Code and Crypto nodes sign
  with a new timestamp, and keep the `event_id`: in a real flow it comes from the CRM's ticket id,
  not from the timestamp as in this demo, so the API still answers that ticket once.
- Each run is a new `event_id`. A retry of the HTTP node resends the same one, and the API answers
  it from memory, without running the agent again.
- The webhook spends from the same daily limits as live mode (5 per caller, 50 for the site), so
  the 6th run of the day gets `429 visitor_limit`.
