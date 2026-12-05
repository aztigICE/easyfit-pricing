// Daily sales: enter pieces sold per item for one date, with live next-day prices.
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, isSunday, nextSellingDay, prevSellingDay, peso, pesoCents, pct, int, plural } from "../format.js";
import { decideNext, suggestedPrice } from "../pricing.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { toast, showError, confirmDialog, priceChip, withTip } from "../ui.js";

let ctx = null;
let root = null;
let selected = null;           // ISO date shown
let data = null;               // last get_daily response
const edits = new Map();       // date -> Map(batch_id -> string typed)
const sortState = loadSort("daily");
let sorter = null;
let saving = false;

function editsFor(date) {
  if (!edits.has(date)) edits.set(date, new Map());
  return edits.get(date);
}

export function hasUnsaved(date = selected) {
  const m = edits.get(date);
  return Boolean(m && m.size);
}

export async function mount(container, c) {
  ctx = c;
  root = container;
  if (!selected) selected = ctx.today;
  sorter = sortControl("daily", sortState, renderTable);
  await load();
}

export function unmount() {
  root = null;
}

export function onRollover(prev, next) {
  if (selected === prev) {
    if (hasUnsaved(prev)) {
      toast(`It's ${fmtDay(next)} now. Your unsaved entries for ${fmtDay(prev)} are kept — save them, then switch to today.`, { tone: "info", timeout: 9000 });
      return;
    }
    selected = next;
  }
  load();
}

async function setDate(iso) {
  if (!iso) return;
  selected = iso;
  await load();
}

async function load() {
  if (!root) return;
  const r = await call("get_daily", selected);
  if (!root) return;
  if (r.error) { showError(r); return; }
  data = r;
  render();
}

// ------------------------------------------------------------------ rendering

let tableHost = null;

function render() {
  clear(root);
  root.append(head());
  if (data.unentered.length) root.append(banner());
  if (data.is_future && !data.closed) {
    root.append(h("div", { class: "nb-alert nb-tone-blue banner", role: "status" }, icon("info", 20),
      h("span", null, `${fmtDay(selected, true)} is in the future. You can enter sales ahead of time; you'll be asked to confirm before saving.`)));
  }
  if (data.closed) {
    root.append(h("div", { class: "empty nb-card" }, h("div", { class: "nb-card-body stack" },
      icon("moon", 48),
      h("div", { class: "empty-title" }, "Closed on Sundays"),
      h("p", null, "Sundays are never selling days — no sales, no price changes. Saturday's prices carry straight on to Monday."),
      h("div", { class: "page-head-actions" },
        h("button", { type: "button", class: "nb-btn nb-btn-secondary", onclick: () => setDate(prevSellingDay(selected)) }, icon("left", 18), `Saturday ${fmtDay(prevSellingDay(selected)).slice(4)}`),
        h("button", { type: "button", class: "nb-btn", onclick: () => setDate(nextSellingDay(selected)) }, `Monday ${fmtDay(nextSellingDay(selected)).slice(4)}`, icon("right", 18))))));
    return;
  }
  if (!ctx.hasItems) {
    root.append(ctx.noItems());
    return;
  }
  if (!data.rows.length) {
    root.append(h("div", { class: "nb-alert nb-tone-neutral" },
      h("strong", { class: "nb-alert-title" }, `Nothing on sale on ${fmtDay(selected, true)}`),
      "Items appear here from the day they go on sale until the day they sell out. Check the date, or add an arrival on Items."));
    return;
  }
  tableHost = h("div", { class: "table-card" });
  root.append(tableHost);
  renderTable();
}

function head() {
  const input = h("input", { class: "nb-input", type: "date", value: selected, "aria-label": "Sales date" });
  input.addEventListener("change", () => setDate(input.value));
  const isToday = selected === ctx.today;
  const save = h("button", { type: "button", class: "nb-btn", disabled: data.closed || !data.rows.length, onclick: () => saveSales(), title: "Save sales (Ctrl+S)" },
    icon("save", 18), "Save sales");
  return h("div", { class: "page-head" },
    h("div", { class: "page-head-titles" },
      h("h1", null, "Daily sales"),
      h("p", { class: "muted" }, isToday ? `Today · ${fmtDay(selected, true)}` : fmtDay(selected, true))),
    h("div", { class: "page-head-actions" },
      h("div", { class: "date-control" },
        h("button", { type: "button", class: "nb-btn nb-btn-secondary icon-btn", "aria-label": "Previous selling day", onclick: () => setDate(prevSellingDay(isSunday(selected) ? nextSellingDay(selected) : selected)) }, icon("left", 18)),
        h("label", { class: "nb-field" }, h("span", { class: "nb-label" }, "Date"), input),
        h("button", { type: "button", class: "nb-btn nb-btn-secondary icon-btn", "aria-label": "Next selling day", onclick: () => setDate(nextSellingDay(selected)) }, icon("right", 18)),
        h("button", { type: "button", class: "nb-btn nb-btn-secondary", disabled: isToday, onclick: () => setDate(ctx.today) }, "Today")),
      sorter.el,
      save));
}

