// Performance: one item's active batch — stat cards, price staircase and daily sales bars.
import { h, s, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, fmtShort, peso, pesoCents, int, pct, plural } from "../format.js";
import { showError, priceChip, showTip, hideTip } from "../ui.js";

let ctx = null;
let root = null;
let itemId = null;
let data = null;

export async function mount(container, c) {
  ctx = c;
  root = container;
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
  const r = await call("get_performance", itemId);
  if (!root) return;
  if (r.error) {
    if (itemId !== null) { itemId = null; return load(); }
    return showError(r);
  }
  data = r;
  if (r.item) itemId = r.item.item_id;
  render();
}

function stat(label, value, sub) {
  return h("div", { class: "nb-card stat" },
    h("span", { class: "nb-label" }, label),
    h("span", { class: "stat-value" }, value),
    h("span", { class: "stat-sub" }, sub));
}

function render() {
  clear(root);
  if (!data.item) { root.append(ctx.noItems()); return; }
  const it = data.item;
  const st = it.stats;
  const picker = h("select", { class: "nb-input", "aria-label": "Item" },
    data.items.map((o) => h("option", { value: String(o.item_id), selected: o.item_id === it.item_id }, o.name)));
  picker.addEventListener("change", () => { itemId = Number(picker.value); load(); });

  root.append(
    h("div", { class: "page-head" },
      h("div", { class: "page-head-titles" }, h("h1", null, "Performance"),
        h("p", { class: "muted" }, `${it.name} · batch ${it.batch_num}${it.batch_count > 1 ? ` of ${it.batch_count}` : ""} · ${plural(it.initial_inventory, "piece")} at ${peso(it.arrival_price)} · on sale from ${fmtDay(it.start_date, true)}`)),
      h("div", { class: "page-head-actions" }, h("label", { class: "nb-field" }, h("span", { class: "nb-label" }, "Item"), picker))),
    h("div", { class: "stats" },
      stat("Sold", int(st.sold), `${pct(st.sold / st.inventory)} of ${int(st.inventory)} pieces · ${int(st.inventory - st.sold)} left`),
      stat("Average per day", st.selling_days ? st.average_per_day.toFixed(1) : "—", st.selling_days ? `pieces over ${plural(st.selling_days, "selling day")}` : "no selling days yet"),
      stat("Markdowns", int(st.markdowns), st.markdowns ? `${peso(it.arrival_price)} → ${peso(lastPrice(it))}` : "still at the arrival price"),
      h("div", { class: "nb-card stat" },
        h("span", { class: "nb-label" }, "Price today"),
        h("span", { class: "stat-value" }, st.price_today !== null ? priceChip(st.price_today, it.old_price) : h("span", { class: "chip-sold-out" }, it.status)),
        h("span", { class: "stat-sub" }, it.next_price !== null ? `Next ${peso(it.next_price)} · ${it.next_reason}` : it.next_reason))),
    h("div", { class: "charts" },
      h("section", { class: "nb-card chart-card" },
        h("div", { class: "nb-card-head" }, icon("chart", 22), "Price"),
        h("div", { class: "nb-card-body" }, priceChart(it), legend())),
      h("section", { class: "nb-card chart-card" },
        h("div", { class: "nb-card-head" }, icon("receipt", 22), "Pieces sold per day"),
        h("div", { class: "nb-card-body" }, barChart(it)))));
}

function lastPrice(it) {
  return it.days.length ? it.days[it.days.length - 1].price : it.arrival_price;
}

// ------------------------------------------------------------------ chart geometry

const W = 1000;
const PL = 64;
const PR = 20;

function scaleX(n) {
  const step = (W - PL - PR) / Math.max(n, 1);
  return { step, x: (i) => PL + i * step };
}

function niceTicks(max, count = 4) {
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((m) => m >= raw) || raw;
  const ticks = [];
  for (let v = 0; v <= max + 1e-9; v += step) ticks.push(Math.round(v * 100) / 100);
  return ticks;
}

function xLabels(dates, x, step, H, PB) {
  const every = Math.max(1, Math.ceil(dates.length / 10));
  return dates.map((d, i) => (i % every === 0
    ? s("text", { class: "tick", x: x(i) + step / 2, y: H - PB + 18, "text-anchor": "middle", text: fmtShort(d) })
    : null));
}

