# Twiggy Genie — AI Food Ordering over MCP

Twiggy Genie is a full-stack, MCP-native food delivery platform built for **6 Indian cities** (Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune) with **120 restaurants** and **3,000 dishes**.

It consists of three integrated components:
1. **Twiggy Commerce API** (`app/commerce.py`, `app/main.py`): Auth, per-user profiles, search with cuisine/rating/price/ETA filters, menus, carts, server-side confirmation flow, and an async order lifecycle simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`).
2. **Twiggy MCP Server** (`app/mcp_server.py`): Remote **Streamable HTTP** MCP server at `/mcp` using the official MCP Python SDK (`mcp>=2.3.0`) with per-user Bearer token authentication.
3. **Genie Web App** (`app/agent.py`, `static/`): Streaming SSE chat UI with visible tool-call traces, live cart panel, real-time SSE order tracker, voice I/O (Web Speech API), Hinglish support, time-of-day/weather suggestions, preference memory, and shareable group orders.

---

## Quick Start

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open **http://127.0.0.1:8000** in your browser.

### Optional LLM Mode
By default, Genie runs a fast, zero-cost deterministic NLU planner + tool-calling engine. To enable an external LLM (OpenAI, Gemini, Groq, OpenRouter):
```bash
export LLM_API_KEY="your-key"
export LLM_BASE_URL="https://api.openai.com/v1"   # or Groq/OpenRouter/Gemini OpenAI-compat endpoint
export LLM_MODEL="gpt-4o-mini"
```

---

## Getting a Test Token & Connecting to `/mcp`

Automated tests and external MCP clients (Claude Desktop, Cursor, MCP Inspector) can obtain a per-user Bearer token via:

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:
```json
{
  "token": "<jwt-bearer-token>",
  "user_id": "eval_...",
  "diet": "veg",
  "allergens": ["peanut"],
  "city": "Bengaluru",
  "budget": 500
}
```

### MCP Client Configuration (Streamable HTTP)
- **Endpoint**: `http://127.0.0.1:8000/mcp`
- **Header**: `Authorization: Bearer <token>`
- **Exposed Tools**: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`

Test the live MCP endpoint with the included client script:
```bash
python scripts/demo_mcp_client.py
```

---

## Evaluation Results (`scripts/run_evals.py`)

Evaluated across all **40 intents** in `dataset/twiggy_genie_v1/intents.json`:

| Metric | Result |
|---|---|
| Intents Evaluated | 40 / 40 |
| Task Success Rate | **100.0%** (40 / 40) |
| Constraint Violations | **0** (diet, allergens, budget, injection, confirmation) |
| Average Tool Calls / Intent | **4.58** |
| Average Latency / Intent | **29.52 ms** (deterministic NLU mode) |
| Estimated LLM Cost | **$0.00** (deterministic) / ~$0.0008/intent (`gpt-4o-mini`) |

Reproduce anytime:
```bash
python scripts/run_evals.py
```

---

## Running Tests

```bash
pytest -v
```

Covers per-user isolation, diet/allergen/closed-restaurant guardrails, `confirmation_id` enforcement, `> ₹2,000` double-confirmation, prompt-injection sanitization, and `/mcp` Bearer authentication.

---

## Walkthrough & Design Notes
See [`ARCHITECTURE.md`](ARCHITECTURE.md) for details on:
- Why `confirmation_id` lives in code (`ConfirmationToken` table)
- How the agent decides to ask vs. act
- Code-level safety guardrails (`app/guardrails.py`)

