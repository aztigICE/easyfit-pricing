// Excel report: pick a date, preview what's inside, download the .xlsx.
import { h, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call, downloadBase64 } from "../api.js";
import { fmtDay, isSunday, toSellingDay, plural } from "../format.js";
import { loadSort, SORT_KEYS } from "../sort.js";
import { toast, showError } from "../ui.js";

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
  const r = await call("get_report_preview", reportDate);
  if (!root) return;
  if (r.error) return showError(r);
  preview = r;
  render();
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
  const download = h("button", { type: "button", class: "nb-btn nb-btn-lg", disabled: !preview.items, onclick: () => doDownload(download) },
    icon("download", 22), "Download Excel report");
  root.append(
    h("div", { class: "page-head" },
      h("div", { class: "page-head-titles" }, h("h1", null, "Excel report"),
        h("p", { class: "muted" }, "A printable workbook of today's prices, the past month and the month ahead.")),
      h("div", { class: "page-head-actions" },
        h("label", { class: "nb-field" }, h("span", { class: "nb-label" }, "Report date"), input, note),
        h("button", { type: "button", class: "nb-btn nb-btn-secondary", disabled: !reportDate, onclick: () => { reportDate = null; load(); } }, "Today"))),
    h("div", { class: "report-grid" },
      h("section", { class: "nb-card" },
        h("div", { class: "nb-card-head nb-tone-yellow" }, icon("sheet", 22), preview.filename),
        h("div", { class: "nb-card-body stack" },
          h("dl", { class: "dl" },
            h("dt", null, "Report date"), h("dd", null, fmtDay(preview.report_date, true)),
            h("dt", null, "Items"), h("dd", null, plural(preview.items, "item")),
            h("dt", null, "Past month"), h("dd", null, preview.history_days ? `${fmtDay(preview.history_from)} – ${fmtDay(preview.history_to, true)} (${plural(preview.history_days, "selling day")})` : "—"),
            h("dt", null, "Next month"), h("dd", null, preview.outlook_days ? `${fmtDay(preview.outlook_from)} – ${fmtDay(preview.outlook_to, true)} (${plural(preview.outlook_days, "selling day")})` : "—"),
            h("dt", null, "Expected markdowns"), h("dd", null, plural(preview.outlook_markdowns, "markdown")),
            h("dt", null, "Order"), h("dd", null, `Same as Items: ${sortMeta.label}, ${sortMeta[sort.dir]}`)),
          preview.items ? null : h("div", { class: "nb-alert nb-tone-neutral" }, "No items to report yet."),
          h("div", null, download))),
      h("section", { class: "nb-card" },
        h("div", { class: "nb-card-head" }, "What's inside"),
        h("div", { class: "nb-card-body stack" },
          h("ul", { class: "sheet-list" },
            h("li", null, h("strong", null, "Price list"), h("span", { class: "small muted" }, `Every item's price on ${fmtDay(preview.report_date)}, stock, suggested price, and the next price with its reason.`)),
            h("li", null, h("strong", null, "Price history"), h("span", { class: "small muted" }, "Daily prices over the past month. Pink cells are markdowns.")),
            h("li", null, h("strong", null, "Price outlook"), h("span", { class: "small muted" }, "Expected prices for the next month if nothing more sells."))),
          h("p", { class: "small muted" }, "Prints landscape, one page wide. Names are stored as plain text.")))));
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
