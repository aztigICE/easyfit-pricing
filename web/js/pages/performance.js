// Performance: one item's active batch — stat cards, price staircase and daily sales bars.
import { h, s, clear } from "../dom.js";
import { icon } from "../icons.js";
import { call } from "../api.js";
import { fmtDay, fmtShort, peso, pesoCents, int, pct, plural } from "../format.js";
import { showError, showTip, hideTip, pageHead, statCard, field } from "../ui.js";

const FLOOR = 10;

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

function render() {
  clear(root);
  if (!data.item) { root.append(ctx.noItems()); return; }
  const it = data.item;
  const st = it.stats;
  const picker = h("select", { class: "nb-input", "aria-label": "Item" },
    data.items.map((o) => h("option", { value: String(o.item_id), selected: o.item_id === it.item_id }, o.name)));
  picker.addEventListener("change", () => { itemId = Number(picker.value); load(); });

  const batch = it.batch_count > 1 ? ` · batch ${it.batch_num} of ${it.batch_count}` : "";
  const since = it.start_date > ctx.today ? `on sale from ${fmtDay(it.start_date)}` : `on sale since ${fmtDay(it.start_date)}`;
  let todaySub = it.next_reason;
  if (it.next_price !== null && st.price_today !== null) {
    todaySub = it.next_price === st.price_today
      ? `Holds at ${peso(it.next_price)} tomorrow`
      : `${peso(it.next_price)} tomorrow · ${it.next_reason}`;
  }
  const priceToday = st.price_today !== null
    ? h("span", null, it.old_price ? h("s", { class: "old-price" }, peso(it.old_price)) : null, peso(st.price_today))
    : it.status;

  root.append(
    pageHead("Performance", `${it.name}${batch} · ${since} · ${plural(st.selling_days, "selling day")}`, field("Item", picker)),
    h("div", { class: "stats" },
      statCard("Sold", int(st.sold), `${pct(st.sold / st.inventory)} of ${int(st.inventory)} pieces · ${int(st.inventory - st.sold)} left`),
      statCard("Average per day", st.selling_days ? st.average_per_day.toFixed(1) : "—",
        st.selling_days ? `pieces over ${plural(st.selling_days, "selling day")}` : "no selling days yet"),
      statCard("Markdowns", int(st.markdowns), st.markdowns ? `${peso(it.arrival_price)} → ${peso(lastPrice(it))}` : "still at the arrival price"),
      statCard("Price today", priceToday, todaySub, it.old_price ? "pink" : "yellow")),
    h("div", { class: "charts" },
      h("section", { class: "nb-card chart-card" },
        h("div", { class: "nb-card-head" }, icon("chart", 22), "Price over time", h("span", { class: "head-note" }, floorNote(it))),
        h("div", { class: "nb-card-body" }, priceChart(it), legend())),
      h("section", { class: "nb-card chart-card" },
        h("div", { class: "nb-card-head" }, icon("bars", 22), "Pieces sold per day",
          it.days.length ? h("span", { class: "head-note" }, `${fmtShort(it.days[0].date)} – ${fmtShort(it.days[it.days.length - 1].date)}`) : null),
        h("div", { class: "nb-card-body" }, barChart(it)))));
}

