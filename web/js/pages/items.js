// Items: add arrivals/restocks and manage each item's batches.
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, isSunday, toSellingDay, nextSellingDay, peso, int, plural, sellingDaysBetween } from "../format.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { toast, showError, confirmDialog, promptDialog, openDialog, priceChip, menuButton, field, pageHead, stockMeter } from "../ui.js";

let ctx = null;
let root = null;
let data = null;
let tableHost = null;
const sortState = loadSort("items");
let sorter = null;
const draft = { name: "", inventory: "", date: "", price: "", cost: "", bale: "" };
let baleNames = [];
const MAX_COST = 100000000;

export async function mount(container, c) {
  ctx = c;
  root = container;
  if (!draft.date) draft.date = toSellingDay(ctx.today);
  sorter = sortControl("items", sortState, renderTable);
  await load();
}

export function unmount() {
  root = null;
}

export function onRollover() {
  if (!draft.date || draft.date < ctx.today) draft.date = toSellingDay(ctx.today);
  load();
}

async function load() {
  const [r, bales] = await Promise.all([call("get_items"), call("list_bale_names")]);
  if (!root) return;
  if (r.error) return showError(r);
  data = r;
  baleNames = bales.error ? [] : bales.names;
  ctx.setHasItems(r.rows.length > 0);
  render();
}

function render() {
  clear(root);
  const inStock = data.rows.filter((r) => r.status !== "Closed").reduce((a, r) => a + (r.stock_left || 0), 0);
  root.append(
    pageHead("Items",
      data.rows.length ? `${plural(data.rows.length, "item")} on the price list · ${plural(inStock, "piece")} in stock` : "Add your first arrival to get started.",
      data.rows.length ? sorter.el : null),
    addForm());
  tableHost = h("div", { class: "table-card" });
  if (data.rows.length) {
    root.append(h("h2", { class: "visually-hidden" }, "All items"), missingNotice() || "", tableHost);
    renderTable();
  }
}

// ------------------------------------------------------------------ cost and bale (records only)

function collapse(text) {
  return text.trim().split(/\s+/).join(" ");
}

/** Bale names match ignoring case and extra spaces, the same way the app stores them. */
function baleKey(text) {
  return collapse(text).toLowerCase();
}

function knownBale(text) {
  const key = baleKey(text);
  return key ? baleNames.find((n) => baleKey(n) === key) : undefined;
}

function baleList(id) {
  return h("datalist", { id }, baleNames.map((n) => h("option", { value: n })));
}

function baleInput(value, listId, label) {
  const input = h("input", { class: "nb-input bale-input", type: "text", value, maxlength: 60, autocomplete: "off", placeholder: "Optional", "aria-label": label });
  if (baleNames.length) input.setAttribute("list", listId);
  return input;
}

function costInput(value, label) {
  return h("input", { class: "nb-input num", type: "text", inputmode: "numeric", value, maxlength: 11, autocomplete: "off", placeholder: "Optional", "aria-label": label });
}

function pesoAffix(input) {
  return h("div", { class: "nb-input-affix" }, h("span", { class: "affix", "aria-hidden": "true" }, "₱"), input);
}

/** "" → null (not entered); otherwise a whole number of pesos, or an error message. */
function readCost(text) {
  const t = text.trim().replace(/,/g, "");
  if (!t) return { value: null };
  if (!/^\d+$/.test(t) || Number(t) > MAX_COST) return { error: "Cost must be a whole number of pesos from ₱0 to ₱100,000,000." };
  return { value: Number(t) };
}

function missingNotice() {
  const n = data.missing_details || 0;
  if (!n) return null;
  return h("div", { class: "nb-callout details-callout" },
    h("span", null, `${plural(n, "arrival")} ${n === 1 ? "doesn't" : "don't"} have a cost or bale yet.`),
    h("button", { type: "button", class: "nb-btn nb-btn-link", onclick: fillMissing }, "Fill in"));
}

