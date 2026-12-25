import type {
  AuthResponse,
  CartData,
  ChatSessionDetail,
  ChatSessionSummary,
  DietType,
  OrderData,
  PreviewData,
  RecommendationsData,
  UserFavorites,
  UserProfile,
} from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";
const TOKEN_KEY = "twiggy_genie_token";

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_KEY);
    }
  } catch {
    // Ignore storage errors in restricted browsing modes.
  }
}

export class ApiError extends Error {
  status: number;
  code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null,
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const activeToken = token ?? getStoredToken();
  if (activeToken) {
    headers.set("Authorization", `Bearer ${activeToken}`);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (res.status === 204) {
    return undefined as T;
  }

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const message =
      (typeof data?.message === "string" && data.message) ||
      (typeof data?.detail === "string" && data.detail) ||
      "Something went wrong. Please try again.";
    throw new ApiError(message, res.status, data?.error);
  }
  return data as T;
}

export interface SignupInput {
  email: string;
  password: string;
  full_name?: string;
  address?: string;
  city: string;
  diet: DietType;
  allergens: string[];
  default_budget: number;
}

export interface ProfilePatchInput {
  full_name?: string | null;
  address?: string | null;
  city?: string;
  diet?: DietType;
  allergens?: string[];
  default_budget?: number;
}

export type StreamEventHandler = (event: string, data: Record<string, unknown>) => void;

async function consumeSseStream(res: Response, onEvent: StreamEventHandler): Promise<void> {
  if (!res.body) {
    throw new ApiError("Streaming response body is unavailable.", 500);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const block = buffer.slice(0, boundary).trim();
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");

      if (!block) continue;
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith(":")) continue; // SSE keepalive comment
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (dataLines.length > 0) {
        try {
          const parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
          onEvent(eventName, parsed);
        } catch {
          // Skip malformed SSE frame cleanly.
        }
      }
    }
  }
}

export const api = {
  signup(input: SignupInput): Promise<AuthResponse> {
    return request<AuthResponse>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(input),
    });
  },

  login(email: string, password: string): Promise<AuthResponse> {
    return request<AuthResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
  },

  logout(): Promise<void> {
    return request<void>("/api/auth/logout", { method: "POST" });
  },

  me(): Promise<UserProfile> {
    return request<UserProfile>("/api/auth/me");
  },

  getProfile(): Promise<UserProfile> {
    return request<UserProfile>("/api/profile");
  },

  updateProfile(patch: ProfilePatchInput): Promise<UserProfile> {
    return request<UserProfile>("/api/profile", {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
  },

  getCart(): Promise<CartData> {
    return request<CartData>("/api/cart");
  },

  addCartItem(dishId: string, quantity = 1): Promise<CartData> {
    return request<CartData>("/api/cart/items", {
      method: "POST",
      body: JSON.stringify({ dish_id: dishId, quantity }),
    });
  },

  updateCartItem(dishId: string, quantity: number): Promise<CartData> {
    return request<CartData>(`/api/cart/items/${encodeURIComponent(dishId)}`, {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
    });
  },

  removeCartItem(dishId: string): Promise<CartData> {
    return request<CartData>(`/api/cart/items/${encodeURIComponent(dishId)}`, {
      method: "DELETE",
    });
  },

  clearCart(): Promise<CartData> {
    return request<CartData>("/api/cart", { method: "DELETE" });
  },

  previewOrder(): Promise<PreviewData> {
    return request<PreviewData>("/api/orders/preview", { method: "POST" });
  },

  trackOrder(orderId: string): Promise<OrderData> {
    return request<OrderData>(`/api/orders/${encodeURIComponent(orderId)}`);
  },

  cancelOrder(orderId: string, reason?: string): Promise<OrderData> {
    return request<OrderData>(`/api/orders/${encodeURIComponent(orderId)}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason: reason ?? null }),
    });
  },

  resetChatSession(sessionId: string): Promise<void> {
    return request<void>(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
    });
  },

  archiveChatSession(sessionId: string): Promise<void> {
    return request<void>(`/api/chat/sessions/${encodeURIComponent(sessionId)}/archive`, {
      method: "POST",
    });
  },

  listChatSessions(): Promise<ChatSessionSummary[]> {
    return request<ChatSessionSummary[]>("/api/chat/sessions");
  },

  getChatSession(sessionId: string): Promise<ChatSessionDetail> {
    return request<ChatSessionDetail>(`/api/chat/sessions/${encodeURIComponent(sessionId)}`);
  },

  getFavorites(): Promise<UserFavorites> {
    return request<UserFavorites>("/api/profile/favorites");
  },

  getRecommendations(): Promise<RecommendationsData> {
    return request<RecommendationsData>("/api/profile/recommendations");
  },

  async transcribeAudio(
    blob: Blob,
    languageCode = "en-IN",
  ): Promise<{ text: string; language_code: string }> {
    const form = new FormData();
    form.append("file", blob, "recording.webm");
    form.append("language_code", languageCode);

    const headers: Record<string, string> = {};
    const token = getStoredToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }

    const res = await fetch(`${API_BASE}/api/voice/transcribe`, {
      method: "POST",
      headers,
      body: form,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg =
        (typeof data?.message === "string" && data.message) ||
        "Could not transcribe audio.";
      throw new ApiError(msg, res.status, data?.error);
    }
    return data as { text: string; language_code: string };
  },

  speakText(
    text: string,
    languageCode = "en-IN",
  ): Promise<{ audio_base64: string; format: string }> {
    return request<{ audio_base64: string; format: string }>("/api/voice/speak", {
      method: "POST",
      body: JSON.stringify({ text: text.slice(0, 500), language_code: languageCode }),
    });
  },

  async streamChat(
    message: string,
    sessionId: string | null,
    onEvent: StreamEventHandler,
    signal?: AbortSignal,
  ): Promise<void> {
    const token = getStoredToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }

    const res = await fetch(`${API_BASE}/api/chat/stream`, {
      method: "POST",
      headers,
      body: JSON.stringify({ message, session_id: sessionId }),
      signal,
    });

    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const msg =
        (typeof errData?.message === "string" && errData.message) ||
        `Chat request failed (${res.status}).`;
      throw new ApiError(msg, res.status, errData?.error);
    }

    await consumeSseStream(res, onEvent);
  },

  async streamOrder(
    orderId: string,
    onEvent: StreamEventHandler,
    signal?: AbortSignal,
  ): Promise<void> {
    const token = getStoredToken();
    const headers: Record<string, string> = {
      Accept: "text/event-stream",
    };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }

    const res = await fetch(
      `${API_BASE}/api/orders/${encodeURIComponent(orderId)}/events`,
      {
        method: "GET",
        headers,
        signal,
      },
    );

    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const msg =
        (typeof errData?.message === "string" && errData.message) ||
        `Order stream failed (${res.status}).`;
      throw new ApiError(msg, res.status, errData?.error);
    }

    await consumeSseStream(res, onEvent);
  },
};
