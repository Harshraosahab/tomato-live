import { createContext, useCallback, useMemo, useRef, useState } from 'react';
import { ESTIMATED_DELIVERY_FEE } from '../utils/constants';

export const CartContext = createContext(null);

function generateIdempotencyKey() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

export function CartProvider({ children }) {
  const [restaurant, setRestaurant] = useState(null);
  const [items, setItems] = useState([]);

  // Persist the idempotency key for the active checkout attempt so retries after
  // network timeouts reuse the exact same key instead of creating duplicates.
  const pendingAttemptRef = useRef({ fingerprint: null, key: null });

  const resetCheckoutKey = useCallback(() => {
    pendingAttemptRef.current = { fingerprint: null, key: null };
  }, []);

  const getOrCreateCheckoutKey = useCallback((fingerprint) => {
    if (
      pendingAttemptRef.current.fingerprint === fingerprint &&
      pendingAttemptRef.current.key
    ) {
      return pendingAttemptRef.current.key;
    }
    const newKey = generateIdempotencyKey();
    pendingAttemptRef.current = { fingerprint, key: newKey };
    return newKey;
  }, []);

  const clearCart = useCallback(() => {
    setRestaurant(null);
    setItems([]);
    resetCheckoutKey();
  }, [resetCheckoutKey]);

  const addItem = useCallback(
    (targetRestaurant, menuItem, quantity = 1) => {
      if (!menuItem?.is_available || quantity <= 0) return { ok: false };

      if (restaurant && restaurant.id !== targetRestaurant.id) {
        return {
          ok: false,
          reason: 'DIFFERENT_RESTAURANT',
          currentRestaurantName: restaurant.name,
        };
      }

      resetCheckoutKey();
      setRestaurant(targetRestaurant);
      setItems((prev) => {
        const idx = prev.findIndex((entry) => entry.menuItem.id === menuItem.id);
        if (idx >= 0) {
          const next = [...prev];
          next[idx] = {
            ...next[idx],
            quantity: next[idx].quantity + quantity,
          };
          return next;
        }
        return [...prev, { menuItem, quantity }];
      });
      return { ok: true };
    },
    [restaurant, resetCheckoutKey]
  );

  const updateQuantity = useCallback(
    (menuItemId, newQuantity) => {
      resetCheckoutKey();
      setItems((prev) => {
        if (newQuantity <= 0) {
          const filtered = prev.filter((entry) => entry.menuItem.id !== menuItemId);
          if (filtered.length === 0) {
            setRestaurant(null);
          }
          return filtered;
        }
        return prev.map((entry) =>
          entry.menuItem.id === menuItemId ? { ...entry, quantity: newQuantity } : entry
        );
      });
    },
    [resetCheckoutKey]
  );

  const removeItem = useCallback(
    (menuItemId) => {
      updateQuantity(menuItemId, 0);
    },
    [updateQuantity]
  );

  const totals = useMemo(() => {
    // Display-only estimate; backend remains authoritative for all monetary totals.
    const subtotalCents = items.reduce(
      (sum, entry) => sum + Math.round(Number(entry.menuItem.price) * 100) * entry.quantity,
      0
    );
    const deliveryCents = items.length > 0 ? Math.round(ESTIMATED_DELIVERY_FEE * 100) : 0;
    return {
      itemCount: items.reduce((sum, entry) => sum + entry.quantity, 0),
      estimatedSubtotal: subtotalCents / 100,
      estimatedDeliveryFee: deliveryCents / 100,
      estimatedTotal: (subtotalCents + deliveryCents) / 100,
    };
  }, [items]);

  return (
    <CartContext.Provider
      value={{
        restaurant,
        items,
        ...totals,
        addItem,
        updateQuantity,
        removeItem,
        clearCart,
        getOrCreateCheckoutKey,
        resetCheckoutKey,
      }}
    >
      {children}
    </CartContext.Provider>
  );
}
