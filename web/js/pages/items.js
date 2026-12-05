// Items: add arrivals/restocks and manage each item's batches.
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, isSunday, toSellingDay, peso, int, plural, sellingDaysBetween } from "../format.js";
import { loadSort, sortControl, sortHeader, sortRows } from "../sort.js";
import { toast, showError, confirmDialog, promptDialog, openDialog, priceChip, menuButton, field, pageHead, stockMeter } from "../ui.js";

let ctx = null;
let root = null;
let data = null;
let tableHost = null;
const sortState = loadSort("items");
let sorter = null;
const draft = { name: "", inventory: "", date: "", price: "" };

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
  const r = await call("get_items");
  if (!root) return;
  if (r.error) return showError(r);
  data = r;
  ctx.setHasItems(r.rows.length > 0);
  render();
}

function render() {
  clear(root);
  const inStock = data.rows.reduce((a, r) => a + (r.stock_left || 0), 0);
  root.append(
    pageHead("Items",
      data.rows.length ? `${plural(data.rows.length, "item")} on the price list · ${plural(inStock, "piece")} in stock` : "Add your first arrival to get started.",
      data.rows.length ? sorter.el : null),
    addForm());
  tableHost = h("div", { class: "table-card" });
  if (data.rows.length) {
    root.append(h("h2", { class: "visually-hidden" }, "All items"), tableHost);
    renderTable();
  }
}

// ------------------------------------------------------------------ add arrival