function fillMissing() {
  const arrivals = data.rows.flatMap((r) => r.arrivals
    .filter((a) => a.cost === null && a.bale_name === null)
    .map((a) => ({ ...a, name: r.name, batch_count: r.batch_count })));
  arrivals.sort((a, b) => a.name.localeCompare(b.name) || a.batch_num - b.batch_num);
  editDetails("Fill in cost and bale", arrivals);
}

function editItemDetails(row) {
  editDetails(`Cost and bale · ${row.name}`, row.arrivals.map((a) => ({ ...a, name: row.name, batch_count: row.batch_count })));
}

async function editDetails(title, arrivals) {
  const listId = "bale-names-edit";
  let savedAny = false;
  const saved = await openDialog({
    title, wide: true,
    build(close) {
      const lines = arrivals.map((a) => {
        const label = a.batch_count > 1 ? `${a.name}, batch ${a.batch_num}` : a.name;
        return { a, label, cost: costInput(a.cost === null ? "" : String(a.cost), `Cost of ${label}`), bale: baleInput(a.bale_name ?? "", listId, `Bale of ${label}`) };
      });
      const err = h("p", { class: "nb-hint nb-hint-error", role: "alert", hidden: true });
      const saveBtn = h("button", { type: "button", class: "nb-btn" }, icon("save", 18), "Save");
      const fail = (line, input, message) => {
        err.textContent = `${line.label}: ${message}`;
        err.hidden = false;
        input.setAttribute("aria-invalid", "true");
        input.focus();
      };
      saveBtn.addEventListener("click", async () => {
        err.hidden = true;
        const changes = [];
        for (const line of lines) {
          line.cost.removeAttribute("aria-invalid");
          line.bale.removeAttribute("aria-invalid");
          const cost = readCost(line.cost.value);
          if (cost.error) return fail(line, line.cost, cost.error);
          const bale = collapse(line.bale.value) || null;
          if (cost.value !== line.a.cost || bale !== line.a.bale_name) changes.push({ line, cost: cost.value, bale });
        }
        saveBtn.disabled = true;
        try {
          for (const c of changes) {
            const r = await call("update_arrival_details", c.line.a.batch_id, c.cost, c.bale);
            if (r.error) return fail(c.line, c.line.bale, r.error);
            c.line.a.cost = r.cost;
            c.line.a.bale_name = r.bale_name;
            savedAny = true;
          }
        } finally {
          saveBtn.disabled = false;
        }
        close(changes.length);
      });
      const tbody = h("tbody", null, lines.map((line) => h("tr", null,
        h("th", { scope: "row" }, h("div", { class: "item-name" },
          h("span", null, line.label),
          h("span", { class: "sub" }, `${fmtDay(line.a.arrival_date, true)} · ${plural(line.a.initial_inventory, "pc")} at ${peso(line.a.arrival_price)}${line.a.sold_out ? " · sold out" : line.a.closed_date ? " · closed" : ""}`))),
        h("td", null, pesoAffix(line.cost)),
        h("td", null, line.bale))));
      return {
        body: [
          h("p", null, "Records for your own reference. Prices never use them, and any box can stay empty."),
          h("div", { class: "corrections-scroll" }, h("table", { class: "grid details-grid" },
            h("thead", null, h("tr", null, h("th", { scope: "col" }, "Arrival"), h("th", { scope: "col" }, "Cost"), h("th", { scope: "col" }, "Bale"))),
            tbody)),
          baleList(listId), err],
        foot: [h("button", { type: "button", class: "nb-btn nb-btn-secondary", onclick: () => close(0) }, "Cancel"), saveBtn],
        focus: lines.length ? lines[0].cost : saveBtn,
      };
    },
  });
  if (saved) toast(`Saved cost and bale for ${plural(saved, "arrival")}.`);
  if (savedAny || saved) load();
}

// ------------------------------------------------------------------ add arrival

