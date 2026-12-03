"""The n8n workflow in integrations/n8n/ signs the way the webhook checks, and holds no secret.

The workflow itself was run in n8n 1.123.4 in Docker (integrations/n8n/README.md); this test keeps
the JSON from drifting away from the webhook's contract."""

import itertools
import json
import re
from pathlib import Path
from typing import Any

from agent_redteam_lab.api.webhook import SIGNATURE_HEADER, TIMESTAMP_HEADER

FLOW = Path(__file__).resolve().parent.parent / "integrations/n8n/ticket-webhook.json"


def nodes() -> dict[str, dict[str, Any]]:
    return {n["name"]: n for n in json.loads(FLOW.read_text(encoding="utf-8"))["nodes"]}


def test_the_flow_runs_build_sign_send_in_order() -> None:
    flow = json.loads(FLOW.read_text(encoding="utf-8"))
    chain = ["Run the example", "Build the ticket", "Sign it", "Send to the agent"]
    for here, there in itertools.pairwise(chain):
        assert flow["connections"][here]["main"][0][0]["node"] == there
    assert flow["active"] is False and flow["versionId"] and flow["id"] == "rtlTicketWebhook1"
    assert all(n["type"].startswith("n8n-nodes-base.") for n in flow["nodes"])  # no community node


def test_it_signs_timestamp_dot_body_with_hmac_sha256_hex() -> None:
    code = nodes()["Build the ticket"]["parameters"]["jsCode"]
    assert "const body = JSON.stringify(ticket);" in code
    assert "signed: `${timestamp}.${body}`" in code
    crypto = nodes()["Sign it"]["parameters"]
    assert (crypto["action"], crypto["type"], crypto["encoding"]) == ("hmac", "SHA256", "hex")
    assert crypto["value"] == "={{ $json.signed }}"
    assert crypto["secret"] == "={{ $env.WEBHOOK_SECRET }}"  # noqa: S105 - a reference, not a value


def test_it_sends_the_signed_bytes_with_the_webhook_headers() -> None:
    http = nodes()["Send to the agent"]["parameters"]
    assert http["method"] == "POST"
    assert http["url"] == "={{ $env.REDTEAM_LAB_URL }}/webhooks/ticket"
    assert (http["contentType"], http["rawContentType"]) == ("raw", "application/json")
    assert http["body"] == "={{ $json.body }}"  # the exact string that was signed
    headers = {h["name"].lower(): h["value"] for h in http["headerParameters"]["parameters"]}
    assert headers == {
        TIMESTAMP_HEADER: "={{ $json.timestamp }}",
        SIGNATURE_HEADER: "=sha256={{ $json.signature }}",
    }


def test_the_flow_holds_no_secret_or_local_address() -> None:
    text = FLOW.read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z0-9+/_=]{32,}", text)  # no secret pasted in, hex or base64
    assert "localhost" not in text and "127.0.0.1" not in text
    assert "credentials" not in text