function banner() {
  const btns = data.unentered.map((d) => h("button", { type: "button", class: "nb-btn nb-btn-secondary nb-btn-sm", onclick: () => setDate(d) }, fmtDay(d)));
  const older = data.unentered_older;
  return h("div", { class: "nb-alert nb-tone-yellow banner", role: "status" },
    icon("alert", 22, "banner-icon"),
    h("strong", null, "No sales entered for:"),
    btns,
    older ? h("span", null, `+ ${plural(older, "older day")}`) : null,
    h("span", { class: "small" }, "Unentered days count as 0 sold."));
}

function typedValue(row) {
  const m = edits.get(selected);
  if (m && m.has(row.batch_id)) return m.get(row.batch_id);
  return row.has_entry ? String(row.pieces_sold) : "";
}

function compute(row) {
  const raw = typedValue(row);
  const pieces = raw === "" ? 0 : Number(raw);
  const soldToDate = row.sold_before + pieces;
  const next = decideNext(row.price, row.days_at_price, row.arrival_price, row.initial_inventory, soldToDate);
  return {
    pieces,
    blank: raw === "",
    soldToDate,
    pctToday: row.stock_open ? pieces / row.stock_open : null,
    pctToDate: soldToDate / row.initial_inventory,
    suggested: suggestedPrice(row.arrival_price, row.initial_inventory, soldToDate),
    next,
  };
}

function tomorrowCell(row, c) {
  const nextDay = nextSellingDay(selected);
  if (c.next.price === null) {
    return [h("span", { class: "chip-sold-out" }, "Sold out"), h("span", { class: "reason" }, "Next batch takes over")];
  }
  const chip = c.next.price < row.price ? priceChip(c.next.price, row.price) : priceChip(c.next.price);
  return [chip, h("span", { class: "reason" }, `${c.next.reason} · ${fmtDay(nextDay)}`)];
}