function addForm() {
  const listId = "item-names";
  const names = h("datalist", { id: listId }, data.names.map((n) => h("option", { value: n })));
  const name = h("input", { class: "nb-input", type: "text", list: listId, value: draft.name, maxlength: 60, autocomplete: "off", placeholder: "e.g. Floral dress", required: true });
  const inventory = h("input", { class: "nb-input num", type: "number", min: 1, step: 1, value: draft.inventory, placeholder: "120", required: true });
  const date = h("input", { class: "nb-input", type: "date", value: draft.date, required: true });
  const price = h("input", { class: "nb-input num", type: "number", min: 25, step: 25, value: draft.price, placeholder: "Multiple of 25", required: true, "aria-label": "Arrival price in pesos" });
  const cost = costInput(draft.cost, "Cost in pesos, optional");
  const bale = baleInput(draft.bale, "bale-names", "Bale, optional");
  const hint = h("div", { class: "form-hint-row nb-hint" });
  const err = (msg) => { hint.replaceChildren(h("span", { class: "nb-hint nb-hint-error" }, msg)); };
  const note = (msg) => { hint.replaceChildren(msg ? h("span", null, msg) : ""); };

  name.addEventListener("input", () => {
    draft.name = name.value;
    const existing = data.names.find((n) => n.toLowerCase() === name.value.trim().toLowerCase());
    note(existing ? `${existing} is already on the list — this adds a new batch (restock).` : "");
  });
  inventory.addEventListener("input", () => { draft.inventory = inventory.value; });
  cost.addEventListener("input", () => { draft.cost = cost.value; });
  bale.addEventListener("input", () => {
    draft.bale = bale.value;
    const known = knownBale(bale.value);
    note(known && known !== collapse(bale.value) ? `This bale is already called ${known} — it will be saved that way.` : "");
  });
  price.addEventListener("input", () => { draft.price = price.value; });
  price.addEventListener("blur", () => {
    const v = Number(price.value);
    if (price.value && v > 0 && v % 25) {
      price.value = String(Math.max(25, Math.round(v / 25) * 25));
      draft.price = price.value;
      note(`Arrival prices go in ₱25 steps — rounded to ${peso(Number(price.value))}.`);
    }
  });
  date.addEventListener("change", () => {
    if (date.value && isSunday(date.value)) {
      const monday = toSellingDay(date.value);
      note(`Closed on Sundays — arrival moved to ${fmtDay(monday)}.`);
      date.value = monday;
    }
    draft.date = date.value;
  });

  const submit = h("button", { type: "submit", class: "nb-btn" }, icon("plus", 18), "Add arrival");
  const baleField = field("Bale", bale);
  baleField.classList.add("field-bale");
  const form = h("form", { class: "add-form", novalidate: true },
    field("Item name", name), field("Pieces", inventory), field("Arrival date", date),
    field("Arrival price", pesoAffix(price)), field("Cost", pesoAffix(cost)), baleField,
    submit, hint, names, baleList("bale-names"));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const n = name.value.trim();
    const inv = Number(inventory.value);
    const p = Number(price.value);
    if (!n) return err("Type the item's name.");
    if (!Number.isInteger(inv) || inv < 1) return err("Initial inventory must be a whole number of pieces (1 or more).");
    if (!date.value) return err("Pick the arrival date.");
    if (!Number.isInteger(p) || p < 25 || p % 25) return err("Arrival price must be ₱25, ₱50, ₱75 … (a multiple of ₱25).");
    const c = readCost(cost.value);
    if (c.error) { cost.focus(); return err(c.error); }
    const b = bale.value.trim() ? bale.value : null;
    submit.disabled = true;
    try {
      const preview = await call("preview_arrival", n, date.value);
      if (preview.error) return err(preview.error);
      if (preview.is_restock) {
        const ok = await confirmDialog({
          title: `Restock ${preview.name}?`,
          message: preview.message,
          details: h("dl", { class: "dl" },
            h("dt", null, "New batch"), h("dd", null, `Batch ${preview.batch_num}: ${plural(inv, "piece")} at ${peso(p)}`),
            h("dt", null, "Arrives"), h("dd", null, fmtDay(preview.arrival_date, true)),
            h("dt", null, preview.prev_sold_out ? "On sale from" : "On sale around"),
            h("dd", null, `${preview.prev_sold_out ? "" : "~"}${fmtDay(preview.start_date, true)}`),
            preview.prev_sold_out ? null : h("dt", null, "Old stock left"),
            preview.prev_sold_out ? null : h("dd", null, plural(preview.remaining, "piece")),
            c.value === null ? null : h("dt", null, "Cost"), c.value === null ? null : h("dd", null, peso(c.value)),
            b === null ? null : h("dt", null, "Bale"), b === null ? null : h("dd", null, knownBale(b) || collapse(b))),
          confirmText: "Add batch",
        });
        if (!ok) return;
      }
      const r = await call("add_arrival", n, inv, date.value, p, c.value, b);
      if (r.error) return err(r.error);
      toast(r.batch_num > 1 ? `Added batch ${r.batch_num} of ${preview.name}.` : `Added ${n}.`);
      draft.name = "";
      draft.inventory = "";
      draft.price = "";
      draft.cost = "";
      draft.bale = "";
      await load();
      const again = root && root.querySelector(".add-form input");
      if (again) again.focus();
    } finally {
      submit.disabled = false;
    }
  });
  return h("section", { class: "nb-card add-card", "aria-label": "Add arrival" },
    h("div", { class: "nb-card-head" }, h("h2", null, "Add arrival"),
      h("span", { class: "head-note" }, "New batches start at their arrival price and step down ₱25 at a time.")),
    h("div", { class: "nb-card-body" }, form));
}

