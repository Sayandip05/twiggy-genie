import type { AuthResponse, DietType, UserProfile } from "../types";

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
};
