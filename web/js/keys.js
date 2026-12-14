// Keyboard shortcut modifier: ⌘ Command on a Mac, Ctrl everywhere else.
export const IS_MAC = /Mac/.test(navigator.platform || navigator.userAgent);

// "⌘" or "Ctrl", for help text.
export const MOD_NAME = IS_MAC ? "⌘" : "Ctrl";

// Compact badge for the sidebar: "⌘1" on a Mac, "^1" elsewhere.
export const modBadge = (key) => (IS_MAC ? `⌘${key}` : `^${key}`);

// Tooltip wording: "⌘1" on a Mac, "Ctrl+1" elsewhere.
export const modLabel = (key) => (IS_MAC ? `⌘${key}` : `Ctrl+${key}`);

// aria-keyshortcuts value: "Meta+1" on a Mac, "Control+1" elsewhere.
export const modAria = (key) => `${IS_MAC ? "Meta" : "Control"}+${key}`;

// True when only the platform's shortcut modifier is held (no Alt, no other modifier).
export function isModShortcut(e) {
  if (e.altKey) return false;
  return IS_MAC ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
}