// ------------------------------------------------------------------ table

function renderTable() {
  if (!tableHost || !data) return;
  const rows = sortRows(data.rows, sortState.key, sortState.dir);
  const tbody = h("tbody");
  for (const row of rows) {
    const today = ctx.today;
    let since;
    if (row.start_date > today) since = `On sale ${fmtDay(row.start_date)}`;
    else if (row.start_date === today) since = row.shifted ? "On sale today" : "Arrived today";
    else since = `${plural(sellingDaysBetween(row.start_date, today), "selling day")}${row.shifted ? ` · from ${fmtDay(row.start_date)}` : ""}`;
    const arrival = h("div", { class: "item-name" }, h("span", { class: "nowrap" }, fmtDay(row.arrival_date, true)), h("span", { class: "sub" }, since));
    let priceCell;
    if (row.price !== null) {
      const reason = row.next_reason === "Hold" ? "Hold tomorrow" : row.next_reason;
      priceCell = h("div", { class: "cell-stack" }, priceChip(row.price, row.old_price),
        h("span", { class: "reason" }, row.next_price !== null && row.next_price !== row.price
          ? `Next ${peso(row.next_price)} · ${row.next_reason}` : reason));
    } else {
      priceCell = h("span", { class: ["Sold out", "Closed"].includes(row.status) ? "chip-sold-out" : "nb-badge nb-tone-blue" }, row.status);
    }
    const details = row.cost === null && row.bale_name === null
      ? h("span", { class: "steady", title: "No cost or bale entered" }, "—")
      : h("div", { class: "item-name" }, h("span", { class: "num" }, peso(row.cost)), h("span", { class: "sub" }, row.bale_name ?? "—"));
    const nb = row.next_batch;
    const closable = row.arrivals.find((a) => a.can_close);
    const reopenable = row.arrivals.find((a) => a.can_reopen);
    const next = nb ? h("div", { class: "item-name" },
      h("span", null, `Batch ${nb.batch_num} · ${plural(nb.initial_inventory, "pc")} at ${peso(nb.arrival_price)}`),
      h("span", { class: "sub" }, `From ${nb.tentative ? "~" : ""}${fmtDay(nb.start_date)}`)) : h("span", { class: "steady" }, "None planned");
    tbody.append(h("tr", null,
      h("th", { scope: "row" }, h("div", { class: "item-name" }, h("span", null, row.name),
        row.batch_count > 1 ? h("span", { class: "sub" }, `Batch ${row.batch_num} of ${row.batch_count}`) : null)),
      h("td", null, arrival),
      h("td", { class: "r num" }, peso(row.arrival_price)),
      h("td", { class: "details" }, details),
      h("td", { class: "r", title: `${int(row.sold)} of ${plural(row.initial_inventory, "piece")} sold` }, int(row.sold)),
      h("td", null, h("span", { class: "stock" }, stockMeter(row.stock_left, row.initial_inventory), int(row.stock_left))),
      h("td", { class: "r" }, priceCell),
      h("td", { class: "next-batch" }, next),
      h("td", { class: "row-menu-cell" }, menuButton(`Actions for ${row.name}`, [
        { label: "Rename", icon: "pencil", run: () => rename(row) },
        { label: "Correct sales", icon: "list", run: () => correctSales(row) },
        { label: "Cost and bale", icon: "receipt", run: () => editItemDetails(row) },
        closable ? { label: "Close arrival", icon: "package", run: () => closeArrival(row, closable) } : null,
        reopenable ? { label: row.batch_count > 1 ? `Reopen batch ${reopenable.batch_num}` : "Reopen arrival", icon: "package", run: () => reopenArrival(row, reopenable) } : null,
        row.can_delete_newest ? { label: "Delete newest batch", icon: "layers", run: () => deleteNewest(row) } : null,
        "sep",
        { label: "Delete item", icon: "trash", danger: true, run: () => deleteItem(row) },
      ]))));
  }
  const th = (label, cls, key) => h("th", { scope: "col", class: cls }, key ? sortHeader(label, key, sortState, sorter) : label);
  clear(tableHost).append(h("div", { class: "table-scroll" }, h("table", { class: "grid items" },
    h("thead", null, h("tr", null,
      th("Item", "", "name"), th("Arrived", "", "arrival"), th("Start price", "r"), th("Cost · bale", ""),
      th("Sold", "r"), th("Stock left", "", "quantity"), th("Price today", "r", "price"), th("Next batch", ""),
      h("th", { scope: "col" }, h("span", { class: "visually-hidden" }, "Actions")))),
    tbody)));
}

