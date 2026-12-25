import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  Clock,
  Flame,
  Loader2,
  Mic,
  MicOff,
  PanelLeft,
  RefreshCw,
  RotateCcw,
  Settings,
  ShoppingBag,
  Sparkles,
  Square,
  Star,
  Trash2,
  Volume2,
  X,
  XCircle,
} from "lucide-react";
import { CartDrawer } from "./components/CartDrawer";
import { GenieMark } from "./components/GenieMark";
import { ProfileModal } from "./components/ProfileModal";
import { api, ApiError, getStoredToken, setStoredToken } from "./lib/api";
import {
  type CartData,
  type ChatMessage,
  type ChatSessionSummary,
  type OrderData,
  type OrderStatus,
  type PreviewData,
  type RecommendationsData,
  type ToolTraceItem,
  type UserProfile,
} from "./types";

const ORDER_STEPS: OrderStatus[] = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

const TERMINAL_ORDER_STATUSES = new Set<OrderStatus>(["DELIVERED", "CANCELLED"]);

function makeId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function timeLabel(): string {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function stripMarkdownForSpeech(text: string): string {
  return text
    .replace(/^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/gm, "")
    .replace(/\|/g, ", ")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^\s*\*\s+/gm, "");
}

const ORDER_UUID_RE_SRC =
  "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const SHORT_ORDER_ID_RE_SRC = "Order #[0-9a-f]{6,}";

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function collectBoldTerms(messages: ChatMessage[]): string[] {
  const seen = new Set<string>();
  for (const m of messages) {
    if (m.preview) {
      if (m.preview.restaurant_name?.trim()) seen.add(m.preview.restaurant_name.trim());
      for (const item of m.preview.items || []) {
        if (item.name?.trim()) seen.add(item.name.trim());
      }
    }
    if (m.order) {
      if (m.order.id?.trim()) seen.add(m.order.id.trim());
      for (const item of m.order.items || []) {
        if (item.dish_name?.trim()) seen.add(item.dish_name.trim());
      }
    }
  }
  return [...seen].sort((a, b) => b.length - a.length);
}

function highlightEntities(text: string, terms: string[], keyPrefix: string): ReactNode[] {
  const parts = [ORDER_UUID_RE_SRC, SHORT_ORDER_ID_RE_SRC, ...terms.map(escapeRegExp)];
  const re = new RegExp(`(${parts.join("|")})`, "gi");
  const segments = text.split(re);
  if (segments.length === 1) return [text];
  return segments.map((seg, i) => {
    if (i % 2 === 1) {
      return (
        <strong key={`${keyPrefix}-h-${i}`} className="font-semibold text-[#111111]">
          {seg}
        </strong>
      );
    }
    return seg;
  });
}

function renderFormattedText(text: string, boldTerms: string[] = []): ReactNode[] {
  const normalized = text.replace(/^(\s*)\*\s+/gm, "$1• ");
  const parts = normalized.split(/(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-[#111111]">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      return (
        <em key={idx} className="italic">
          {highlightEntities(part.slice(1, -1), boldTerms, `e-${idx}`)}
        </em>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={idx} className="rounded bg-black/5 px-1 font-mono text-[0.9em] text-[#111111]">
          {part.slice(1, -1)}
        </code>
      );
    }
    return <span key={idx}>{highlightEntities(part, boldTerms, `p-${idx}`)}</span>;
  });
}

const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/;

function splitTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((cell) => cell.trim());
}