function addForm() {
  const listId = "item-names";
  const names = h("datalist", { id: listId }, data.names.map((n) => h("option", { value: n })));
  const name = h("input", { class: "nb-input", type: "text", list: listId, value: draft.name, maxlength: 60, autocomplete: "off", placeholder: "e.g. Floral dress", required: true });
  const inventory = h("input", { class: "nb-input num", type: "number", min: 1, step: 1, value: draft.inventory, placeholder: "e.g. 120", required: true });
  const date = h("input", { class: "nb-input", type: "date", value: draft.date, required: true });
  const price = h("input", { class: "nb-input num", type: "number", min: 25, step: 25, value: draft.price, placeholder: "Multiple of 25", required: true, "aria-label": "Arrival price in pesos" });
  const hint = h("div", { class: "form-hint-row nb-hint" });
  const err = (msg) => { hint.replaceChildren(h("span", { class: "nb-hint nb-hint-error" }, msg)); };
  const note = (msg) => { hint.replaceChildren(msg ? h("span", null, msg) : ""); };

  name.addEventListener("input", () => {
    draft.name = name.value;
    const existing = data.names.find((n) => n.toLowerCase() === name.value.trim().toLowerCase());
    note(existing ? `${existing} is already on the list — this adds a new batch (restock).` : "");
  });
  inventory.addEventListener("input", () => { draft.inventory = inventory.value; });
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
  const form = h("form", { class: "add-form", novalidate: true },
    field("Item name", name), field("Pieces", inventory), field("Arrival date", date),
    field("Arrival price", h("div", { class: "nb-input-affix" }, h("span", { class: "affix", "aria-hidden": "true" }, "₱"), price)),
    h("div", { class: "form-actions" }, submit, hint), names);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const n = name.value.trim();
    const inv = Number(inventory.value);
    const p = Number(price.value);
    if (!n) return err("Type the item's name.");
    if (!Number.isInteger(inv) || inv < 1) return err("Initial inventory must be a whole number of pieces (1 or more).");
    if (!date.value) return err("Pick the arrival date.");
    if (!Number.isInteger(p) || p < 25 || p % 25) return err("Arrival price must be ₱25, ₱50, ₱75 … (a multiple of ₱25).");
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
            preview.prev_sold_out ? null : h("dd", null, plural(preview.remaining, "piece"))),
          confirmText: "Add batch",
        });
        if (!ok) return;
      }
      const r = await call("add_arrival", n, inv, date.value, p);
      if (r.error) return err(r.error);
      toast(r.batch_num > 1 ? `Added batch ${r.batch_num} of ${preview.name}.` : `Added ${n}.`);
      draft.name = "";
      draft.inventory = "";
      draft.price = "";
      await load();
      const again = root && root.querySelector(".add-form input");
      if (again) again.focus();
    } finally {
      submit.disabled = false;
    }
  });
  return h("section", { class: "nb-card add-card", "aria-label": "Add arrival" },
    h("div", { class: "nb-card-head nb-tone-yellow" }, icon("package", 22), "Add arrival",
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
      priceCell = h("span", { class: row.status === "Sold out" ? "chip-sold-out" : "nb-badge nb-tone-mint" }, row.status);
    }
    const nb = row.next_batch;
    const next = nb ? h("div", { class: "item-name" },
      h("span", null, `Batch ${nb.batch_num} · ${plural(nb.initial_inventory, "pc")} at ${peso(nb.arrival_price)}`),
      h("span", { class: "sub" }, `From ${nb.tentative ? "~" : ""}${fmtDay(nb.start_date)}`)) : h("span", { class: "steady" }, "None planned");
    tbody.append(h("tr", null,
      h("th", { scope: "row" }, h("div", { class: "item-name" }, h("span", null, row.name),
        row.batch_count > 1 ? h("span", { class: "sub" }, `Batch ${row.batch_num} of ${row.batch_count}`) : null)),
      h("td", null, arrival),
      h("td", { class: "r num" }, peso(row.arrival_price)),
      h("td", { class: "r" }, h("span", { class: "frac" }, int(row.sold), h("span", { class: "of" }, ` / ${int(row.initial_inventory)}`))),
      h("td", null, h("span", { class: "stock" }, stockMeter(row.stock_left, row.initial_inventory), int(row.stock_left))),
      h("td", { class: "r" }, priceCell),
      h("td", { class: "next-batch" }, next),
      h("td", { class: "row-menu-cell" }, menuButton(`Actions for ${row.name}`, [
        { label: "Rename", icon: "pencil", run: () => rename(row) },
        { label: "Correct sales", icon: "list", run: () => correctSales(row) },
        row.can_delete_newest ? { label: "Delete newest batch", icon: "layers", run: () => deleteNewest(row) } : null,
        "sep",
        { label: "Delete item", icon: "trash", danger: true, run: () => deleteItem(row) },
      ]))));
  }
  const th = (label, cls, key) => h("th", { scope: "col", class: cls }, key ? sortHeader(label, key, sortState, sorter) : label);
  clear(tableHost).append(h("div", { class: "table-scroll" }, h("table", { class: "grid items" },
    h("thead", null, h("tr", null,
      th("Item", "", "name"), th("Arrived", "", "arrival"), th("Start price", "r"),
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
      const tabs = h("div", { class: "batch-tabs segmented", role: "group", "aria-label": "Batch" });
      const tableWrap = h("div", { class: "corrections-scroll" });
      const total = h("span", { class: "nb-badge nb-tone-neutral" });
      const saveBtn = h("button", { type: "button", class: "nb-btn" }, icon("save", 18), "Save corrections");
      const info = h("p", { class: "small muted" });

      function paintTotal() {
        const vals = values.get(batch.batch_id);
        const sum = vals.reduce((a, v) => a + (v === "" ? 0 : Number(v)), 0);
        total.textContent = `Total ${int(sum)} of ${int(batch.initial_inventory)} pieces`;
        const over = sum > batch.initial_inventory;
        total.className = `nb-badge ${over ? "nb-tone-red" : sum === batch.initial_inventory ? "nb-tone-green" : "nb-tone-neutral"}`;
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
            h("td", null, d.has_entry ? h("span", { class: "muted small" }, "Saved") : h("span", { class: "nb-badge nb-tone-yellow" }, "No entry")),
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
