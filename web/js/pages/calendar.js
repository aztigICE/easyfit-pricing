// Pricing calendar: Forecast (today → each item's ₱10 day) and History (last 30 selling days).
import { h, clear } from "../dom.js";
import { call } from "../api.js";
import { fmtDay, fmtShort, weekday, peso, int, plural, parseISO, monthYear } from "../format.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { showError, priceChip, showTip, hideTip, pageHead, statCard, stockMeter } from "../ui.js";

const FLOOR = 10;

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
  const first = data.days[0];
  const last = data.days[data.days.length - 1];
  const sub = mode === "forecast"
    ? `${fmtDay(first)} – ${fmtDay(last, true)} · ${plural(data.days.length, "selling day")} until the last item reaches ₱10 if nothing more sells`
    : `${fmtDay(first)} – ${fmtDay(last, true)} · the last ${plural(data.days.length, "selling day")}, with pieces sold under each price`;
  root.append(pageHead("Pricing calendar", sub), h("div", { class: "toolbar" }, seg, sorter.el));
  if (!data.rows.length) {
    root.append(ctx.noItems());
    return;
  }
  if (mode === "forecast") root.append(forecastStats());
  root.append(legend());
  gridHost = h("div", { class: "table-card cal-card" });
  root.append(gridHost);
  renderGrid();
}

// ------------------------------------------------------------------ summary cards

function forecastStats() {
  const rows = data.rows;
  const days = data.days;
  const onFloor = rows.filter((r) => r.price !== null);
  const coming = rows.filter((r) => r.price === null && r.status !== "Sold out");
  const firstDayOf = (r) => days[r.cells.findIndex((c) => c.state === "price")];
  const comingDates = coming.map(firstDayOf).filter(Boolean).sort();
  const floorSub = coming.length
    ? `${int(coming.length)} more arriving ${comingDates.length ? fmtDay(comingDates[0]) : "soon"}`
    : "Everything is on sale";

  const units = rows.reduce((a, r) => a + (r.stock_left || 0), 0);
  const unitsSub = rows.length <= 4 ? `${rows.map((r) => int(r.stock_left)).join(" · ")} by item` : `across ${plural(rows.length, "item")}`;

  let dropIdx = -1;
  for (let i = 0; i < days.length && dropIdx < 0; i += 1) if (rows.some((r) => r.cells[i].dropped)) dropIdx = i;
  let dropSub = "No markdowns ahead";
  if (dropIdx >= 0) {
    const hits = rows.filter((r) => r.cells[dropIdx].dropped);
    const c = hits[0].cells[dropIdx];
    dropSub = `${hits[0].name} ${peso(c.old_price)} → ${peso(c.price)}${hits.length > 1 ? ` +${hits.length - 1} more` : ""}`;
  }

  let floorIdx = -1;
  for (const r of rows) {
    const i = r.cells.findIndex((c) => c.state === "price" && c.price === FLOOR);
    if (i > floorIdx) floorIdx = i;
  }
  const today = days[0] === ctx.priceDate;
  return h("div", { class: "stats" },
    statCard("Items on the floor", int(onFloor.length), floorSub),
    statCard("Units left", int(units), unitsSub),
    statCard("Next price drop", dropIdx >= 0 ? fmtDay(days[dropIdx]) : "—", dropSub, "pink"),
    statCard("Floor price ₱10 reached", floorIdx >= 0 ? fmtDay(days[floorIdx]) : "—",
      floorIdx >= 0 ? `${plural(floorIdx, "selling day")} from ${today ? "today" : fmtDay(days[0])}` : "Not within two years", "ink"));
}

function legend() {
  const items = mode === "forecast"
    ? [[h("span", { class: "swatch md" }), "Price drops that day"],
      [h("span", { class: "nb-badge nb-badge-sm new-badge" }, "New"), "Batch arrives"],
      [h("span", { class: "swatch hatch" }), "Not on sale yet"],
      [h("span", { class: "swatch today" }), "Today"],
      [h("span", { class: "swatch week" }), "New week"]]
    : [[h("span", { class: "swatch md" }), "Marked down that day"],
      [h("span", { class: "nb-badge nb-badge-sm new-badge" }, "New"), "Batch arrived"],
      [h("span", { class: "swatch hatch" }), "Not on sale"],
      [h("span", { class: "no-entry-sample" }, "no entry"), "Sales not entered"]];
  return h("div", { class: "legend-row" },
    h("div", { class: "legend" }, items.map(([sw, text]) => h("span", null, sw, text))),
    h("span", { class: "legend-note" }, "Hover a day for details · Shift + scroll to move across"));
}

