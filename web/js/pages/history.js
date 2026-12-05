// 3-week history: totals first, then each selling day's price and pieces sold.
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, weekday, fmtShort, peso, int, plural, prevSellingDay, nextSellingDay } from "../format.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { showError, showTip, hideTip } from "../ui.js";

let ctx = null;
let root = null;
let endDate = null;     // null = follow today
let data = null;
let gridHost = null;
const sortState = loadSort("history");
let sorter = null;

export async function mount(container, c) {
  ctx = c;
  root = container;
  sorter = sortControl("history", sortState, renderGrid);
  await load();
}

export function unmount() {
  root = null;
  hideTip();
}

export function onRollover(prev) {
  if (endDate === prev) endDate = null;
  load();
}

async function load() {
  const r = await call("get_three_week", endDate);
  if (!root) return;
  if (r.error) return showError(r);
  data = r;
  render();
}

function render() {
  clear(root);
  const input = h("input", { class: "nb-input", type: "date", value: data.end_date, min: data.earliest, max: data.today, "aria-label": "Window ends" });
  input.addEventListener("change", () => { endDate = input.value || null; load(); });
  const atStart = data.end_date <= data.earliest;
  const atEnd = data.end_date >= data.today || nextSellingDay(data.end_date) > data.today;
  root.append(
    h("div", { class: "page-head" },
      h("div", { class: "page-head-titles" }, h("h1", null, "3-week history"),
        h("p", { class: "muted" }, `${fmtDay(data.days[0])} – ${fmtDay(data.end_date, true)} · ${plural(data.days.length, "selling day")}`)),
      h("div", { class: "page-head-actions" },
        h("div", { class: "date-control" },
          h("button", { type: "button", class: "nb-btn nb-btn-secondary icon-btn", disabled: atStart, "aria-label": "One selling day earlier", onclick: () => { endDate = prevSellingDay(data.end_date); load(); } }, icon("left", 18)),
          h("label", { class: "nb-field" }, h("span", { class: "nb-label" }, "Ends on"), input),
          h("button", { type: "button", class: "nb-btn nb-btn-secondary icon-btn", disabled: atEnd, "aria-label": "One selling day later", onclick: () => { endDate = nextSellingDay(data.end_date); load(); } }, icon("right", 18)),
          h("button", { type: "button", class: "nb-btn nb-btn-secondary", disabled: data.end_date === data.today, onclick: () => { endDate = null; load(); } }, "Today")),
        sorter.el)),
    h("p", { class: "legend toolbar" }, h("span", null, h("span", { class: "legend-swatch md" }), "Marked down that day"),
      h("span", null, "Items restocked during the window show one row per batch."),
      h("span", null, `You can look back up to 60 days (to ${fmtDay(data.earliest)}).`)));
  if (!data.rows.length) {
    root.append(h("div", { class: "nb-alert nb-tone-neutral" }, "No items were on sale during these three weeks."));
    return;
  }
  gridHost = h("div", { class: "table-card" });
  root.append(gridHost);
  renderGrid();
}

function dayCell(row, cell, day) {
  if (cell.state !== "price") return h("td", { class: "day is-empty" }, "");
  const noEntry = cell.sold === null || !cell.has_entry;
  const td = h("td", { class: ["day", cell.dropped && "is-drop", cell.new_batch && "is-start", noEntry && "no-entry"], tabindex: "0" },
    h("span", { class: "cell-price" }, peso(cell.price)),
    h("span", { class: "cell-sub" }, cell.sold === null ? "Not saved" : noEntry ? "No entry" : `${cell.sold} sold`));
  const lines = () => [`${row.name} · ${fmtDay(day, true)}`, `Price ${peso(cell.price)}${cell.dropped ? " (marked down)" : ""}`,
    cell.sold === null ? "Today — not saved yet" : noEntry ? "No entry — counted as 0 sold" : `${plural(cell.sold, "piece")} sold`,
    cell.new_batch ? `Batch ${row.batch_num} first day on sale` : null];
  td.addEventListener("mouseenter", () => showTip(td, lines()));
  td.addEventListener("mouseleave", () => hideTip(td));
  td.addEventListener("focus", () => showTip(td, lines()));
  td.addEventListener("blur", () => hideTip(td));
  return td;
}

function renderGrid() {
  if (!gridHost || !data) return;
  const rows = sortRows(data.rows, sortState.key, sortState.dir);
  const totalsHead = [["Sold", "r", "quantity"], ["First price", "r"], ["Last price", "r", "price"], ["Markdowns", "r"], ["Stock left", "r"]];
  const head = h("tr", null,
    h("th", { scope: "col", class: "sticky-1" }, sortHeader("Item", "name", sortState, sorter)),
    totalsHead.map(([label, cls, key], i) => h("th", { scope: "col", class: [cls, i === totalsHead.length - 1 && "totals-end"] },
      key ? sortHeader(label, key, sortState, sorter) : label)),
    data.days.map((d) => h("th", { scope: "col", class: d === data.today ? "today-col" : "" },
      h("span", { class: "cell-label" }, d === data.today ? "Today" : weekday(d)), fmtShort(d))));
  const body = h("tbody", null, rows.map((row) => {
    const t = row.totals;
    return h("tr", null,
      h("th", { scope: "row", class: "sticky-1" }, h("div", { class: "item-name" }, h("span", null, row.name),
        row.multi_batch ? h("span", { class: "sub" }, `Batch ${row.batch_num}`) : null)),
      h("td", { class: "r num" }, int(t.sold)),
      h("td", { class: "r num" }, peso(t.first_price)),
      h("td", { class: "r num" }, t.last_price < t.first_price ? h("span", { class: "price" }, h("s", { class: "old-price" }, peso(t.first_price)), h("span", { class: "markdown" }, peso(t.last_price))) : peso(t.last_price)),
      h("td", { class: "r num" }, int(t.markdowns)),
      h("td", { class: "r num totals-end" }, int(t.stock_left)),
      row.cells.map((cell, i) => dayCell(row, cell, data.days[i])));
  }));
  clear(gridHost).append(h("div", { class: "cal-wrap" }, h("table", { class: "grid cal history" }, h("thead", null, head), body)));
  gridHost.querySelector(".cal-wrap").addEventListener("scroll", () => hideTip(), { passive: true });
}