// ------------------------------------------------------------------ actions

async function rename(row) {
  const value = await promptDialog({
    title: `Rename ${row.name}`, label: "New name", value: row.name,
    validate: (v) => (v.trim() ? null : "The name can't be empty."),
  });
  if (value === undefined) return;
  const r = await call("rename_item", row.item_id, value);
  if (r.error) return showError(r);
  toast(`Renamed to ${r.name}.`);
  load();
}

/** End an arrival that still has pieces left, so its restock can start. */
async function closeArrival(row, arrival) {
  const restock = row.arrivals.find((a) => a.batch_num === arrival.batch_num + 1);
  const which = row.batch_count > 1 ? `batch ${arrival.batch_num} of ${row.name}` : row.name;
  const closed = await openDialog({
    title: `Close ${which}?`,
    build(close) {
      const day = h("input", { class: "nb-input", type: "date", value: arrival.close_to, min: arrival.close_from, max: arrival.close_to });
      const after = h("p", { role: "status" });
      const err = h("div", { class: "nb-hint nb-hint-error", role: "alert" });
      const paint = () => {
        err.textContent = "";
        if (!day.value) { after.textContent = ""; return; }
        if (!restock) {
          after.textContent = `No restock is waiting. The next arrival you add can go on sale from ${fmtDay(nextSellingDay(day.value), true)}.`;
          return;
        }
        const next = nextSellingDay(day.value);
        const start = restock.arrival_date > next ? restock.arrival_date : next;
        after.textContent = `Batch ${restock.batch_num} (${plural(restock.initial_inventory, "piece")} at ${peso(restock.arrival_price)}) goes on sale ${fmtDay(start, true)}.`;
      };
      day.addEventListener("change", paint);
      paint();
      const ok = h("button", { type: "button", class: "nb-btn" }, "Close arrival");
      ok.addEventListener("click", async () => {
        if (!day.value) { err.textContent = "Pick the last day it was on sale."; return; }
        ok.disabled = true;
        const r = await call("close_arrival", arrival.batch_id, day.value);
        ok.disabled = false;
        if (r.error) { err.textContent = r.error; return; }
        close(r);
      });
      return {
        body: [
          h("p", null, `${plural(arrival.stock_left, "piece")} ${arrival.stock_left === 1 ? "is" : "are"} left. They stay on record as left over and don't count as sold.`),
          field("Last day on sale", day), after, err,
          h("p", { class: "small muted" }, "You can reopen it from the same menu until the next batch has sales.")],
        foot: [h("button", { type: "button", class: "nb-btn nb-btn-secondary", onclick: () => close(undefined) }, "Cancel"), ok],
        focus: ok,
      };
    },
  });
  if (!closed) return;
  toast(`Closed ${which} with ${plural(closed.stock_left, "piece")} left.`);
  load();
}

