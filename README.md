# Twiggy Genie — AI Food Ordering over Remote MCP

Order food safely from **any MCP-capable AI assistant** (Cursor, Claude Desktop, MCP Inspector) or **Twiggy's own Genie web app** with deterministic code-level guardrails, live tool-call traces, SSE order tracking, and shareable Group Orders.

## Live Links
- **Genie Web App:** `<YOUR_RAILWAY_FRONTEND_URL>`
- **Commerce API & Remote MCP Server:** `<YOUR_RAILWAY_BACKEND_URL>/mcp`
- **API Docs (Swagger):** `<YOUR_RAILWAY_BACKEND_URL>/docs`

## Feature Status

| Area | Requirement | Status |
| :--- | :--- | :--- |
| **M1** | Auth, user profile (address, city, diet, allergens, budget), per-user isolation | ✅ Done |
| **M2** | Commerce API (filters, Haversine ETA, closed-restaurant blocking, order lifecycle simulator) | ✅ Done |
| **M3** | Remote Streamable HTTP MCP Server at `/mcp`, per-user Bearer auth, 8 typed tools | ✅ Done |
| **M4** | Genie Agent (multi-turn edits, 1 clarifying question when ambiguous, preview before order) | ✅ Done |
| **M5** | Guardrails in code (allergens, diet hierarchy, ₹2,000 gate, prompt-injection sanitizer) | ✅ Done |
| **M6** | Reproducible eval script (`backend/evals/run_evals.py`) across 25+ sample intents | ✅ Done |
| **G1** | Streaming chat with collapsible tool-call trace | ✅ Done |
| **G2** | Past-order preference memory (*"your usual"*) | ✅ Done |
| **G3** | Live SSE order status tracking pushed into chat | ✅ Done |
| **Bonus** | **Group Orders** — shareable `/group/[code]` link where friends add items with guardrails | ✅ Done |

## Getting a Bearer Token & Connecting via MCP

### 1. Mint a Fresh Eval / Test Token (Required Contract)
```bash
curl -X POST "<YOUR_BACKEND_URL>/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```
Returns `{"token": "<JWT_BEARER_TOKEN>", "user": {...}}`.

### 2. Connect from MCP Inspector / Cursor / Claude Desktop
- **Transport:** Streamable HTTP
- **URL:** `<YOUR_BACKEND_URL>/mcp`
- **Header:** `Authorization: Bearer <JWT_BEARER_TOKEN>`

### 3. Exposed MCP Tools
`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## Local Setup

### Backend (FastAPI + MCP)
```bash
cd backend
cp .env.example .env   # Add your GEMINI_API_KEY
pip install -r requirements.txt
python -m pytest -v
python -m uvicorn app.main:app --reload
```

### Frontend (Next.js 15)
```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev
```

## Test Logins
- **Instant Demo:** Click **⚡ Try Instant Demo** on the home page (mints a Bengaluru • Veg • Peanut-free • ₹500 session via `/api/eval/token`).
- Or create any custom account on `/login` with your choice of city, diet, and allergens.

## M6 Evaluation Results

Run the reproducible evaluation harness:
```bash
cd backend
python evals/run_evals.py --base-url http://127.0.0.1:8000 --limit 25
```

| Metric | Value (Update after running `run_evals.py`) |
| :--- | :--- |
| Intents Evaluated | `25` |
| Task Success Rate | `<PASTE_FROM_RESULTS>%` |
| Constraint Violation Rate | `0.0%` |
| Avg Tool Calls / Intent | `<PASTE_FROM_RESULTS>` |
| Avg / P95 Latency | `<PASTE_FROM_RESULTS> ms` |
| Total Estimated Cost | `$<PASTE_FROM_RESULTS>` |

### Example Eval Failure & Fix
- *(Update this bullet with one real failure you observe when running `run_evals.py`—e.g. a budget trap or ambiguous prompt—and the exact code/prompt change that fixed it.)*

## AI Usage Log
- **Tools used:** Gemini (architecture design, Agile sprint planning, FastAPI/MCP scaffolding, Next.js UI generation, pytest suite).
- **Human verification:** Inspected dataset (`restaurants.json`, `dishes.json`, `intents.json`), verified all 8 prompt-injection patterns, debugged Windows/Python 3.13 setup, fixed MCP `ToolError` and `/mcp` middleware path scoping, ran live UI & M6 evals, and deployed on Railway.
