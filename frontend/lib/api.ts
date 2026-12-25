export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

export const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"] as const;
export const DIETS = ["veg", "jain", "eggetarian", "nonveg"] as const;
export const ALLERGENS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"] as const;

export interface UserProfile {
  id: string;
  email: string;
  name: string;
  address: string;
  city: string;
  diet: string;
  allergens: string[];
  default_budget: number;
}

export interface CartItemView {
  dish_id: string;
  name: string;
  price: number;
  quantity: number;
  line_total: number;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  added_by?: string | null;
}

export interface CartState {
  empty: boolean;
  restaurant: { id: string; name: string; city: string; is_open: boolean } | null;
  items: CartItemView[];
  subtotal: number;
  delivery_fee: number;
  total: number;
  eta_minutes: number;
  delivery_address?: string;
  user_budget: number;
  exceeds_user_budget: boolean;
  requires_high_value_confirm: boolean;
}

export interface OrderState {
  order_id: string;
  restaurant: { id: string; name?: string; city?: string };
  items: CartItemView[];
  total: number;
  eta_minutes: number;
  delivery_address: string;
  status: string;
  status_history: { status: string; timestamp: string }[];
  created_at: string;
}

export interface ToolTraceEvent {
  tool: string;
  args?: Record<string, unknown>;
  is_error?: boolean;
  summary?: string;
  data?: unknown;
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  traces?: ToolTraceEvent[];
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("twiggy_token");
}

export function setStoredToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) localStorage.setItem("twiggy_token", token);
  else localStorage.removeItem("twiggy_token");
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, auth = true): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (auth) {
    const token = getStoredToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  const res = await fetch(`${API_URL}${path}`, { ...init, headers });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      typeof body?.detail === "string"
        ? body.detail
        : body?.detail?.message || body?.message || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return body as T;
}

export async function streamGenieChat(
  messages: { role: "user" | "assistant"; content: string }[],
  onEvent: (ev: Record<string, unknown>) => void
): Promise<void> {
  const token = getStoredToken();
  const res = await fetch(`${API_URL}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ messages }),
  });
  if (!res.ok || !res.body) {
    throw new Error(`Chat stream failed (HTTP ${res.status})`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";

    for (const part of parts) {
      const line = part.trim();
      if (!line.startsWith("data:")) continue;
      const raw = line.slice(5).trim();
      if (!raw) continue;
      try {
        onEvent(JSON.parse(raw));
      } catch {
        // Ignore partial frames
      }
    }
  }
}
