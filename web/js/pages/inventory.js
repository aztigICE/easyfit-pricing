// Inventory & sales: every item's latest arrival (Summary) and one item's arrivals over time (Arrival history).
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, fmtShort, peso, pesoCents, int, plural } from "../format.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { showError, pageHead } from "../ui.js";

let ctx = null;
let root = null;
let data = null;
let view = "summary";
let itemId = null;
let tableHost = null;
const sortState = loadSort("inventory");
let sorter = null;

export async function mount(container, c) {
  ctx = c;
  root = container;
  sorter = sortControl("inventory", sortState, renderSummary);
  await load();
}

export function unmount() {
  root = null;
}

export function onRollover() {
  load();
}

async function load() {
  const r = await call("get_inventory");
  if (!root) return;
  if (r.error) return showError(r);
  data = r;
  render();
}

function render() {
  clear(root);
  if (!data.rows.length) {
    root.append(pageHead("Inventory & sales", "Nothing to show until the first arrival is added."), ctx.noItems());
    return;
  }
  const seg = h("div", { class: "nb-segmented", role: "group", "aria-label": "Inventory view" },
    [["summary", "Summary"], ["history", "Arrival history"]].map(([id, label]) => h("button", {
      type: "button", "aria-pressed": view === id ? "true" : "false",
      onclick: () => { if (view !== id) { view = id; render(); } },
    }, label)));
  const asOf = data.as_of === data.today
    ? `As of ${fmtDay(data.as_of, true)}`
    : `Closed today · prices for ${fmtDay(data.as_of, true)}`;
  tableHost = h("div", { class: "table-card" });
  if (view === "summary") {
    root.append(
      pageHead("Inventory & sales", `${asOf} · each item's latest arrival`, seg, sorter.el),
      h("div", { class: "legend-row" },
        h("div", { class: "legend" }, h("span", null, h("span", { class: "swatch inactive" }), "Grey: sold out or closed, nothing newer on sale")),
        h("span", { class: "legend-note" }, "Choose an item to see all its arrivals")),
      tableHost);
    renderSummary();
  } else {
    renderHistory(asOf, seg);
  }
}

function openHistory(id) {
  itemId = id;
  view = "history";
  render();
  const picker = root.querySelector(".item-select");
  if (picker) picker.focus();
}

// ------------------------------------------------------------------ cells

const percent = (n) => `${n.toFixed(2)}%`;

function endCell(row) {
  if (row.upcoming) return h("span", { class: "nb-badge nb-tone-blue" }, `Starts ${fmtDay(row.start_date)}`);
  if (row.active) return h("span", null, "On sale");
  return h("div", { class: "item-name" }, h("span", { class: "nowrap" }, fmtDay(row.end_date, true)), h("span", { class: "sub" }, row.closed ? "Closed" : "Sold out"));
}

function priceCell(row) {
  if (row.price !== null) return peso(row.price);
  return h("div", { class: "item-name" }, h("span", null, peso(row.last_price)), h("span", { class: "sub" }, "last price"));
}

function detailsCell(row) {
  if (row.cost === null && row.bale_name === null) return h("span", { class: "steady", title: "No cost or bale entered" }, "—");
  return h("div", { class: "item-name" }, h("span", { class: "num" }, peso(row.cost)), h("span", { class: "sub" }, row.bale_name ?? "—"));
}

/** The columns both tables share, in the order of the shop's own sheet. */
function figures(row) {
  return [
    h("td", { class: "r" }, int(row.initial_inventory)),
    h("td", null, endCell(row)),
    h("td", { class: "r" }, int(row.stock_left)),
    h("td", { class: "r" }, int(row.sold)),
    h("td", { class: "r" }, priceCell(row)),
    h("td", { class: "r" }, percent(row.sold_pct)),
    h("td", { class: "r" }, int(row.days)),
    h("td", { class: "r" }, pesoCents(row.suggested_price)),
    h("td", { class: "details" }, detailsCell(row)),
  ];
}

