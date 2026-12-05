// Client-side sorting shared by Daily sales, Items, Pricing calendar and 3-week history.
// Same rules as pricing.sort_rows in Python (used for the Excel report).
import { h } from "./dom.js";
import { icon } from "./icons.js";

export const SORT_KEYS = [
  { key: "name", label: "Name", asc: "A–Z", desc: "Z–A", short: { asc: "A–Z", desc: "Z–A" } },
  { key: "quantity", label: "Quantity", asc: "Fewest first", desc: "Most first", short: { asc: "Fewest", desc: "Most" } },
  { key: "price", label: "Price", asc: "Lowest first", desc: "Highest first", short: { asc: "Lowest", desc: "Highest" } },
  { key: "arrival", label: "Arrival date", asc: "Oldest first", desc: "Newest first", short: { asc: "Oldest", desc: "Newest" } },
];
export const DEFAULT_DIR = { name: "asc", quantity: "desc", price: "desc", arrival: "desc" };

const collator = new Intl.Collator(undefined, { sensitivity: "base", numeric: false });

function tie(a, b) {
  return collator.compare(a.name, b.name) || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0)
    || (a.item_id || 0) - (b.item_id || 0) || (a.batch_num || 0) - (b.batch_num || 0);
}

export function sortRows(rows, key = "name", dir) {
  if (!DEFAULT_DIR[key]) key = "name";
  if (dir !== "asc" && dir !== "desc") dir = DEFAULT_DIR[key];
  const sign = dir === "desc" ? -1 : 1;
  const out = rows.slice();
  if (key === "name") return out.sort((a, b) => sign * tie(a, b));
  if (key === "quantity") return out.sort((a, b) => sign * ((a.stock_left || 0) - (b.stock_left || 0)) || tie(a, b));
  if (key === "price") {
    return out.sort((a, b) => {
      const an = a.price === null || a.price === undefined;
      const bn = b.price === null || b.price === undefined;
      if (an !== bn) return an ? 1 : -1; // unpriced always last
      return sign * ((a.price || 0) - (b.price || 0)) || tie(a, b);
    });
  }
  return out.sort((a, b) => {
    const av = a.arrival_date || "";
    const bv = b.arrival_date || "";
    if (!av !== !bv) return av ? -1 : 1;
    return sign * (av < bv ? -1 : av > bv ? 1 : 0) || tie(a, b);
  });
}

function storageKey(page) {
  return `easyfit.sort.${page}`;
}

export function loadSort(page) {
  try {
    const raw = window.localStorage.getItem(storageKey(page));
    if (raw) {
      const v = JSON.parse(raw);
      if (DEFAULT_DIR[v.key] && (v.dir === "asc" || v.dir === "desc")) return v;
    }
  } catch (_) { /* storage unavailable: fall back to default */ }
  return { key: "name", dir: "asc" };
}

export function saveSort(page, state) {
  try {
    window.localStorage.setItem(storageKey(page), JSON.stringify(state));
  } catch (_) { /* ignore */ }
}

/**
 * Sort picker + direction toggle. `state` is mutated; `onChange()` re-renders.
 * Returns {el, setFromHeader(key)} so table headers can drive it too.
 */
export function sortControl(page, state, onChange) {
  const select = h("select", { class: "nb-input", id: `sort-${page}`, "aria-label": "Sort by" },
    SORT_KEYS.map((k) => h("option", { value: k.key, selected: k.key === state.key }, k.label)));
  const dirBtn = h("button", { type: "button", class: "nb-btn nb-btn-secondary sort-dir" });
  function paintDir() {
    const meta = SORT_KEYS.find((k) => k.key === state.key);
    dirBtn.replaceChildren(icon(state.dir === "asc" ? "up" : "down", 16), h("span", { class: "mono" }, meta.short[state.dir]));
    dirBtn.setAttribute("aria-label", `Sort direction: ${meta[state.dir]}`);
    select.value = state.key;
  }
  function commit() {
    saveSort(page, state);
    paintDir();
    onChange();
  }
  select.addEventListener("change", () => {
    state.key = select.value;
    state.dir = DEFAULT_DIR[state.key];
    commit();
  });
  dirBtn.addEventListener("click", () => {
    state.dir = state.dir === "asc" ? "desc" : "asc";
    commit();
  });
  paintDir();
  const el = h("div", { class: "sort-control" },
    h("label", { class: "nb-field" }, h("span", { class: "nb-label" }, "Sort by"), select), dirBtn);
  return {
    el,
    setFromHeader(key) {
      if (state.key === key) state.dir = state.dir === "asc" ? "desc" : "asc";
      else { state.key = key; state.dir = DEFAULT_DIR[key]; }
      commit();
    },
  };
}

/** Header cell content that sorts on click. */
export function sortHeader(label, key, state, control) {
  const active = state.key === key;
  return h("button", {
    type: "button", class: "th-sort", "data-active": active ? "true" : "false",
    "aria-label": `Sort by ${label}`, onclick: () => control.setFromHeader(key),
  }, label, active ? icon(state.dir === "asc" ? "up" : "down", 13) : null);
}
