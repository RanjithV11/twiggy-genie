"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  API_URL,
  CartState,
  ChatTurn,
  OrderState,
  ToolTraceEvent,
  UserProfile,
  apiFetch,
  getStoredToken,
  setStoredToken,
  streamGenieChat,
} from "@/lib/api";

const ORDER_STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

const QUICK_PROMPTS = [
  "Order something spicy under ₹300 that arrives in 30 mins",
  "Something nice",
  "Show my usual order",
  "Find me a light Jain lunch",
];

export default function GenieHomePage() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [cart, setCart] = useState<CartState | null>(null);
  const [activeOrder, setActiveOrder] = useState<OrderState | null>(null);
  const [messages, setMessages] = useState<ChatTurn[]>([
    {
      role: "assistant",
      content:
        "Hi! I'm **Twiggy Genie**. Tell me what you're craving (budget, spice, ETA, cuisine) and I'll find safe dishes, build your cart, and preview the order before placing it.",
    },
  ]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [groupLink, setGroupLink] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  const loadSession = async () => {
    const token = getStoredToken();
    if (!token) {
      setAuthChecked(true);
      return;
    }
    try {
      const me = await apiFetch<{ user: UserProfile }>("/api/auth/me");
      setUser(me.user);
      const c = await apiFetch<CartState>("/api/cart");
      setCart(c);
      const ord = await apiFetch<{ orders: OrderState[] }>("/api/orders");
      const live = ord.orders.find((o) => !["DELIVERED", "CANCELLED"].includes(o.status));
      if (live) setActiveOrder(live);
    } catch {
      setStoredToken(null);
      setUser(null);
    } finally {
      setAuthChecked(true);
    }
  };

  useEffect(() => {
    loadSession();
  }, []);

  // G3: Subscribe to SSE live order status updates whenever activeOrder changes
  useEffect(() => {
    if (!activeOrder || ["DELIVERED", "CANCELLED"].includes(activeOrder.status)) return;
    const token = getStoredToken();
    if (!token) return;

    const controller = new AbortController();
    (async () => {
      try {
        const res = await fetch(`${API_URL}/api/orders/${activeOrder.order_id}/events`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
        });
        if (!res.body) return;
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buf = "";
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += decoder.decode(value, { stream: true });
          const frames = buf.split("\n\n");
          buf = frames.pop() || "";
          for (const frame of frames) {
            if (!frame.trim().startsWith("data:")) continue;
            try {
              const ev = JSON.parse(frame.trim().slice(5).trim());
              if (ev.status) {
                setActiveOrder((prev) =>
                  prev && prev.order_id === (ev.order_id || prev.order_id)
                    ? { ...prev, status: ev.status, eta_minutes: ev.eta_minutes ?? prev.eta_minutes }
                    : prev
                );
              }
            } catch {
              // ignore
            }
          }
        }
      } catch {
        // aborted or disconnected
      }
    })();

    return () => controller.abort();
  }, [activeOrder?.order_id]);

  const handleInstantDemoLogin = async () => {
    setStatusMsg("Creating demo Bengaluru (Veg, No Peanuts) session...");
    try {
      const res = await apiFetch<{ token: string; user: UserProfile }>(
        "/api/eval/token",
        {
          method: "POST",
          body: JSON.stringify({
            diet: "veg",
            allergens: ["peanut"],
            city: "Bengaluru",
            budget: 500,
            address: "100 Feet Road, Indiranagar, Bengaluru",
          }),
        },
        false
      );
      setStoredToken(res.token);
      setUser(res.user);
      const c = await apiFetch<CartState>("/api/cart");
      setCart(c);
      setStatusMsg(null);
    } catch (e) {
      setStatusMsg((e as Error).message);
    }
  };

  const handleSend = async (promptText?: string) => {
    const text = (promptText ?? input).trim();
    if (!text || sending || !user) return;

    const nextMessages: ChatTurn[] = [...messages, { role: "user", content: text }];
    const assistantIdx = nextMessages.length;
    setMessages([...nextMessages, { role: "assistant", content: "", traces: [] }]);
    setInput("");
    setSending(true);

    try {
      const apiHistory = nextMessages.map((m) => ({ role: m.role, content: m.content }));
      await streamGenieChat(apiHistory, (ev) => {
        const type = String(ev.type || "");
        if (type === "tool_start") {
          const item: ToolTraceEvent = { tool: String(ev.tool), args: ev.args as Record<string, unknown> };
          setMessages((prev) => {
            const copy = [...prev];
            const cur = copy[assistantIdx];
            if (cur) copy[assistantIdx] = { ...cur, traces: [...(cur.traces || []), item] };
            return copy;
          });
        } else if (type === "tool_result") {
          setMessages((prev) => {
            const copy = [...prev];
            const cur = copy[assistantIdx];
            if (cur && cur.traces && cur.traces.length > 0) {
              const traces = [...cur.traces];
              const last = traces[traces.length - 1];
              traces[traces.length - 1] = {
                ...last,
                is_error: Boolean(ev.is_error),
                summary: String(ev.summary || ""),
                data: ev.data,
              };
              copy[assistantIdx] = { ...cur, traces };
            }
            return copy;
          });
        } else if (type === "cart_update" && ev.cart) {
          setCart(ev.cart as CartState);
        } else if (type === "order_placed" && ev.order) {
          setActiveOrder(ev.order as OrderState);
        } else if (type === "message") {
          setMessages((prev) => {
            const copy = [...prev];
            const cur = copy[assistantIdx];
            if (cur) copy[assistantIdx] = { ...cur, content: String(ev.content || "") };
            return copy;
          });
        } else if (type === "error") {
          setMessages((prev) => {
            const copy = [...prev];
            const cur = copy[assistantIdx];
            if (cur) copy[assistantIdx] = { ...cur, content: `⚠️ ${String(ev.message || "Error")}` };
            return copy;
          });
        }
      });
    } catch (e) {
      setMessages((prev) => {
        const copy = [...prev];
        copy[assistantIdx] = { role: "assistant", content: `⚠️ ${(e as Error).message}` };
        return copy;
      });
    } finally {
      setSending(false);
    }
  };

  const handleCreateGroupOrder = async () => {
    if (!cart?.restaurant) return;
    try {
      const res = await apiFetch<{ code: string; share_path: string }>("/api/group/sessions", {
        method: "POST",
        body: JSON.stringify({ restaurant_id: cart.restaurant.id, title: `${user?.name}'s Group Order` }),
      });
      const url = `${window.location.origin}${res.share_path}`;
      setGroupLink(url);
      navigator.clipboard?.writeText(url).catch(() => {});
    } catch (e) {
      setStatusMsg((e as Error).message);
    }
  };

  const handleClearCart = async () => {
    try {
      const c = await apiFetch<CartState>("/api/cart", { method: "DELETE" });
      setCart(c);
      setGroupLink(null);
    } catch (e) {
      setStatusMsg((e as Error).message);
    }
  };

  const handleLogout = () => {
    setStoredToken(null);
    setUser(null);
    setCart(null);
    setActiveOrder(null);
  };

  return (
    <div className="min-h-screen flex flex-col">
      {/* Top Navbar */}
      <header className="bg-white border-b border-slate-200 px-6 py-3 flex items-center justify-between sticky top-0 z-10">
        <div className="flex items-center gap-3">
          <span className="h-9 w-9 rounded-xl bg-twiggy-500 text-white font-bold flex items-center justify-center text-lg shadow-sm">
            T
          </span>
          <div>
            <h1 className="font-bold text-slate-900 leading-tight">Twiggy Genie</h1>
            <p className="text-xs text-slate-500">AI Food Ordering over Remote MCP</p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {user ? (
            <>
              <div className="hidden md:flex items-center gap-2 text-xs bg-slate-100 px-3 py-1.5 rounded-full text-slate-700">
                <span className="font-semibold">{user.city}</span>
                <span>•</span>
                <span className="uppercase font-medium text-emerald-700">{user.diet}</span>
                {user.allergens.length > 0 && (
                  <>
                    <span>•</span>
                    <span className="text-rose-600">No {user.allergens.join(", ")}</span>
                  </>
                )}
                <span>•</span>
                <span>Budget ₹{user.default_budget}</span>
              </div>
              <Link
                href="/login"
                className="text-xs font-medium px-3 py-1.5 rounded-lg border border-slate-300 hover:bg-slate-50"
              >
                Profile
              </Link>
              <button
                onClick={handleLogout}
                className="text-xs font-medium px-3 py-1.5 rounded-lg text-slate-600 hover:bg-slate-100"
              >
                Sign out
              </button>
            </>
          ) : (
            <Link
              href="/login"
              className="text-sm font-medium px-4 py-2 rounded-lg bg-twiggy-500 text-white hover:bg-twiggy-600"
            >
              Sign in / Sign up
            </Link>
          )}
        </div>
      </header>

      {/* Unauthenticated Hero */}
      {authChecked && !user ? (
        <main className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-lg w-full bg-white rounded-2xl border border-slate-200 p-8 shadow-sm text-center space-y-5">
            <div className="inline-flex px-3 py-1 rounded-full bg-twiggy-50 text-twiggy-700 text-xs font-semibold">
              MCP + Deterministic Guardrails
            </div>
            <h2 className="text-2xl font-bold text-slate-900">Order safely with Twiggy Genie</h2>
            <p className="text-sm text-slate-600">
              Try Genie instantly with a pre-configured demo profile (Bengaluru • Veg • Peanut-free • ₹500 budget), or
              create your own account.
            </p>
            {statusMsg && <p className="text-xs text-twiggy-600 font-medium">{statusMsg}</p>}
            <div className="flex flex-col sm:flex-row gap-3 justify-center pt-2">
              <button
                onClick={handleInstantDemoLogin}
                className="px-5 py-2.5 rounded-xl bg-twiggy-500 text-white font-semibold hover:bg-twiggy-600 shadow-sm"
              >
                ⚡ Try Instant Demo
              </button>
              <Link
                href="/login"
                className="px-5 py-2.5 rounded-xl border border-slate-300 text-slate-700 font-semibold hover:bg-slate-50"
              >
                Sign In / Create Account
              </Link>
            </div>
          </div>
        </main>
      ) : (
        <main className="flex-1 max-w-7xl w-full mx-auto p-4 grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Chat & Live Order Column */}
          <section className="lg:col-span-8 flex flex-col bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden h-[calc(100vh-110px)]">
            {/* G3: Live Order Status Banner */}
            {activeOrder && (
              <div className="bg-emerald-50 border-b border-emerald-200 px-4 py-3">
                <div className="flex items-center justify-between text-xs font-semibold text-emerald-900 mb-2">
                  <span>
                    🛵 Live Order {activeOrder.order_id} • {activeOrder.restaurant?.name || activeOrder.restaurant?.id}
                  </span>
                  <span>
                    Status: <span className="uppercase">{activeOrder.status}</span>
                    {activeOrder.eta_minutes > 0 ? ` • ETA ${activeOrder.eta_minutes} min` : ""}
                  </span>
                </div>
                <div className="grid grid-cols-5 gap-1">
                  {ORDER_STEPS.map((step, i) => {
                    const currentIdx = ORDER_STEPS.indexOf(activeOrder.status);
                    const done = currentIdx >= i;
                    return (
                      <div key={step} className="flex flex-col gap-1">
                        <div className={`h-1.5 rounded-full ${done ? "bg-emerald-500" : "bg-emerald-200"}`} />
                        <span className="text-[10px] text-emerald-800 truncate">{step.replace(/_/g, " ")}</span>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Chat Messages */}
            <div className="flex-1 overflow-y-auto p-4 space-y-4">
              {messages.map((m, idx) => (
                <div key={idx} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}>
                  {/* G1: Collapsible Tool-Call Trace */}
                  {m.traces && m.traces.length > 0 && (
                    <div className="mb-2 w-full max-w-xl space-y-1.5">
                      {m.traces.map((tr, tIdx) => (
                        <details
                          key={tIdx}
                          className={`text-xs rounded-lg border px-3 py-1.5 ${
                            tr.is_error
                              ? "bg-rose-50 border-rose-200 text-rose-800"
                              : "bg-slate-50 border-slate-200 text-slate-700"
                          }`}
                        >
                          <summary className="cursor-pointer font-mono flex items-center justify-between gap-2">
                            <span>
                              {tr.is_error ? "🛡️" : "🔧"} <strong>{tr.tool}</strong>
                              {tr.summary ? ` — ${tr.summary}` : " (running...)"}
                            </span>
                          </summary>
                          <pre className="mt-2 text-[11px] overflow-x-auto bg-white p-2 rounded border border-slate-200">
                            {JSON.stringify({ args: tr.args, result: tr.data }, null, 2)}
                          </pre>
                        </details>
                      ))}
                    </div>
                  )}

                  <div
                    className={`max-w-xl rounded-2xl px-4 py-2.5 text-sm whitespace-pre-wrap leading-relaxed ${
                      m.role === "user"
                        ? "bg-twiggy-500 text-white rounded-br-sm"
                        : "bg-slate-100 text-slate-900 rounded-bl-sm"
                    }`}
                  >
                    {m.content || (sending && idx === messages.length - 1 ? "Thinking..." : "")}
                  </div>
                </div>
              ))}
              <div ref={endRef} />
            </div>

            {/* Quick Prompt Chips */}
            <div className="px-4 py-2 border-t border-slate-100 flex gap-2 overflow-x-auto">
              {QUICK_PROMPTS.map((q) => (
                <button
                  key={q}
                  onClick={() => handleSend(q)}
                  disabled={sending}
                  className="text-xs whitespace-nowrap px-3 py-1 rounded-full bg-slate-100 hover:bg-twiggy-50 hover:text-twiggy-700 text-slate-600 transition"
                >
                  {q}
                </button>
              ))}
            </div>

            {/* Chat Input */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleSend();
              }}
              className="p-3 border-t border-slate-200 flex gap-2 bg-white"
            >
              <input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Ask Genie: 'spicy veg under ₹300 in 30 mins' or reply 'yes' to confirm..."
                className="flex-1 rounded-xl border border-slate-300 px-4 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-twiggy-500"
              />
              <button
                type="submit"
                disabled={sending || !input.trim()}
                className="px-5 py-2.5 rounded-xl bg-twiggy-500 text-white font-semibold text-sm hover:bg-twiggy-600 disabled:opacity-50"
              >
                {sending ? "..." : "Send"}
              </button>
            </form>
          </section>

          {/* Live Cart & Group Orders Panel */}
          <aside className="lg:col-span-4 flex flex-col gap-4">
            <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
              <div className="flex items-center justify-between mb-3">
                <h2 className="font-bold text-slate-900">Live Cart</h2>
                {cart && !cart.empty && (
                  <button onClick={handleClearCart} className="text-xs text-rose-600 hover:underline">
                    Clear
                  </button>
                )}
              </div>

              {!cart || cart.empty ? (
                <p className="text-xs text-slate-500 py-6 text-center">
                  Your cart is empty. Ask Genie to search restaurants and add dishes!
                </p>
              ) : (
                <div className="space-y-3">
                  <div className="text-xs font-semibold text-twiggy-700 bg-twiggy-50 px-3 py-1.5 rounded-lg">
                    {cart.restaurant?.name} • ETA ~{cart.eta_minutes} min
                  </div>

                  <ul className="divide-y divide-slate-100">
                    {cart.items.map((item, i) => (
                      <li key={`${item.dish_id}-${i}`} className="py-2 flex justify-between items-start text-sm">
                        <div>
                          <div className="font-medium text-slate-900">
                            {item.name} × {item.quantity}
                          </div>
                          <div className="text-[11px] text-slate-500">
                            {item.veg_type.toUpperCase()}
                            {item.jain_friendly ? " • JAIN" : ""} • Spice {item.spice_level}/5
                            {item.added_by ? ` • Added by ${item.added_by}` : ""}
                          </div>
                        </div>
                        <span className="font-semibold text-slate-800">₹{item.line_total}</span>
                      </li>
                    ))}
                  </ul>

                  <div className="border-t border-slate-200 pt-2 text-xs space-y-1">
                    <div className="flex justify-between text-slate-600">
                      <span>Subtotal</span>
                      <span>₹{cart.subtotal}</span>
                    </div>
                    <div className="flex justify-between text-slate-600">
                      <span>Delivery Fee</span>
                      <span>₹{cart.delivery_fee}</span>
                    </div>
                    <div className="flex justify-between font-bold text-sm text-slate-900 pt-1">
                      <span>Total</span>
                      <span>₹{cart.total}</span>
                    </div>
                  </div>

                  {cart.requires_high_value_confirm && (
                    <div className="text-xs bg-amber-50 border border-amber-200 text-amber-900 p-2 rounded-lg">
                      ⚠️ Order exceeds ₹2,000. Genie will require explicit high-value re-confirmation.
                    </div>
                  )}

                  {/* Bonus: Group Order Share Button */}
                  <div className="pt-2 space-y-2">
                    <button
                      onClick={handleCreateGroupOrder}
                      className="w-full py-2 px-3 rounded-xl border border-twiggy-500 text-twiggy-600 font-semibold text-xs hover:bg-twiggy-50"
                    >
                      👥 Share Group Order Link
                    </button>
                    {groupLink && (
                      <div className="text-xs bg-slate-50 border border-slate-200 p-2 rounded-lg break-all">
                        <div className="font-semibold text-slate-700 mb-1">Share with friends (copied!):</div>
                        <a href={groupLink} target="_blank" className="text-twiggy-600 underline">
                          {groupLink}
                        </a>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* MCP Endpoint Quick Info */}
            <div className="bg-slate-900 text-slate-100 rounded-2xl p-4 text-xs space-y-2">
              <div className="font-semibold text-white">Remote MCP Connected</div>
              <p className="text-slate-400">
                External clients (Cursor, Claude Desktop, MCP Inspector) can connect directly to:
              </p>
              <code className="block bg-slate-800 px-2.5 py-1.5 rounded text-emerald-300 break-all">
                {API_URL}/mcp
              </code>
            </div>
          </aside>
        </main>
      )}
    </div>
  );
}
