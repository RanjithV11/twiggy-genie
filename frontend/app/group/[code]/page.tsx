"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ALLERGENS, CartState, DIETS, apiFetch } from "@/lib/api";

interface GroupDish {
  id: string;
  name: string;
  price: number;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  rating: number;
}

interface GroupSessionData {
  code: string;
  title: string;
  host_name: string;
  is_active: boolean;
  restaurant: { id: string; name: string; city: string; cuisine: string; rating: number };
  dishes: GroupDish[];
  cart: CartState;
}

export default function GroupOrderPage() {
  const params = useParams<{ code: string }>();
  const code = params?.code || "";
  const [session, setSession] = useState<GroupSessionData | null>(null);
  const [friendName, setFriendName] = useState("");
  const [friendDiet, setFriendDiet] = useState("veg");
  const [friendAllergens, setFriendAllergens] = useState<string[]>([]);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fetchSession = async () => {
    try {
      const data = await apiFetch<GroupSessionData>(`/api/group/sessions/${code}`, {}, false);
      setSession(data);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  useEffect(() => {
    if (code) fetchSession();
  }, [code]);

  const toggleAllergen = (a: string) => {
    setFriendAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  };

  const handleAddDish = async (dishId: string) => {
    if (!friendName.trim()) {
      setError("Please enter your name first so the host knows what you added!");
      return;
    }
    setError(null);
    setFeedback(null);
    try {
      const updated = await apiFetch<GroupSessionData>(
        `/api/group/sessions/${code}/items`,
        {
          method: "POST",
          body: JSON.stringify({
            friend_name: friendName.trim(),
            dish_id: dishId,
            quantity: 1,
            friend_diet: friendDiet,
            friend_allergens: friendAllergens,
          }),
        },
        false
      );
      setSession(updated);
      setFeedback("Added to the shared group cart!");
    } catch (e) {
      setError((e as Error).message);
    }
  };

  if (!session && error) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6">
        <div className="bg-white p-6 rounded-2xl border border-slate-200 max-w-md text-center space-y-3">
          <p className="text-rose-600 font-semibold">{error}</p>
          <Link href="/" className="text-sm text-twiggy-600 underline">
            Go to Twiggy Genie
          </Link>
        </div>
      </div>
    );
  }

  if (!session) {
    return <div className="p-8 text-center text-sm text-slate-500">Loading group order...</div>;
  }

  return (
    <div className="min-h-screen max-w-6xl mx-auto p-4 space-y-4">
      <header className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <span className="text-xs font-semibold text-twiggy-600 uppercase">Group Order • {session.code}</span>
          <h1 className="text-xl font-bold text-slate-900">
            {session.title} — {session.restaurant.name}
          </h1>
          <p className="text-xs text-slate-500">
            Hosted by {session.host_name} • {session.restaurant.cuisine} • {session.restaurant.city}
          </p>
        </div>
        <span
          className={`px-3 py-1 rounded-full text-xs font-semibold ${
            session.is_active ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-700"
          }`}
        >
          {session.is_active ? "Open for Items" : "Locked by Host"}
        </span>
      </header>

      {/* Friend Info & Safety Preferences */}
      <section className="bg-white rounded-2xl border border-slate-200 p-4 grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Your Name *</label>
          <input
            value={friendName}
            onChange={(e) => setFriendName(e.target.value)}
            placeholder="e.g. Priya"
            className="w-full rounded-lg border border-slate-300 px-3 py-2"
          />
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Your Diet</label>
          <select
            value={friendDiet}
            onChange={(e) => setFriendDiet(e.target.value)}
            className="w-full rounded-lg border border-slate-300 px-3 py-2"
          >
            {DIETS.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="block text-xs font-medium text-slate-600 mb-1">Your Allergens (Auto-Blocked)</label>
          <div className="flex flex-wrap gap-1.5">
            {ALLERGENS.map((a) => (
              <button
                type="button"
                key={a}
                onClick={() => toggleAllergen(a)}
                className={`px-2 py-0.5 rounded-full text-xs border ${
                  friendAllergens.includes(a)
                    ? "bg-rose-100 border-rose-400 text-rose-800 font-semibold"
                    : "bg-slate-50 border-slate-200 text-slate-600"
                }`}
              >
                {a}
              </button>
            ))}
          </div>
        </div>
      </section>

      {error && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-xs px-4 py-2.5 rounded-xl">{error}</div>}
      {feedback && (
        <div className="bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs px-4 py-2.5 rounded-xl">{feedback}</div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Menu */}
        <div className="lg:col-span-8 bg-white rounded-2xl border border-slate-200 p-4 space-y-2">
          <h2 className="font-bold text-slate-900 mb-2">Menu ({session.dishes.length} dishes)</h2>
          <div className="divide-y divide-slate-100">
            {session.dishes.map((d) => (
              <div key={d.id} className="py-3 flex items-center justify-between gap-3">
                <div>
                  <div className="font-semibold text-sm text-slate-900">{d.name}</div>
                  <div className="text-xs text-slate-500">
                    ₹{d.price} • {d.veg_type.toUpperCase()}
                    {d.jain_friendly ? " • JAIN" : ""} • Spice {d.spice_level}/5 • ★ {d.rating}
                    {d.allergens.length > 0 ? ` • Allergens: ${d.allergens.join(", ")}` : ""}
                  </div>
                </div>
                <button
                  disabled={!session.is_active}
                  onClick={() => handleAddDish(d.id)}
                  className="px-3 py-1.5 rounded-lg bg-twiggy-500 text-white text-xs font-semibold hover:bg-twiggy-600 disabled:opacity-40"
                >
                  + Add
                </button>
              </div>
            ))}
          </div>
        </div>

        {/* Shared Cart */}
        <div className="lg:col-span-4 bg-white rounded-2xl border border-slate-200 p-4 h-fit space-y-3">
          <h2 className="font-bold text-slate-900">Shared Group Cart</h2>
          {session.cart.empty ? (
            <p className="text-xs text-slate-500">No items added yet.</p>
          ) : (
            <>
              <ul className="divide-y divide-slate-100 text-sm">
                {session.cart.items.map((i, idx) => (
                  <li key={`${i.dish_id}-${idx}`} className="py-2 flex justify-between">
                    <div>
                      <div className="font-medium">
                        {i.name} × {i.quantity}
                      </div>
                      <div className="text-[11px] text-slate-500">Added by {i.added_by || session.host_name}</div>
                    </div>
                    <span className="font-semibold">₹{i.line_total}</span>
                  </li>
                ))}
              </ul>
              <div className="border-t border-slate-200 pt-2 flex justify-between font-bold text-sm">
                <span>Total (incl. delivery)</span>
                <span>₹{session.cart.total}</span>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
