// 3-week history: totals first, then each selling day's price and pieces sold.
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, weekday, fmtShort, peso, int, plural, prevSellingDay, nextSellingDay, parseISO } from "../format.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { showError, showTip, hideTip, pageHead, field } from "../ui.js";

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
    pageHead("3-week history", `${fmtDay(data.days[0])} – ${fmtDay(data.end_date, true)} · ${plural(data.days.length, "selling day")}`,
      h("div", { class: "date-control" },
        h("button", { type: "button", class: "nb-btn nb-btn-secondary icon-btn", disabled: atStart, "aria-label": "One selling day earlier", onclick: () => { endDate = prevSellingDay(data.end_date); load(); } }, icon("left", 18)),
        field("Ends on", input),
        h("button", { type: "button", class: "nb-btn nb-btn-secondary icon-btn", disabled: atEnd, "aria-label": "One selling day later", onclick: () => { endDate = nextSellingDay(data.end_date); load(); } }, icon("right", 18)),
        h("button", { type: "button", class: "nb-btn nb-btn-secondary", disabled: data.end_date === data.today, onclick: () => { endDate = null; load(); } }, "Today")),
      sorter.el),
    h("div", { class: "legend-row" },
      h("div", { class: "legend" },
        h("span", null, h("span", { class: "swatch md" }), "Marked down that day"),
        h("span", null, h("span", { class: "nb-badge nb-badge-sm new-badge" }, "New"), "Batch arrived"),
        h("span", null, h("span", { class: "swatch hatch" }), "Not in stock yet"),
        h("span", null, h("span", { class: "no-entry-sample" }, "no entry"), "Sales not entered")),
      h("span", { class: "legend-note" }, `Restocks show one row per batch · look back up to 60 days (to ${fmtDay(data.earliest)})`)));
  if (!data.rows.length) {
    root.append(h("div", { class: "nb-alert nb-tone-neutral" }, "No items were on sale during these three weeks."));
    return;
  }
  gridHost = h("div", { class: "table-card cal-card" });
  root.append(gridHost);
  renderGrid();
}

function dayCell(row, cell, day, i, seen) {
  const cls = ["day", day === data.today && "today-col", i > 0 && parseISO(day).getDay() === 1 && "week-start"];
  if (cell.state !== "price") {
    return seen
      ? h("td", { class: [...cls, "is-empty"] }, h("span", { class: "cell-sub" }, "—"))
      : h("td", { class: [...cls, "is-before"], "aria-label": "Not in stock yet" });
  }
  const noEntry = cell.sold === null || !cell.has_entry;
  const td = h("td", { class: [...cls, cell.dropped && "is-drop", cell.new_batch && "is-start", noEntry && "no-entry"], tabindex: "0" },
    cell.new_batch ? h("span", { class: "nb-badge nb-badge-sm new-badge cell-label" }, "New") : null,
    h("span", { class: "cell-price" }, peso(cell.price)),
    h("span", { class: "cell-sub" }, cell.sold === null ? "not saved" : noEntry ? "no entry" : `${cell.sold} sold`));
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
  const totalsHead = [["Sold", "quantity"], ["First"], ["Last", "price"], ["Mkdn"], ["Left"]];
  const head = h("tr", { class: "days" },
    h("th", { scope: "col", class: "sticky-1" }, sortHeader("Item", "name", sortState, sorter)),
    totalsHead.map(([label, key], i) => h("th", { scope: "col", class: ["t", `t${i + 1}`, i === 2 && "t-last", i === totalsHead.length - 1 && "t-end"] },
      key ? sortHeader(label, key, sortState, sorter) : label)),
    data.days.map((d, i) => h("th", { scope: "col", class: ["dcol", d === data.today && "today-col", i > 0 && parseISO(d).getDay() === 1 && "week-start"] },
      h("span", { class: "wd" }, d === data.today ? "Today" : weekday(d)), h("span", { class: "dm" }, fmtShort(d)))));
  let sold = 0;
  let markdowns = 0;
  const markedItems = new Set();
  const body = h("tbody", null, rows.map((row) => {
    const t = row.totals;
    sold += t.sold;
    markdowns += t.markdowns;
    if (t.markdowns) markedItems.add(row.item_id);
    let seen = false;
    const cells = row.cells.map((cell, i) => {
      const td = dayCell(row, cell, data.days[i], i, seen);
      if (cell.state === "price") seen = true;
      return td;
    });
    return h("tr", null,
      h("th", { scope: "row", class: "sticky-1" }, h("div", { class: "item-name" }, h("span", null, row.name),
        row.multi_batch ? h("span", { class: "sub" }, `Batch ${row.batch_num}`) : null)),
      h("td", { class: "t t1" }, int(t.sold)),
      h("td", { class: "t t2" }, peso(t.first_price)),
      h("td", { class: "t t3 t-last" }, t.last_price < t.first_price
        ? h("span", { class: "price" }, h("s", { class: "old-price" }, peso(t.first_price)), h("span", { class: "markdown" }, peso(t.last_price)))
        : h("span", { class: "price" }, peso(t.last_price))),
      h("td", { class: "t t4" }, int(t.markdowns)),
      h("td", { class: "t t5 t-end" }, int(t.stock_left)),
      cells);
  }));
  const wrap = h("div", { class: "cal-wrap" }, h("table", { class: "grid cal history" }, h("thead", null, head), body));
  const foot = h("div", { class: "cal-foot" },
    h("span", null, h("strong", null, plural(sold, "piece")), " sold in this window · ",
      `${plural(markdowns, "markdown")} across ${plural(markedItems.size, "item")}`),
    h("span", { class: "muted" }, "Hover a day for its price and sales"));
  clear(gridHost).append(wrap, foot);
  wrap.addEventListener("scroll", () => hideTip(), { passive: true });
  wrap.scrollLeft = wrap.scrollWidth;
}
