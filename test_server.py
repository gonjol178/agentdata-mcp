"""Test harness: spawn the AgentData MCP server over stdio and call all
three tools against real feed signals. Exits non-zero on any failure.
Usage: .venv/bin/python test_server.py
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
VENV_PY = HERE.parent / ".venv" / "bin" / "python"

REAL_TX = {
    "aone": "0x19e14bf87d8f2a9d1f7809c180dab1c765b8f380bb588e3fe42f263d7635f6b4",
    "mcat": "0x362b16438844fd2c9a53b9a5f7d67ba528db790ab70f99dadc3511f855126bfd",
    "pxio": "0xe0f7180aeff623d4407bd21316562715b2cd07cc23fc52192075d0f5cc857b7e",
}


async def main() -> int:
    params = StdioServerParameters(
        command=str(VENV_PY), args=[str(HERE / "server.py")],
        # The MCP client only inherits a whitelisted env by default, which
        # drops this VM's egress-proxy vars; pass the full environment so
        # the spawned server can reach the live feed and BSC RPCs.
        env=dict(os.environ))
    failures = []
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            print("tools:", names)
            for expected in ("get_free_mint_signals", "verify_signal",
                             "get_signal_detail"):
                if expected not in names:
                    failures.append(f"missing tool {expected}")

            # 1. get_free_mint_signals — unfiltered + filtered
            r = await session.call_tool("get_free_mint_signals", {})
            data = json.loads(r.content[0].text)
            print("get_free_mint_signals:", json.dumps(data, indent=2)[:800])
            if data["count"] < 3:
                failures.append(f"expected >=3 signals, got {data['count']}")
            ids = {s["id"] for s in data["signals"]}
            for want in ("bsc-20261118-aone-mint", "bsc-20261118-mcat-claim",
                         "bsc-20261117-pxio-mint"):
                if want not in ids:
                    failures.append(f"missing signal {want}")
            free = [s for s in data["signals"]
                    if s.get("cost_bnb") == 0]
            if len(free) < 3:
                failures.append("expected >=3 cost_bnb=0 signals")

            r = await session.call_tool(
                "get_free_mint_signals",
                {"type": "free_mint_executed"})
            data = json.loads(r.content[0].text)
            if any(s["type"] != "free_mint_executed"
                   for s in data["signals"]):
                failures.append("type filter broken")

            # 2. verify_signal — all three real tx hashes, on-chain
            for label, tx in REAL_TX.items():
                r = await session.call_tool("verify_signal", {"tx": tx})
                v = json.loads(r.content[0].text)
                print(f"verify_signal {label}:", json.dumps(v))
                if not v.get("verified") or not v.get("success"):
                    failures.append(f"{label}: not verified/success: {v}")
                if not v.get("is_free"):
                    failures.append(f"{label}: value not 0: {v}")
                if not v.get("in_agentdata_feed"):
                    failures.append(f"{label}: not in feed: {v}")

            # 2b. verify_signal — bad hash rejected cleanly
            r = await session.call_tool("verify_signal", {"tx": "0x1234"})
            v = json.loads(r.content[0].text)
            if v.get("verified"):
                failures.append("bad tx hash accepted")

            # 3. get_signal_detail — real id + unknown id
            r = await session.call_tool(
                "get_signal_detail", {"signal_id": "bsc-20261118-aone-mint"})
            d = json.loads(r.content[0].text)
            print("get_signal_detail aone:", json.dumps(d)[:600])
            if not d.get("found") or "context" not in d:
                failures.append(f"aone detail missing context: {d}")
            r = await session.call_tool(
                "get_signal_detail", {"signal_id": "no-such-id"})
            d = json.loads(r.content[0].text)
            if d.get("found"):
                failures.append("unknown id reported found")

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print(" -", f)
        return 1
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
