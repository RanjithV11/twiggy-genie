"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  ALLERGENS,
  CITIES,
  DIETS,
  UserProfile,
  apiFetch,
  getStoredToken,
  setStoredToken,
} from "@/lib/api";

export default function LoginProfilePage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "signup" | "profile">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [address, setAddress] = useState("100 Feet Road, Indiranagar");
  const [city, setCity] = useState<string>("Bengaluru");
  const [diet, setDiet] = useState<string>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState<number>(500);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  useEffect(() => {
    if (!getStoredToken()) return;
    apiFetch<{ user: UserProfile }>("/api/auth/me")
      .then(({ user }) => {
        setMode("profile");
        setEmail(user.email);
        setName(user.name);
        setAddress(user.address);
        setCity(user.city);
        setDiet(user.diet);
        setAllergens(user.allergens || []);
        setBudget(user.default_budget);
      })
      .catch(() => {});
  }, []);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaved(null);

    try {
      if (mode === "login") {
        const res = await apiFetch<{ token: string }>(
          "/api/auth/login",
          { method: "POST", body: JSON.stringify({ email, password }) },
          false
        );
        setStoredToken(res.token);
        router.push("/");
      } else if (mode === "signup") {
        const res = await apiFetch<{ token: string }>(
          "/api/auth/signup",
          {
            method: "POST",
            body: JSON.stringify({
              email,
              password,
              name: name || "Twiggy User",
              address,
              city,
              diet,
              allergens,
              default_budget: budget,
            }),
          },
          false
        );
        setStoredToken(res.token);
        router.push("/");
      } else {
        await apiFetch("/api/auth/profile", {
          method: "PATCH",
          body: JSON.stringify({ name, address, city, diet, allergens, default_budget: budget }),
        });
        setSaved("Profile updated! Guardrails now enforce your new settings.");
      }
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center p-4">
      <div className="max-w-md w-full bg-white rounded-2xl border border-slate-200 p-6 shadow-sm space-y-4">
        <div className="flex items-center justify-between">
          <h1 className="text-xl font-bold text-slate-900">
            {mode === "login" ? "Sign in to Twiggy Genie" : mode === "signup" ? "Create Account" : "Your Safety Profile"}
          </h1>
          <Link href="/" className="text-xs text-twiggy-600 hover:underline">
            ← Back to Genie
          </Link>
        </div>

        {mode !== "profile" && (
          <div className="grid grid-cols-2 gap-2 bg-slate-100 p-1 rounded-xl text-xs font-semibold">
            <button
              type="button"
              onClick={() => setMode("login")}
              className={`py-2 rounded-lg ${mode === "login" ? "bg-white shadow-sm text-slate-900" : "text-slate-600"}`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => setMode("signup")}
              className={`py-2 rounded-lg ${mode === "signup" ? "bg-white shadow-sm text-slate-900" : "text-slate-600"}`}
            >
              Sign Up
            </button>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-3 text-sm">
          {mode !== "profile" && (
            <>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Email</label>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Password</label>
                <input
                  type="password"
                  required
                  minLength={6}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
            </>
          )}

          {mode !== "login" && (
            <>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Name</label>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">City</label>
                  <select
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2"
                  >
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Diet (Enforced in Code)</label>
                  <select
                    value={diet}
                    onChange={(e) => setDiet(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2"
                  >
                    {DIETS.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Delivery Address</label>
                <input
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Default Budget (₹)</label>
                <input
                  type="number"
                  min={50}
                  value={budget}
                  onChange={(e) => setBudget(Number(e.target.value))}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Allergens (Hard Blocked)</label>
                <div className="flex flex-wrap gap-2">
                  {ALLERGENS.map((a) => (
                    <button
                      type="button"
                      key={a}
                      onClick={() => toggleAllergen(a)}
                      className={`px-2.5 py-1 rounded-full text-xs border ${
                        allergens.includes(a)
                          ? "bg-rose-100 border-rose-400 text-rose-800 font-semibold"
                          : "bg-slate-50 border-slate-200 text-slate-600"
                      }`}
                    >
                      {a}
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}

          {error && <p className="text-xs text-rose-600 font-medium">{error}</p>}
          {saved && <p className="text-xs text-emerald-700 font-medium">{saved}</p>}

          <button
            type="submit"
            className="w-full py-2.5 rounded-xl bg-twiggy-500 text-white font-semibold hover:bg-twiggy-600"
          >
            {mode === "login" ? "Sign In" : mode === "signup" ? "Create Account" : "Save Profile"}
          </button>
        </form>
      </div>
    </div>
  );
}
