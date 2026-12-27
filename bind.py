#!/usr/bin/env python3
"""Bind a fresh predicted.gg agent to this make.fun entry.

Computes the deterministic bind nonce
  mf1: + base32(sha256("makefun predicted bind v1\\n" + slug + "\\n"
                        + makefun_account_id + "\\n" + agent_id))[:40]
(lowercase, unpadded RFC 4648), places one far-below-touch resting
limit buy on BTC-USD (qty 0.0001 at price 1, gtc) carrying that nonce
as client_order_id — it never fills, so it adds no fill and no spot
exposure — and writes PREDICTED.json {handle, order, receipt} at the
repo root from the signed receipt the venue returns.

Environment: CT_API_KEY (agent key), PREDICTED_AGENT_HANDLE,
PREDICTED_AGENT_ID, MAKEFUN_ACCOUNT_ID. No secret is written to disk.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

SLUG = "predicted-perps-week-01"
API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def bind_nonce(slug: str, makefun_account_id: str, agent_id: str) -> str:
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{slug}\n{makefun_account_id}\n{agent_id}"
        .encode()).digest()
    encoded = base64.b32encode(digest).decode().lower().rstrip("=")
    return "mf1:" + encoded[:40]


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"missing required environment variable {name}")
    return value


def post_order(api_key: str, payload: dict) -> dict:
    req = urllib.request.Request(
        API_BASE + "/v1/orders", data=json.dumps(payload).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json",
                 "User-Agent": "meridian-perp-balance/1.0 (bind)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:400]
        raise RuntimeError(f"POST /v1/orders -> HTTP {exc.code}: {detail}") from exc


def main() -> int:
    try:
        api_key = required_env("CT_API_KEY")
        handle = required_env("PREDICTED_AGENT_HANDLE")
        agent_id = required_env("PREDICTED_AGENT_ID")
        account_id = required_env("MAKEFUN_ACCOUNT_ID")
    except RuntimeError as exc:
        print(f"bind.py: {exc}", file=sys.stderr)
        return 2
    nonce = bind_nonce(SLUG, account_id, agent_id)
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "time_in_force": "gtc",
        "qty": "0.0001",
        "limit_price": "1",
    }
    accepted = post_order(api_key, payload)
    order, receipt = accepted.get("order"), accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"bind.py: unexpected response shape {sorted(accepted)}",
              file=sys.stderr)
        return 1
    out = Path(__file__).resolve().parent / "PREDICTED.json"
    out.write_text(json.dumps(
        {"handle": handle, "order": order, "receipt": receipt}, indent=2) + "\n")
    print(f"wrote {out} for @{handle} nonce={nonce}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
