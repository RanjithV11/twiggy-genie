import asyncio
import json
import time
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from google import genai
from google.genai import types as genai_types
from sqlalchemy.orm import Session

from app.agent.prompts import build_genie_system_prompt, build_preference_memory
from app.config import settings
from app.core.guardrails import GuardrailViolation
from app.db.models import User
from app.services import commerce

PLACEHOLDER_KEYS = {"", "your-gemini-api-key", "your-fastllm-api-key", "changeme"}


def _is_real_key(val: str | None) -> bool:
    return bool(val and val.strip() and val.strip().lower() not in PLACEHOLDER_KEYS)


def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "429" in msg or "resource_exhausted" in msg or "rate limit" in msg or "quota" in msg


def _is_transient_server_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("503", "unavailable", "high demand", "overloaded", "500", "502", "504", "timeout"))


# Tool schemas matching the exact 8 MCP tools at /mcp
MCP_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "search_restaurants",
        "description": "Search open restaurants and matching safe dishes for the user with distance-based ETA.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Dish, restaurant name, or cuisine keyword"},
                "city": {"type": "string", "description": "City name (defaults to user profile city)"},
                "cuisine": {"type": "string", "description": "Cuisine filter (e.g. South Indian, Biryani, Chinese)"},
                "veg_only": {"type": "boolean", "description": "Restrict to vegetarian dishes"},
                "diet": {"type": "string", "description": "Diet filter: veg, jain, eggetarian, nonveg"},
                "max_price": {"type": "integer", "description": "Maximum dish price in INR"},
                "min_rating": {"type": "number", "description": "Minimum restaurant rating (0-5)"},
                "max_eta_minutes": {"type": "integer", "description": "Maximum total delivery ETA in minutes"},
                "min_spice_level": {"type": "integer", "description": "Minimum spice level (0-5)"},
                "max_spice_level": {"type": "integer", "description": "Maximum spice level (0-5)"},
                "open_only": {"type": "boolean", "description": "Only return open restaurants (default true)"},
                "limit": {"type": "integer", "description": "Max restaurants to return (1-25)"},
            },
        },
    },
    {
        "name": "get_menu",
        "description": "Get the menu for a restaurant_id (e.g. 'R001') with safety flags and ETAs.",
        "parameters": {
            "type": "object",
            "properties": {
                "restaurant_id": {"type": "string", "description": "Exact restaurant ID like 'R001'"},
                "only_safe": {"type": "boolean", "description": "Return only dishes safe for user diet and allergens"},
                "max_price": {"type": "integer", "description": "Max dish price in INR"},
                "min_spice_level": {"type": "integer", "description": "Min spice level (0-5)"},
                "max_spice_level": {"type": "integer", "description": "Max spice level (0-5)"},
            },
            "required": ["restaurant_id"],
        },
    },
    {
        "name": "add_to_cart",
        "description": "Add a dish_id to the user's cart (or remove it if quantity <= 0). Enforces diet, allergen, and open-restaurant guardrails.",
        "parameters": {
            "type": "object",
            "properties": {
                "dish_id": {"type": "string", "description": "Exact dish ID like 'D0001'"},
                "quantity": {"type": "integer", "description": "Quantity to add (0 to remove)"},
                "replace_cart": {"type": "boolean", "description": "Clear existing items from another restaurant first"},
            },
            "required": ["dish_id"],
        },
    },
    {
        "name": "view_cart",
        "description": "View the user's current cart, subtotal, delivery fee, total, ETA, and high-value flags.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "preview_order",
        "description": "Validate cart against guardrails and return a confirmation_id, total, ETA, and warnings.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "place_order",
        "description": "Place order using a valid confirmation_id from preview_order. Requires high_value_confirmed=true if total > 2000.",
        "parameters": {
            "type": "object",
            "properties": {
                "confirmation_id": {"type": "string", "description": "Valid confirmation_id from preview_order"},
                "high_value_confirmed": {"type": "boolean", "description": "True only after explicit user re-confirmation for > ₹2000"},
            },
            "required": ["confirmation_id"],
        },
    },
    {
        "name": "track_order",
        "description": "Track live status and status history of a user's order.",
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Order ID like 'ORD-XXXXXXXX'"},
            },
            "required": ["order_id"],
        },
    },
    {
        "name": "cancel_order",
        "description": "Cancel a user's order if it is still PLACED or ACCEPTED.",
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Order ID to cancel"},
            },
            "required": ["order_id"],
        },
    },
]


