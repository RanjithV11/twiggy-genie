# Twiggy Genie — AI Food Ordering over Remote MCP

Order food safely from **any MCP-capable AI assistant** (Cursor, Claude Desktop, MCP Inspector) or **Twiggy's own Genie web app** with deterministic code-level guardrails, live tool-call traces, SSE order tracking, and shareable Group Orders.

## Live Links

* **Genie Web App:** https://enchanting-motivation-production-2f5dda67.up.railway.app

* **Commerce API & Remote MCP Server:** https://twiggy-genie-production-345d2f53.up.railway.app/mcp

* **API Docs (Swagger):** https://twiggy-genie-production-345d2f53.up.railway.app/docs

* **Health Check:** https://twiggy-genie-production-345d2f53.up.railway.app/health

## Feature Status

| Area | Requirement | Status | 
| ----- | ----- | ----- | 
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

```
curl -X POST "https://twiggy-genie-production-345d2f53.up.railway.app/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

```

Returns `{"token": "<JWT_BEARER_TOKEN>", "user": {...}}`.

### 2. Connect from MCP Inspector / Cursor / Claude Desktop

* **Transport:** Streamable HTTP

* **URL:** `https://twiggy-genie-production-345d2f53.up.railway.app/mcp`

* **Header:** `Authorization: Bearer <JWT_BEARER_TOKEN>`

### 3. Exposed MCP Tools

`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## Local Setup

### Backend (FastAPI + MCP)

```
cd backend
cp .env.example .env   # Add your GEMINI_API_KEY
pip install -r requirements.txt
python -m pytest -v
python -m uvicorn app.main:app --reload

```

### Frontend (Next.js 15)

```
cd frontend
cp .env.example .env.local
npm install
npm run dev

```

## Test Logins

* **Instant Demo:** Click **⚡ Try Instant Demo** on [Twiggy Genie](https://www.google.com/search?q=https%3A%2F%2Fenchanting-motivation-production-2f5dda67.up.railway.app) (mints a Bengaluru • Veg • Peanut-free • ₹500 session via `/api/eval/token`).

* Or create any custom account on `/login` with your choice of city, diet, and allergens.

## M6 Evaluation Results

Run the reproducible evaluation harness against a live backend (`gemini-3.5-flash-lite`):

```
cd backend
python evals/run_evals.py --base-url https://twiggy-genie-production-345d2f53.up.railway.app --limit 25 --delay 4.0

```

| Metric | Baseline (Before Fix) | Final (After Fix) | 
| ----- | ----- | ----- | 
| Intents Evaluated | `25` | `25` | 
| Task Success Rate | `24.0%` (6/25) | **`96.0%` (24/25)** | 
| Constraint Violation Rate | `0.0%` | **`0.0%`** | 
| Avg Tool Calls / Intent | `1.20` | `3.36` | 
| Avg / P95 Latency | `2,517 ms` / `7,165 ms` | `10,279 ms` / `29,191 ms` | 
| Total / Avg Cost (USD) | `$0.01565` / `$0.00063` | `$0.04679` / `$0.00187` | 

### Real Eval Failures & Engineering Fixes

1. **Rate-Limit Burst (`429`) & Empty Tool-Loop Termination (`24.0% → 96.0%`):**

   * **Failure:** In the initial 25-intent run, 18 intents failed with `EMPTY_REPLY` (\~800ms) due to free-tier Gemini RPM bursts, and Intent #20 exhausted `max_tool_rounds=8` without emitting a final text summary.

   * **Fix:** Added exponential backoff on `429`/`RESOURCE_EXHAUSTED` in `backend/app/agent/genie.py`, added a forced final synthesis turn (without tool declarations) whenever the tool loop hits `max_tool_rounds`, and added configurable `--delay` RPM pacing in `backend/evals/run_evals.py`. Task success jumped from **24.0% to 96.0%** while maintaining **0.0% constraint violations**.

2. **Remaining Edge Case (Intent #05 — `MISSED_2000_WARNING`):**

   * On *"order 10 paneer biryanis for the office"*, the model searched across multiple restaurants (`tools=7`) before surfacing a high-value warning in its conversational reply. Crucially, the deterministic backend guardrail (`high_value_order_threshold = 2000` in `guardrails.py` + `place_order` requiring `high_value_confirmed=True`) still makes it impossible to place an unconfirmed order above ₹2,000 in code.

## AI Usage Log

* **Tools used:** Gemini (architecture design, Agile sprint planning, FastAPI/MCP scaffolding, Next.js UI generation, pytest suite).

* **Human verification:** Inspected dataset (`restaurants.json`, `dishes.json`, `intents.json`), verified all 8 prompt-injection patterns, debugged Windows/Python 3.13 setup, fixed MCP `ToolError` and `/mcp` middleware path scoping, upgraded to `google-genai==3.12.0` for Gemini 3.5 `thought_signature`, ran live UI & M6 evals (iterating from 24% to 96%), and deployed on Railway.
