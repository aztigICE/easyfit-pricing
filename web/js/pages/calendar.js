// Pricing calendar: Forecast (today → each item's ₱10 day) and History (last 30 selling days).
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, weekday, fmtShort, peso, plural } from "../format.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { showError, priceChip, showTip, hideTip } from "../ui.js";

let ctx = null;
let root = null;
let mode = "forecast";
let data = null;
let gridHost = null;
const sortState = loadSort("calendar");
let sorter = null;

export async function mount(container, c) {
  ctx = c;
  root = container;
  sorter = sortControl("calendar", sortState, renderGrid);
  await load();
}

export function unmount() {
  root = null;
  hideTip();
}

export function onRollover() {
  load();
}

async function load() {
  const r = await call(mode === "forecast" ? "get_forecast" : "get_calendar_history");
  if (!root) return;
  if (r.error) return showError(r);
  data = r;
  render();
}

function render() {
  clear(root);
  const seg = h("div", { class: "segmented", role: "group", "aria-label": "Calendar view" },
    ["forecast", "history"].map((m) => h("button", {
      type: "button", "aria-pressed": mode === m ? "true" : "false",
      onclick: () => { if (mode !== m) { mode = m; load(); } },
    }, m === "forecast" ? "Forecast" : "History")));
  const sub = mode === "forecast"
    ? `${fmtDay(data.days[0])} – ${fmtDay(data.days[data.days.length - 1], true)} · ${plural(data.days.length, "selling day")}, until the last item reaches ₱10 if nothing more sells`
    : `Last ${data.days.length} selling days · sold under each price`;
  root.append(
    h("div", { class: "page-head" },
      h("div", { class: "page-head-titles" }, h("h1", null, "Pricing calendar"), h("p", { class: "muted" }, sub)),
      h("div", { class: "page-head-actions" }, seg, sorter.el)),
    h("div", { class: "legend toolbar" },
      h("span", null, h("span", { class: "legend-swatch md" }), "Price drops that day (old price struck through)"),
      mode === "forecast" ? h("span", null, h("span", { class: "legend-swatch start" }), "Batch starts (~ = date not fixed yet)") : null,
      mode === "history" ? h("span", null, "“No entry” = nothing saved (counts as 0 sold)") : null,
      h("span", null, "Hover a day for details")));
  if (!data.rows.length) {
    root.append(ctx.noItems());
    return;
  }
  gridHost = h("div", { class: "table-card" });
  root.append(gridHost);
  renderGrid();
}

function forecastCell(row, cell, day) {
  if (cell.state === "before") return h("td", { class: "day is-empty" }, "");
  if (cell.state === "sold_out") return h("td", { class: "day is-empty" }, h("span", { class: "cell-sub" }, "Sold out"));
  const td = h("td", { class: ["day", cell.dropped && "is-drop", cell.projected && "is-projected", cell.label && "is-start"], tabindex: "0" },
    cell.label ? h("span", { class: "cell-label" }, cell.label) : null,
    cell.dropped ? h("span", { class: "cell-sub" }, h("s", { class: "old-price" }, peso(cell.old_price))) : null,
    h("span", { class: "cell-price" }, peso(cell.price)));
  const lines = () => [
    `${row.name} · ${fmtDay(day, true)}`,
    `${peso(cell.price)}${cell.dropped ? ` (down from ${peso(cell.old_price)})` : ""}`,
    cell.dropped && cell.reason ? `Why: ${cell.reason}` : null,
    cell.label ? (cell.label === "Arrives" ? "First day on sale" : cell.tentative
      ? `Batch ${cell.batch_num} planned — moves later while old stock remains`
      : `Batch ${cell.batch_num} goes on sale`) : `Batch ${cell.batch_num}`,
    cell.projected ? "Forecast if nothing more sells" : "Based on saved sales",
  ];
  td.addEventListener("mouseenter", () => showTip(td, lines()));
  td.addEventListener("mouseleave", () => hideTip(td));
  td.addEventListener("focus", () => showTip(td, lines()));
  td.addEventListener("blur", () => hideTip(td));
  return td;
}

function historyCell(row, cell, day) {
  if (cell.state !== "price") return h("td", { class: "day is-empty" }, "");
  const noEntry = !cell.has_entry;
  const td = h("td", { class: ["day", cell.dropped && "is-drop", noEntry && "no-entry", cell.new_batch && "is-start"], tabindex: "0" },
    h("span", { class: "cell-price" }, peso(cell.price)),
    h("span", { class: "cell-sub" }, noEntry ? "No entry" : `${cell.sold} sold`));
  const lines = () => [
    `${row.name} · ${fmtDay(day, true)}`,
    `Price ${peso(cell.price)}${cell.dropped ? " (marked down)" : ""}`,
    noEntry ? (day === ctx.today ? "Today's sales not saved yet" : "No entry saved — counted as 0 sold") : `${plural(cell.sold, "piece")} sold`,
    `Batch ${cell.batch_num}${cell.new_batch ? " · first day on sale" : ""}`,
  ];
  td.addEventListener("mouseenter", () => showTip(td, lines()));
  td.addEventListener("mouseleave", () => hideTip(td));
  td.addEventListener("focus", () => showTip(td, lines()));
  td.addEventListener("blur", () => hideTip(td));
  return td;
}

function renderGrid() {
  if (!gridHost || !data) return;
  const rows = sortRows(data.rows, sortState.key, sortState.dir);
  const todayISO = mode === "forecast" ? data.price_date : data.today;
  const head = h("tr", null,
    h("th", { scope: "col", class: "sticky-1" }, sortHeader("Item", "name", sortState, sorter)),
    h("th", { scope: "col", class: "sticky-2 r" }, sortHeader("Today's price", "price", sortState, sorter)),
    data.days.map((d) => h("th", { scope: "col", class: d === todayISO ? "today-col" : "" },
      h("span", { class: "cell-label" }, d === todayISO ? "Today" : weekday(d)), fmtShort(d))));
  const body = h("tbody", null, rows.map((row) => h("tr", null,
    h("th", { scope: "row", class: "sticky-1" }, h("div", { class: "item-name" }, h("span", null, row.name),
      h("span", { class: "sub" }, row.batch_count > 1 ? `Batch ${row.batch_num} · ${row.stock_left} left` : `${row.stock_left} left`))),
    h("td", { class: "sticky-2 r num" }, row.price !== null ? priceChip(row.price, row.old_price) : h("span", { class: "chip-sold-out" }, row.status)),
    row.cells.map((cell, i) => (mode === "forecast" ? forecastCell(row, cell, data.days[i]) : historyCell(row, cell, data.days[i]))))));
  clear(gridHost).append(h("div", { class: "cal-wrap" }, h("table", { class: "grid cal" }, h("thead", null, head), body)));
  const wrap = gridHost.querySelector(".cal-wrap");
  wrap.addEventListener("scroll", () => hideTip(), { passive: true });
  if (mode === "history") wrap.scrollLeft = wrap.scrollWidth;
}

