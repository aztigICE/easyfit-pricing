// Live preview of the next-day decision while typing on Daily sales.
// Mirrors pricing.decide_next in pricing.py exactly, using integer maths only.
// The saved result always comes from the Python engine.

export const REASONS = {
  HOLD: "Hold",
  GAP: "Suggested ₱25+ below",
  STALE: "3 days at this price",
  LAST: "Last drop to ₱10",
  FLOOR: "At floor",
  SOLD_OUT: "Sold out",
};

export function decideNext(price, daysAtPrice, arrivalPrice, inventory, soldToDate) {
  if (soldToDate >= inventory) return { price: null, reason: REASONS.SOLD_OUT };
  if (price > 25) {
    if ((price - 25) * inventory >= arrivalPrice * (inventory - soldToDate)) return { price: price - 25, reason: REASONS.GAP };
    if (daysAtPrice >= 3) return { price: price - 25, reason: REASONS.STALE };
    return { price, reason: REASONS.HOLD };
  }
  if (price === 25) {
    if (daysAtPrice >= 2) return { price: 10, reason: REASONS.LAST };
    return { price, reason: REASONS.HOLD };
  }
  return { price, reason: REASONS.FLOOR };
}

/** arrival × (1 − sold / inventory), rounded half-up to 2 decimals. */
export function suggestedPrice(arrivalPrice, inventory, soldToDate) {
  const n = arrivalPrice * (inventory - soldToDate) * 200; // 2 × cents × inventory
  return Math.floor((n + inventory) / (2 * inventory)) / 100;
}
