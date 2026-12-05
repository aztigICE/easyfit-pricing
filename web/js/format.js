// Dates are handled as ISO "YYYY-MM-DD" strings in local time; money as whole pesos.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

export function parseISO(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function toISO(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function localTodayISO() {
  return toISO(new Date());
}

export function addDays(iso, n) {
  const d = parseISO(iso);
  d.setDate(d.getDate() + n);
  return toISO(d);
}

export function isSunday(iso) {
  return parseISO(iso).getDay() === 0;
}

export function nextSellingDay(iso) {
  let n = addDays(iso, 1);
  if (isSunday(n)) n = addDays(n, 1);
  return n;
}

export function prevSellingDay(iso) {
  let p = addDays(iso, -1);
  if (isSunday(p)) p = addDays(p, -1);
  return p;
}

export function toSellingDay(iso) {
  return isSunday(iso) ? addDays(iso, 1) : iso;
}

export function weekday(iso) {
  return DAYS[parseISO(iso).getDay()];
}

/** "Mon 7 Dec" (adds the year when it differs from `yearOf`). */
export function fmtDay(iso, withYear = false) {
  if (!iso) return "—";
  const d = parseISO(iso);
  const base = `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
  return withYear ? `${base} ${d.getFullYear()}` : base;
}

const MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** "December 2026" */
export function monthYear(iso) {
  const d = parseISO(iso);
  return `${MONTHS_LONG[d.getMonth()]} ${d.getFullYear()}`;
}

/** Selling days (Mon–Sat) from `start` up to but not including `end`. */
export function sellingDaysBetween(start, end) {
  let n = 0;
  for (let d = start; d < end; d = addDays(d, 1)) if (!isSunday(d)) n += 1;
  return n;
}

export function fmtShort(iso) {
  const d = parseISO(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

const intFmt = new Intl.NumberFormat("en-PH", { maximumFractionDigits: 0 });
const centsFmt = new Intl.NumberFormat("en-PH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function peso(n) {
  if (n === null || n === undefined) return "—";
  return `₱${intFmt.format(n)}`;
}

export function pesoCents(n) {
  if (n === null || n === undefined) return "—";
  return `₱${centsFmt.format(n)}`;
}

export function int(n) {
  return n === null || n === undefined ? "—" : intFmt.format(n);
}

export function pct(fraction) {
  if (fraction === null || fraction === undefined || !Number.isFinite(fraction)) return "—";
  return `${Math.round(fraction * 100)}%`;
}

export function plural(n, word, many = `${word}s`) {
  return `${int(n)} ${n === 1 ? word : many}`;
}
