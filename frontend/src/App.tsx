import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  ArrowUpRight,
  Flame,
  PanelLeft,
  Paperclip,
  RotateCcw,
  Settings,
  ShieldCheck,
  User as UserIcon,
  UtensilsCrossed,
} from "lucide-react";
import { CartDrawer } from "./components/CartDrawer";
import { GenieMark } from "./components/GenieMark";
import { ProfileModal } from "./components/ProfileModal";
import { api, getStoredToken, setStoredToken } from "./lib/api";
import { DIET_LABELS, type ChatMessage, type UserProfile } from "./types";

const SUGGESTION_CARDS = [
  {
    id: "spicy",
    title: "Spicy under ₹300",
    subtitle: "Arrives in 30 mins",
    prompt: "Order something spicy under ₹300 that arrives in 30 minutes.",
    icon: Flame,
  },
  {
    id: "jain",
    title: "Safe Jain Dinner",
    subtitle: "Verified Jain-friendly",
    prompt: "Find me a verified Jain-friendly dinner with no peanuts.",
    icon: ShieldCheck,
  },
  {
    id: "quick",
    title: "Top-Rated Near Me",
    subtitle: "Best rated open kitchens",
    prompt: "Show me top-rated open restaurants near me under ₹400.",
    icon: UtensilsCrossed,
  },
] as const;