async function reopenArrival(row, arrival) {
  const which = row.batch_count > 1 ? `batch ${arrival.batch_num} of ${row.name}` : row.name;
  const waiting = row.batch_count > arrival.batch_num;
  const ok = await confirmDialog({
    title: `Reopen ${which}?`,
    message: `Its last ${plural(arrival.stock_left, "piece")} will be for sale again. Selling days since ${fmtDay(arrival.closed_date, true)} count as 0 sold, so its price may have stepped down.`
      + (waiting ? " The newer batch goes back to waiting." : ""),
    confirmText: "Reopen",
  });
  if (!ok) return;
  const r = await call("reopen_arrival", arrival.batch_id);
  if (r.error) return showError(r);
  toast(`Reopened ${which}.`);
  load();
}

async function deleteNewest(row) {
  const nb = row.next_batch;
  const ok = await confirmDialog({
    title: "Delete newest batch?",
    message: `Remove the newest batch of ${row.name}${nb ? ` (batch ${nb.batch_num}, ${plural(nb.initial_inventory, "piece")} at ${peso(nb.arrival_price)})` : ""}? It has no sales. A backup is saved first.`,
    confirmText: "Delete batch", danger: true,
  });
  if (!ok) return;
  const r = await call("delete_newest_batch", row.item_id);
  if (r.error) return showError(r);
  toast(`Deleted batch ${r.deleted_batch} of ${row.name}.`);
  load();
}

async function deleteItem(row) {
  const ok = await confirmDialog({
    title: `Delete ${row.name}?`,
    message: `This removes ${row.name}, all ${plural(row.batch_count, "batch", "batches")} and every sale recorded for it. A backup of your data is saved first, so it can be brought back with Restore Backup.`,
    confirmText: "Delete item", danger: true,
  });
  if (!ok) return;
  const r = await call("delete_item", row.item_id);
  if (r.error) return showError(r);
  toast(`Deleted ${r.deleted}. A backup was saved first.`);
  load();
}

