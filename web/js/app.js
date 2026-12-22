// App shell: navigation, keyboard shortcuts, startup warnings, midnight rollover, backups.
import { h, clear } from "./dom.js";
import { icon } from "./icons.js";
import { call, isDesktop, downloadBase64, readFileBase64 } from "./api.js";
import { toast, showError, openDialog, confirmDialog, emptyState, closeMenu, hideTip, pageHead, kbd } from "./ui.js";
import { isModShortcut, modAria, modBadge, modLabel } from "./keys.js";
import * as daily from "./pages/daily.js";
import * as items from "./pages/items.js";
import * as calendar from "./pages/calendar.js";
import * as performance from "./pages/performance.js";
import * as history from "./pages/history.js";
import * as report from "./pages/report.js";
import * as inventory from "./pages/inventory.js";
import * as help from "./pages/help.js";

const PAGES = [
  { id: "daily", title: "Daily sales", icon: "dollar", group: "Daily", mod: daily, needsItems: false },
  { id: "items", title: "Items", icon: "shirt", group: "Daily", mod: items, needsItems: false },
  { id: "calendar", title: "Pricing calendar", icon: "calendar", group: "Reports", mod: calendar, needsItems: true },
  { id: "performance", title: "Performance", icon: "chart", group: "Reports", mod: performance, needsItems: true },
  { id: "history", title: "3-week history", icon: "history", group: "Reports", mod: history, needsItems: true },
  { id: "report", title: "Excel report", icon: "sheet", group: "Reports", mod: report, needsItems: false },
  { id: "help", title: "How pricing works", icon: "help", group: "bottom", mod: help, needsItems: false },
  // Last, so the shortcuts of the pages above keep their numbers. The sidebar shows it under Reports.
  { id: "inventory", title: "Inventory & sales", icon: "package", group: "Reports", mod: inventory, needsItems: false },
];

const ctx = {
  today: null,
  priceDate: null,
  mode: isDesktop() ? "desktop" : "serve",
  hasItems: false,
  current: null,
  go,
  setHasItems(v) { ctx.hasItems = v; },
  rerender() { if (ctx.current) go(ctx.current.id, { force: true }); },
};

const main = document.getElementById("main");
const navLinks = new Map();

function buildNav() {
  document.getElementById("brand-icon").append(icon("tag", 18));
  const nav = document.getElementById("nav");
  const groups = {};
  PAGES.forEach((p, i) => {
    const link = h("button", {
      type: "button", class: "nav-link", "data-page": p.id,
      title: `${p.title} (${modLabel(i + 1)})`, onclick: () => go(p.id),
    }, icon(p.icon, 18), h("span", null, p.title), kbd(modBadge(i + 1), true));
    link.setAttribute("aria-keyshortcuts", modAria(i + 1));
    navLinks.set(p.id, link);
    if (p.group === "bottom") {
      document.getElementById("nav-bottom").append(link);
      return;
    }
    if (!groups[p.group]) {
      groups[p.group] = h("div", { class: "nav-group" }, h("div", { class: "nav-heading label" }, p.group));
      nav.append(groups[p.group]);
    }
    groups[p.group].append(link);
  });
  const tools = document.getElementById("sidebar-tools");
  tools.append(
    h("button", { type: "button", class: "nav-link", title: "Save a copy of all your data", onclick: exportBackup },
      icon("exportDown", 18), h("span", null, "Export backup")),
    h("button", { type: "button", class: "nav-link", title: "Replace all data with a backup file", onclick: restoreBackup },
      icon("importUp", 18), h("span", null, "Restore backup")));
}

