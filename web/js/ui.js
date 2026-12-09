// Shared UI pieces: toasts, dialogs, row menus, tooltips and price chips.
import { h, clear } from "./dom.js";
import { icon } from "./icons.js";
import { peso } from "./format.js";

// ------------------------------------------------------------------ toasts

const TOAST_ICONS = { success: "check", info: "info", warning: "alertCircle", error: "alertCircle" };

export function toast(message, { tone = "success", action = null, timeout = 5200 } = {}) {
  const host = document.getElementById("toasts");
  const el = h("div", { class: ["toast", `is-${TOAST_ICONS[tone] ? tone : "info"}`], role: tone === "error" ? "alert" : "status" },
    icon(TOAST_ICONS[tone] || "info", 18),
    h("span", null, message));
  if (action) {
    el.append(h("button", {
      type: "button", class: "nb-btn nb-btn-link",
      onclick: () => { action.run(); dismiss(); },
    }, action.icon ? icon(action.icon, 16) : null, action.label));
  }
  el.append(h("button", { type: "button", class: "nb-btn nb-btn-ghost nb-btn-sm", "aria-label": "Dismiss", onclick: () => dismiss() }, icon("x", 16)));
  host.append(el);
  let timer = setTimeout(dismiss, tone === "error" ? timeout * 2 : timeout);
  el.addEventListener("mouseenter", () => clearTimeout(timer));
  el.addEventListener("mouseleave", () => { timer = setTimeout(dismiss, 2500); });
  function dismiss() {
    clearTimeout(timer);
    if (!el.isConnected) return;
    el.classList.add("leaving");
    setTimeout(() => el.remove(), 160);
  }
  return dismiss;
}

export function showError(result) {
  toast(result && result.error ? result.error : "Something went wrong.", { tone: "error" });
}

// ------------------------------------------------------------------ dialogs

/**
 * Open a modal dialog. `build(close)` returns {body, foot} nodes.
 * Resolves with whatever is passed to close(value) (undefined on Esc).
 */
export function openDialog({ title, danger = false, wide = false, build }) {
  return new Promise((resolve) => {
    const dlg = h("dialog", { class: ["nb-dialog", wide && "wide"], "aria-label": title });
    let result;
    const close = (value) => { result = value; dlg.close(); };
    const { body, foot, focus } = build(close);
    dlg.append(
      h("div", { class: ["dialog-head", danger && "danger"] },
        h("h3", null, title),
        h("button", { type: "button", class: "nb-btn nb-btn-ghost nb-btn-sm", "aria-label": "Close", onclick: () => close(undefined) }, icon("x", 18))),
      h("div", { class: "dialog-body" }, body),
      foot ? h("div", { class: "dialog-foot" }, foot) : null);
    dlg.addEventListener("close", () => { dlg.remove(); resolve(result); });
    document.body.append(dlg);
    dlg.showModal();
    if (focus) focus.focus();
  });
}

export function confirmDialog({ title, message, details = null, confirmText = "OK", danger = false, cancelText = "Cancel" }) {
  return openDialog({
    title, danger,
    build(close) {
      const ok = h("button", { type: "button", class: ["nb-btn", danger ? "nb-btn-danger" : ""], onclick: () => close(true) }, confirmText);
      return {
        body: [h("p", null, message), details],
        foot: [h("button", { type: "button", class: "nb-btn nb-btn-secondary", onclick: () => close(false) }, cancelText), ok],
        focus: ok,
      };
    },
  }).then(Boolean);
}

export function promptDialog({ title, label, value = "", confirmText = "Save", validate }) {
  return openDialog({
    title,
    build(close) {
      const input = h("input", { class: "nb-input", type: "text", value, maxlength: 60, autocomplete: "off" });
      const err = h("span", { class: "nb-hint nb-hint-error", hidden: true });
      const submit = async () => {
        const message = validate ? await validate(input.value) : null;
        if (message) { err.textContent = message; err.hidden = false; input.setAttribute("aria-invalid", "true"); input.focus(); return; }
        close(input.value);
      };
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } });
      setTimeout(() => input.select(), 0);
      return {
        body: h("label", { class: "nb-field" }, h("span", { class: "nb-label" }, label), input, err),
        foot: [h("button", { type: "button", class: "nb-btn nb-btn-secondary", onclick: () => close(undefined) }, "Cancel"),
          h("button", { type: "button", class: "nb-btn", onclick: submit }, confirmText)],
        focus: input,
      };
    },
  });
}

