// Runs synchronously in <head> so the right theme is set before first paint.
(function () {
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function apply() {
    document.documentElement.setAttribute("data-theme", mq && mq.matches ? "dark" : "light");
  }
  apply();
  if (mq && mq.addEventListener) mq.addEventListener("change", apply);
})();
