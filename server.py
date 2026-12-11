"""
AgentData MCP Server — Track 2, Agent Stack 48 (lablab, 11-13 Des 2026).

Exposes XMail's live, on-chain-verified free-mint / free-claim signal feed
(https://xmail.my.id/feed.json) to AI agents as three MCP tools:

  get_free_mint_signals  - list verified free mint/claim signals (filterable)
  verify_signal          - verify a signal tx on-chain via BSC RPC
  get_signal_detail      - full record for one signal, incl. AIsa enrichment

Transport: stdio (MCP spec). No API key needed for the public sample feed.
Feed source: live https://xmail.my.id/feed.json, with the bundled
data/feed.json as offline fallback.
"""
import json
import os
import sys
import time
from pathlib import Path

import requests
from mcp.server.fastmcp import FastMCP

BASE_DIR = Path(__file__).resolve().parent
LOCAL_FEED = BASE_DIR / "data" / "feed.json"
ENRICHED_FEED = BASE_DIR / "data" / "feed-enriched.json"
LIVE_FEED_URL = "https://xmail.my.id/feed.json"

# BSC public RPCs. Order matters: 48.club (Ken's usual primary) returns null
# for older receipts (pruned), and publicnode needs a token for archive
# lookups, so the Binance dataseeds go first for verify_signal.
BSC_RPCS = [
    "https://bsc-dataseed.binance.org/",
    "https://bsc-dataseed1.defibit.io/",
    "https://bsc-dataseed1.ninicoin.io/",
    "https://rpc-bsc.48.club/",
    "https://bsc.publicnode.com",
]
CHAIN_IDS = {"bsc": 56, 56: 56}

mcp = FastMCP("agentdata")


def load_feed() -> dict:
    """Live feed first; fall back to the bundled snapshot if unreachable.

    The egress proxy occasionally drops a connection mid-request, so the
    live fetch gets two attempts with a short pause between them.
    """
    for _attempt in range(2):
        try:
            r = requests.get(LIVE_FEED_URL, timeout=10)
            r.raise_for_status()
            feed = r.json()
            if isinstance(feed, dict) and feed.get("signals"):
                return feed
        except Exception as e:  # noqa: BLE001 - retry, then offline fallback
            print(f"[agentdata] live feed attempt failed ({e})",
                  file=sys.stderr)
            time.sleep(1)
    print("[agentdata] live feed unreachable; using bundled snapshot",
          file=sys.stderr)
    return json.loads(LOCAL_FEED.read_text())


def load_enrichment() -> dict:
    """signal id -> enrichment context (AIsa market layer), if present."""
    try:
        data = json.loads(ENRICHED_FEED.read_text())
        return {s["id"]: s.get("context") for s in data.get("signals", [])
                if s.get("id")}
    except Exception:
        return {}


def _rpc(method: str, params: list):
    """One JSON-RPC call, trying each BSC endpoint in order.

    A null result (pruned node) or an error payload counts as a miss, not
    an answer, so the next RPC is tried. Two attempts per endpoint because
    the egress proxy occasionally drops a connection mid-request.
    """
    last_err = None
    saw_null_only = True
    for url in BSC_RPCS:
        for _attempt in range(2):
            try:
                r = requests.post(url, json={
                    "jsonrpc": "2.0", "method": method, "params": params,
                    "id": 1,
                }, timeout=15)
                r.raise_for_status()
                payload = r.json()
                if payload.get("error"):
                    last_err = payload["error"]
                    saw_null_only = False
                    break
                result = payload.get("result")
                if result is None:
                    last_err = f"{url} returned null (pruned?)"
                    break
                return result
            except Exception as e:  # noqa: BLE001 - try next RPC/attempt
                last_err = str(e)
                saw_null_only = False
    if saw_null_only:
        # Every node answered "null": the tx genuinely isn't on BSC
        # (as far as the public endpoints can tell).
        return None
    raise RuntimeError(f"all BSC RPCs failed: {last_err}")


@mcp.tool()
def get_free_mint_signals(chain: str = "bsc", type: str | None = None,
                          date: str | None = None,
                          limit: int = 10) -> str:
    """List verified free-mint / free-claim signals from the AgentData feed.

    Every signal was verified on-chain before publication (cost_bnb = 0).
    Filters: chain (default "bsc"), type ("free_mint_executed",
    "free_claim_executed", "supply_alert"), date ("YYYY-MM-DD").
    Returns JSON: {count, signals: [...]}.
    """
    feed = load_feed()
    signals = feed.get("signals", [])
    out = []
    for s in signals:
        if chain and s.get("chain") != chain.lower():
            continue
        if type and s.get("type") != type:
            continue
        if date and s.get("date") != date:
            continue
        out.append(s)
    out = out[: max(1, min(limit, 50))]
    return json.dumps({"count": len(out), "feed_updated": feed.get("updated"),
                       "signals": out}, indent=2)


@mcp.tool()
def verify_signal(tx: str) -> str:
    """Verify one signal transaction on-chain (BSC, chain_id 56).

    Looks up the tx receipt + tx object via BSC RPC and reports:
    status (1 = success), block number, value in BNB (0 = free mint/claim),
    gas used, from/to, and whether the tx is in the AgentData feed.
    Returns JSON.
    """
    tx = tx.strip()
    if not (tx.startswith("0x") and len(tx) == 66):
        return json.dumps({"verified": False,
                           "error": "tx must be a 0x-prefixed 32-byte hash"})
    feed = load_feed()
    in_feed = next((s for s in feed.get("signals", []) if s.get("tx") == tx),
                   None)
    try:
        receipt = _rpc("eth_getTransactionReceipt", [tx])
        txn = _rpc("eth_getTransactionByHash", [tx])
    except Exception as e:  # noqa: BLE001 - surfaced in the result
        return json.dumps({"verified": False, "tx": tx,
                           "error": f"RPC lookup failed: {e}"})
    if receipt is None or txn is None:
        return json.dumps({"verified": False, "tx": tx,
                           "error": "transaction not found on BSC"})
    value_wei = int(txn.get("value", "0x0"), 16)
    result = {
        "verified": True,
        "tx": tx,
        "in_agentdata_feed": bool(in_feed),
        "feed_signal_id": in_feed.get("id") if in_feed else None,
        "status": int(receipt.get("status", "0x0"), 16),
        "success": receipt.get("status") == "0x1",
        "block_number": int(receipt.get("blockNumber", "0x0"), 16),
        "from": txn.get("from"),
        "to": txn.get("to"),
        "value_bnb": value_wei / 10 ** 18,
        "is_free": value_wei == 0,
        "gas_used": int(receipt.get("gasUsed", "0x0"), 16),
        "chain_id": 56,
    }
    return json.dumps(result, indent=2)


@mcp.tool()
def get_signal_detail(signal_id: str) -> str:
    """Full record for one signal by id (e.g. "bsc-20261118-aone-mint"),
    including the AIsa market-context enrichment when available.
    Returns JSON.
    """
    feed = load_feed()
    signal = next((s for s in feed.get("signals", [])
                   if s.get("id") == signal_id), None)
    if signal is None:
        known = [s.get("id") for s in feed.get("signals", [])]
        return json.dumps({"found": False, "id": signal_id,
                           "known_ids": known})
    detail = dict(signal)
    detail["found"] = True
    enrichment = load_enrichment().get(signal_id)
    if enrichment:
        detail["context"] = enrichment
    detail["feed_updated"] = feed.get("updated")
    return json.dumps(detail, indent=2)


if __name__ == "__main__":
    mcp.run()
