// Excel report: pick a date, preview what's inside, download the .xlsx.
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call, downloadBase64 } from "../api.js";
import { fmtDay, isSunday, toSellingDay, peso, int, plural } from "../format.js";
import { loadSort, SORT_KEYS } from "../sort.js";
import { toast, showError, pageHead, field } from "../ui.js";

let ctx = null;
let root = null;
let reportDate = null;   // null = follow today
let preview = null;
let busy = false;

export async function mount(container, c) {
  ctx = c;
  root = container;
  await load();
}

export function unmount() {
  root = null;
}

export function onRollover(prev) {
  if (reportDate === prev) reportDate = null;
  load();
}

async function load() {
  const sort = loadSort("items");
  const r = await call("get_report_preview", reportDate, sort.key, sort.dir);
  if (!root) return;
  if (r.error) return showError(r);
  preview = r;
  render();
}

function range(from, to, days) {
  if (!days) return "—";
  return [`${fmtDay(from)} – ${fmtDay(to, true)}`, h("span", { class: "muted" }, ` · ${plural(days, "selling day")}`)];
}

function render() {
  clear(root);
  const sort = loadSort("items");
  const sortMeta = SORT_KEYS.find((k) => k.key === sort.key);
  const input = h("input", { class: "nb-input", type: "date", value: preview.report_date, "aria-label": "Report date" });
  const note = h("span", { class: "nb-hint" });
  input.addEventListener("change", () => {
    if (!input.value) return;
    if (isSunday(input.value)) {
      note.textContent = "Closed on Sundays — using Monday.";
      input.value = toSellingDay(input.value);
    }
    reportDate = input.value;
    load();
  });
  const download = h("button", { type: "button", class: "nb-btn nb-btn-ink nb-btn-block", disabled: !preview.items, onclick: () => doDownload(download) },
    icon("download", 22), "Download Excel report");
  const sheets = [
    ["1", "yellow", "Price list", `Every item's price on ${fmtDay(preview.report_date)}, stock, suggested price, and the next price with its reason.`],
    ["2", "pink", "Price history", "Daily prices over the past month. Pink cells are markdowns."],
    ["3", "mint", "Price outlook", "Expected prices for the next month if nothing more sells."],
  ];

  root.append(
    pageHead("Excel report", "A printable workbook of today's prices, the past month and the month ahead.",
      h("div", { class: "date-control" },
        field("Report date", input, note),
        h("button", { type: "button", class: "nb-btn nb-btn-secondary", disabled: !reportDate, onclick: () => { reportDate = null; load(); } }, "Today"))),
    h("div", { class: "report-grid" },
      h("section", { class: "nb-card report-card" },
        h("div", { class: "file-head" },
          h("span", { class: "file-icon", "aria-hidden": "true" }, h("span", null, "XLSX")),
          h("div", null,
            h("div", { class: "file-title" }, preview.filename),
            h("div", { class: "file-sub" }, "3 sheets · landscape · one page wide"))),
        h("div", { class: "nb-card-body" },
          h("dl", { class: "dl" },
            h("dt", null, "Report date"), h("dd", null, fmtDay(preview.report_date, true)),
            h("dt", null, "Items"), h("dd", null, plural(preview.items, "item")),
            h("dt", null, "Past month"), h("dd", null, range(preview.history_from, preview.history_to, preview.history_days)),
            h("dt", null, "Next month"), h("dd", null, range(preview.outlook_from, preview.outlook_to, preview.outlook_days)),
            h("dt", null, "Expected markdowns"), h("dd", null, h("span", { class: "count-chip" }, int(preview.outlook_markdowns)),
              preview.outlook_markdowns === 1 ? "markdown" : "markdowns"),
            h("dt", null, "Order"), h("dd", null, `Same as Items · ${sortMeta.label}, ${sortMeta[sort.dir]}`)),
          preview.items ? null : h("div", { class: "nb-alert nb-tone-neutral" }, "No items to report yet."),
          download)),
      h("section", { class: "inside", "aria-label": "What's inside" },
        h("span", { class: "label" }, "What's inside · 3 sheets"),
        sheets.map(([n, tone, title, text]) => h("div", { class: "sheet-card" },
          h("span", { class: ["sheet-num", `nb-tone-${tone}`] }, n),
          h("div", null, h("h3", null, title), h("p", null, text)))),
        sheetPreview(),
        h("p", { class: "preview-caption" }, "Preview of sheet 1. Prints landscape, one page wide. Names are stored as plain text."))));
}

function sheetPreview() {
  const rows = preview.sheet_rows || [];
  const body = rows.map((r) => h("tr", null,
    h("td", null, r.name),
    h("td", { class: ["r", r.marked_down && "md"] }, r.price !== null ? peso(r.price) : (r.status || "—")),
    h("td", { class: "r" }, int(r.stock_left)),
    h("td", { class: "r" }, r.next_price !== null ? peso(r.next_price) : "—")));
  if (preview.sheet_more) body.push(h("tr", { class: "more" }, h("td", { colspan: "4" }, `+ ${plural(preview.sheet_more, "more item")}`)));
  if (!rows.length) body.push(h("tr", { class: "more" }, h("td", { colspan: "4" }, "No items yet")));
  return h("div", { class: "sheet-preview" },
    h("table", null,
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Item"), h("th", { scope: "col", class: "r" }, "Today"),
        h("th", { scope: "col", class: "r" }, "Stock"), h("th", { scope: "col", class: "r" }, "Next"))),
      h("tbody", null, body)),
    h("div", { class: "sheet-tabs", "aria-hidden": "true" },
      h("span", { class: "on" }, "Price list"), h("span", null, "Price history"), h("span", null, "Price outlook")));
}

async function doDownload(btn) {
  if (busy) return;
  busy = true;
  btn.disabled = true;
  const sort = loadSort("items");
  try {
    if (ctx.mode === "desktop") {
      const r = await call("save_report", preview.report_date, sort.key, sort.dir);
      if (r.cancelled) return;
      if (r.error) return showError(r);
      toast(`Saved ${r.filename}`, { action: { label: "Open folder", icon: "folder", run: () => call("open_export_folder") } });
    } else {
      const r = await call("download_report", preview.report_date, sort.key, sort.dir);
      if (r.error) return showError(r);
      downloadBase64(r.filename, r.data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
      toast(`Downloaded ${r.filename}`);
    }
  } finally {
    busy = false;
    btn.disabled = false;
  }
}