async function go(id, { force = false } = {}) {
  const page = PAGES.find((p) => p.id === id) || PAGES[0];
  if (!force && ctx.current && ctx.current.id === page.id) return;
  closeMenu();
  hideTip();
  if (ctx.current && ctx.current.mod.unmount) ctx.current.mod.unmount();
  ctx.current = page;
  for (const [pid, link] of navLinks) {
    if (pid === page.id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = `${page.title} · EasyFit Pricing`;
  try { window.localStorage.setItem("easyfit.page", page.id); } catch (_) { /* ignore */ }
  clear(main);
  main.scrollTop = 0;
  const container = h("div", { class: "page" });
  main.append(container);
  if (page.needsItems && !ctx.hasItems) {
    container.append(pageHead(page.title, "Nothing to show until the first arrival is added."), noItems());
    return;
  }
  await page.mod.mount(container, ctx);
}

function noItems() {
  return emptyState({
    title: "Nothing to price yet",
    text: "EasyFit Pricing starts empty. Add your first arrival on the Items page — item name, inventory, arrival date and arrival price — and every price from then on is worked out for you.",
    actionLabel: "Go to Items",
    onAction: () => go("items"),
  });
}
ctx.noItems = noItems;

// ------------------------------------------------------------------ backups

async function exportBackup() {
  if (ctx.mode === "desktop") {
    const r = await call("export_backup");
    if (r.cancelled) return;
    if (r.error) return showError(r);
    toast(`Backup saved: ${r.filename}`, { action: { label: "Open folder", icon: "folder", run: () => call("open_export_folder") } });
  } else {
    const r = await call("download_backup");
    if (r.error) return showError(r);
    downloadBase64(r.filename, r.data, "application/octet-stream");
    toast(`Backup downloaded: ${r.filename}`);
  }
}

async function restoreBackup() {
  const ok = await confirmDialog({
    title: "Restore a backup?",
    message: "All current items and sales will be replaced by the backup you choose. A safety copy of your current data is saved first, so this can be undone by restoring that copy.",
    confirmText: "Choose backup…",
    danger: true,
  });
  if (!ok) return;
  let r;
  if (ctx.mode === "desktop") {
    r = await call("restore_backup");
  } else {
    const input = document.getElementById("restore-file");
    input.value = "";
    const file = await new Promise((resolve) => {
      input.onchange = () => resolve(input.files[0] || null);
      input.click();
    });
    if (!file) return;
    r = await call("restore_backup_data", await readFileBase64(file));
  }
  if (r.cancelled) return;
  if (r.error) return showError(r);
  toast("Backup restored. Reloading…");
  setTimeout(() => window.location.reload(), 700);
}

// ------------------------------------------------------------------ keyboard

document.addEventListener("keydown", (e) => {
  if (!isModShortcut(e)) return;
  if (document.querySelector("dialog[open]")) {
    if (e.key.toLowerCase() === "s") e.preventDefault();
    return;
  }
  const n = Number(e.key);
  if (n >= 1 && n <= PAGES.length) {
    e.preventDefault();
    go(PAGES[n - 1].id);
  } else if (e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (ctx.current && ctx.current.mod.save) ctx.current.mod.save();
  }
});

// ------------------------------------------------------------------ rollover

async function heartbeat() {
  const r = await call("heartbeat");
  if (r.error || !r.today) return;
  if (r.today !== ctx.today) {
    const prev = ctx.today;
    ctx.today = r.today;
    ctx.priceDate = r.price_date;
    if (ctx.current && ctx.current.mod.onRollover) ctx.current.mod.onRollover(prev, r.today, ctx);
    else if (ctx.current) ctx.rerender();
  }
}

function showWarnings(warnings) {
  if (!warnings || !warnings.length) return;
  openDialog({
    title: "Please check",
    build(close) {
      const ok = h("button", { type: "button", class: "nb-btn", onclick: () => close(true) }, "OK");
      return {
        body: warnings.map((w) => h("div", { class: "nb-alert nb-tone-red", role: "alert" }, icon("alertCircle", 18), h("span", null, w))),
        foot: [ok],
        focus: ok,
      };
    },
  });
}

// ------------------------------------------------------------------ start

async function start() {
  buildNav();
  main.append(h("div", { class: "loading" }, "Loading…"));
  let boot;
  try {
    boot = await call("bootstrap");
  } catch (err) {
    boot = { error: String(err && err.message ? err.message : err) };
  }
  if (boot.error) {
    clear(main).append(h("div", { class: "page" }, h("div", { class: "nb-alert nb-tone-red", role: "alert" }, boot.error)));
    return;
  }
  ctx.today = boot.today;
  ctx.priceDate = boot.price_date;
  ctx.mode = boot.mode === "desktop" && isDesktop() ? "desktop" : "serve";
  ctx.hasItems = boot.has_items;
  let first = ctx.hasItems ? "daily" : "items";
  try {
    const saved = window.localStorage.getItem("easyfit.page");
    if (ctx.hasItems && PAGES.some((p) => p.id === saved)) first = saved;
  } catch (_) { /* ignore */ }
  await go(first);
  showWarnings(boot.warnings);
  setInterval(heartbeat, 30000);
}

start();