function table(label, first, rows, sortable) {
  const th = (text, cls, key, title) => h("th", { scope: "col", class: cls, title },
    key && sortable ? sortHeader(text, key, sortState, sorter) : text);
  return h("div", { class: "inventory-scroll", tabindex: "0", role: "region", "aria-label": label },
    h("table", { class: "grid inventory" },
      h("thead", null, h("tr", null, first,
        th("Pieces", "r", null, "Pieces that arrived"), th("Ending", ""), th("Left", "r", "quantity"), th("Sold", "r"),
        th("Price", "r", "price"), th("% sold", "r"), th("Days", "r", null, "Calendar days since the arrival went on sale, Sundays included"),
        th("Suggested", "r"), th("Cost · bale", ""))),
      h("tbody", null, rows)));
}

// ------------------------------------------------------------------ summary

function renderSummary() {
  if (!tableHost || !data || view !== "summary") return;
  const rows = sortRows(data.rows, sortState.key, sortState.dir);
  const body = rows.map((row) => h("tr", { class: row.active ? null : "is-inactive" },
    h("th", { scope: "row" }, h("div", { class: "item-name" },
      h("button", { type: "button", class: "nb-btn nb-btn-link", title: `All arrivals of ${row.name}`, onclick: () => openHistory(row.item_id) }, row.name),
      row.waiting.length ? h("span", { class: "sub" }, `Restock waiting · ${plural(row.waiting.reduce((a, w) => a + w.initial_inventory, 0), "pc")}`) : null)),
    figures(row)));
  const active = rows.filter((r) => r.active).length;
  clear(tableHost).append(
    table("Inventory and sales summary", h("th", { scope: "col" }, sortHeader("Item", "name", sortState, sorter)), body, true),
    h("div", { class: "cal-foot" },
      h("span", null, h("strong", null, int(active)), " active · ", h("strong", null, int(rows.length - active)), " sold out or closed"),
      h("span", { class: "muted" }, "Includes items that ended long ago and are no longer on the price list")));
}

// ------------------------------------------------------------------ arrival history

function renderHistory(asOf, seg) {
  const items = sortRows(data.rows, "name", "asc");
  const item = items.find((r) => r.item_id === itemId) || items[0];
  itemId = item.item_id;
  const picker = h("select", { class: "nb-input item-select", "aria-label": "Item" },
    items.map((o) => h("option", { value: String(o.item_id), selected: o.item_id === itemId }, o.name)));
  picker.addEventListener("change", () => openHistory(Number(picker.value)));
  const body = item.rows.map((row) => h("tr", null,
    h("th", { scope: "row" }, h("div", { class: "item-name" },
      h("span", { class: "nowrap" }, fmtDay(row.start_date, true)),
      h("span", { class: "sub" }, `Batch ${row.batch_num} · started at ${peso(row.arrival_price)}`))),
    figures(row)));
  const sold = item.rows.reduce((a, r) => a + r.sold, 0);
  clear(tableHost).append(
    table(`Arrivals of ${item.name}`, h("th", { scope: "col" }, "On sale from"), body, false),
    h("div", { class: "cal-foot" },
      h("span", null, h("strong", null, plural(item.rows.length, "arrival")), " · ", h("strong", null, plural(sold, "piece")), " sold in all"),
      h("span", { class: "muted" }, "Oldest first · starts with the first arrival entered in this app")));
  root.append(
    pageHead("Inventory & sales", `${asOf} · ${item.name}, one row per arrival`, seg, picker),
    item.waiting.length ? waitingNote(item.waiting) : "",
    tableHost);
}

function waitingNote(waiting) {
  return h("div", { class: "nb-callout" }, icon("package", 18),
    h("div", null, waiting.map((w) => h("div", null,
      `Batch ${w.batch_num} is waiting: ${plural(w.initial_inventory, "piece")} at ${peso(w.arrival_price)}, `
      + (w.tentative ? `planned for around ${fmtShort(w.start_date)}, once the old stock sells out or is closed.` : `on sale from ${fmtDay(w.start_date, true)}.`)))));
}