def execute_mcp_tool(db: Session, user: User, tool_name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Execute one of the 8 MCP tools through the exact same Commerce + Guardrail engine."""
    clean_args = {k: v for k, v in (args or {}).items() if v is not None}
    try:
        if tool_name == "search_restaurants":
            return False, commerce.search_restaurants(db, user, **clean_args)
        if tool_name == "get_menu":
            return False, commerce.get_menu(db, user, **clean_args)
        if tool_name == "add_to_cart":
            return False, commerce.add_to_cart(db, user, **clean_args)
        if tool_name == "view_cart":
            return False, commerce.view_cart(db, user)
        if tool_name == "preview_order":
            return False, commerce.preview_order(db, user)
        if tool_name == "place_order":
            return False, commerce.place_order(db, user, **clean_args)
        if tool_name == "track_order":
            return False, commerce.track_order(db, user, **clean_args)
        if tool_name == "cancel_order":
            return False, commerce.cancel_order(db, user, **clean_args)
        return True, {"code": "UNKNOWN_TOOL", "message": f"Unknown tool '{tool_name}'"}
    except GuardrailViolation as exc:
        return True, {"code": exc.code, "message": exc.message, "details": exc.details}
    except TypeError as exc:
        return True, {"code": "INVALID_ARGUMENTS", "message": f"Invalid arguments for {tool_name}: {exc}"}


def _summarize_tool_result(tool_name: str, is_error: bool, data: dict[str, Any]) -> str:
    if is_error:
        return f"Blocked ({data.get('code', 'ERROR')}): {data.get('message', 'Failed')}"
    if tool_name == "search_restaurants":
        return f"Found {data.get('count', 0)} open restaurant(s) in {data.get('city', '')}"
    if tool_name == "get_menu":
        r = data.get("restaurant", {})
        return f"Loaded {data.get('dish_count', 0)} dishes from {r.get('name', r.get('id', ''))}"
    if tool_name in ("add_to_cart", "view_cart"):
        if data.get("empty"):
            return "Cart is empty"
        return f"Cart: {len(data.get('items', []))} item(s), total ₹{data.get('total', 0)}, ETA {data.get('eta_minutes', 0)} min"
    if tool_name == "preview_order":
        return f"Preview ready ({data.get('confirmation_id')}) — total ₹{data.get('total', 0)}, ETA {data.get('eta_minutes', 0)} min"
    if tool_name == "place_order":
        return f"Order {data.get('order_id')} placed ({data.get('status')})"
    if tool_name in ("track_order", "cancel_order"):
        return f"Order {data.get('order_id')}: {data.get('status')}"
    return "OK"


def _to_gemini_schema(params: dict[str, Any]) -> dict[str, Any] | None:
    props = params.get("properties") or {}
    if not props:
        return None
    converted_props = {}
    for k, v in props.items():
        converted_props[k] = {
            "type": str(v.get("type", "string")).upper(),
            "description": v.get("description", ""),
        }
    schema: dict[str, Any] = {"type": "OBJECT", "properties": converted_props}
    if params.get("required"):
        schema["required"] = list(params["required"])
    return schema


def _gemini_tool_declarations() -> list[genai_types.Tool]:
    decls = []
    for spec in MCP_TOOL_SPECS:
        schema = _to_gemini_schema(spec["parameters"])
        kwargs: dict[str, Any] = {
            "name": spec["name"],
            "description": spec["description"],
        }
        if schema is not None:
            kwargs["parameters"] = schema
        decls.append(genai_types.FunctionDeclaration(**kwargs))
    return [genai_types.Tool(function_declarations=decls)]


def _openai_tool_specs() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": spec["name"],
                "description": spec["description"],
                "parameters": spec["parameters"],
            },
        }
        for spec in MCP_TOOL_SPECS
    ]


class GenieAgent:
    """Multi-turn Genie Agent using Gemini (`google-genai`) with 429 backoff and forced final synthesis."""

    def __init__(self, max_tool_rounds: int = 8):
        self.max_tool_rounds = max_tool_rounds

    async def _call_gemini_with_retry(self, client: genai.Client, *, model: str, contents, config):
        """Retry automatically on transient 429 rate-limit or 503 high-demand errors."""
        rate_delays = [6, 12, 20]
        server_delays = [2, 5, 10]
        max_retries = 3
        for attempt in range(max_retries + 1):
            try:
                return await asyncio.to_thread(
                    client.models.generate_content,
                    model=model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                if attempt < max_retries:
                    if _is_rate_limit_error(exc):
                        await asyncio.sleep(rate_delays[attempt])
                        continue
                    if _is_transient_server_error(exc):
                        await asyncio.sleep(server_delays[attempt])
                        continue
                raise

    async def stream_turn(
        self,
        db: Session,
        user: User,
        messages: list[dict[str, str]],
        *,
        provider: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        t0 = time.perf_counter()
        memory = build_preference_memory(db, user)
        system_prompt = build_genie_system_prompt(user, memory)

        has_gemini = _is_real_key(settings.gemini_api_key)
        has_fastllm = _is_real_key(settings.fastllm_api_key)

        chosen = provider or ("gemini" if has_gemini else ("fastllm" if has_fastllm else "none"))
        if chosen == "none":
            yield {
                "type": "message",
                "content": (
                    "Genie needs a real `GEMINI_API_KEY` (or `FASTLLM_API_KEY`) in `backend/.env` to respond. "
                    "Replace the placeholder key in `backend/.env` and restart uvicorn!"
                ),
            }
            yield {"type": "done", "latency_ms": int((time.perf_counter() - t0) * 1000), "tool_calls_count": 0, "provider": "none"}
            return

        if chosen == "gemini":
            try:
                async for ev in self._run_gemini_loop(db, user, system_prompt, messages, t0):
                    yield ev
                return
            except Exception as exc:
                if has_fastllm:
                    yield {"type": "status", "message": f"Gemini error ({type(exc).__name__}), trying fastllmapi..."}
                    try:
                        async for ev in self._run_openai_compat_loop(db, user, system_prompt, messages, t0):
                            yield ev
                        return
                    except Exception as fb_exc:
                        yield {"type": "error", "message": f"Gemini error: {exc} | Fallback error: {fb_exc}"}
                        yield {"type": "done", "latency_ms": int((time.perf_counter() - t0) * 1000), "tool_calls_count": 0, "provider": "error"}
                        return
                if _is_transient_server_error(exc) or _is_rate_limit_error(exc):
                    yield {"type": "error", "message": "Gemini is briefly busy (high demand). Your cart is saved — please send your message again in a few seconds."}
                else:
                    yield {"type": "error", "message": f"Gemini API error: {exc}"}
                yield {"type": "done", "latency_ms": int((time.perf_counter() - t0) * 1000), "tool_calls_count": 0, "provider": "gemini"}
                return

        try:
            async for ev in self._run_openai_compat_loop(db, user, system_prompt, messages, t0):
                yield ev
        except Exception as exc:
            yield {"type": "error", "message": f"LLM provider error: {exc}"}
            yield {"type": "done", "latency_ms": int((time.perf_counter() - t0) * 1000), "tool_calls_count": 0, "provider": "fastllm"}

    async def _run_gemini_loop(
        self,
        db: Session,
        user: User,
        system_prompt: str,
        messages: list[dict[str, str]],
        t0: float,
    ) -> AsyncGenerator[dict[str, Any], None]:
        client = genai.Client(api_key=settings.gemini_api_key.strip())
        contents: list[genai_types.Content] = []
        for m in messages:
            role = "model" if m.get("role") == "assistant" else "user"
            contents.append(genai_types.Content(role=role, parts=[genai_types.Part.from_text(text=m.get("content", ""))]))

        tools = _gemini_tool_declarations()
        tool_calls_count = 0
        prompt_tokens = 0
        output_tokens = 0
        emitted_message = False

        for _round in range(self.max_tool_rounds):
            resp = await self._call_gemini_with_retry(
                client,
                model=settings.gemini_model,
                contents=contents,
                config=genai_types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    tools=tools,
                    temperature=0.2,
                ),
            )
            if getattr(resp, "usage_metadata", None):
                prompt_tokens += getattr(resp.usage_metadata, "prompt_token_count", 0) or 0
                output_tokens += getattr(resp.usage_metadata, "candidates_token_count", 0) or 0

            cand = resp.candidates[0] if resp.candidates else None
            if not cand or not cand.content:
                break

            contents.append(cand.content)
            fn_calls = [p.function_call for p in (cand.content.parts or []) if getattr(p, "function_call", None)]

            if not fn_calls:
                final_text = "".join(p.text for p in (cand.content.parts or []) if getattr(p, "text", None))
                yield {"type": "message", "content": final_text.strip()}
                emitted_message = True
                break

            response_parts: list[genai_types.Part] = []
            for fc in fn_calls:
                tool_calls_count += 1
                tool_name = fc.name
                tool_args = dict(fc.args) if fc.args else {}
                yield {"type": "tool_start", "tool": tool_name, "args": tool_args}

                is_error, data = execute_mcp_tool(db, user, tool_name, tool_args)
                summary = _summarize_tool_result(tool_name, is_error, data)
                yield {
                    "type": "tool_result",
                    "tool": tool_name,
                    "is_error": is_error,
                    "summary": summary,
                    "data": data,
                }

                if tool_name in ("add_to_cart", "view_cart", "place_order") and not is_error:
                    yield {"type": "cart_update", "cart": commerce.view_cart(db, user)}
                if tool_name == "place_order" and not is_error:
                    yield {"type": "order_placed", "order": data}

                response_parts.append(
                    genai_types.Part.from_function_response(
                        name=tool_name,
                        response={"is_error": is_error, "result": data},
                    )
                )

            contents.append(genai_types.Content(role="user", parts=response_parts))

        # Forced final synthesis turn if max_tool_rounds was reached without a text reply
        if not emitted_message:
            final_resp = await self._call_gemini_with_retry(
                client,
                model=settings.gemini_model,
                contents=contents
                + [
                    genai_types.Content(
                        role="user",
                        parts=[
                            genai_types.Part.from_text(
                                text="Summarize the options or current cart preview clearly for the user now without calling more tools."
                            )
                        ],
                    )
                ],
                config=genai_types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.2,
                ),
            )
            if getattr(final_resp, "usage_metadata", None):
                prompt_tokens += getattr(final_resp.usage_metadata, "prompt_token_count", 0) or 0
                output_tokens += getattr(final_resp.usage_metadata, "candidates_token_count", 0) or 0
            cand = final_resp.candidates[0] if final_resp.candidates else None
            text = "".join(p.text for p in (cand.content.parts or []) if getattr(p, "text", None)) if cand and cand.content else ""
            yield {"type": "message", "content": text.strip() or "I've updated your search/cart. Would you like me to preview or modify anything?"}

        yield {
            "type": "done",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "tool_calls_count": tool_calls_count,
            "usage": {"prompt_tokens": prompt_tokens, "output_tokens": output_tokens},
            "provider": f"gemini:{settings.gemini_model}",
        }

    async def _run_openai_compat_loop(
        self,
        db: Session,
        user: User,
        system_prompt: str,
        messages: list[dict[str, str]],
        t0: float,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Fallback OpenAI-compatible loop for fastllmapi."""
        convo: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for m in messages:
            convo.append({"role": m.get("role", "user"), "content": m.get("content", "")})

        tool_calls_count = 0
        prompt_tokens = 0
        output_tokens = 0
        url = f"{settings.fastllm_base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {settings.fastllm_api_key.strip()}", "Content-Type": "application/json"}

        async with httpx.AsyncClient(timeout=45.0) as http:
            for _round in range(self.max_tool_rounds):
                payload = {
                    "model": "gpt-4o-mini",
                    "messages": convo,
                    "tools": _openai_tool_specs(),
                    "temperature": 0.2,
                }
                r = await http.post(url, headers=headers, json=payload)
                r.raise_for_status()
                body = r.json()
                usage = body.get("usage") or {}
                prompt_tokens += int(usage.get("prompt_tokens", 0))
                output_tokens += int(usage.get("completion_tokens", 0))

                msg = body["choices"][0]["message"]
                convo.append(msg)
                t_calls = msg.get("tool_calls") or []
                if not t_calls:
                    yield {"type": "message", "content": (msg.get("content") or "").strip()}
                    break

                for tc in t_calls:
                    tool_calls_count += 1
                    tool_name = tc["function"]["name"]
                    raw_args = tc["function"].get("arguments") or "{}"
                    tool_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    yield {"type": "tool_start", "tool": tool_name, "args": tool_args}

                    is_error, data = execute_mcp_tool(db, user, tool_name, tool_args)
                    summary = _summarize_tool_result(tool_name, is_error, data)
                    yield {
                        "type": "tool_result",
                        "tool": tool_name,
                        "is_error": is_error,
                        "summary": summary,
                        "data": data,
                    }

                    if tool_name in ("add_to_cart", "view_cart", "place_order") and not is_error:
                        yield {"type": "cart_update", "cart": commerce.view_cart(db, user)}
                    if tool_name == "place_order" and not is_error:
                        yield {"type": "order_placed", "order": data}

                    convo.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps({"is_error": is_error, "result": data}),
                        }
                    )

        yield {
            "type": "done",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "tool_calls_count": tool_calls_count,
            "usage": {"prompt_tokens": prompt_tokens, "output_tokens": output_tokens},
            "provider": "fastllm",
        }


genie_agent = GenieAgent()