function renderTable() {
  if (!tableHost || !data) return;
  const rows = sortRows(data.rows, sortState.key, sortState.dir);
  const tbody = h("tbody");
  const inputs = [];
  rows.forEach((row, index) => {
    const c = compute(row);
    const cells = {
      today: h("td", { class: "r num" }),
      sold: h("td", { class: "r num" }),
      toDate: h("td", { class: "r num" }),
      sugg: h("td", { class: "r num" }),
      next: h("td"),
    };
    const input = h("input", {
      class: ["nb-input", "pieces", editsFor(selected).has(row.batch_id) && "is-dirty"], type: "text", inputmode: "numeric",
      autocomplete: "off", value: typedValue(row), placeholder: "0", "aria-label": `Pieces sold of ${row.name}`,
      "data-index": String(index),
    });
    const cap = h("span", { class: "cap", title: "Most you can enter for this day" }, `/ ${int(row.max_pieces)}`);
    const paint = () => {
      const k = compute(row);
      cells.today.textContent = k.blank && !row.has_entry ? "—" : pct(k.pctToday);
      cells.sold.textContent = int(k.soldToDate);
      cells.toDate.textContent = pct(k.pctToDate);
      cells.sugg.textContent = pesoCents(k.suggested);
      cells.next.replaceChildren(...tomorrowCell(row, k));
    };
    input.addEventListener("input", () => {
      let v = input.value.replace(/[^\d]/g, "").replace(/^0+(?=\d)/, "");
      if (v !== "" && Number(v) > row.max_pieces) {
        v = String(row.max_pieces);
        toast(`${row.name}: only ${plural(row.max_pieces, "piece")} can be sold on ${fmtDay(selected)}.`, { tone: "warning", timeout: 3500 });
      }
      if (input.value !== v) input.value = v;
      const m = editsFor(selected);
      const saved = row.has_entry ? String(row.pieces_sold) : "";
      if (v === saved) m.delete(row.batch_id); else m.set(row.batch_id, v);
      input.classList.toggle("is-dirty", m.has(row.batch_id));
      paint();
      paintTotals();
    });
    input.addEventListener("keydown", (e) => {
      let to = null;
      if (e.key === "Enter" || e.key === "ArrowDown") to = index + 1;
      if (e.key === "ArrowUp") to = index - 1;
      if (to === null) return;
      e.preventDefault();
      const target = inputs[to];
      if (target) { target.focus(); target.select(); }
    });
    input.addEventListener("focus", () => input.select());
    inputs.push(input);

    const status = row.status === "New arrival"
      ? h("span", { class: "nb-badge nb-tone-green" }, "New arrival")
      : row.status === "Marked down" ? h("span", { class: "nb-badge nb-tone-pink" }, icon("trendDown", 12), "Marked down") : h("span", { class: "muted" }, "—");
    const nameCell = h("th", { scope: "row" }, h("div", { class: "item-name" }, h("span", null, row.name),
      row.batch_count > 1 ? h("span", { class: "sub" }, `Batch ${row.batch_num} · ${peso(row.arrival_price)}`) : h("span", { class: "sub" }, `Arrived at ${peso(row.arrival_price)}`)));
    tbody.append(h("tr", null,
      nameCell,
      h("td", { class: "r num" }, int(row.stock_open)),
      h("td", { class: "r num" }, priceChip(row.price, row.old_price)),
      h("td", null, status),
      h("td", { class: "r" }, h("div", { class: "pieces-wrap" }, input, cap)),
      cells.today, cells.sold, cells.toDate, cells.sugg, cells.next));
    paint();
  });

  const totals = h("td", { colspan: "10" });
  function paintTotals() {
    let pieces = 0;
    let entered = 0;
    for (const row of data.rows) {
      const raw = typedValue(row);
      if (raw !== "") { pieces += Number(raw); entered += 1; }
    }
    const pending = editsFor(selected).size;
    totals.replaceChildren(...[
      h("span", null, `${plural(pieces, "piece")} sold · ${entered} of ${data.rows.length} items entered`),
      pending ? h("span", { class: "nb-badge nb-tone-yellow totals-badge" }, `${pending} unsaved`) : null,
      h("span", { class: "muted small totals-hint" }, "Blank boxes save as 0 · Enter / ↑ ↓ move between rows"),
    ].filter(Boolean));
  }
  paintTotals();

  const th = (label, cls, key, tip) => {
    const cell = h("th", { class: cls, scope: "col" }, key ? sortHeader(label, key, sortState, sorter) : label);
    if (tip) withTip(cell, () => [label, tip]);
    return cell;
  };
  const table = h("table", { class: "grid daily" },
    h("thead", null, h("tr", null,
      th("Item", "", "name"),
      th("Inventory at open", "r", "quantity", "Pieces in stock when the shop opened that day."),
      th("Price", "r", "price", "Selling price for this date."),
      th("Status", ""),
      th("Pieces sold", "r"),
      th("% sold today", "r", null, "Pieces sold ÷ inventory at open."),
      th("Sold to date", "r"),
      th("% to date", "r", null, "Sold to date ÷ initial inventory."),
      th("Suggested price after today", "r", null, "Arrival price × (1 − sold to date ÷ initial inventory)."),
      th("Tomorrow", "", null, "Price on the next selling day (Saturday → Monday), and why."))),
    tbody,
    h("tfoot", null, h("tr", null, totals)));
  clear(tableHost).append(h("div", { class: "table-scroll" }, table));
}

// ------------------------------------------------------------------ save

export async function save() {
  return saveSales();
}

async function saveSales() {
  if (saving || !data || data.closed || !data.rows.length) return;
  if (data.is_future) {
    const ok = await confirmDialog({
      title: "Save sales for a future date?",
      message: `${fmtDay(selected, true)} hasn't happened yet. Saving now counts these sales in every price from that day on.`,
      confirmText: "Save anyway",
    });
    if (!ok) return;
  }
  const entries = data.rows.map((row) => {
    const raw = typedValue(row);
    return { batch_id: row.batch_id, pieces_sold: raw === "" ? 0 : Number(raw) };
  });
  saving = true;
  const r = await call("save_daily", selected, entries);
  saving = false;
  if (r.error) return showError(r);
  edits.delete(selected);
  const total = entries.reduce((a, e) => a + e.pieces_sold, 0);
  toast(`Saved ${fmtDay(selected)}: ${plural(total, "piece")} sold across ${plural(entries.length, "item")}.`);
  await load();
}