async function correctSales(row) {
  const r = await call("get_corrections", row.item_id);
  if (r.error) return showError(r);
  if (!r.batches.length) return toast("No batch of this item is on sale yet.", { tone: "info" });
  let batch = r.batches.find((b) => b.batch_id === r.current_batch_id) || r.batches[r.batches.length - 1];
  const values = new Map(r.batches.map((b) => [b.batch_id, b.days.map((d) => String(d.pieces_sold))]));

  await openDialog({
    title: `Correct sales · ${r.name}`, wide: true,
    build(close) {
      const tabs = h("div", { class: "batch-tabs nb-segmented", role: "group", "aria-label": "Batch" });
      const tableWrap = h("div", { class: "corrections-scroll" });
      const total = h("span", { class: "nb-badge nb-tone-grey" });
      const saveBtn = h("button", { type: "button", class: "nb-btn" }, icon("save", 18), "Save corrections");
      const info = h("p", { class: "small muted" });

      function paintTotal() {
        const vals = values.get(batch.batch_id);
        const sum = vals.reduce((a, v) => a + (v === "" ? 0 : Number(v)), 0);
        total.textContent = `Total ${int(sum)} of ${int(batch.initial_inventory)} pieces`;
        const over = sum > batch.initial_inventory;
        total.className = `nb-badge ${over ? "nb-tone-red" : sum === batch.initial_inventory ? "nb-tone-blue" : "nb-tone-grey"}`;
        saveBtn.disabled = over || !batch.days.length;
      }
      function paint() {
        tabs.replaceChildren(...(r.batches.length > 1 ? r.batches.map((b) => h("button", {
          type: "button", "aria-pressed": b.batch_id === batch.batch_id ? "true" : "false",
          onclick: () => { batch = b; paint(); },
        }, `Batch ${b.batch_num}`)) : []));
        tabs.hidden = r.batches.length < 2;
        info.textContent = `Batch ${batch.batch_num}: ${plural(batch.initial_inventory, "piece")} at ${peso(batch.arrival_price)}, on sale from ${fmtDay(batch.start_date, true)}. Change any day, then save — every price is recalculated.`;
        const vals = values.get(batch.batch_id);
        const inputs = [];
        const tbody = h("tbody", null, batch.days.map((d, i) => {
          const input = h("input", { class: "nb-input pieces", type: "text", inputmode: "numeric", value: vals[i], "aria-label": `Pieces sold on ${fmtDay(d.date)}` });
          input.addEventListener("input", () => {
            const v = input.value.replace(/[^\d]/g, "").replace(/^0+(?=\d)/, "");
            if (input.value !== v) input.value = v;
            vals[i] = v;
            input.classList.toggle("is-dirty", v !== String(d.pieces_sold));
            paintTotal();
          });
          input.addEventListener("keydown", (e) => {
            let to = null;
            if (e.key === "Enter" || e.key === "ArrowDown") to = i + 1;
            if (e.key === "ArrowUp") to = i - 1;
            if (to === null || !inputs[to]) return;
            e.preventDefault();
            inputs[to].focus();
            inputs[to].select();
          });
          inputs.push(input);
          return h("tr", null,
            h("th", { scope: "row" }, fmtDay(d.date, true)),
            h("td", { class: "r num" }, peso(d.price)),
            h("td", null, d.has_entry ? h("span", { class: "muted small" }, "Saved") : h("span", { class: "nb-badge nb-tone-grey" }, "No entry")),
            h("td", { class: "r" }, input));
        }));
        tableWrap.replaceChildren(batch.days.length
          ? h("table", { class: "grid" }, h("thead", null, h("tr", null,
            h("th", { scope: "col" }, "Date"), h("th", { scope: "col", class: "r" }, "Price"), h("th", { scope: "col" }, "Entry"),
            h("th", { scope: "col", class: "r" }, "Pieces sold"))), tbody)
          : h("p", { class: "nb-card-body muted" }, "No selling days have been counted for this batch yet."));
        paintTotal();
      }
      saveBtn.addEventListener("click", async () => {
        const vals = values.get(batch.batch_id);
        const entries = batch.days.map((d, i) => ({ date: d.date, pieces_sold: vals[i] === "" ? 0 : Number(vals[i]) }));
        saveBtn.disabled = true;
        const res = await call("save_corrections", batch.batch_id, entries);
        saveBtn.disabled = false;
        if (res.error) return showError(res);
        toast(`Sales for ${r.name} batch ${batch.batch_num} corrected.`);
        close(true);
      });
      paint();
      return {
        body: [tabs, info, tableWrap],
        foot: [h("span", { class: "spacer" }, total),
          h("button", { type: "button", class: "nb-btn nb-btn-secondary", onclick: () => close(false) }, "Cancel"), saveBtn],
      };
    },
  });
  load();
}
