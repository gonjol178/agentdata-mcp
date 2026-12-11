"""Demo agent for AgentData MCP Server (Track 2, Agent Stack 48).

Spawns the MCP server over stdio, routes a natural-language question to
the right tool, and answers in plain language. Routing is rule-based so
the demo runs anywhere with no LLM key; the tool calls are the real
product — swap `route()` for an LLM tool-calling loop to make it a full
agent (the MCP client session is already wired for that).

Usage:
  .venv/bin/python demo_agent.py "ada free mint apa hari ini?"
  .venv/bin/python demo_agent.py --demo        # scripted Q&A transcript
  .venv/bin/python demo_agent.py               # interactive prompt
"""
import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
VENV_PY = HERE.parent / ".venv" / "bin" / "python"
TX_RE = re.compile(r"0x[0-9a-fA-F]{64}")
ID_RE = re.compile(r"bsc-\d{8}-[a-z0-9-]+")


def route(question: str) -> tuple[str, dict]:
    """Question -> (tool_name, arguments)."""
    q = question.lower()
    tx = TX_RE.search(question)
    if tx and ("verif" in q or "cek" in q or "check" in q or "valid" in q):
        return "verify_signal", {"tx": tx.group(0)}
    sig = ID_RE.search(question)
    if sig and ("detail" in q or "tentang" in q or "info" in q):
        return "get_signal_detail", {"signal_id": sig.group(0)}
    args: dict = {}
    if "claim" in q:
        args["type"] = "free_claim_executed"
    elif "mint" in q:
        args["type"] = "free_mint_executed"
    m = re.search(r"20\d\d-\d\d-\d\d", question)
    if m:
        args["date"] = m.group(0)
    return "get_free_mint_signals", args


def answer(question: str, tool: str, args: dict, result: dict) -> str:
    if tool == "get_free_mint_signals":
        sigs = result.get("signals", [])
        if not sigs:
            return "Tidak ada sinyal free mint/claim yang cocok di feed AgentData saat ini."
        lines = [f"Ada {len(sigs)} sinyal terverifikasi di feed AgentData "
                 f"(update {result.get('feed_updated')}):"]
        for s in sigs:
            kind = "free mint" if s["type"] == "free_mint_executed" else (
                "free claim" if s["type"] == "free_claim_executed"
                else s["type"])
            cost = s.get("cost_bnb")
            cost_txt = "gratis (0 BNB)" if cost == 0 else f"cost {cost} BNB"
            lines.append(f"- {s['asset']} — {kind}, {s.get('date')}, "
                         f"{cost_txt}, id {s['id']}")
        lines.append("Semua sinyal di atas sudah terverifikasi on-chain "
                     "sebelum dipublikasikan; minta saya verifikasi tx-nya "
                     "kalau mau bukti on-chain.")
        return "\n".join(lines)
    if tool == "verify_signal":
        if not result.get("verified"):
            return (f"Tx {result.get('tx')} tidak terverifikasi: "
                    f"{result.get('error')}")
        free = "GRATIS (value 0 BNB)" if result.get("is_free") else (
            f"BERBAYAR (value {result.get('value_bnb')} BNB)")
        in_feed = ("dan tercatat di feed AgentData sebagai "
                   f"{result.get('feed_signal_id')}" if result.get(
                       "in_agentdata_feed") else
                   "tapi TIDAK tercatat di feed AgentData")
        return (f"Terverifikasi on-chain: tx sukses (status 1) di blok "
                f"{result.get('block_number')}, {free}, gas "
                f"{result.get('gas_used')}, {in_feed}.")
    if tool == "get_signal_detail":
        if not result.get("found"):
            return (f"Sinyal {result.get('id')} tidak ditemukan. "
                    f"ID yang dikenal: {', '.join(result.get('known_ids', []))}")
        ctx = result.get("context", {})
        extra = (f" Konteks pasar: {ctx.get('verdict')}"
                 if ctx.get("verdict") else "")
        return (f"{result.get('asset')} — {result.get('type')}, "
                f"{result.get('date')}, cost {result.get('cost_bnb')} BNB, "
                f"tx {result.get('tx')}.{extra}")
    return json.dumps(result, indent=2)


async def ask(session: ClientSession, question: str) -> str:
    tool, args = route(question)
    res = await session.call_tool(tool, args)
    data = json.loads(res.content[0].text)
    return answer(question, tool, args, data)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", default=None)
    ap.add_argument("--demo", action="store_true",
                    help="run the scripted demo transcript")
    ns = ap.parse_args()

    params = StdioServerParameters(
        command=str(VENV_PY), args=[str(HERE / "server.py")],
        env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            if ns.demo:
                questions = [
                    "ada free mint apa hari ini?",
                    "verifikasi tx 0x19e14bf87d8f2a9d1f7809c180dab1c765b8f380bb588e3fe42f263d7635f6b4",
                    "detail sinyal bsc-20261118-mcat-claim",
                ]
                for q in questions:
                    print(f"\n> {q}")
                    print(await ask(session, q))
                return 0
            if ns.question:
                print(await ask(session, ns.question))
                return 0
            print("AgentData demo agent — ketik pertanyaan (kosong untuk keluar).")
            while True:
                try:
                    q = input("kamu: ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if not q:
                    break
                print(await ask(session, q))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