function floorNote(it) {
  const hit = it.projection.find((p) => p.price === FLOOR);
  if (hit) return `Reaches ₱10 around ${fmtDay(hit.date)} if nothing more sells`;
  if (it.days.length && it.days[it.days.length - 1].price === FLOOR) return "At the ₱10 floor";
  return "";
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

function niceTicks(max, count = 3) {
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((m) => m >= raw) || raw;
  const ticks = [];
  for (let v = 0; v <= max + 1e-9; v += step) ticks.push(Math.round(v * 100) / 100);
  if (ticks[ticks.length - 1] < max) ticks.push(Math.round((ticks[ticks.length - 1] + step) * 100) / 100);
  return ticks;
}

function xLabels(dates, x, step, H, PB, todayISO) {
  const every = Math.max(1, Math.ceil(dates.length / 9));
  return dates.map((d, i) => {
    const isToday = d === todayISO;
    if (i % every !== 0 && !isToday) return null;
    if (!isToday && dates.indexOf(todayISO) >= 0 && Math.abs(dates.indexOf(todayISO) - i) < every / 2) return null;
    return s("text", { class: ["tick", isToday && "today"], x: x(i) + step / 2, y: H - PB + 22, "text-anchor": "middle", text: fmtShort(d) });
  });
}

function priceChart(it) {
  const H = 360;
  const PT = 44;
  const PB = 36;
  const days = it.days;
  const proj = it.projection;
  const all = [...days.map((d) => ({ ...d, projected: false })), ...proj.map((p) => ({ ...p, projected: true }))];
  if (!all.length) return h("p", { class: "muted" }, "No prices to show yet.");
  const n = all.length;
  const { step, x } = scaleX(n);
  const maxP = Math.max(it.arrival_price, ...all.map((d) => d.price));
  const ticks = niceTicks(maxP);
  const yMax = ticks[ticks.length - 1];
  const y = (p) => PT + (1 - p / yMax) * (H - PT - PB);
  const todayIdx = all.findIndex((d) => d.date >= ctx.priceDate);

  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Price of ${it.name} by selling day` });
  // shaded span of saved sales, up to today
  if (days.length) {
    const end = todayIdx >= 0 ? todayIdx : days.length;
    svg.append(s("rect", { class: "actual-area", x: PL, y: PT, width: Math.max(0, x(end) - PL), height: H - PT - PB }));
  }
  for (const t of ticks) {
    svg.append(s("line", { class: "gridline", x1: PL, x2: W - PR, y1: y(t), y2: y(t) }),
      s("text", { class: "tick", x: PL - 10, y: y(t) + 4, "text-anchor": "end", text: peso(t) }));
  }
  svg.append(s("line", { class: "axis", x1: PL, x2: PL, y1: PT, y2: H - PB }),
    s("line", { class: "axis", x1: PL, x2: W - PR, y1: H - PB, y2: H - PB }));
  svg.append(...xLabels(all.map((d) => d.date), x, step, H, PB, ctx.priceDate).filter(Boolean));

  // staircase: actual (solid, through today) then forecast (dashed)
  const cut = all.findIndex((d) => d.date > ctx.priceDate);
  const k = cut < 0 ? n : cut;
  if (k < n) {
    let d = k ? `M ${x(k)} ${y(all[k - 1].price)} V ${y(all[k].price)}` : `M ${x(0)} ${y(all[0].price)}`;
    d += ` H ${x(k + 1)}`;
    for (let j = k + 1; j < n; j += 1) d += ` V ${y(all[j].price)} H ${x(j + 1)}`;
    svg.append(s("path", { class: "proj-line", d }));
  }
  if (k > 0) {
    let d = `M ${x(0)} ${y(all[0].price)}`;
    for (let j = 0; j < k; j += 1) {
      if (j > 0) d += ` V ${y(all[j].price)}`;
      d += ` H ${x(j + 1)}`;
    }
    svg.append(s("path", { class: "price-line", d }));
  }

  // today marker with a tag
  if (todayIdx >= 0) {
    const tx = x(todayIdx);
    svg.append(s("line", { class: "today-line", x1: tx, x2: tx, y1: PT - 6, y2: H - PB }),
      s("g", { class: "today-tag" },
        s("rect", { x: tx - 34, y: PT - 32, width: 68, height: 24, rx: 3 }),
        s("text", { x: tx, y: PT - 15.5, "text-anchor": "middle", text: "TODAY" })));
  }
  // markdowns: made (pink) and planned (open)
  all.forEach((d, i) => {
    if (!d.dropped_today) return;
    const planned = i >= k;
    svg.append(s("circle", { class: planned ? "plan-dot" : "md-dot", cx: x(i), cy: y(d.price), r: planned ? 6 : 7.5 }));
  });
  // hover columns
  all.forEach((d, i) => {
    const rect = s("rect", { class: "hit", x: x(i), y: PT, width: step, height: H - PT - PB });
    const lines = () => [
      fmtDay(d.date, true),
      `Price ${peso(d.price)}${d.dropped_today ? " · marked down" : ""}`,
      d.projected ? (d.date === ctx.priceDate ? "Today's price" : "Forecast if nothing more sells") : `${plural(d.pieces_sold, "piece")} sold${d.has_entry ? "" : " (no entry)"}`,
      d.projected ? null : `Suggested after the day ${pesoCents(d.suggested_price)}`,
    ];
    rect.addEventListener("mousemove", (e) => showTip(rect, lines(), e.clientX, e.clientY));
    rect.addEventListener("mouseleave", () => hideTip(rect));
    svg.append(rect);
  });
  return svg;
}

function legend() {
  const sample = (child) => s("svg", { width: 30, height: 16, viewBox: "0 0 30 16", "aria-hidden": "true", class: "chart legend-sample" }, child);
  return h("div", { class: "chart-legend" },
    h("span", null, sample(s("path", { class: "price-line", d: "M 1 8 H 29" })), "Actual price"),
    h("span", null, sample(s("path", { class: "proj-line", d: "M 1 8 H 29" })), "Forecast if nothing more sells"),
    h("span", null, sample(s("circle", { class: "md-dot", cx: 15, cy: 8, r: 6 })), "Markdown made"),
    h("span", null, sample(s("circle", { class: "plan-dot", cx: 15, cy: 8, r: 5.5 })), "Planned markdown"));
}

function barChart(it) {
  const days = it.days;
  if (!days.length) return h("p", { class: "muted" }, "No selling days counted yet — bars appear after the first day.");
  const H = 190;
  const PT = 22;
  const PB = 34;
  const { step, x } = scaleX(days.length);
  const maxSold = Math.max(...days.map((d) => d.pieces_sold));
  const ticks = maxSold ? niceTicks(maxSold, 3).filter((t) => Number.isInteger(t)) : [];
  const yMax = Math.max(1, maxSold, ticks[ticks.length - 1] || 1);
  const y = (v) => PT + (1 - v / yMax) * (H - PT - PB);
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Pieces of ${it.name} sold per day` });
  for (const t of ticks) {
    svg.append(s("line", { class: "gridline", x1: PL, x2: W - PR, y1: y(t), y2: y(t) }),
      s("text", { class: "tick", x: PL - 10, y: y(t) + 4, "text-anchor": "end", text: int(t) }));
  }
  svg.append(s("line", { class: "axis", x1: PL, x2: W - PR, y1: H - PB, y2: H - PB }));
  const every = Math.max(1, Math.ceil(days.length / 12));
  days.forEach((d, i) => {
    if (i % every === 0) {
      const dt = new Date(`${d.date}T00:00:00`);
      const label = i === 0 || dt.getDate() === 1 ? fmtShort(d.date) : String(dt.getDate());
      svg.append(s("text", { class: "tick", x: x(i) + step / 2, y: H - PB + 22, "text-anchor": "middle", text: label }));
    }
  });
  const bw = Math.max(4, Math.min(step * 0.62, 44));
  days.forEach((d, i) => {
    const top = d.pieces_sold ? y(d.pieces_sold) : H - PB - 5;
    const bar = s("rect", { class: ["bar", !d.pieces_sold && "zero"], x: x(i) + (step - bw) / 2, y: top, width: bw, height: H - PB - top });
    const val = s("text", { class: "bar-val", x: x(i) + step / 2, y: top - 7, "text-anchor": "middle", text: int(d.pieces_sold) });
    const hit = s("rect", { class: "hit", x: x(i), y: PT, width: step, height: H - PT - PB });
    const lines = () => [fmtDay(d.date, true), `${plural(d.pieces_sold, "piece")} sold at ${peso(d.price)}`,
      d.has_entry ? `${int(d.stock_left)} left after the day` : "No entry saved — counted as 0"];
    hit.addEventListener("mousemove", (e) => { bar.classList.add("hover"); showTip(hit, lines(), e.clientX, e.clientY); });
    hit.addEventListener("mouseleave", () => { bar.classList.remove("hover"); hideTip(hit); });
    svg.append(bar, val, hit);
  });
  const nothingYet = days.every((d) => !d.pieces_sold);
  return [svg, nothingYet ? h("div", { class: "nb-callout" },
    h("span", null, h("strong", null, "No pieces recorded yet. "), "Enter sales each day and this chart fills in."),
    h("button", { type: "button", class: "nb-btn nb-btn-secondary", onclick: () => ctx.go("daily") }, "Go to Daily sales", icon("right", 18))) : null];
}
