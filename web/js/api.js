// Bridge to the Python Api: pywebview's js_api in the desktop window,
// or JSON POSTs to /api/<method> when run with --serve.
//
// The mode is not guessed from the browser engine (Edge on Windows, WebKit on
// Mac): the desktop window announces itself with "pywebviewready", and the
// --serve server marks every response with the X-EasyFit-Mode header.

let transport = null;

async function servedByEasyFit() {
  try {
    const resp = await fetch("/", { cache: "no-store" });
    return resp.headers.get("X-EasyFit-Mode") === "serve";
  } catch (_) {
    return false;
  }
}

const NOT_STARTED = "The app's engine didn't start. Close the window and open EasyFit Pricing again.";

// pywebview creates an empty window.pywebview.api first and adds the functions
// later, so only a real function counts as the bridge being ready.
function bridgeHas(name) {
  return Boolean(window.pywebview && window.pywebview.api && typeof window.pywebview.api[name] === "function");
}

const ready = new Promise((resolve, reject) => {
  const settle = (mode) => {
    if (transport) return;
    transport = mode;
    resolve(mode);
  };
  if (bridgeHas("bootstrap")) return settle("desktop");
  window.addEventListener("pywebviewready", () => {
    if (bridgeHas("bootstrap")) settle("desktop");
  }, { once: true });
  servedByEasyFit().then((serve) => {
    if (serve) settle("serve");
  });
  setTimeout(() => {
    if (bridgeHas("bootstrap")) settle("desktop");
    else if (!transport) reject(new Error(NOT_STARTED));
  }, 15000);
});

export async function call(name, ...args) {
  const mode = await ready;
  try {
    if (mode === "desktop") {
      if (typeof window.pywebview.api[name] !== "function") return { error: NOT_STARTED };
      const result = await window.pywebview.api[name](...args);
      return result ?? {};
    }
    const resp = await fetch(`/api/${name}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ args }),
    });
    const body = await resp.json();
    if (!resp.ok && !body.error) return { error: `Request failed (${resp.status}).` };
    return body;
  } catch (err) {
    return { error: `Couldn't reach the app's engine (${err && err.message ? err.message : err}).` };
  }
}

/** True once the desktop bridge answered; false before then and in --serve. */
export function isDesktop() {
  return transport === "desktop";
}

/** Browser download of base64 data (serve mode). */
export function downloadBase64(filename, b64, mime) {
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: mime }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export function readFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}