// ------------------------------------------------------------------ cells

function attachTip(td, lines) {
  td.addEventListener("mouseenter", () => showTip(td, lines()));
  td.addEventListener("mouseleave", () => hideTip(td));
  td.addEventListener("focus", () => showTip(td, lines()));
  td.addEventListener("blur", () => hideTip(td));
  return td;
}

function dayClasses(day, i, todayISO) {
  return ["day", day === todayISO && "today-col", i > 0 && parseISO(day).getDay() === 1 && "week-start"];
}

function newBadge(text = "New") {
  return h("span", { class: "nb-badge nb-badge-sm new-badge cell-label" }, text);
}

function forecastCell(row, cell, day, i, todayISO) {
  const base = dayClasses(day, i, todayISO);
  if (cell.state === "before") return h("td", { class: [...base, "is-before"], "aria-label": "Not on sale yet" });
  if (cell.state === "sold_out") return h("td", { class: [...base, "is-empty"] }, h("span", { class: "cell-sub" }, "Sold out"));
  const td = h("td", { class: [...base, cell.dropped && "is-drop", cell.projected && "is-projected", cell.label && "is-start"], tabindex: "0" },
    cell.label ? newBadge(cell.tentative ? "New ~" : "New") : null,
    cell.dropped ? h("span", { class: "cell-sub old" }, peso(cell.old_price)) : null,
    h("span", { class: "cell-price" }, cell.dropped ? `↓ ${peso(cell.price)}` : peso(cell.price)));
  return attachTip(td, () => [
    `${row.name} · ${fmtDay(day, true)}`,
    `${peso(cell.price)}${cell.dropped ? ` (down from ${peso(cell.old_price)})` : ""}`,
    cell.dropped && cell.reason ? `Why: ${cell.reason}` : null,
    cell.label ? (cell.label === "Arrives" ? "First day on sale" : cell.tentative
      ? `Batch ${cell.batch_num} planned — moves later while old stock remains`
      : `Batch ${cell.batch_num} goes on sale`) : `Batch ${cell.batch_num}`,
    cell.projected ? "Forecast if nothing more sells" : "Based on saved sales",
  ]);
}

function historyCell(row, cell, day, i, todayISO, seen) {
  const base = dayClasses(day, i, todayISO);
  if (cell.state !== "price") {
    return seen
      ? h("td", { class: [...base, "is-empty"] }, h("span", { class: "cell-sub" }, "—"))
      : h("td", { class: [...base, "is-before"], "aria-label": "Not on sale" });
  }
  const noEntry = !cell.has_entry;
  const td = h("td", { class: [...base, cell.dropped && "is-drop", noEntry && "no-entry", cell.new_batch && "is-start"], tabindex: "0" },
    cell.new_batch ? newBadge() : null,
    h("span", { class: "cell-price" }, peso(cell.price)),
    h("span", { class: "cell-sub" }, noEntry ? "no entry" : `${cell.sold} sold`));
  return attachTip(td, () => [
    `${row.name} · ${fmtDay(day, true)}`,
    `Price ${peso(cell.price)}${cell.dropped ? " (marked down)" : ""}`,
    noEntry ? (day === ctx.today ? "Today's sales not saved yet" : "No entry saved — counted as 0 sold") : `${plural(cell.sold, "piece")} sold`,
    `Batch ${cell.batch_num}${cell.new_batch ? " · first day on sale" : ""}`,
  ]);
}

// ------------------------------------------------------------------ grid

function monthRuns(days) {
  const runs = [];
  for (const d of days) {
    const key = d.slice(0, 7);
    if (runs.length && runs[runs.length - 1].key === key) runs[runs.length - 1].n += 1;
    else runs.push({ key, n: 1, first: d });
  }
  return runs;
}

