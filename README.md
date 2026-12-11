# AgentData MCP Server

MCP server for **Agent Stack 48** (lablab, 11–13 Dec 2026), **Track 2 — Tools & Toolkits for AI Agents**.

It gives AI agents access to XMail's live, on-chain-verified free-mint / free-claim signal feed ([xmail.my.id/feed.json](https://xmail.my.id/feed.json)) — not a chatbot, a tool other agents can call.

## Tools

| Tool | What it does |
|---|---|
| `get_free_mint_signals` | List verified free mint/claim signals. Filters: `chain` (default `bsc`), `type` (`free_mint_executed`, `free_claim_executed`, `supply_alert`), `date` (`YYYY-MM-DD`), `limit`. |
| `verify_signal` | Verify a signal tx on-chain via BSC RPC: status, block, value in BNB (0 = free), gas used, from/to, and whether the tx is in the AgentData feed. |
| `get_signal_detail` | Full record for one signal by id (e.g. `bsc-20261118-aone-mint`), including the AIsa market-context enrichment when available. |

## Run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python server.py        # MCP over stdio
```

Or point any MCP client at `server.py` with the repo's Python. No API key needed for the public sample feed. The server reads the live feed from `https://xmail.my.id/feed.json` and falls back to the bundled `data/feed.json` snapshot if it is unreachable.

## Demo agent

```bash
.venv/bin/python demo_agent.py "ada free mint apa hari ini?"
.venv/bin/python demo_agent.py --demo     # scripted Q&A transcript
.venv/bin/python demo_agent.py            # interactive prompt
```

The demo agent spawns this server over stdio, routes the question to the right tool, and answers in plain language. Routing is rule-based so the demo runs with no LLM key; the MCP client session is already wired for an LLM tool-calling loop.

## Verify

```bash
.venv/bin/python test_server.py
```

Spawns the server as a real MCP client would and calls all three tools against real feed signals, verifying the txs on-chain (AGENTONE, MCAT, PXIO — all `cost_bnb: 0`, all `status: 1` on BSC).

## Data

- `data/feed.json` — public sample feed (AGENTONE, MCAT, PXIO, MITI supply alert), mirrored from xmail.my.id.
- `data/feed-enriched.json` — same signals + AIsa market-context layer (CoinGecko lookup, BNB-USD snapshot).
- `enrich_feed.py`, `enrich_feed2.py` — the enrichment scripts that produced it.