// ------------------------------------------------------------------ row menus

let openMenu = null;

export function closeMenu() {
  if (!openMenu) return;
  const { el, button } = openMenu;
  openMenu = null;
  el.remove();
  button.setAttribute("aria-expanded", "false");
}

/** items: [{label, icon, danger, run}] or "sep" */
export function menuButton(label, items) {
  const button = h("button", {
    type: "button", class: "nb-btn nb-btn-ghost nb-btn-sm row-menu-btn",
    "aria-haspopup": "menu", "aria-expanded": "false", "aria-label": label,
  }, icon("more", 18));
  button.addEventListener("click", (e) => {
    e.stopPropagation();
    if (openMenu && openMenu.button === button) return closeMenu();
    closeMenu();
    const el = h("div", { class: "menu", role: "menu" },
      items.filter(Boolean).map((it) => it === "sep" ? h("hr") : h("button", {
        type: "button", role: "menuitem", class: it.danger ? "danger" : "",
        onclick: () => { closeMenu(); it.run(); },
      }, icon(it.icon, 16), it.label)));
    document.body.append(el);
    const r = button.getBoundingClientRect();
    const mw = el.offsetWidth;
    const mh = el.offsetHeight;
    const top = r.bottom + 6 + mh > window.innerHeight ? r.top - mh - 6 : r.bottom + 6;
    el.style.setProperty("left", `${Math.max(8, r.right - mw)}px`);
    el.style.setProperty("top", `${Math.max(8, top)}px`);
    button.setAttribute("aria-expanded", "true");
    openMenu = { el, button, openedAt: performance.now() };
    const first = el.querySelector("button");
    if (first) first.focus();
    el.addEventListener("keydown", (ev) => {
      const buttons = Array.from(el.querySelectorAll("button"));
      const i = buttons.indexOf(document.activeElement);
      if (ev.key === "ArrowDown") { ev.preventDefault(); buttons[(i + 1) % buttons.length].focus(); }
      if (ev.key === "ArrowUp") { ev.preventDefault(); buttons[(i - 1 + buttons.length) % buttons.length].focus(); }
      if (ev.key === "Escape") { ev.preventDefault(); closeMenu(); button.focus(); }
      if (ev.key === "Tab") closeMenu();
    });
  });
  return button;
}

document.addEventListener("click", (e) => {
  if (openMenu && !openMenu.el.contains(e.target)) closeMenu();
});
window.addEventListener("resize", closeMenu);
document.addEventListener("scroll", () => {
  // ignore the scroll that brings a just-clicked button into view
  if (openMenu && performance.now() - openMenu.openedAt > 300) closeMenu();
}, true);

// ------------------------------------------------------------------ tooltip

let tipTarget = null;

export function showTip(target, lines, x, y) {
  const tip = document.getElementById("tooltip");
  clear(tip);
  lines.filter(Boolean).forEach((line, i) => tip.append(i === 0 ? h("strong", null, line) : h("div", null, line)));
  tipTarget = target;
  tip.classList.add("show");
  const rect = target.getBoundingClientRect ? target.getBoundingClientRect() : null;
  const px = x ?? (rect ? rect.left + rect.width / 2 : 0);
  const py = y ?? (rect ? rect.top : 0);
  const w = tip.offsetWidth;
  const th = tip.offsetHeight;
  let left = px - w / 2;
  left = Math.min(Math.max(8, left), window.innerWidth - w - 8);
  let top = py - th - 10;
  if (top < 8) top = (rect ? rect.bottom : py) + 10;
  tip.style.setProperty("left", `${left}px`);
  tip.style.setProperty("top", `${top}px`);
}

