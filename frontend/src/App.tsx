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
    <div className="genie-canvas relative flex h-dvh w-full flex-col overflow-hidden text-[#37353b]">
      {/* Top floating bar */}
      <header className="relative z-10 flex w-full items-center justify-between px-4 pt-[max(0.9rem,env(safe-area-inset-top))] pb-3 sm:px-6 md:px-8 xl:px-10 xl:py-5">
        <div className="flex items-center gap-2.5">
          <div className="genie-squircle-sm flex h-9 w-9 items-center justify-center rounded-[11px] text-white md:h-10 md:w-10">
            <GenieMark className="h-5 w-5 md:h-[22px] md:w-[22px]" />
          </div>
          <span className="text-[16px] font-semibold tracking-tight text-[#2f2d33] md:text-[18px]">
            Twiggy Genie
          </span>
        </div>

        <div className="flex items-center gap-2 sm:gap-2.5">
          {messages.length > 0 && (
            <button
              type="button"
              onClick={() => setMessages([])}
              className="flex items-center gap-1.5 rounded-full bg-white/65 px-3 py-1.5 text-xs font-medium text-[#5c5761] shadow-xs backdrop-blur-md transition hover:bg-white/90"
              aria-label="Start new chat"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">New chat</span>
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

          {/* Compact cart toggle for phones & tablets (desktop uses bottom-left floating toggle) */}
          <button
            type="button"
            onClick={() => setCartOpen(true)}
            className="flex h-9 w-9 items-center justify-center rounded-full border border-white/80 bg-[#ebe7ed]/80 text-[#6d6770] shadow-xs backdrop-blur-md transition hover:bg-white lg:hidden"
            aria-label="Open cart panel"
            title="Open live cart"
          >
            <PanelLeft className="h-[17px] w-[17px]" strokeWidth={1.75} />
          </button>

          <button
            type="button"
            onClick={() => setProfileOpen(true)}
            className="flex h-9 w-9 items-center justify-center rounded-full border border-white/80 bg-[#ebe7ed]/80 text-[#6d6770] shadow-xs backdrop-blur-md transition hover:bg-white md:h-10 md:w-10"
            aria-label={user ? "Open profile" : "Sign in"}
            title={user ? `${user.email} — Preferences` : "Sign in / Create account"}
          >
            <UserIcon className="h-[18px] w-[18px]" strokeWidth={1.75} />
          </button>
        </div>
      </header>

      {/* Main area: scrollable on short screens/landscape tablets so nothing ever clips */}
      <main className="relative z-10 flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-4 sm:px-6 md:px-8">
        {messages.length === 0 ? (
          <div className="mx-auto flex w-full max-w-xl flex-1 flex-col items-center justify-between gap-8 py-6 sm:py-8 md:max-w-2xl md:py-10 lg:py-12 xl:max-w-3xl 2xl:max-w-4xl">
            {/* Hero greeting with fluid typography for phone -> tablet -> big laptop */}
            <div className="my-auto flex flex-col items-center text-center">
              <div className="genie-squircle mb-5 flex h-16 w-16 items-center justify-center rounded-[20px] text-white sm:mb-6 sm:h-[74px] sm:w-[74px] sm:rounded-[22px] xl:h-20 xl:w-20 xl:rounded-[24px]">
                <GenieMark className="h-9 w-9 sm:h-10 sm:w-10 xl:h-11 xl:w-11" />
              </div>

              <p className="genie-hero-greeting font-medium leading-tight tracking-tight text-[#a09aa1]">
                Hi, {displayName}
              </p>
              <h1 className="genie-hero-title mt-1 font-bold leading-tight tracking-[-0.025em] text-[#353339]">
                What are you craving today?
              </h1>
              <p className="mt-3 max-w-sm text-[13px] leading-relaxed text-[#8d878f] sm:max-w-md sm:text-[14px] xl:max-w-lg xl:text-[15px]">
                Ready to find, filter, and safely order food across 6 cities.
                Your diet and allergen guardrails are always enforced in code.
              </p>
            </div>

            {/* 3 suggestion cards: stacked compact rows on phones, 3 balanced columns on tablet+ */}
            <div className="grid w-full grid-cols-1 gap-2.5 sm:grid-cols-3 sm:gap-3.5 md:gap-4 xl:gap-5">
              {SUGGESTION_CARDS.map((card) => {
                const Icon = card.icon;
                return (
                  <button
                    key={card.id}
                    type="button"
                    onClick={() => submitMessage(card.prompt)}
                    className="genie-card group flex flex-row items-center gap-3.5 rounded-[20px] p-3.5 text-left transition duration-200 hover:-translate-y-0.5 sm:flex-col sm:items-start sm:gap-0 sm:rounded-[22px] sm:p-4 md:p-5"
                  >
                    <div className="genie-squircle-sm flex h-10 w-10 shrink-0 items-center justify-center rounded-[13px] text-white transition group-hover:scale-[1.03] sm:mb-5 sm:h-11 sm:w-11 sm:rounded-[14px] xl:mb-6 xl:h-12 xl:w-12">
                      <Icon className="h-5 w-5" strokeWidth={1.8} />
                    </div>
                    <div className="min-w-0">
                      <p className="text-[14px] font-semibold leading-snug text-[#2f2d33] sm:text-[14.5px] xl:text-[15.5px]">
                        {card.title}
                      </p>
                      <p className="mt-0.5 text-[11.5px] text-[#9b959d] sm:mt-1 xl:text-[12.5px]">
                        {card.subtitle}
                      </p>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        ) : (
          <div className="mx-auto w-full max-w-2xl flex-1 py-4 lg:max-w-3xl xl:max-w-4xl">
            <div className="space-y-4 pb-4">
              {messages.map((msg) => (
                <div
                  key={msg.id}
                  className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
                >
                  {msg.role === "user" ? (
                    <div className="max-w-[85%] rounded-2xl rounded-br-md bg-[#37353b] px-4 py-2.5 text-[14px] leading-relaxed text-white shadow-sm sm:max-w-[78%] md:text-[15px]">
                      <p>{msg.content}</p>
                    </div>
                  ) : (
                    <div className="flex max-w-[90%] items-start gap-2.5 sm:max-w-[82%]">
                      <div className="genie-squircle-sm mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] text-white">
                        <GenieMark className="h-4 w-4" />
                      </div>
                      <div className="genie-card rounded-2xl rounded-tl-md px-4 py-3 text-[14px] leading-relaxed text-[#353339] md:text-[15px]">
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
      <footer className="relative z-10 px-4 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))] sm:px-6 md:px-8 md:pb-6">
        <div className="mx-auto flex w-full max-w-2xl items-center justify-center gap-2 sm:gap-2.5 lg:max-w-3xl xl:max-w-4xl">
          {/* Dark circular settings button */}
          <button
            type="button"
            onClick={() => setProfileOpen(true)}
            className="genie-squircle-sm flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white transition hover:scale-[1.03] sm:h-12 sm:w-12"
            aria-label="Food preferences and guardrails"
            title="Diet, allergens & budget"
          >
            <Settings className="h-[18px] w-[18px] sm:h-[19px] sm:w-[19px]" strokeWidth={1.75} />
          </button>

          {/* Main glass pill input */}
          <form
            onSubmit={handleFormSubmit}
            className="genie-composer flex h-11 flex-1 items-center gap-1.5 rounded-full pl-3.5 pr-1.5 sm:h-12 sm:gap-2 sm:pl-4 md:h-[52px]"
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
              className="min-w-0 flex-1 bg-transparent text-[13.5px] text-[#333137] placeholder-[#a09aa2] outline-none sm:text-[14px] md:text-[15px]"
            />

            <button
              type="submit"
              disabled={!draft.trim()}
              className="genie-send-btn flex h-8 shrink-0 items-center gap-1 rounded-full px-3.5 text-[12.5px] font-semibold text-white transition sm:h-9 sm:px-4 sm:text-[13px] md:h-10 md:px-5"
            >
              <span>Send</span>
              <ArrowUpRight className="h-3.5 w-3.5" strokeWidth={2.2} />
            </button>
          </form>
        </div>

        {/* Bottom-left standalone panel toggle on desktop+ (never overlaps composer on tablets!) */}
        <button
          type="button"
          onClick={() => setCartOpen(true)}
          className="genie-card fixed bottom-6 left-6 z-20 hidden h-11 w-11 items-center justify-center rounded-full text-[#6f6973] transition hover:text-[#2f2d33] lg:flex xl:left-8"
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