function renderMessageContent(text: string, boldTerms: string[] = []): ReactNode {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let textBuf: string[] = [];

  const flushText = (key: string) => {
    if (textBuf.length === 0) return;
    const joined = textBuf.join("\n").replace(/^\n+|\n+$/g, "");
    textBuf = [];
    if (joined) {
      blocks.push(
        <p key={key} className="whitespace-pre-wrap">
          {renderFormattedText(joined, boldTerms)}
        </p>,
      );
    }
  };

  let i = 0;
  while (i < lines.length) {
    if (
      i + 1 < lines.length &&
      lines[i].includes("|") &&
      TABLE_SEP_RE.test(lines[i + 1])
    ) {
      flushText(`t-${i}`);
      const headers = splitTableRow(lines[i]);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim() !== "") {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      blocks.push(
        <div
          key={`tbl-${i}`}
          className="overflow-x-auto rounded-xl border border-black/10 bg-white/80"
        >
          <table className="w-full border-collapse text-left text-[12.5px] leading-snug">
            <thead className="bg-black/[0.04] text-[#4a464f]">
              <tr>
                {headers.map((h, hIdx) => (
                  <th
                    key={hIdx}
                    className="whitespace-nowrap border-b border-black/10 px-3 py-2 font-semibold"
                  >
                    {renderFormattedText(h, boldTerms)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-black/6">
              {rows.map((row, rIdx) => (
                <tr key={rIdx} className="hover:bg-black/[0.02]">
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} className="px-3 py-2 text-[#353339]">
                      {renderFormattedText(row[cIdx] ?? "", boldTerms)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    textBuf.push(lines[i]);
    i += 1;
  }

  flushText("t-end");
  return <div className="space-y-2">{blocks}</div>;
}

function ToolTraceToggle({ tools }: { tools: ToolTraceItem[] }) {
  const [open, setOpen] = useState(false);
  const runningTool = [...tools].reverse().find((t) => t.status === "running");
  const isConfirmWait = (t: ToolTraceItem) =>
    t.status === "error" && (t.summary?.startsWith("Blocked: waiting for user confirmation") ?? false);
  const confirmWaitCount = tools.filter(isConfirmWait).length;
  const errorCount = tools.filter((t) => t.status === "error" && !isConfirmWait(t)).length;

  return (
    <div className="mb-2">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        className="inline-flex items-center gap-1.5 rounded-full bg-black/[0.04] px-2.5 py-1 text-[11.5px] font-medium text-[#66616a] transition hover:bg-black/[0.08]"
      >
        {runningTool ? (
          <>
            <Loader2 className="h-3 w-3 animate-spin" />
            <span>Working · {runningTool.name}…</span>
          </>
        ) : (
          <>
            {errorCount > 0 ? (
              <XCircle className="h-3 w-3 text-amber-600" />
            ) : confirmWaitCount > 0 ? (
              <AlertTriangle className="h-3 w-3 text-amber-600" />
            ) : (
              <CheckCircle2 className="h-3 w-3 text-emerald-600" />
            )}
            <span>
              Used {tools.length} {tools.length === 1 ? "tool" : "tools"}
              {errorCount > 0 ? ` · ${errorCount} blocked` : ""}
              {confirmWaitCount > 0 ? " · awaiting confirmation" : ""}
            </span>
          </>
        )}
        <ChevronDown
          aria-hidden="true"
          className={`h-3 w-3 transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>

      {open && (
        <div className="mt-1.5 flex flex-col gap-1 rounded-xl border border-black/8 bg-black/[0.025] p-2">
          {tools.map((t) => {
            const waiting = isConfirmWait(t);
            return (
              <div
                key={t.id}
                className={`flex items-start gap-1.5 text-[11.5px] leading-snug ${
                  t.status === "running"
                    ? "text-[#5e5962]"
                    : t.status === "ok"
                      ? "text-emerald-700"
                      : waiting
                        ? "text-amber-700"
                        : "text-red-700"
                }`}
              >
                <span className="mt-0.5 shrink-0">
                  {t.status === "running" && <Loader2 className="h-3 w-3 animate-spin" />}
                  {t.status === "ok" && <CheckCircle2 className="h-3 w-3" />}
                  {t.status === "error" && waiting && <AlertTriangle className="h-3 w-3" />}
                  {t.status === "error" && !waiting && <XCircle className="h-3 w-3" />}
                </span>
                <span className="min-w-0">
                  <span className="font-semibold">{t.name}</span>
                  {t.summary && (
                    <span className="text-[#5e5962]">
                      {" "}
                      · {waiting ? "Waiting for your confirmation" : t.summary}
                    </span>
                  )}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function PreviewCard({
  preview,
  disabled,
  onConfirm,
  onEditCart,
}: {
  preview: PreviewData;
  disabled: boolean;
  onConfirm: (text: string) => void;
  onEditCart: () => void;
}) {
  return (
    <div className="mt-3 rounded-2xl border border-black/8 bg-white/85 p-3.5 text-xs text-[#333137]">
      <div className="flex items-center justify-between gap-2">
        <p className="font-semibold text-[#2d2b30]">{preview.restaurant_name}</p>
        <span className="rounded-full bg-black/5 px-2 py-0.5 text-[11px] font-medium text-[#5e5962]">
          ~{preview.eta_minutes}m
        </span>
      </div>
      <div className="mt-2 space-y-1 border-y border-black/6 py-2">
        {preview.items.map((it) => (
          <div key={it.dish_id} className="flex justify-between gap-2">
            <span className="truncate">
              {it.quantity}× {it.name}
            </span>
            <span className="shrink-0 font-medium">₹{it.line_total_inr}</span>
          </div>
        ))}
      </div>
      <div className="mt-2 space-y-0.5 text-[11.5px] text-[#6d6770]">
        <div className="flex justify-between">
          <span>Delivery</span>
          <span>{preview.delivery_fee_inr === 0 ? "FREE" : `₹${preview.delivery_fee_inr}`}</span>
        </div>
        <div className="flex justify-between text-xs font-semibold text-[#2d2b30]">
          <span>Total</span>
          <span>₹{preview.total_inr}</span>
        </div>
      </div>

      {preview.exceeds_budget && (
        <div className="mt-2 flex items-start gap-1.5 rounded-xl bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-800">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            {preview.budget_warning ||
              `Above your ₹${preview.default_budget_inr} budget.`}
          </span>
        </div>
      )}

      {preview.requires_extra_confirmation && (
        <div className="mt-2 flex items-start gap-1.5 rounded-xl bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-800">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>Above ₹2,000 — reply &ldquo;yes&rdquo; twice to confirm.</span>
        </div>
      )}

      <div className="mt-3 flex gap-2">
        <button
          type="button"
          disabled={disabled}
          onClick={() => onConfirm("yes")}
          className="genie-send-btn flex-1 rounded-full py-1.5 text-xs font-semibold text-white transition disabled:opacity-50"
        >
          Yes, place order
        </button>
        <button
          type="button"
          disabled={disabled}
          onClick={onEditCart}
          className="rounded-full bg-black/5 px-3 py-1.5 text-xs font-medium text-[#55505a] transition hover:bg-black/10 disabled:opacity-50"
        >
          Edit cart
        </button>
      </div>
    </div>
  );
}

function OrderStatusCard({
  order,
  isLive,
  onRefresh,
  onCancel,
}: {
  order: OrderData;
  isLive: boolean;
  onRefresh: (orderId: string) => void;
  onCancel: (orderId: string) => void;
}) {
  const isCancelled = order.status === "CANCELLED";
  const currentIdx = ORDER_STEPS.indexOf(order.status);
  const canCancel = order.status === "PLACED" || order.status === "ACCEPTED";
  const latestNote = order.events[order.events.length - 1]?.note;

  return (
    <div className="mt-3 rounded-2xl border border-black/8 bg-white/85 p-3.5 text-xs text-[#333137]">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <p className="font-semibold text-[#2d2b30]">
            Order #{order.id.slice(0, 8)} · ₹{order.total_inr}
          </p>
          {isLive && (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
              Live
            </span>
          )}
        </div>
        <span
          className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
            isCancelled
              ? "bg-red-50 text-red-700"
              : order.status === "DELIVERED"
                ? "bg-emerald-50 text-emerald-700"
                : "bg-amber-50 text-amber-800"
          }`}
        >
          {order.status.replace(/_/g, " ")}
        </span>
      </div>

      {!isCancelled && (
        <div className="mt-2.5 flex gap-1">
          {ORDER_STEPS.map((step, idx) => (
            <div
              key={step}
              title={step.replace(/_/g, " ")}
              className={`h-1.5 flex-1 rounded-full transition ${
                idx <= currentIdx ? "bg-[#dc8970]" : "bg-black/10"
              }`}
            />
          ))}
        </div>
      )}

      {latestNote && <p className="mt-2 text-[11.5px] text-[#6d6770]">{latestNote}</p>}

      <div className="mt-2.5 flex items-center gap-2">
        <button
          type="button"
          onClick={() => onRefresh(order.id)}
          className="flex items-center gap-1 rounded-full bg-black/5 px-3 py-1 text-[11px] font-medium text-[#4a464f] transition hover:bg-black/10"
        >
          <RefreshCw className="h-3 w-3" />
          Refresh
        </button>
        {canCancel && (
          <button
            type="button"
            onClick={() => onCancel(order.id)}
            className="rounded-full bg-red-50 px-3 py-1 text-[11px] font-medium text-red-700 transition hover:bg-red-100"
          >
            Cancel
          </button>
        )}
      </div>
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [cart, setCart] = useState<CartData | null>(null);
  const [recs, setRecs] = useState<RecommendationsData | null>(null);
  const [loadingRecs, setLoadingRecs] = useState(false);
  const [pastSessions, setPastSessions] = useState<ChatSessionSummary[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [deletingSessionId, setDeletingSessionId] = useState<string | null>(null);
  const [loadingSession, setLoadingSession] = useState(false);
  const [viewingPast, setViewingPast] = useState<{
    session_id: string;
    title: string;
    messages: ChatMessage[];
  } | null>(null);
  const [isReadOnly, setIsReadOnly] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [cartOpen, setCartOpen] = useState(false);
  const [draft, setDraft] = useState("");
  const [listening, setListening] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [speakingMsgId, setSpeakingMsgId] = useState<string | null>(null);
  const [micNote, setMicNote] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [liveOrderIds, setLiveOrderIds] = useState<string[]>([]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const threadEndRef = useRef<HTMLDivElement | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const orderStreamsRef = useRef<Map<string, AbortController>>(new Map());
  const lastOrderStatusRef = useRef<Map<string, OrderStatus>>(new Map());
  const sessionReqIdRef = useRef(0);

  const stopOrderStream = useCallback((orderId: string) => {
    const controller = orderStreamsRef.current.get(orderId);
    if (controller) {
      controller.abort();
      orderStreamsRef.current.delete(orderId);
    }
    setLiveOrderIds((prev) => (prev.includes(orderId) ? prev.filter((id) => id !== orderId) : prev));
  }, []);

  const stopAllOrderStreams = useCallback(() => {
    orderStreamsRef.current.forEach((controller) => controller.abort());
    orderStreamsRef.current.clear();
    lastOrderStatusRef.current.clear();
    setLiveOrderIds([]);
  }, []);

  const applyOrderUpdate = useCallback((updated: OrderData, announceTransition: boolean) => {
    const prevStatus = lastOrderStatusRef.current.get(updated.id);
    lastOrderStatusRef.current.set(updated.id, updated.status);

    setMessages((prev) =>
      prev.map((m) => (m.order?.id === updated.id ? { ...m, order: updated } : m)),
    );

    if (announceTransition && prevStatus && prevStatus !== updated.status) {
      const note = updated.events[updated.events.length - 1]?.note;
      const statusLabel = updated.status.replace(/_/g, " ");
      setMessages((prev) => [
        ...prev,
        {
          id: makeId(),
          role: "assistant",
          content: note
            ? `Order #${updated.id.slice(0, 8)} · ${statusLabel}: ${note}`
            : `Order #${updated.id.slice(0, 8)} is now ${statusLabel}.`,
          timestamp: timeLabel(),
        },
      ]);
    }
  }, []);

  const startOrderStream = useCallback(
    (order: OrderData) => {
      if (!lastOrderStatusRef.current.has(order.id)) {
        lastOrderStatusRef.current.set(order.id, order.status);
      }
      if (TERMINAL_ORDER_STATUSES.has(order.status)) {
        stopOrderStream(order.id);
        return;
      }
      if (orderStreamsRef.current.has(order.id)) {
        return;
      }

      const controller = new AbortController();
      orderStreamsRef.current.set(order.id, controller);
      setLiveOrderIds((prev) => (prev.includes(order.id) ? prev : [...prev, order.id]));

      api
        .streamOrder(
          order.id,
          (event, data) => {
            if (event === "order") {
              const updated = data as unknown as OrderData;
              if (updated && typeof updated.id === "string" && typeof updated.status === "string") {
                applyOrderUpdate(updated, true);
                if (TERMINAL_ORDER_STATUSES.has(updated.status)) {
                  stopOrderStream(updated.id);
                }
              }
            } else if (event === "end" || event === "error") {
              stopOrderStream(order.id);
            }
          },
          controller.signal,
        )
        .catch(() => {
          // Stream aborted or dropped; manual Refresh button remains available.
        })
        .finally(() => {
          if (orderStreamsRef.current.get(order.id) === controller) {
            orderStreamsRef.current.delete(order.id);
            setLiveOrderIds((prev) => prev.filter((id) => id !== order.id));
          }
        });
    },
    [applyOrderUpdate, stopOrderStream],
  );

  useEffect(() => {
    return () => {
      orderStreamsRef.current.forEach((controller) => controller.abort());
      orderStreamsRef.current.clear();
    };
  }, []);

  const refreshCart = useCallback(async () => {
    try {
      const data = await api.getCart();
      setCart(data);
    } catch {
      // Ignore if signed out or backend restarting.
    }
  }, []);

  const refreshRecommendations = useCallback(async () => {
    setLoadingRecs(true);
    try {
      const data = await api.getRecommendations();
      setRecs(data);
    } catch {
      setRecs(null);
    } finally {
      setLoadingRecs(false);
    }
  }, []);

  const refreshPastSessions = useCallback(async () => {
    setLoadingHistory(true);
    try {
      const rows = await api.listChatSessions();
      setPastSessions(rows);
    } catch {
      setPastSessions([]);
    } finally {
      setLoadingHistory(false);
    }
  }, []);

  useEffect(() => {
    const token = getStoredToken();
    if (!token) return;
    api
      .me()
      .then((u) => {
        setUser(u);
        return Promise.all([
          refreshCart(),
          refreshRecommendations(),
          refreshPastSessions(),
        ]);
      })
      .catch(() => {
        setStoredToken(null);
        setUser(null);
        setCart(null);
        setRecs(null);
        setPastSessions([]);
      });
  }, [refreshCart, refreshRecommendations, refreshPastSessions]);

  useEffect(() => {
    threadEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  function handleAuthChange(nextUser: UserProfile | null) {
    setUser(nextUser);
    if (nextUser) {
      void refreshCart();
      void refreshRecommendations();
      void refreshPastSessions();
    } else {
      stopAllOrderStreams();
      setCart(null);
      setRecs(null);
      setPastSessions([]);
      setHistoryOpen(false);
      setLoadingSession(false);
      setViewingPast(null);
      sessionReqIdRef.current += 1;
      setIsReadOnly(false);
      setSessionId(null);
      setMessages([]);
    }
  }

  async function handleNewChat() {
    // Never spawn a new active session while peeking at history or mid-order.
    if (viewingPast || (messages.length > 0 && !isReadOnly)) return;
    sessionReqIdRef.current += 1;
    setLoadingSession(false);
    setViewingPast(null);
    stopAllOrderStreams();
    setSessionId(null);
    setIsReadOnly(false);
    setMessages([]);
    if (user) {
      void refreshRecommendations();
      void refreshPastSessions();
    }
  }

  function handleBackToCurrentChat() {
    sessionReqIdRef.current += 1;
    setLoadingSession(false);
    setViewingPast(null);
    setHistoryOpen(false);
  }

  async function handleDeletePastSession(targetId: string) {
    if (deletingSessionId) return;
    setDeletingSessionId(targetId);
    try {
      await api.resetChatSession(targetId);
      setPastSessions((prev) => prev.filter((s) => s.session_id !== targetId));
      if (viewingPast?.session_id === targetId) {
        sessionReqIdRef.current += 1;
        setLoadingSession(false);
        setViewingPast(null);
      }
    } catch (err) {
      setMicNote(err instanceof ApiError ? err.message : "Could not delete chat.");
    } finally {
      setDeletingSessionId(null);
    }
  }

  async function handleOpenPastSession(targetId: string) {
    const reqId = ++sessionReqIdRef.current;
    setHistoryOpen(false);
    setLoadingSession(true);
    setViewingPast({ session_id: targetId, title: "Past chat", messages: [] });
    try {
      const detail = await api.getChatSession(targetId);
      if (sessionReqIdRef.current !== reqId) return;
      setViewingPast({
        session_id: detail.session_id,
        title: detail.title,
        messages: detail.messages.map((m, idx) => ({
          id: `${detail.session_id}-${idx}`,
          role: m.role,
          content: m.content,
          timestamp: new Date(m.timestamp * 1000).toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
          }),
        })),
      });
    } catch {
      if (sessionReqIdRef.current !== reqId) return;
      setViewingPast(null);
      setMicNote("Could not load that past chat. Please try again.");
    } finally {
      if (sessionReqIdRef.current === reqId) {
        setLoadingSession(false);
      }
    }
  }

  function handlePreviewFromCart(preview: PreviewData) {
    const msg: ChatMessage = {
      id: makeId(),
      role: "assistant",
      content: `Here's your order preview for ₹${preview.total_inr}. Reply "yes" to place it${
        preview.requires_extra_confirmation ? " (twice, since it's above ₹2,000)" : ""
      }.`,
      timestamp: timeLabel(),
      preview,
    };
    setMessages((prev) => [...prev, msg]);
  }

  async function handleRefreshOrder(orderId: string) {
    try {
      const updated = await api.trackOrder(orderId);
      applyOrderUpdate(updated, false);
      if (TERMINAL_ORDER_STATUSES.has(updated.status)) {
        stopOrderStream(orderId);
      } else {
        startOrderStream(updated);
      }
    } catch {
      // Ignore transient errors cleanly.
    }
  }

  async function handleCancelOrder(orderId: string) {
    try {
      const updated = await api.cancelOrder(orderId, "Cancelled from chat UI");
      stopOrderStream(orderId);
      applyOrderUpdate(updated, false);
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "Could not cancel order.";
      setMessages((prev) => [
        ...prev,
        { id: makeId(), role: "assistant", content: message, timestamp: timeLabel() },
      ]);
    }
  }

  async function submitMessage(text: string) {
    const cleaned = text.trim();
    if (!cleaned || sending) return;

    if (!user) {
      setProfileOpen(true);
      return;
    }

    const userMsg: ChatMessage = {
      id: makeId(),
      role: "user",
      content: cleaned,
      timestamp: timeLabel(),
    };
    const assistantId = makeId();
    const assistantPlaceholder: ChatMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      timestamp: timeLabel(),
      tools: [],
      isStreaming: true,
    };

    setMessages((prev) => [...prev, userMsg, assistantPlaceholder]);
    setDraft("");
    setSending(true);

    const patchAssistant = (updater: (m: ChatMessage) => ChatMessage) => {
      setMessages((prev) => prev.map((m) => (m.id === assistantId ? updater(m) : m)));
    };

    try {
      await api.streamChat(cleaned, sessionId, (event, data) => {
        if (event === "tool_start") {
          const name = String(data.name ?? "tool");
          const item: ToolTraceItem = { id: `${name}-${Date.now()}`, name, status: "running" };
          patchAssistant((m) => ({ ...m, tools: [...(m.tools ?? []), item] }));
        } else if (event === "tool_end") {
          const name = String(data.name ?? "tool");
          const ok = Boolean(data.ok);
          const summary = typeof data.summary === "string" ? data.summary : undefined;
          patchAssistant((m) => {
            const tools = [...(m.tools ?? [])];
            const idx = [...tools].reverse().findIndex((t) => t.name === name && t.status === "running");
            if (idx !== -1) {
              const targetIdx = tools.length - 1 - idx;
              tools[targetIdx] = { ...tools[targetIdx], status: ok ? "ok" : "error", summary };
            }
            return { ...m, tools };
          });
        } else if (event === "cart_updated") {
          if (data.cart) {
            setCart(data.cart as CartData);
          } else {
            void refreshCart();
          }
        } else if (event === "preview" && data.preview) {
          patchAssistant((m) => ({ ...m, preview: data.preview as PreviewData }));
        } else if (event === "order" && data.order) {
          const order = data.order as OrderData;
          lastOrderStatusRef.current.set(order.id, order.status);
          patchAssistant((m) => ({ ...m, order }));
          startOrderStream(order);
        } else if (event === "token" && typeof data.text === "string") {
          patchAssistant((m) => ({ ...m, content: m.content + data.text }));
        } else if (event === "done") {
          if (typeof data.session_id === "string") {
            setSessionId(data.session_id);
          }
          if (data.read_only === true) {
            setIsReadOnly(true);
            void refreshRecommendations();
            void refreshPastSessions();
          }
          patchAssistant((m) => ({ ...m, isStreaming: false }));
        } else if (event === "error") {
          const msg =
            typeof data.message === "string" ? data.message : "Genie ran into an error.";
          patchAssistant((m) => ({
            ...m,
            isStreaming: false,
            error: msg,
            content: m.content || msg,
          }));
        }
      });
      patchAssistant((m) => ({ ...m, isStreaming: false }));
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "Could not reach Genie.";
      patchAssistant((m) => ({ ...m, isStreaming: false, error: msg, content: msg }));
    } finally {
      setSending(false);
    }
  }

  async function toggleVoiceInput() {
    setMicNote(null);
    if (!user) {
      setProfileOpen(true);
      return;
    }

    if (listening && recorderRef.current) {
      recorderRef.current.stop();
      return;
    }

    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setMicNote("Voice recording isn't supported in this browser.");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "";
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      chunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((track) => track.stop());
        setListening(false);
        recorderRef.current = null;
        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || "audio/webm" });
        if (blob.size === 0) return;

        setTranscribing(true);
        try {
          const res = await api.transcribeAudio(blob, "en-IN");
          if (res.text) {
            setDraft((prev) => (prev ? `${prev} ${res.text}` : res.text));
          } else {
            setMicNote("Didn't catch that. Try speaking again.");
          }
        } catch (err) {
          setMicNote(err instanceof ApiError ? err.message : "Could not transcribe audio.");
        } finally {
          setTranscribing(false);
        }
      };

      recorderRef.current = recorder;
      recorder.start();
      setListening(true);
    } catch {
      setListening(false);
      setMicNote("Please allow microphone access to use voice ordering.");
    }
  }

  async function toggleSpeakMessage(msgId: string, text: string) {
    if (speakingMsgId === msgId) {
      audioRef.current?.pause();
      audioRef.current = null;
      setSpeakingMsgId(null);
      return;
    }
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
    setSpeakingMsgId(msgId);
    try {
      const res = await api.speakText(text, "en-IN");
      const audio = new Audio(`data:audio/wav;base64,${res.audio_base64}`);
      audioRef.current = audio;
      audio.onended = () => {
        setSpeakingMsgId(null);
        audioRef.current = null;
      };
      audio.onerror = () => {
        setSpeakingMsgId(null);
        audioRef.current = null;
      };
      await audio.play();
    } catch {
      setSpeakingMsgId(null);
      setMicNote("Could not play voice reply right now.");
    }
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    void submitMessage(draft);
  }

  const displayName =
    user?.full_name?.trim() ||
    user?.email?.split("@")[0] ||
    "there";
  const cartCount = cart?.item_count ?? 0;
  const displayedMessages = viewingPast ? viewingPast.messages : messages;
  const hasActiveUnfinishedChat = messages.length > 0 && !isReadOnly;
  const canStartNewChat = !viewingPast && isReadOnly && messages.length > 0;
  const activeChatTitle =
    messages.find((m) => m.role === "user")?.content?.trim().slice(0, 42) || "Current chat";

  return (
    <div className="genie-canvas relative flex h-dvh w-full flex-col overflow-hidden text-[#37353b]">
      {/* Top floating bar */}
      <header className="relative z-10 flex w-full items-center justify-between px-4 pt-[max(0.9rem,env(safe-area-inset-top))] pb-3 sm:px-6 md:px-8 xl:px-10 xl:py-5">
        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={() => setHistoryOpen(true)}
            className="flex h-9 w-9 items-center justify-center rounded-full border border-white/80 bg-[#ebe7ed]/80 text-[#6d6770] shadow-xs backdrop-blur-md transition hover:bg-white lg:hidden"
            aria-label="Open chat history"
            title="Chat history"
          >
            <PanelLeft className="h-[17px] w-[17px]" strokeWidth={1.75} />
          </button>
          <div className="genie-squircle-sm flex h-9 w-9 items-center justify-center rounded-[11px] text-white md:h-10 md:w-10">
            <GenieMark className="h-5 w-5 md:h-[22px] md:w-[22px]" />
          </div>
          <span className="text-[16px] font-semibold tracking-tight text-[#2f2d33] md:text-[18px]">
            Twiggy Genie
          </span>
        </div>

        <div className="flex items-center gap-2 sm:gap-2.5">
          {canStartNewChat && (
            <button
              type="button"
              onClick={handleNewChat}
              className="flex items-center gap-1.5 rounded-full bg-white/65 px-3 py-1.5 text-xs font-medium text-[#5c5761] shadow-xs backdrop-blur-md transition hover:bg-white/90"
              aria-label="Start new chat"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">New chat</span>
            </button>
          )}

          {user && (
            <div
              className="flex items-center gap-1.5 rounded-full bg-white/65 px-3 py-1.5 text-xs font-medium text-[#4d4852] shadow-xs backdrop-blur-md"
              aria-label={`Signed in as ${displayName}`}
              title={user.email}
            >
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              <span className="max-w-[200px] truncate">{displayName}</span>
            </div>
          )}

          <button
            type="button"
            onClick={() => setCartOpen(true)}
            className="relative flex h-9 w-9 items-center justify-center rounded-full border border-white/80 bg-[#ebe7ed]/80 text-[#6d6770] shadow-xs backdrop-blur-md transition hover:bg-white lg:hidden"
            aria-label="Open cart bag"
            title="Open cart"
          >
            <ShoppingBag className="h-[17px] w-[17px]" strokeWidth={1.75} />
            {cartCount > 0 && (
              <span className="absolute -top-1 -right-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[#dc8970] px-1 text-[10px] font-bold text-white">
                {cartCount}
              </span>
            )}
          </button>

          {!user && (
            <button
              type="button"
              onClick={() => setProfileOpen(true)}
              className="rounded-full bg-[#2f2d33] px-4 py-1.5 text-xs font-semibold text-white shadow-xs transition hover:opacity-90"
            >
              Sign in
            </button>
          )}
        </div>
      </header>

      {/* Main area */}
      <main className="relative z-10 flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-4 sm:px-6 md:px-8">
        {loadingSession ? (
          <div
            className="mx-auto w-full max-w-2xl flex-1 space-y-4 py-6 lg:max-w-3xl xl:max-w-4xl"
            aria-busy="true"
            aria-label="Loading chat history"
          >
            <div className="flex justify-end">
              <div className="h-10 w-44 animate-pulse rounded-2xl rounded-br-md bg-black/10 sm:w-56" />
            </div>
            <div className="flex items-start gap-2.5">
              <div className="h-8 w-8 shrink-0 animate-pulse rounded-[10px] bg-black/10" />
              <div className="genie-card w-full max-w-[78%] space-y-2 rounded-2xl rounded-tl-md p-4">
                <div className="h-3.5 w-3/4 animate-pulse rounded-full bg-black/10" />
                <div className="h-3.5 w-full animate-pulse rounded-full bg-black/8" />
                <div className="h-3.5 w-1/2 animate-pulse rounded-full bg-black/8" />
              </div>
            </div>
            <div className="flex justify-end">
              <div className="h-10 w-36 animate-pulse rounded-2xl rounded-br-md bg-black/10 sm:w-48" />
            </div>
            <div className="flex items-start gap-2.5">
              <div className="h-8 w-8 shrink-0 animate-pulse rounded-[10px] bg-black/10" />
              <div className="genie-card w-full max-w-[72%] space-y-2 rounded-2xl rounded-tl-md p-4">
                <div className="h-3.5 w-2/3 animate-pulse rounded-full bg-black/10" />
                <div className="h-3.5 w-5/6 animate-pulse rounded-full bg-black/8" />
              </div>
            </div>
          </div>
        ) : displayedMessages.length === 0 ? (
          <div
            className={`mx-auto flex w-full max-w-xl flex-1 flex-col items-center gap-7 pb-4 md:max-w-2xl lg:gap-8 xl:max-w-3xl 2xl:max-w-4xl ${
              user ? "justify-start pt-6 sm:pt-8 lg:pt-10" : "justify-center pb-12"
            }`}
          >
            <div className="flex flex-col items-center text-center">
              <p className="genie-hero-greeting font-medium leading-tight tracking-tight text-[#a09aa1]">
                Hi, {displayName}
              </p>
              <h1 className="genie-hero-title mt-1 font-bold leading-tight tracking-[-0.025em] text-[#353339]">
                What are you craving today?
              </h1>
              <p className="mt-2.5 max-w-sm text-[13px] leading-relaxed text-[#8d878f] sm:max-w-md sm:text-[14px] xl:max-w-lg xl:text-[15px]">
                Tell us what you want to eat. We&apos;ll find it, check your diet
                and allergies, and get it to your door.
              </p>
            </div>

            {user && loadingRecs && !recs && (
              <div
                className="w-full space-y-3"
                aria-busy="true"
                aria-label="Loading recommendations"
              >
                <div className="flex items-center justify-between px-1">
                  <div className="h-3.5 w-44 animate-pulse rounded-full bg-black/10" />
                  <div className="h-3 w-32 animate-pulse rounded-full bg-black/8" />
                </div>
                <div className="grid w-full grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {[0, 1, 2, 3, 4, 5].map((idx) => (
                    <div
                      key={idx}
                      className="genie-card flex h-[126px] flex-col justify-between rounded-[20px] p-4"
                    >
                      <div className="space-y-2.5">
                        <div className="flex items-center justify-between">
                          <div className="h-4 w-20 animate-pulse rounded-full bg-black/8" />
                          <div className="h-4 w-10 animate-pulse rounded-full bg-black/10" />
                        </div>
                        <div className="h-4 w-3/4 animate-pulse rounded-full bg-black/10" />
                        <div className="h-3 w-1/2 animate-pulse rounded-full bg-black/8" />
                      </div>
                      <div className="flex items-center gap-2">
                        <div className="h-3 w-10 animate-pulse rounded-full bg-black/8" />
                        <div className="h-3 w-10 animate-pulse rounded-full bg-black/8" />
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {user && recs && recs.items.length > 0 && (
              <div className="w-full space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                  <p className="flex items-center gap-1.5 text-xs font-semibold text-[#4a464f]">
                    <Sparkles className="h-3.5 w-3.5 text-[#d85d38]" />
                    {recs.customer_type === "returning"
                      ? `Something new · ${recs.meal_label}`
                      : `${recs.meal_label} in ${user.city} · under ₹${user.default_budget}`}
                  </p>
                  <span className="text-[11px] text-[#8b858d]">
                    Safe for your diet &amp; allergies
                  </span>
                </div>

                <div className="grid w-full grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {recs.items.slice(0, 6).map((item) => (
                    <button
                      key={item.dish_id}
                      type="button"
                      onClick={() =>
                        void submitMessage(
                          `Order ${item.dish_name} from ${item.restaurant_name}.`,
                        )
                      }
                      className="genie-card group flex flex-col justify-between rounded-[20px] p-4 text-left transition duration-200 hover:-translate-y-0.5 hover:border-[#ee845f]/50"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-black/[0.04] px-2 py-0.5 text-[10.5px] font-medium text-[#5e5962]">
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${
                                item.veg_type === "veg"
                                  ? "bg-emerald-500"
                                  : item.veg_type === "egg"
                                    ? "bg-amber-500"
                                    : "bg-red-500"
                              }`}
                            />
                            {item.cuisine}
                          </span>
                          <span className="text-[13.5px] font-bold text-[#2f2d33]">
                            ₹{item.price_inr}
                          </span>
                        </div>

                        <p className="mt-2.5 line-clamp-1 text-[14.5px] font-semibold text-[#2f2d33] group-hover:text-[#c94e2a]">
                          {item.dish_name}
                        </p>
                        <p className="mt-0.5 truncate text-[12px] text-[#7c7680]">
                          {item.restaurant_name}
                        </p>
                      </div>

                      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-black/5 pt-2.5 text-[11px] font-medium text-[#6d6770]">
                        <span className="inline-flex items-center gap-0.5">
                          <Star className="h-3 w-3 fill-amber-400 text-amber-400" />
                          {item.rating.toFixed(1)}
                        </span>
                        <span className="inline-flex items-center gap-0.5">
                          <Clock className="h-3 w-3" />
                          {item.eta_minutes}m
                        </span>
                        {item.spice_level >= 3 && (
                          <span className="inline-flex items-center gap-0.5 rounded-full bg-orange-50 px-1.5 py-0.5 text-[10px] text-orange-700">
                            <Flame className="h-2.5 w-2.5" />
                            Spicy
                          </span>
                        )}
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="mx-auto w-full max-w-2xl flex-1 py-4 lg:max-w-3xl xl:max-w-4xl">
            <div className="space-y-4 pb-4">
              {(() => {
                const chatBoldTerms = collectBoldTerms(displayedMessages);
                return displayedMessages.map((msg) => (
                <div
                  key={msg.id}
                  className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
                >
                  {msg.role === "user" ? (
                    <div className="max-w-[85%] rounded-2xl rounded-br-md bg-[#37353b] px-4 py-2.5 text-[14px] leading-relaxed text-white shadow-sm sm:max-w-[78%] md:text-[15px]">
                      <p>{msg.content}</p>
                    </div>
                  ) : (
                    <div className="flex max-w-[92%] items-start gap-2.5 sm:max-w-[84%]">
                      <div className="genie-squircle-sm mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] text-white">
                        <GenieMark className="h-4 w-4" />
                      </div>
                      <div className="genie-card min-w-0 rounded-2xl rounded-tl-md px-4 py-3 text-[14px] leading-relaxed text-[#353339] md:text-[15px]">
                        {msg.tools && msg.tools.length > 0 && (
                          <ToolTraceToggle tools={msg.tools} />
                        )}

                        {msg.content ? (
                          renderMessageContent(msg.content, chatBoldTerms)
                        ) : msg.isStreaming ? (
                          <p className="flex items-center gap-1.5 text-xs text-[#8b858d]">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Thinking...
                          </p>
                        ) : null}

                        {msg.content && !msg.isStreaming && (
                          <button
                            type="button"
                            onClick={() =>
                              void toggleSpeakMessage(msg.id, stripMarkdownForSpeech(msg.content))
                            }
                            className="mt-2 inline-flex items-center gap-1 rounded-full bg-black/5 px-2.5 py-1 text-[11px] font-medium text-[#5e5962] transition hover:bg-black/10"
                            aria-label={speakingMsgId === msg.id ? "Stop audio" : "Read aloud"}
                          >
                            {speakingMsgId === msg.id ? (
                              <>
                                <Square className="h-2.5 w-2.5 fill-current" />
                                Stop
                              </>
                            ) : (
                              <>
                                <Volume2 className="h-3 w-3" />
                                Listen
                              </>
                            )}
                          </button>
                        )}

                        {msg.preview && (
                          <PreviewCard
                            preview={msg.preview}
                            disabled={sending}
                            onConfirm={(reply) => void submitMessage(reply)}
                            onEditCart={() => setCartOpen(true)}
                          />
                        )}

                        {msg.order && (
                          <OrderStatusCard
                            order={msg.order}
                            isLive={liveOrderIds.includes(msg.order.id)}
                            onRefresh={(id) => void handleRefreshOrder(id)}
                            onCancel={(id) => void handleCancelOrder(id)}
                          />
                        )}
                      </div>
                    </div>
                  )}
                </div>
                ));
              })()}
              <div ref={threadEndRef} />
            </div>
          </div>
        )}
      </main>

      {/* Bottom floating composer bar */}
      <footer className="relative z-10 px-4 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))] sm:px-6 md:px-8 md:pb-6">
        <div className="mx-auto flex w-full max-w-2xl items-center justify-center gap-2 sm:gap-2.5 lg:max-w-3xl xl:max-w-4xl">
          <button
            type="button"
            onClick={() => setProfileOpen(true)}
            className="genie-squircle-sm flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white transition hover:scale-[1.03] sm:h-12 sm:w-12"
            aria-label="Food preferences"
            title="Diet, allergens & budget"
          >
            <Settings className="h-[18px] w-[18px] sm:h-[19px] sm:w-[19px]" strokeWidth={1.75} />
          </button>

          {viewingPast ? (
            <div className="genie-composer flex h-12 flex-1 items-center justify-between gap-3 rounded-full px-4">
              <span className="truncate text-xs font-medium text-[#6d6770] sm:text-sm">
                Viewing past chat (read-only)
              </span>
              <button
                type="button"
                onClick={handleBackToCurrentChat}
                className="genie-send-btn shrink-0 rounded-full px-4 py-1.5 text-xs font-semibold text-white"
              >
                {messages.length > 0 ? "Back to current chat" : "Back"}
              </button>
            </div>
          ) : isReadOnly ? (
            <div className="genie-composer flex h-12 flex-1 items-center justify-between gap-3 rounded-full px-4">
              <span className="truncate text-xs font-medium text-[#6d6770] sm:text-sm">
                Order complete. Start a new chat for your next order.
              </span>
              <button
                type="button"
                onClick={() => void handleNewChat()}
                className="genie-send-btn shrink-0 rounded-full px-4 py-1.5 text-xs font-semibold text-white"
              >
                New chat
              </button>
            </div>
          ) : (
            <form
              onSubmit={handleFormSubmit}
              className="genie-composer flex h-11 flex-1 items-center gap-1.5 rounded-full pl-3.5 pr-1.5 sm:h-12 sm:gap-2 sm:pl-4 md:h-[52px]"
            >
              <button
                type="button"
                disabled={transcribing}
                onClick={() => void toggleVoiceInput()}
                className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition ${
                  listening
                    ? "animate-pulse bg-red-100 text-red-600"
                    : transcribing
                      ? "bg-black/5 text-[#5e5962]"
                      : "text-[#8b858d] hover:bg-black/5 hover:text-[#37353b]"
                }`}
                aria-label={
                  transcribing
                    ? "Transcribing voice"
                    : listening
                      ? "Stop recording"
                      : "Start voice input"
                }
                aria-pressed={listening}
                title={
                  transcribing
                    ? "Transcribing..."
                    : listening
                      ? "Recording… click to stop & transcribe"
                      : "Voice input (Sarvam AI)"
                }
              >
                {transcribing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : listening ? (
                  <MicOff className="h-4 w-4" strokeWidth={1.9} />
                ) : (
                  <Mic className="h-4 w-4" strokeWidth={1.9} />
                )}
              </button>

              <input
                type="text"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder={user ? "Ask Twiggy Genie anything..." : "Sign in to chat with Genie..."}
                className="min-w-0 flex-1 bg-transparent text-[13.5px] text-[#333137] placeholder-[#a09aa2] outline-none sm:text-[14px] md:text-[15px]"
              />

              <button
                type="submit"
                disabled={!draft.trim() || sending}
                className="genie-send-btn flex h-8 shrink-0 items-center gap-1 rounded-full px-3.5 text-[12.5px] font-semibold text-white transition sm:h-9 sm:px-4 sm:text-[13px] md:h-10 md:px-5"
              >
                <span>{sending ? "..." : "Send"}</span>
                <ArrowUpRight className="h-3.5 w-3.5" strokeWidth={2.2} />
              </button>
            </form>
          )}
        </div>
        {micNote && (
          <p className="mx-auto mt-1.5 max-w-md text-center text-[11.5px] text-[#7a6f75]">
            {micNote}
          </p>
        )}

        <button
          type="button"
          onClick={() => setHistoryOpen(true)}
          className="genie-card fixed left-6 bottom-6 z-20 hidden h-11 w-11 items-center justify-center rounded-full text-[#6f6973] transition hover:text-[#2f2d33] lg:flex xl:left-8"
          aria-label="Open chat history"
          title="Chat history"
        >
          <PanelLeft className="h-[18px] w-[18px]" strokeWidth={1.75} />
        </button>

        <button
          type="button"
          onClick={() => setCartOpen(true)}
          className="genie-card fixed right-6 bottom-6 z-20 hidden h-11 w-11 items-center justify-center rounded-full text-[#6f6973] transition hover:text-[#2f2d33] lg:flex xl:right-8"
          aria-label="Open cart bag"
          title="Open cart"
        >
          <ShoppingBag className="h-[18px] w-[18px]" strokeWidth={1.75} />
          {cartCount > 0 && (
            <span className="absolute -top-1 -right-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[#dc8970] px-1 text-[10px] font-bold text-white">
              {cartCount}
            </span>
          )}
        </button>
      </footer>

      <ProfileModal
        open={profileOpen}
        onClose={() => setProfileOpen(false)}
        user={user}
        onAuthChange={handleAuthChange}
      />
      <CartDrawer
        open={cartOpen}
        onClose={() => setCartOpen(false)}
        signedIn={Boolean(user)}
        cart={cart}
        onCartChange={setCart}
        onPreviewCreated={handlePreviewFromCart}
        onRequestSignIn={() => setProfileOpen(true)}
      />

      {historyOpen && (
        <div
          className="fixed inset-0 z-50 flex"
          role="dialog"
          aria-modal="true"
          aria-label="Chat history"
        >
          <aside className="relative flex h-full w-[88vw] max-w-xs flex-col rounded-r-3xl border-r border-black/8 bg-white/95 p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] text-[#333137] shadow-2xl backdrop-blur-md sm:p-6">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="genie-squircle-sm flex h-9 w-9 items-center justify-center rounded-xl text-white">
                  <PanelLeft className="h-4 w-4" />
                </div>
                <div>
                  <h2 className="text-base font-semibold leading-tight">Chat History</h2>
                  <p className="text-xs text-[#8b858d]">Read-only past chats</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setHistoryOpen(false)}
                className="flex h-8 w-8 items-center justify-center rounded-full bg-black/5 text-[#5e5962] transition hover:bg-black/10"
                aria-label="Close chat history"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {user && canStartNewChat && (
              <button
                type="button"
                onClick={() => {
                  setHistoryOpen(false);
                  void handleNewChat();
                }}
                className="genie-send-btn mt-4 flex w-full items-center justify-center gap-1.5 rounded-full py-2 text-xs font-semibold text-white transition"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                New chat
              </button>
            )}

            <div className="mt-4 flex-1 space-y-2 overflow-y-auto pr-1">
              {user && messages.length > 0 && (
                <button
                  type="button"
                  onClick={handleBackToCurrentChat}
                  className={`flex w-full items-center justify-between gap-2 rounded-2xl border px-3.5 py-2.5 text-left text-xs transition ${
                    !viewingPast
                      ? "border-[#ee845f]/50 bg-[#fff5f1]"
                      : "border-black/10 bg-white hover:bg-[#fff8f5]"
                  }`}
                >
                  <span className="truncate font-semibold text-[#2f2d33]">{activeChatTitle}</span>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      hasActiveUnfinishedChat
                        ? "bg-emerald-50 text-emerald-700"
                        : "bg-black/5 text-[#6d6770]"
                    }`}
                  >
                    {hasActiveUnfinishedChat ? "Current" : "Ordered"}
                  </span>
                </button>
              )}
              {!user ? (
                <div className="flex h-full flex-col items-center justify-center text-center">
                  <p className="text-sm font-medium text-[#3f3c43]">Sign in to see past chats</p>
                  <button
                    type="button"
                    onClick={() => {
                      setHistoryOpen(false);
                      setProfileOpen(true);
                    }}
                    className="genie-send-btn mt-3 rounded-full px-5 py-2 text-xs font-semibold text-white"
                  >
                    Sign in
                  </button>
                </div>
              ) : loadingHistory && pastSessions.length === 0 ? (
                <div className="space-y-2" aria-busy="true" aria-label="Loading past chats">
                  {[0, 1, 2, 3].map((idx) => (
                    <div
                      key={idx}
                      className="flex items-center justify-between gap-2 rounded-2xl border border-black/6 bg-white/70 px-3.5 py-3"
                    >
                      <div className="h-3 w-2/3 animate-pulse rounded-full bg-black/10" />
                      <div className="h-4 w-12 animate-pulse rounded-full bg-black/8" />
                    </div>
                  ))}
                </div>
              ) : pastSessions.length === 0 ? (
                <div className="flex h-full flex-col items-center justify-center text-center">
                  <p className="text-sm font-medium text-[#3f3c43]">No past chats yet</p>
                  <p className="mt-1 max-w-[220px] text-xs leading-relaxed text-[#8b858d]">
                    Finished orders and earlier chats show up here as read-only records.
                  </p>
                </div>
              ) : (
                pastSessions.map((s) => (
                  <div
                    key={s.session_id}
                    className="flex w-full items-center gap-1 rounded-2xl border border-black/8 bg-white/90 pl-3.5 pr-1.5 py-1.5 transition hover:bg-white"
                  >
                    <button
                      type="button"
                      onClick={() => void handleOpenPastSession(s.session_id)}
                      className="flex min-w-0 flex-1 items-center justify-between gap-2 py-1 text-left text-xs"
                    >
                      <span className="truncate font-medium text-[#2f2d33]">{s.title}</span>
                      <span className="shrink-0 rounded-full bg-black/5 px-2 py-0.5 text-[10px] text-[#6d6770]">
                        {s.order_placed ? "Ordered" : `${s.message_count} msgs`}
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={deletingSessionId === s.session_id}
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleDeletePastSession(s.session_id);
                      }}
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[#8b858d] transition hover:bg-red-50 hover:text-red-600 disabled:opacity-50"
                      aria-label={`Delete chat ${s.title}`}
                      title="Delete chat (order stays saved)"
                    >
                      {deletingSessionId === s.session_id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Trash2 className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </div>
                ))
              )}
            </div>
          </aside>
          <button
            type="button"
            onClick={() => setHistoryOpen(false)}
            className="flex-1 bg-black/15 backdrop-blur-[2px]"
            aria-label="Close chat history backdrop"
          />
        </div>
      )}
    </div>
  );
}
