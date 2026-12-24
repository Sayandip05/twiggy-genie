import { useEffect, useState, type FormEvent } from "react";
import { ChevronDown, Eye, EyeOff, LogOut, ShieldCheck, X } from "lucide-react";
import { api, ApiError, setStoredToken } from "../lib/api";
import {
  ALLERGENS,
  CITIES,
  DIET_LABELS,
  type DietType,
  type UserProfile,
} from "../types";

interface ProfileModalProps {
  open: boolean;
  onClose: () => void;
  user: UserProfile | null;
  onAuthChange: (user: UserProfile | null) => void;
}

const DIETS: DietType[] = ["veg", "jain", "eggetarian", "nonveg"];

function formatAllergen(value: string): string {
  return value.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function ProfileModal({ open, onClose, user, onAuthChange }: ProfileModalProps) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [fullName, setFullName] = useState("");
  const [address, setAddress] = useState("");
  const [city, setCity] = useState<string>("Bengaluru");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState<string>("500");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setNotice(null);
    setShowPassword(false);
    if (user) {
      setFullName(user.full_name ?? "");
      setAddress(user.address ?? "");
      setCity(user.city);
      setDiet(user.diet);
      setAllergens(user.allergens);
      setBudget(String(user.default_budget));
    }
  }, [open, user]);

  if (!open) return null;

  function toggleAllergen(item: string) {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item],
    );
  }

  function parseBudget(): number | null {
    const trimmed = budget.trim();
    if (!trimmed) return null;
    const num = Number(trimmed);
    if (!Number.isInteger(num) || num < 50 || num > 100000) return null;
    return num;
  }

  async function handleAuthSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);

    let parsedBudget = 500;
    if (mode === "signup") {
      const checked = parseBudget();
      if (checked === null) {
        setError("Enter a default budget between ₹50 and ₹1,00,000.");
        return;
      }
      parsedBudget = checked;
    }

    setBusy(true);
    try {
      const res =
        mode === "login"
          ? await api.login(email, password)
          : await api.signup({
              email,
              password,
              full_name: fullName.trim() || undefined,
              address: address.trim() || undefined,
              city,
              diet,
              allergens,
              default_budget: parsedBudget,
            });
      setStoredToken(res.token);
      onAuthChange(res.user);
      setPassword("");
      setShowPassword(false);
      setNotice(null);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't connect right now. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  async function handleProfileSave(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);

    const parsedBudget = parseBudget();
    if (parsedBudget === null) {
      setError("Enter a default budget between ₹50 and ₹1,00,000.");
      return;
    }

    setBusy(true);
    try {
      const updated = await api.updateProfile({
        full_name: fullName.trim() || null,
        address: address.trim() || null,
        city,
        diet,
        allergens,
        default_budget: parsedBudget,
      });
      onAuthChange(updated);
      setNotice("Preferences saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save preferences.");
    } finally {
      setBusy(false);
    }
  }

  async function handleLogout() {
    setBusy(true);
    setError(null);
    try {
      await api.logout();
    } catch {
      // Clear local session even if token already expired on the server.
    } finally {
      setStoredToken(null);
      onAuthChange(null);
      setBusy(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/20 p-3 backdrop-blur-xs sm:p-6"
      role="dialog"
      aria-modal="true"
      aria-label={user ? "Profile and food preferences" : "Sign in to Twiggy Genie"}
    >
      <div className="genie-card relative max-h-[90dvh] w-full max-w-md overflow-y-auto rounded-3xl p-5 text-[#333137] sm:p-6 lg:max-w-lg">
        <button
          type="button"
          onClick={onClose}
          className="absolute top-4 right-4 flex h-8 w-8 items-center justify-center rounded-full bg-black/5 text-[#5e5962] transition hover:bg-black/10"
          aria-label="Close"
        >
          <X className="h-4 w-4" />
        </button>

        <div className="mb-5 flex items-center gap-3">
          <div className="genie-squircle-sm flex h-10 w-10 items-center justify-center rounded-xl text-white">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-lg font-semibold leading-tight">
              {user ? "Your Food Profile" : "Twiggy Genie Account"}
            </h2>
            <p className="text-xs text-[#8b858d]">
              {user
                ? user.email
                : "Sign in to save your diet, allergens, address, and budget."}
            </p>
          </div>
        </div>

        {!user ? (
          <>
            <div className="mb-4 grid grid-cols-2 rounded-full bg-black/5 p-1 text-sm font-medium">
              <button
                type="button"
                onClick={() => {
                  setMode("login");
                  setError(null);
                }}
                className={`rounded-full py-1.5 transition ${
                  mode === "login"
                    ? "bg-white text-[#2d2b30] shadow-sm"
                    : "text-[#7a747d] hover:text-[#2d2b30]"
                }`}
              >
                Sign in
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode("signup");
                  setError(null);
                }}
                className={`rounded-full py-1.5 transition ${
                  mode === "signup"
                    ? "bg-white text-[#2d2b30] shadow-sm"
                    : "text-[#7a747d] hover:text-[#2d2b30]"
                }`}
              >
                Create account
              </button>
            </div>

            <form onSubmit={handleAuthSubmit} className="space-y-3">
              {mode === "signup" && (
                <div>
                  <label className="mb-1 block text-xs font-medium text-[#66616a]">
                    Name
                  </label>
                  <input
                    type="text"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="Sayandip"
                    className="w-full rounded-xl border border-black/10 bg-white/90 px-3 py-2 text-sm outline-none focus:border-[#dc8970]"
                  />
                </div>
              )}

              <div>
                <label className="mb-1 block text-xs font-medium text-[#66616a]">
                  Email
                </label>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  className="w-full rounded-xl border border-black/10 bg-white/90 px-3 py-2 text-sm outline-none focus:border-[#dc8970]"
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-[#66616a]">
                  Password
                </label>
                <div className="relative">
                  <input
                    type={showPassword ? "text" : "password"}
                    required
                    minLength={mode === "signup" ? 8 : 1}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={mode === "signup" ? "At least 8 characters" : "Your password"}
                    className="w-full rounded-xl border border-black/10 bg-white/90 py-2 pr-10 pl-3 text-sm outline-none focus:border-[#dc8970]"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    aria-pressed={showPassword}
                    className="absolute inset-y-0 right-0 flex w-10 items-center justify-center rounded-r-xl text-[#8b858d] transition hover:text-[#333137]"
                  >
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </div>

              {mode === "signup" && (
                <>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-xs font-medium text-[#66616a]">
                        City
                      </label>
                      <div className="relative">
                        <select
                          value={city}
                          onChange={(e) => setCity(e.target.value)}
                          className="w-full appearance-none rounded-xl border border-black/10 bg-white/90 py-2 pr-9 pl-3 text-sm outline-none focus:border-[#dc8970]"
                        >
                          {CITIES.map((c) => (
                            <option key={c} value={c}>
                              {c}
                            </option>
                          ))}
                        </select>
                        <ChevronDown
                          aria-hidden="true"
                          className="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-[#66616a]"
                        />
                      </div>
                    </div>
                    <div>
                      <label className="mb-1 block text-xs font-medium text-[#66616a]">
                        Diet
                      </label>
                      <div className="relative">
                        <select
                          value={diet}
                          onChange={(e) => setDiet(e.target.value as DietType)}
                          className="w-full appearance-none rounded-xl border border-black/10 bg-white/90 py-2 pr-9 pl-3 text-sm outline-none focus:border-[#dc8970]"
                        >
                          {DIETS.map((d) => (
                            <option key={d} value={d}>
                              {DIET_LABELS[d]}
                            </option>
                          ))}
                        </select>
                        <ChevronDown
                          aria-hidden="true"
                          className="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-[#66616a]"
                        />
                      </div>
                    </div>
                  </div>

                  <div>
                    <label className="mb-1 block text-xs font-medium text-[#66616a]">
                      Delivery address
                    </label>
                    <input
                      type="text"
                      maxLength={500}
                      value={address}
                      onChange={(e) => setAddress(e.target.value)}
                      placeholder="Flat, street, landmark"
                      className="w-full rounded-xl border border-black/10 bg-white/90 px-3 py-2 text-sm outline-none focus:border-[#dc8970]"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-xs font-medium text-[#66616a]">
                      Default budget (₹)
                    </label>
                    <input
                      type="number"
                      required
                      min={50}
                      max={100000}
                      step={1}
                      inputMode="numeric"
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                      placeholder="50 - 100000"
                      className="w-full rounded-xl border border-black/10 bg-white/90 px-3 py-2 text-sm outline-none focus:border-[#dc8970]"
                    />
                  </div>

                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-[#66616a]">
                      Allergies to avoid
                    </label>
                    <div className="flex flex-wrap gap-1.5">
                      {ALLERGENS.map((item) => {
                        const active = allergens.includes(item);
                        return (
                          <button
                            key={item}
                            type="button"
                            onClick={() => toggleAllergen(item)}
                            className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                              active
                                ? "bg-[#3a383e] text-white"
                                : "bg-black/5 text-[#66616a] hover:bg-black/10"
                            }`}
                          >
                            {formatAllergen(item)}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </>
              )}

              {error && (
                <p className="rounded-xl bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>
              )}

              <button
                type="submit"
                disabled={busy}
                className="genie-send-btn mt-1 w-full rounded-full py-2.5 text-sm font-semibold text-white transition"
              >
                {busy
                  ? "Please wait..."
                  : mode === "login"
                    ? "Sign in"
                    : "Create account"}
              </button>
            </form>
          </>
        ) : (
          <form onSubmit={handleProfileSave} className="space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-medium text-[#66616a]">
                  Name
                </label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="w-full rounded-xl border border-black/10 bg-white/90 px-3 py-2 text-sm outline-none focus:border-[#dc8970]"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-[#66616a]">
                  Default budget (₹)
                </label>
                <input
                  type="number"
                  required
                  min={50}
                  max={100000}
                  step={1}
                  inputMode="numeric"
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  placeholder="50 - 100000"
                  className="w-full rounded-xl border border-black/10 bg-white/90 px-3 py-2 text-sm outline-none focus:border-[#dc8970]"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-medium text-[#66616a]">
                  City
                </label>
                <div className="relative">
                  <select
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    className="w-full appearance-none rounded-xl border border-black/10 bg-white/90 py-2 pr-9 pl-3 text-sm outline-none focus:border-[#dc8970]"
                  >
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                  <ChevronDown
                    aria-hidden="true"
                    className="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-[#66616a]"
                  />
                </div>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-[#66616a]">
                  Diet preference
                </label>
                <div className="relative">
                  <select
                    value={diet}
                    onChange={(e) => setDiet(e.target.value as DietType)}
                    className="w-full appearance-none rounded-xl border border-black/10 bg-white/90 py-2 pr-9 pl-3 text-sm outline-none focus:border-[#dc8970]"
                  >
                    {DIETS.map((d) => (
                      <option key={d} value={d}>
                        {DIET_LABELS[d]}
                      </option>
                    ))}
                  </select>
                  <ChevronDown
                    aria-hidden="true"
                    className="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-[#66616a]"
                  />
                </div>
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-[#66616a]">
                Delivery address
              </label>
              <input
                type="text"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                placeholder="Flat, street, landmark"
                className="w-full rounded-xl border border-black/10 bg-white/90 px-3 py-2 text-sm outline-none focus:border-[#dc8970]"
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-[#66616a]">
                Allergies to avoid
              </label>
              <div className="flex flex-wrap gap-1.5">
                {ALLERGENS.map((item) => {
                  const active = allergens.includes(item);
                  return (
                    <button
                      key={item}
                      type="button"
                      onClick={() => toggleAllergen(item)}
                      className={`rounded-full px-3 py-1 text-xs font-medium transition ${
                        active
                          ? "bg-[#3a383e] text-white"
                          : "bg-black/5 text-[#66616a] hover:bg-black/10"
                      }`}
                    >
                      {formatAllergen(item)}
                    </button>
                  );
                })}
              </div>
            </div>

            {error && (
              <p className="rounded-xl bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>
            )}
            {notice && (
              <p className="rounded-xl bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                {notice}
              </p>
            )}

            <div className="flex items-center gap-2 pt-1">
              <button
                type="submit"
                disabled={busy}
                className="genie-send-btn flex-1 rounded-full py-2.5 text-sm font-semibold text-white transition"
              >
                {busy ? "Saving..." : "Save preferences"}
              </button>
              <button
                type="button"
                onClick={handleLogout}
                disabled={busy}
                className="flex items-center gap-1.5 rounded-full bg-black/5 px-4 py-2.5 text-sm font-medium text-[#4a464f] transition hover:bg-black/10"
              >
                <LogOut className="h-4 w-4" />
                Out
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