function renderGrid() {
  if (!gridHost || !data) return;
  const rows = sortRows(data.rows, sortState.key, sortState.dir);
  const todayISO = mode === "forecast" ? data.price_date : data.today;
  const band = h("tr", { class: "band" },
    h("th", { scope: "col", class: "sticky-1" }, `${plural(rows.length, "item")} · ₱25 steps`),
    h("th", { scope: "col", class: "sticky-2" }),
    monthRuns(data.days).map((run) => h("th", { scope: "colgroup", colspan: String(run.n), class: "month" }, `${monthYear(run.first)} →`)));
  const head = h("tr", { class: "days" },
    h("th", { scope: "col", class: "sticky-1" }, sortHeader("Item", "name", sortState, sorter)),
    h("th", { scope: "col", class: "sticky-2 r" }, sortHeader("Today's price", "price", sortState, sorter)),
    data.days.map((d, i) => h("th", { scope: "col", class: ["dcol", d === todayISO && "today-col", i > 0 && parseISO(d).getDay() === 1 && "week-start"] },
      h("span", { class: "wd" }, d === todayISO ? "Today" : weekday(d)), h("span", { class: "dm" }, fmtShort(d)))));
  const body = h("tbody", null, rows.map((row) => {
    let seen = false;
    const cells = row.cells.map((cell, i) => {
      const td = mode === "forecast"
        ? forecastCell(row, cell, data.days[i], i, todayISO)
        : historyCell(row, cell, data.days[i], i, todayISO, seen);
      if (cell.state === "price") seen = true;
      return td;
    });
    const priceNow = row.price !== null ? priceChip(row.price, row.old_price)
      : h("span", { class: row.status === "Sold out" ? "chip-sold-out" : "nb-badge nb-tone-mint" }, row.status);
    return h("tr", null,
      h("th", { scope: "row", class: "sticky-1" }, h("div", { class: "item-name" }, h("span", null, row.name),
        h("span", { class: "row-meta" }, stockMeter(row.stock_left, row.initial_inventory, true),
          h("span", { class: "sub" }, row.batch_count > 1 ? `Batch ${row.batch_num} · ${int(row.stock_left)} left` : `${int(row.stock_left)} left`)))),
      h("td", { class: "sticky-2 r" }, priceNow),
      cells);
  }));
  const wrap = h("div", { class: "cal-wrap" }, h("table", { class: "grid cal" }, h("thead", null, band, head), body));
  const range = h("span", { class: "mono" });
  const foot = h("div", { class: "cal-foot" },
    h("span", null, mode === "forecast"
      ? "If nothing more sells, prices step down ₱25 at a time until each item reaches ₱10."
      : "Prices as they were each day. Days with no entry count as 0 sold."),
    range);
  clear(gridHost).append(wrap, foot);

  const paintRange = () => {
    const box = wrap.getBoundingClientRect();
    const stickyEdge = wrap.querySelector("thead tr.days th.sticky-2").getBoundingClientRect().right;
    const visible = data.days.filter((_, i) => {
      const th = head.children[i + 2].getBoundingClientRect();
      return th.right > stickyEdge + 8 && th.left < box.right - 8;
    });
    if (!visible.length) { range.textContent = ""; return; }
    const lastShown = visible[visible.length - 1];
    const lastDay = data.days[data.days.length - 1];
    let more = "";
    if (lastShown < lastDay) {
      const nextHidden = data.days[data.days.indexOf(lastShown) + 1];
      more = nextHidden.slice(0, 7) !== lastShown.slice(0, 7) ? ` · scroll for ${monthYear(nextHidden).split(" ")[0]}` : " · scroll for more";
    }
    range.textContent = `Showing ${fmtShort(visible[0])} – ${fmtShort(lastShown)}${more}`;
  };
  wrap.addEventListener("scroll", () => { hideTip(); paintRange(); }, { passive: true });
  if (mode === "history") wrap.scrollLeft = wrap.scrollWidth;
  requestAnimationFrame(paintRange);
}
