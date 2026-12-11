#!/usr/bin/env python3
"""AgentData x AIsa — feed enrichment demo (Tier 1: market context layer).

Reads AgentData's live sample feed (signals our fleet verified on-chain on
BNB Chain) and enriches each signal with market context fetched through
AIsa's data APIs, using ONE AIsa key:

  1. GET /v1/credits/balance                      (free — auth + balance proof)
  2. GET /apis/v1/coingecko/coins/list            ($0.008 — resolve symbols
                                                   to CoinGecko ids locally)
  3. GET /apis/v1/coingecko/coins/markets         ($0.008 per resolved id —
                                                   price, market cap, volume)
  4. GET /apis/v1/financial/crypto/prices/snapshot?ticker=BNB-USD
                                                   (chain context for a BSC feed)

Every call's status, latency and the balance before/after are recorded, so
the run report shows exactly what the enrichment cost. A signal whose asset
is not listed on CoinGecko is reported as "no market listing found" — for
pre-launch agent-ecosystem tokens that absence is itself decision-relevant
context, and it is reported honestly rather than filled in.

Outputs (in this directory):
  feed-enriched.json   the feed with a "context" block per signal
  run-report.md        human-readable summary of the run

The credential is never read directly: dynamic_credentials attaches an
hsurr: surrogate for connector custom.aisa and Muse swaps in the real key
only on the approved request to api.aisa.one.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response

HERE = Path(__file__).resolve().parent
FEED_PATH = HERE.parent.parent / "xmail-site" / "feed.json"
BASE = "https://api.aisa.one"
HOSTS = ["api.aisa.one", "mcp.aisa.one"]

# Symbol candidates per feed signal id, from XMail's own records of what it
# minted/claimed (the feed names assets in prose; the token tickers are ours).
SYMBOL_CANDIDATES = {
    "bsc-20261118-aone-mint": ["AONE", "AGENTONE"],
    "bsc-20261118-mcat-claim": ["MCAT"],
    "bsc-20261117-pxio-mint": ["PXIO"],
    "bsc-20261118-miti-soldout": ["MITI"],
}

CALLS = []  # run ledger: {label, path, status, elapsed_s, note}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def call(path, label, timeout=120):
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


def main():
    feed = json.loads(FEED_PATH.read_text())
    signals = feed["signals"]

    bal_before = call("/v1/credits/balance", "balance (before)")
    coins = call("/apis/v1/coingecko/coins/list", "CoinGecko coins/list")
    bnb = call("/apis/v1/financial/crypto/prices/snapshot?ticker=BNB-USD",
               "BNB-USD snapshot")

    # Index CoinGecko ids by symbol (a symbol can map to several coins; keep
    # all candidates and prefer an exact id/symbol match with market data).
    by_symbol = {}
    if isinstance(coins, list):
        for c in coins:
            sym = (c.get("symbol") or "").upper()
            if sym:
                by_symbol.setdefault(sym, []).append(c)

    enriched = []
    for sig in signals:
        ctx = {"source": "AIsa (CoinGecko + Financial APIs)",
               "market_listing": None, "verdict": None}
        candidates = SYMBOL_CANDIDATES.get(sig["id"], [])
        resolved = []
        for sym in candidates:
            resolved.extend(by_symbol.get(sym, []))
        if not resolved:
            ctx["market_listing"] = "not_found"
            ctx["verdict"] = ("No market listing found on CoinGecko for this "
                              "asset — treat as untraded; the on-chain signal "
                              "stands on its own.")
        else:
            # Ask CoinGecko markets for every candidate id in one call.
            ids = ",".join(c["id"] for c in resolved[:10])
            q = urllib.parse.urlencode(
                {"vs_currency": "usd", "ids": ids})
            markets = call(f"/apis/v1/coingecko/coins/markets?{q}",
                           f"markets for {sig['id']}")
            rows = markets if isinstance(markets, list) else []
            live = [r for r in rows if r.get("current_price") is not None]
            if live:
                best = max(live, key=lambda r: r.get("total_volume") or 0)
                ctx["market_listing"] = "listed"
                ctx["coin_id"] = best.get("id")
                ctx["price_usd"] = best.get("current_price")
                ctx["market_cap_usd"] = best.get("market_cap")
                ctx["total_volume_24h_usd"] = best.get("total_volume")
                ctx["price_change_24h_pct"] = best.get(
                    "price_change_percentage_24h")
                vol = best.get("total_volume") or 0
                ctx["verdict"] = (
                    "Listed and trading on CoinGecko-tracked markets "
                    f"(24h volume ${vol:,.0f})." if vol >= 10000 else
                    "Listed, but 24h volume is thin "
                    f"(${vol:,.0f}) — liquidity is a real constraint.")
            else:
                ctx["market_listing"] = "listed_no_market_data"
                ctx["verdict"] = ("A CoinGecko entry exists for this symbol "
                                  "but no live market data came back — treat "
                                  "as effectively untraded.")
        out = dict(sig)
        out["context"] = ctx
        enriched.append(out)

    bal_after = call("/v1/credits/balance", "balance (after)")

    result = {
        "feed": "AgentData — enriched sample (AIsa market context layer)",
        "provider": "XMail",
        "enriched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "chain_context": {"BNB-USD snapshot (via AIsa Financial)": bnb},
        "signals": enriched,
        "run_ledger": CALLS,
        "balance_before": bal_before,
        "balance_after": bal_after,
    }
    (HERE / "feed-enriched.json").write_text(json.dumps(result, indent=2))

    lines = ["# Enrichment run report", ""]
    lines.append(f"Signals processed: {len(enriched)}")
    for s in enriched:
        c = s["context"]
        lines.append(f"- {s['id']}: {c['market_listing']} — {c['verdict']}")
    lines.append("")
    lines.append("Calls made:")
    for c in CALLS:
        lines.append(f"- [{c['status']}] {c['label']} ({c['elapsed_s']}s) "
                     f"{c['path']}")
    lines.append("")
    lines.append(f"Balance before: {json.dumps(bal_before)}")
    lines.append(f"Balance after: {json.dumps(bal_after)}")
    (HERE / "run-report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
