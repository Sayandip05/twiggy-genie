export type DietType = "veg" | "jain" | "eggetarian" | "nonveg";

export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export const CITIES = [
  "Bengaluru",
  "Mumbai",
  "Delhi",
  "Hyderabad",
  "Chennai",
  "Pune",
] as const;

export const ALLERGENS = [
  "dairy",
  "gluten",
  "soy",
  "peanut",
  "tree_nut",
  "egg",
  "shellfish",
] as const;

export const DIET_LABELS: Record<DietType, string> = {
  veg: "Veg",
  jain: "Jain",
  eggetarian: "Eggetarian",
  nonveg: "Non-veg",
};

export interface UserProfile {
  id: string;
  email: string;
  full_name: string | null;
  address: string | null;
  city: string;
  lat: number | null;
  lng: number | null;
  diet: DietType;
  allergens: string[];
  default_budget: number;
  is_eval_user?: boolean;
}

export interface AuthResponse {
  token: string;
  token_type: "bearer";
  expires_at: string;
  user: UserProfile;
}

export interface CartItem {
  dish_id: string;
  name: string;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
  prep_minutes: number;
}

export interface CartData {
  cart_id: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  restaurant_is_open: boolean | null;
  version: number;
  items: CartItem[];
  item_count: number;
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  eta_minutes: number | null;
  requires_extra_confirmation: boolean;
  default_budget_inr?: number;
  exceeds_budget?: boolean;
  budget_warning?: string | null;
}

export interface PreviewItem {
  dish_id: string;
  name: string;
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
}

export interface PreviewData {
  confirmation_id: string;
  cart_id: string;
  restaurant_id: string;
  restaurant_name: string;
  items: PreviewItem[];
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  eta_minutes: number;
  delivery_address: string;
  requires_extra_confirmation: boolean;
  extra_confirmation_reason?: string | null;
  default_budget_inr?: number;
  exceeds_budget?: boolean;
  budget_warning?: string | null;
  expires_at: string;
}

export interface OrderItemData {
  dish_id: string;
  dish_name: string;
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
}

export interface OrderEventData {
  status: OrderStatus;
  note: string | null;
  created_at: string;
}

export interface OrderData {
  id: string;
  restaurant_id: string;
  confirmation_id: string;
  status: OrderStatus;
  subtotal_inr: number;
  delivery_fee_inr: number;
  total_inr: number;
  eta_minutes: number;
  delivery_address: string;
  created_at: string;
  updated_at: string;
  items: OrderItemData[];
  events: OrderEventData[];
}

export interface ToolTraceItem {
  id: string;
  name: string;
  status: "running" | "ok" | "error";
  summary?: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  tools?: ToolTraceItem[];
  preview?: PreviewData;
  order?: OrderData;
  isStreaming?: boolean;
  error?: string;
}

export interface FavoriteDish {
  dish_id: string;
  dish_name: string;
  restaurant_id: string;
  restaurant_name: string;
  order_count: number;
}

export interface UserFavorites {
  top_restaurant_id: string | null;
  top_restaurant_name: string | null;
  dishes: FavoriteDish[];
}

export interface RecommendedDish {
  dish_id: string;
  dish_name: string;
  restaurant_id: string;
  restaurant_name: string;
  cuisine: string;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  price_inr: number;
  prep_minutes: number;
  eta_minutes: number;
  rating: number;
  reason: string;
}

export interface LastOrderItem {
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price_inr: number;
}

export interface LastOrderSummary {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  total_inr: number;
  status: OrderStatus;
  items: LastOrderItem[];
  can_reorder: boolean;
  reorder_blocked_reason?: string | null;
}

export interface QuickChip {
  label: string;
  prompt: string;
}

export interface RecommendationsData {
  customer_type: "new" | "returning";
  order_count: number;
  meal_slot: "breakfast" | "lunch" | "snack" | "dinner" | "late_night";
  meal_label: string;
  items: RecommendedDish[];
  favorites: FavoriteDish[];
  last_order: LastOrderSummary | null;
  quick_chips: QuickChip[];
}

export interface ChatSessionSummary {
  session_id: string;
  title: string;
  order_placed: boolean;
  read_only: boolean;
  message_count: number;
  created_at: number;
  updated_at: number;
}

export interface ChatSessionDetail {
  session_id: string;
  title: string;
  order_placed: boolean;
  read_only: boolean;
  messages: { role: "user" | "assistant"; content: string; timestamp: number }[];
}
