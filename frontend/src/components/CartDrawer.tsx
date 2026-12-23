import { useState } from "react";
import { AlertTriangle, Minus, Plus, ShoppingBag, Trash2, X } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { CartData, PreviewData } from "../types";

interface CartDrawerProps {
  open: boolean;
  onClose: () => void;
  signedIn: boolean;
  cart: CartData | null;
  onCartChange: (cart: CartData) => void;
  onPreviewCreated: (preview: PreviewData) => void;
  onRequestSignIn: () => void;
}

export function CartDrawer({
  open,
  onClose,
  signedIn,
  cart,
  onCartChange,
  onPreviewCreated,
  onRequestSignIn,
}: CartDrawerProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  const items = cart?.items ?? [];

  async function mutate(fn: () => Promise<CartData>) {
    setBusy(true);
    setError(null);
    try {
      const updated = await fn();
      onCartChange(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update cart.");
    } finally {
      setBusy(false);
    }
  }

  async function handlePreview() {
    setBusy(true);
    setError(null);
    try {
      const preview = await api.previewOrder();
      onPreviewCreated(preview);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not preview order.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-40 flex" role="dialog" aria-modal="true" aria-label="Live cart">
      <button
        type="button"
        onClick={onClose}
        className="flex-1 bg-black/15 backdrop-blur-[2px]"
        aria-label="Close cart panel"
      />
      <aside className="genie-card relative flex h-full w-[92vw] max-w-sm flex-col rounded-l-3xl p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] text-[#333137] sm:p-6 md:max-w-md">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="genie-squircle-sm flex h-9 w-9 items-center justify-center rounded-xl text-white">
              <ShoppingBag className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-base font-semibold leading-tight">Your Cart</h2>
              <p className="text-xs text-[#8b858d]">
                {cart?.restaurant_name
                  ? `${cart.restaurant_name} · ${cart.item_count} item(s)`
                  : `${cart?.item_count ?? 0} items`}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-8 w-8 items-center justify-center rounded-full bg-black/5 text-[#5e5962] transition hover:bg-black/10"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {!signedIn ? (
          <div className="flex flex-1 flex-col items-center justify-center text-center">
            <p className="text-sm font-medium text-[#3f3c43]">Sign in to view your cart</p>
            <button
              type="button"
              onClick={() => {
                onClose();
                onRequestSignIn();
              }}
              className="genie-send-btn mt-4 rounded-full px-5 py-2 text-xs font-semibold text-white"
            >
              Sign in
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="flex flex-1 flex-col items-center justify-center text-center">
            <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-black/5 text-[#8b858d]">
              <ShoppingBag className="h-5 w-5" />
            </div>
            <p className="text-sm font-medium text-[#3f3c43]">Your cart is empty</p>
            <p className="mt-1 max-w-[240px] text-xs leading-relaxed text-[#8b858d]">
              Add dishes through chat and your total and delivery time will show up here.
            </p>
          </div>
        ) : (
          <>
            <div className="mt-4 flex-1 space-y-2.5 overflow-y-auto pr-1">
              {items.map((item) => (
                <div
                  key={item.dish_id}
                  className="rounded-2xl border border-black/5 bg-white/75 p-3 shadow-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-[#2f2d33]">{item.name}</p>
                      <p className="text-xs text-[#8b858d]">
                        ₹{item.unit_price_inr} each · {item.prep_minutes}m prep
                      </p>
                    </div>
                    <p className="shrink-0 text-sm font-semibold text-[#2f2d33]">
                      ₹{item.line_total_inr}
                    </p>
                  </div>

                  <div className="mt-2.5 flex items-center justify-between">
                    <div className="flex items-center gap-1.5 rounded-full bg-black/5 p-0.5">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => mutate(() => api.updateCartItem(item.dish_id, item.quantity - 1))}
                        className="flex h-6 w-6 items-center justify-center rounded-full bg-white text-[#4a464f] shadow-xs transition hover:bg-black/5 disabled:opacity-50"
                        aria-label={`Decrease quantity of ${item.name}`}
                      >
                        <Minus className="h-3 w-3" />
                      </button>
                      <span className="min-w-5 text-center text-xs font-semibold">
                        {item.quantity}
                      </span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => mutate(() => api.updateCartItem(item.dish_id, item.quantity + 1))}
                        className="flex h-6 w-6 items-center justify-center rounded-full bg-white text-[#4a464f] shadow-xs transition hover:bg-black/5 disabled:opacity-50"
                        aria-label={`Increase quantity of ${item.name}`}
                      >
                        <Plus className="h-3 w-3" />
                      </button>
                    </div>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => mutate(() => api.removeCartItem(item.dish_id))}
                      className="flex h-7 w-7 items-center justify-center rounded-full text-[#9a949d] transition hover:bg-red-50 hover:text-red-600 disabled:opacity-50"
                      aria-label={`Remove ${item.name}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>

            <div className="mt-4 space-y-2 border-t border-black/10 pt-4 text-sm">
              <div className="flex justify-between text-[#6b6570]">
                <span>Subtotal</span>
                <span>₹{cart?.subtotal_inr ?? 0}</span>
              </div>
              <div className="flex justify-between text-[#6b6570]">
                <span>Delivery</span>
                <span>
                  {(cart?.delivery_fee_inr ?? 0) === 0 ? "FREE" : `₹${cart?.delivery_fee_inr}`}
                </span>
              </div>
              <div className="flex justify-between text-base font-semibold text-[#2d2b30]">
                <span>Total</span>
                <span>₹{cart?.total_inr ?? 0}</span>
              </div>
              {cart?.eta_minutes != null && (
                <p className="text-xs text-[#8b858d]">Estimated delivery: ~{cart.eta_minutes} mins</p>
              )}

              {cart?.exceeds_budget && (
                <div className="flex items-start gap-2 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>
                    {cart.budget_warning ||
                      `This total is above your ₹${cart.default_budget_inr} budget.`}
                  </span>
                </div>
              )}

              {cart?.requires_extra_confirmation && (
                <div className="flex items-start gap-2 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>Orders above ₹2,000 require a second explicit confirmation.</span>
                </div>
              )}

              {error && (
                <p className="rounded-xl bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>
              )}

              <div className="flex gap-2 pt-1">
                <button
                  type="button"
                  disabled={busy}
                  onClick={handlePreview}
                  className="genie-send-btn flex-1 rounded-full py-2.5 text-sm font-semibold text-white transition disabled:opacity-50"
                >
                  {busy ? "Please wait..." : "Preview order"}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => mutate(() => api.clearCart())}
                  className="rounded-full bg-black/5 px-4 py-2.5 text-xs font-medium text-[#5c5761] transition hover:bg-black/10 disabled:opacity-50"
                >
                  Clear
                </button>
              </div>
            </div>
          </>
        )}
      </aside>
    </div>
  );
}