export function hideTip(target) {
  if (target && tipTarget !== target) return;
  tipTarget = null;
  document.getElementById("tooltip").classList.remove("show");
}

/** Attach hover/focus tooltip to an element; `lines()` is evaluated lazily. */
export function withTip(el, lines) {
  el.addEventListener("mouseenter", () => showTip(el, lines()));
  el.addEventListener("mouseleave", () => hideTip(el));
  el.addEventListener("focus", () => showTip(el, lines()));
  el.addEventListener("blur", () => hideTip(el));
  return el;
}

// ------------------------------------------------------------------ price display

/** "₱350" or, when it dropped, struck old price + red new price. */
export function priceChip(price, oldPrice = null) {
  if (price === null || price === undefined) return h("span", { class: "muted" }, "—");
  if (oldPrice !== null && oldPrice !== undefined && oldPrice > price) {
    return h("span", { class: "price" },
      h("s", { class: "old-price", "aria-label": `was ${peso(oldPrice)}` }, peso(oldPrice)),
      h("span", { class: "markdown", "aria-label": `now ${peso(price)}` }, peso(price)));
  }
  return h("span", { class: "price" }, peso(price));
}

// ------------------------------------------------------------------ page furniture

/** Page title, muted subtitle and right-hand controls. */
export function pageHead(title, subtitle, ...actions) {
  const controls = actions.flat(Infinity).filter(Boolean);
  return h("div", { class: "page-head" },
    h("div", { class: "page-head-titles" },
      h("h1", null, title),
      subtitle ? h("p", { class: "subtitle" }, subtitle) : null),
    controls.length ? h("div", { class: "page-head-actions" }, controls) : null);
}

/** One stat in a stat row: label, big value, small line under it. tone: "red" (markdowns) or "blue" (today). */
export function statCard(label, value, sub, tone = "") {
  return h("div", { class: ["nb-stat", tone && `is-${tone}`] },
    h("span", { class: "nb-stat-label" }, label),
    h("span", { class: "nb-stat-value" }, value),
    sub ? h("span", { class: "nb-stat-sub" }, sub) : null);
}

/** Stat cards joined into one row with dividers. */
export function statRow(...cards) {
  return h("div", { class: "nb-stats" }, cards);
}

/** [‹][date][›] joined into one control. */
export function dateGroup(prevButton, input, nextButton) {
  return h("div", { class: "date-group" }, prevButton, input, nextButton);
}

/** Blue stock bar: share of the batch still in stock. */
export function stockMeter(left, total, small = false) {
  const share = total > 0 ? Math.max(0, Math.min(1, left / total)) : 0;
  const fill = h("span", { style: { width: `${Math.round(share * 100)}%` } });
  return h("span", { class: ["nb-meter", small && "nb-meter-sm"], role: "img", "aria-label": `${left} of ${total} pieces left` }, fill);
}

export function kbd(text, decorative = false) {
  return h("kbd", { class: "nb-kbd", "aria-hidden": decorative ? "true" : null }, text);
}

/** Status pill for a row: marked down (red), new arrival (blue), or a quiet word. */
export function statusBadge(status) {
  if (status === "Marked down") return h("span", { class: "nb-badge nb-badge-dot nb-tone-red" }, "Marked down");
  if (status === "New arrival") return h("span", { class: "nb-badge nb-badge-dot nb-tone-blue" }, "New arrival");
  if (status) return h("span", { class: "nb-badge nb-tone-blue" }, status);
  return h("span", { class: "steady" }, "Steady");
}

export function emptyState({ title, text, actionLabel, onAction, iconName = "package" }) {
  return h("div", { class: "empty nb-card" },
    h("div", { class: "nb-card-body stack" },
      h("span", { class: "empty-icon" }, icon(iconName, 24)),
      h("div", { class: "empty-title" }, title),
      h("p", null, text),
      actionLabel ? h("button", { type: "button", class: "nb-btn", onclick: onAction }, actionLabel, icon("arrowRight", 18)) : null));
}

export function field(label, control, hint) {
  return h("label", { class: "nb-field" }, h("span", { class: "nb-label" }, label), control, hint || null);
}
