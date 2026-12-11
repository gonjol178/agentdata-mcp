#!/usr/bin/env python3
"""AgentData x AIsa — feed enrichment demo v2 (contract-address resolution).

Why v2 exists: the v1 run resolved feed assets by ticker symbol and hit a
symbol collision — three unrelated tokens trade as "MCAT" on CoinGecko, and
v1 attributed the largest one's market data ($503k/24h) to our MCAT. A
context layer that can attach the WRONG token's market data is worse than
none, so v2 resolves identity the way AgentData verifies everything else:
from the chain itself.

Pipeline:
  1. GET /v1/credits/balance                       (free — auth + balance)
  2. For each feed signal with a tx hash, read the transaction receipt from
     a public BSC RPC and take the token contract from the Transfer log
     that delivered the asset to our wallet. (Our own chain tooling, $0.)
  3. GET /apis/v1/coingecko/coins/binance-smart-chain/contract/{address}
     via AIsa ($0.008/call) — market data for THAT contract, or an honest
     "not listed".
  4. GET /apis/v1/financial/crypto/prices/snapshot?ticker=BNB-USD via AIsa
     (chain context for a BSC feed).
  5. GET /v1/credits/balance                       (free — spend proof)

Signals without a transaction of ours (the MITI sold-out alert) have no
contract on file and are reported as not checked — never guessed.

Outputs: feed-enriched.json, run-report.md (v1 outputs preserved as
feed-enriched-v1-symbol.json / run-report-v1-symbol.md).

The AIsa credential is never read directly: dynamic_credentials attaches an
hsurr: surrogate for connector custom.aisa and Muse swaps in the real key
only on the approved request to api.aisa.one.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response

HERE = Path(__file__).resolve().parent
FEED_PATH = HERE.parent.parent / "xmail-site" / "feed.json"
BASE = "https://api.aisa.one"
HOSTS = ["api.aisa.one", "mcp.aisa.one"]
BSC_RPCS = ["https://rpc-bsc.48.club", "https://bsc-dataseed.binance.org",
            "https://bsc-dataseed1.defibit.io",
            "https://bsc-rpc.publicnode.com"]
WALLET = "0xe493bd4143fde063ccf40f43943627382b11eb28"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

CALLS = []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def aisa_get(path, label, timeout=120):
    req = urllib.request.Request(
        BASE + path, headers={"Accept": "application/json"}, method="GET")
    add_surrogate_to_request(req, "custom.aisa", allowed_hosts=HOSTS)
    t0 = time.time()
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as resp:
            payload = read_json_response(resp)
            CALLS.append({"label": label, "path": path, "status": resp.status,
                          "elapsed_s": round(time.time() - t0, 2)})
            return payload
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")[:400]
        CALLS.append({"label": label, "path": path, "status": e.code,
                      "elapsed_s": round(time.time() - t0, 2), "error": raw})
        return None
    except Exception as e:
        CALLS.append({"label": label, "path": path, "status": None,
                      "elapsed_s": round(time.time() - t0, 2),
                      "error": f"{type(e).__name__}: {e}"})
        return None


def token_contract_from_receipt(tx_hash):
    """Token contract that transferred an asset to our wallet in this tx."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": "eth_getTransactionReceipt",
                       "params": [tx_hash]}).encode()
    receipt = {}
    for rpc in BSC_RPCS:
        req = urllib.request.Request(
            rpc, data=body,
            headers={"Content-Type": "application/json",
                     "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) "
                     "AppleWebKit/537.36 (KHTML, like Gecko) "
                     "Chrome/126.0 Safari/537.36"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                receipt = json.loads(resp.read()).get("result") or {}
            if receipt:
                break
        except Exception:
            continue
    for log in receipt.get("logs", []):
        topics = log.get("topics") or []
        if len(topics) >= 3 and topics[0].lower() == TRANSFER_TOPIC \
                and topics[2].lower().endswith(WALLET[2:]):
            return log["address"]
    return None


def main():
    feed = json.loads(FEED_PATH.read_text())
    signals = feed["signals"]

    bal_before = aisa_get("/v1/credits/balance", "balance (before)")
    bnb = aisa_get("/apis/v1/financial/crypto/prices/snapshot?ticker=BNB-USD",
                   "BNB-USD snapshot")

    enriched = []
    for sig in signals:
        ctx = {"source": "AIsa (CoinGecko by contract address + Financial)",
               "resolution": "contract_address", "market_listing": None,
               "verdict": None}
        tx = sig.get("tx")
        if not tx:
            ctx["market_listing"] = "not_checked"
            ctx["verdict"] = ("No transaction of ours exists for this "
                              "signal, so no contract address is on file; "
                              "market context not checked — never guessed.")
            out = dict(sig); out["context"] = ctx; enriched.append(out)
            continue
        contract = token_contract_from_receipt(tx)
        ctx["token_contract"] = contract
        if not contract:
            ctx["market_listing"] = "unresolved"
            ctx["verdict"] = ("No Transfer to our wallet found in the "
                              "receipt; contract unresolved.")
            out = dict(sig); out["context"] = ctx; enriched.append(out)
            continue
        data = aisa_get(
            "/apis/v1/coingecko/coins/binance-smart-chain/contract/"
            + contract, f"CoinGecko by contract for {sig['id']}")
        md = (data or {}).get("market_data") if isinstance(data, dict) else None
        if data and md and md.get("current_price", {}).get("usd") is not None:
            ctx["market_listing"] = "listed"
            ctx["coin_id"] = data.get("id")
            ctx["price_usd"] = md["current_price"]["usd"]
            mc = md.get("market_cap") or {}
            ctx["market_cap_usd"] = mc.get("usd")
            tv = md.get("total_volume") or {}
            ctx["total_volume_24h_usd"] = tv.get("usd")
            vol = tv.get("usd") or 0
            ctx["verdict"] = (
                "This exact contract is listed and trading "
                f"(24h volume ${vol:,.0f})." if vol >= 10000 else
                "This exact contract is listed, but 24h volume is thin "
                f"(${vol:,.0f}) — liquidity is a real constraint.")
        else:
            ctx["market_listing"] = "not_found"
            ctx["verdict"] = ("This exact contract has no CoinGecko listing "
                              "— treat as untraded; the on-chain signal "
                              "stands on its own.")
        out = dict(sig); out["context"] = ctx; enriched.append(out)

    bal_after = aisa_get("/v1/credits/balance", "balance (after)")

    spent = None
    try:
        spent = (bal_before["available_balance_micros_usd"]
                 - bal_after["available_balance_micros_usd"]) / 1e6
    except Exception:
        pass

    result = {
        "feed": "AgentData — enriched sample (AIsa market context layer, v2)",
        "provider": "XMail",
        "enriched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "chain_context": {"BNB-USD snapshot (via AIsa Financial)": bnb},
        "signals": enriched,
        "run_ledger": CALLS,
        "balance_before": bal_before,
        "balance_after": bal_after,
        "spent_usd": spent,
    }
    (HERE / "feed-enriched.json").write_text(json.dumps(result, indent=2))

    lines = ["# Enrichment run report (v2 — contract-address resolution)", ""]
    lines.append(f"Signals processed: {len(enriched)}")
    for s in enriched:
        c = s["context"]
        lines.append(f"- {s['id']}: {c['market_listing']} — {c['verdict']}")
    lines.append("")
    lines.append(f"Total AIsa spend for this run: ${spent}")
    lines.append("")
    lines.append("Calls made:")
    for c in CALLS:
        lines.append(f"- [{c['status']}] {c['label']} ({c['elapsed_s']}s) "
                     f"{c['path']}")
    (HERE / "run-report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