function makeId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function timeLabel(): string {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export default function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [cartOpen, setCartOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const threadEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const token = getStoredToken();
    if (!token) return;
    api
      .me()
      .then(setUser)
      .catch(() => {
        setStoredToken(null);
        setUser(null);
      });
  }, []);

  useEffect(() => {
    threadEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  function submitMessage(text: string) {
    const cleaned = text.trim();
    if (!cleaned) return;

    const userMsg: ChatMessage = {
      id: makeId(),
      role: "user",
      content: cleaned,
      timestamp: timeLabel(),
    };

    const replyMsg: ChatMessage = {
      id: makeId(),
      role: "assistant",
      content: user
        ? `Got it! Your ${DIET_LABELS[user.diet]} profile in ${user.city} is active${
            user.allergens.length > 0 ? ` (blocking ${user.allergens.join(", ")})` : ""
          }. Live restaurant search, cart actions, and order confirmation will connect here as soon as we finish Phase 3 (catalog, cart, orders) and Phase 4 (MCP + Genie agent).`
        : "Got it! Sign in using the top-right profile button to set your diet, allergens, city, and budget. Live restaurant search, cart actions, and order confirmation will connect here in Phase 3 & Phase 4.",
      timestamp: timeLabel(),
      note: "UI preview · MCP agent connects in Phase 4",
    };

    setMessages((prev) => [...prev, userMsg, replyMsg]);
    setDraft("");
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    submitMessage(draft);
  }

  const displayName = user?.full_name?.trim().split(" ")[0] || "there";

  return (
    <div className="genie-canvas relative flex h-full w-full flex-col overflow-hidden text-[#37353b]">
      {/* Top floating bar */}
      <header className="relative z-10 flex items-center justify-between px-5 py-4 sm:px-7 sm:py-5">
        <div className="flex items-center gap-2.5">
          <div className="genie-squircle-sm flex h-9 w-9 items-center justify-center rounded-[11px] text-white">
            <GenieMark className="h-5 w-5" />
          </div>
          <span className="text-[17px] font-semibold tracking-tight text-[#2f2d33]">
            Twiggy Genie
          </span>
        </div>

        <div className="flex items-center gap-2.5">
          {messages.length > 0 && (
            <button
              type="button"
              onClick={() => setMessages([])}
              className="hidden items-center gap-1.5 rounded-full bg-white/65 px-3 py-1.5 text-xs font-medium text-[#5c5761] shadow-xs backdrop-blur-md transition hover:bg-white/90 sm:flex"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              New chat
            </button>
          )}

          {user && (
            <button
              type="button"
              onClick={() => setProfileOpen(true)}
              className="hidden items-center gap-1.5 rounded-full bg-white/65 px-3 py-1.5 text-xs font-medium text-[#4d4852] shadow-xs backdrop-blur-md transition hover:bg-white/90 sm:flex"
            >
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              {DIET_LABELS[user.diet]} · {user.city}
            </button>
          )}

          <button
            type="button"
            onClick={() => setProfileOpen(true)}
            className="flex h-9 w-9 items-center justify-center rounded-full border border-white/80 bg-[#ebe7ed]/80 text-[#6d6770] shadow-xs backdrop-blur-md transition hover:bg-white"
            aria-label={user ? "Open profile" : "Sign in"}
            title={user ? `${user.email} — Preferences` : "Sign in / Create account"}
          >
            <UserIcon className="h-[18px] w-[18px]" strokeWidth={1.75} />
          </button>
        </div>
      </header>

      {/* Main area: hero empty state or active chat thread */}
      <main className="relative z-10 flex min-h-0 flex-1 flex-col items-center px-4">
        {messages.length === 0 ? (
          <div className="flex w-full max-w-xl flex-1 flex-col items-center justify-between pt-8 pb-6 sm:pt-14 sm:pb-8">
            {/* Hero greeting matching reference proportions */}
            <div className="flex flex-col items-center text-center">
              <div className="genie-squircle mb-6 flex h-[74px] w-[74px] items-center justify-center rounded-[22px] text-white">
                <GenieMark className="h-10 w-10" />
              </div>

              <p className="text-[28px] font-medium leading-tight tracking-tight text-[#a09aa1] sm:text-[34px]">
                Hi, {displayName}
              </p>
              <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-[-0.025em] text-[#353339] sm:text-[36px]">
                What are you craving today?
              </h1>
              <p className="mt-3 max-w-md text-[13.5px] leading-relaxed text-[#8d878f] sm:text-[14px]">
                Ready to find, filter, and safely order food across 6 cities.
                Your diet and allergen guardrails are always enforced in code.
              </p>
            </div>

            {/* 3 floating suggestion cards */}
            <div className="mt-10 grid w-full grid-cols-1 gap-3.5 sm:grid-cols-3">
              {SUGGESTION_CARDS.map((card) => {
                const Icon = card.icon;
                return (
                  <button
                    key={card.id}
                    type="button"
                    onClick={() => submitMessage(card.prompt)}
                    className="genie-card group flex flex-col items-start rounded-[22px] p-4 text-left transition duration-200 hover:-translate-y-0.5"
                  >
                    <div className="genie-squircle-sm mb-5 flex h-11 w-11 items-center justify-center rounded-[14px] text-white transition group-hover:scale-[1.03]">
                      <Icon className="h-5 w-5" strokeWidth={1.8} />
                    </div>
                    <p className="text-[14.5px] font-semibold leading-snug text-[#2f2d33]">
                      {card.title}
                    </p>
                    <p className="mt-1 text-[11.5px] text-[#9b959d]">{card.subtitle}</p>
                  </button>
                );
              })}
            </div>
          </div>
        ) : (
          <div className="w-full max-w-2xl flex-1 overflow-y-auto py-4 pr-1">
            <div className="space-y-4 pb-4">
              {messages.map((msg) => (
                <div
                  key={msg.id}
                  className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
                >
                  {msg.role === "user" ? (
                    <div className="max-w-[82%] rounded-2xl rounded-br-md bg-[#37353b] px-4 py-2.5 text-[14px] leading-relaxed text-white shadow-sm">
                      <p>{msg.content}</p>
                    </div>
                  ) : (
                    <div className="flex max-w-[86%] items-start gap-2.5">
                      <div className="genie-squircle-sm mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] text-white">
                        <GenieMark className="h-4 w-4" />
                      </div>
                      <div className="genie-card rounded-2xl rounded-tl-md px-4 py-3 text-[14px] leading-relaxed text-[#353339]">
                        <p>{msg.content}</p>
                        {msg.note && (
                          <p className="mt-2 text-[11px] font-medium text-[#9a949d]">{msg.note}</p>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              ))}
              <div ref={threadEndRef} />
            </div>
          </div>
        )}
      </main>

      {/* Bottom floating composer bar */}
      <footer className="relative z-10 px-4 pt-2 pb-5 sm:px-6 sm:pb-6">
        <div className="relative mx-auto flex w-full max-w-2xl items-center justify-center gap-2.5">
          {/* Dark circular settings button */}
          <button
            type="button"
            onClick={() => setProfileOpen(true)}
            className="genie-squircle-sm flex h-12 w-12 shrink-0 items-center justify-center rounded-full text-white transition hover:scale-[1.03]"
            aria-label="Food preferences and guardrails"
            title="Diet, allergens & budget"
          >
            <Settings className="h-[19px] w-[19px]" strokeWidth={1.75} />
          </button>

          {/* Main glass pill input */}
          <form
            onSubmit={handleFormSubmit}
            className="genie-composer flex h-12 flex-1 items-center gap-2 rounded-full pl-4 pr-1.5"
          >
            <button
              type="button"
              onClick={() => setCartOpen(true)}
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[#8b858d] transition hover:bg-black/5 hover:text-[#37353b]"
              aria-label="Open cart"
              title="Open cart drawer"
            >
              <Paperclip className="h-4 w-4" strokeWidth={1.8} />
            </button>

            <input
              type="text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="Ask Twiggy Genie anything..."
              className="min-w-0 flex-1 bg-transparent text-[14px] text-[#333137] placeholder-[#a09aa2] outline-none"
            />

            <button
              type="submit"
              disabled={!draft.trim()}
              className="genie-send-btn flex h-9 shrink-0 items-center gap-1 rounded-full px-4 text-[13px] font-semibold text-white transition"
            >
              <span>Send</span>
              <ArrowUpRight className="h-3.5 w-3.5" strokeWidth={2.2} />
            </button>
          </form>
        </div>

        {/* Bottom-left standalone panel toggle matching reference */}
        <button
          type="button"
          onClick={() => setCartOpen(true)}
          className="genie-card fixed bottom-5 left-5 z-20 hidden h-11 w-11 items-center justify-center rounded-full text-[#6f6973] transition hover:text-[#2f2d33] sm:flex"
          aria-label="Toggle cart panel"
          title="Open live cart"
        >
          <PanelLeft className="h-[18px] w-[18px]" strokeWidth={1.75} />
        </button>
      </footer>

      <ProfileModal
        open={profileOpen}
        onClose={() => setProfileOpen(false)}
        user={user}
        onAuthChange={setUser}
      />
      <CartDrawer open={cartOpen} onClose={() => setCartOpen(false)} />
    </div>
  );
}