function priceChart(it) {
  const H = 340;
  const PT = 16;
  const PB = 32;
  const days = it.days;
  const proj = it.projection;
  const all = [...days.map((d) => ({ ...d, projected: false })), ...proj.map((p) => ({ ...p, projected: true }))];
  if (!all.length) return h("p", { class: "muted" }, "No prices to show yet.");
  const n = all.length;
  const { step, x } = scaleX(n);
  const maxP = Math.max(it.arrival_price, ...all.map((d) => d.price));
  const yMax = niceTicks(maxP).slice(-1)[0] < maxP ? maxP : niceTicks(maxP).slice(-1)[0];
  const y = (p) => PT + (1 - p / yMax) * (H - PT - PB);

  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Price of ${it.name} by selling day` });
  for (const t of niceTicks(yMax)) {
    svg.append(s("line", { class: "gridline", x1: PL, x2: W - PR, y1: y(t), y2: y(t) }),
      s("text", { class: "tick", x: PL - 8, y: y(t) + 4, "text-anchor": "end", text: peso(t) }));
  }
  svg.append(s("line", { class: "axis", x1: PL, x2: PL, y1: PT, y2: H - PB }),
    s("line", { class: "axis", x1: PL, x2: W - PR, y1: H - PB, y2: H - PB }));
  svg.append(...xLabels(all.map((d) => d.date), x, step, H, PB).filter(Boolean));

  // staircase: actual (solid) then projection (dashed)
  const stair = (list, offset) => {
    if (!list.length) return "";
    let path = `M ${x(offset)} ${y(list[0].price)}`;
    list.forEach((d, i) => {
      if (i > 0) path += ` V ${y(d.price)}`;
      path += ` H ${x(offset + i + 1)}`;
    });
    return path;
  };
  if (days.length) {
    const sugg = [`M ${x(0)} ${y(it.arrival_price)}`, ...days.map((d, i) => `L ${x(i + 1)} ${y(d.suggested_price)}`)].join(" ");
    svg.append(s("path", { class: "sugg-line", d: sugg }));
  }
  if (proj.length) {
    const k = days.length;
    let d = k ? `M ${x(k)} ${y(days[k - 1].price)} V ${y(proj[0].price)}` : `M ${x(0)} ${y(proj[0].price)}`;
    d += ` H ${x(k + 1)}`;
    proj.slice(1).forEach((p, j) => { d += ` V ${y(p.price)} H ${x(k + j + 2)}`; });
    svg.append(s("path", { class: "proj-line", d }));
  }
  if (days.length) svg.append(s("path", { class: "price-line", d: stair(days, 0) }));

  // today marker
  const todayIdx = all.findIndex((d) => d.date >= ctx.priceDate);
  if (todayIdx >= 0) {
    svg.append(s("line", { class: "today-line", x1: x(todayIdx), x2: x(todayIdx), y1: PT, y2: H - PB }),
      s("text", { class: "today-label", x: x(todayIdx) + 4, y: PT + 10, text: "Today" }));
  }
  // markdown dots
  all.forEach((d, i) => {
    if (d.dropped_today) svg.append(s("circle", { class: "md-dot", cx: x(i), cy: y(d.price), r: d.projected ? 5 : 7 }));
  });
  // hover columns
  all.forEach((d, i) => {
    const rect = s("rect", { class: "hit", x: x(i), y: PT, width: step, height: H - PT - PB });
    const lines = () => [
      fmtDay(d.date, true),
      `Price ${peso(d.price)}${d.dropped_today ? " · marked down" : ""}`,
      d.projected ? "Forecast if nothing more sells" : `${plural(d.pieces_sold, "piece")} sold${d.has_entry ? "" : " (no entry)"}`,
      d.projected ? null : `Suggested after the day ${pesoCents(d.suggested_price)}`,
    ];
    rect.addEventListener("mousemove", (e) => showTip(rect, lines(), e.clientX, e.clientY));
    rect.addEventListener("mouseleave", () => hideTip(rect));
    svg.append(rect);
  });
  return svg;
}

function legend() {
  const sample = (cls, extra) => s("svg", { width: 28, height: 12, viewBox: "0 0 28 12", "aria-hidden": "true", class: "chart legend-sample" },
    extra || s("path", { class: cls, d: "M 1 6 H 27" }));
  return h("div", { class: "chart-legend" },
    h("span", null, sample("price-line"), "Price (saved sales)"),
    h("span", null, sample("proj-line"), "Forecast to ₱10 if nothing more sells"),
    h("span", null, sample("sugg-line"), "Suggested price"),
    h("span", null, sample(null, s("circle", { class: "md-dot", cx: 14, cy: 6, r: 5 })), "Markdown"));
}

function barChart(it) {
  const days = it.days;
  if (!days.length) return h("p", { class: "muted" }, "No selling days counted yet — bars appear after the first day.");
  const H = 200;
  const PT = 12;
  const PB = 32;
  const n = days.length + it.projection.length;
  const { step, x } = scaleX(n);
  const maxSold = Math.max(1, ...days.map((d) => d.pieces_sold));
  const ticks = niceTicks(maxSold, 3).filter((t) => Number.isInteger(t));
  const yMax = Math.max(maxSold, ticks[ticks.length - 1] || 1);
  const y = (v) => PT + (1 - v / yMax) * (H - PT - PB);
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Pieces of ${it.name} sold per day` });
  for (const t of ticks) {
    svg.append(s("line", { class: "gridline", x1: PL, x2: W - PR, y1: y(t), y2: y(t) }),
      s("text", { class: "tick", x: PL - 8, y: y(t) + 4, "text-anchor": "end", text: int(t) }));
  }
  svg.append(s("line", { class: "axis", x1: PL, x2: PL, y1: PT, y2: H - PB }),
    s("line", { class: "axis", x1: PL, x2: W - PR, y1: H - PB, y2: H - PB }));
  svg.append(...xLabels(days.map((d) => d.date), x, step, H, PB).filter(Boolean));
  const bw = Math.max(3, Math.min(step * 0.7, 40));
  days.forEach((d, i) => {
    const top = d.pieces_sold ? y(d.pieces_sold) : H - PB - 3;
    const bar = s("rect", { class: ["bar", !d.pieces_sold && "zero"], x: x(i) + (step - bw) / 2, y: top, width: bw, height: H - PB - top });
    const hit = s("rect", { class: "hit", x: x(i), y: PT, width: step, height: H - PT - PB });
    const lines = () => [fmtDay(d.date, true), `${plural(d.pieces_sold, "piece")} sold at ${peso(d.price)}`,
      d.has_entry ? `${int(d.stock_left)} left after the day` : "No entry saved — counted as 0"];
    hit.addEventListener("mousemove", (e) => { bar.classList.add("hover"); showTip(hit, lines(), e.clientX, e.clientY); });
    hit.addEventListener("mouseleave", () => { bar.classList.remove("hover"); hideTip(hit); });
    svg.append(bar, hit);
  });
  return svg;
}
