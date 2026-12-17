window.jvPaused = false;
window.jvFresh = (hw) => {
  const age = Date.now() - Date.parse(hw?.at);
  return age < 75000 && age >= -10000;
};
window.jvStopped = (d) =>
  d?.hw?.recording === false &&
  (window.jvFresh(d.hw) ||
    (!d.recording && Date.parse(d.hw.at) >= Date.parse(d.received_to)));
window.jvCapture = (d) =>
  window.jvFresh(d?.hw) && typeof d.hw.recording === "boolean"
    ? d.hw.recording
    : !!d?.recording;
window.jvOpen = (d) =>
  !!d?.conversation &&
  (d.recording || window.jvCapture(d) || d.queued > 0 || d.analyzing === true);

window.addEventListener("app-hidden", () => {
  window.jvPaused = true;
  document.documentElement.classList.add("jv-rest");
});
window.addEventListener("app-visible", () => {
  window.jvPaused = false;
  document.documentElement.classList.remove("jv-rest");
});

(() => {
  const key = "jarvis-page-retry:" + location.pathname;
  let waiting = false;
  function fail() {
    if (waiting || document.querySelector("#app main")) return;
    waiting = true;
    const recent = Number(sessionStorage.getItem(key) || 0);
    if (Date.now() - recent > 90000) {
      sessionStorage.setItem(key, String(Date.now()));
      setTimeout(() => {
        if (!document.querySelector("#app main")) location.reload();
      }, 1100);
    } else {
      const offer = () => {
        if (document.querySelector("#app main")) return;
        const retry = document.createElement("button");
        retry.id = "jarvis-retry";
        retry.style.cssText =
          "display:block;margin:25vh auto;padding:14px 24px;border:0;border-radius:24px;background:var(--surface,#eee);color:var(--fg,#222);font-size:16px";
        retry.textContent = "页面未加载，轻点重试";
        retry.onclick = () => location.reload();
        document.body.append(retry);
      };
      if (document.body) offer();
      else document.addEventListener("DOMContentLoaded", offer, { once: true });
    }
  }
  function check() {
    if (document.querySelector("#app main")) {
      document.getElementById("jarvis-retry")?.remove();
      sessionStorage.removeItem(key);
      clearInterval(tick);
    } else if (performance.now() > 12000) fail();
  }
  if (!["/", "/speakers", "/live"].includes(location.pathname)) return;
  const tick = setInterval(check, 500);
  window.addEventListener("vite:preloadError", fail);
  window.addEventListener(
    "error",
    (ev) => {
      if (ev.target?.matches?.('script[src*="/assets/index-"]')) fail();
    },
    true,
  );
})();
