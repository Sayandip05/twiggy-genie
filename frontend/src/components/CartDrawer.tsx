import { ShoppingBag, X } from "lucide-react";

interface CartDrawerProps {
  open: boolean;
  onClose: () => void;
}

/** Live cart panel shell (plugs directly into Phase 3 cart & orders API). */
export function CartDrawer({ open, onClose }: CartDrawerProps) {
  if (!open) return null;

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
              <p className="text-xs text-[#8b858d]">0 items</p>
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

        <div className="flex flex-1 flex-col items-center justify-center text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-black/5 text-[#8b858d]">
            <ShoppingBag className="h-5 w-5" />
          </div>
          <p className="text-sm font-medium text-[#3f3c43]">Your cart is empty</p>
          <p className="mt-1 max-w-[240px] text-xs leading-relaxed text-[#8b858d]">
            Live cart updates, server-side pricing, and preview confirmation connect in Phase 3.
          </p>
        </div>
      </aside>
    </div>
  );
}
