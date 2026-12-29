(() => {
  "use strict";
  const panel = document.querySelector("[data-live-status]");
  if (!panel) return;
  const indicator = document.getElementById("live-indicator");
  const active = document.getElementById("live-active");
  const waiting = document.getElementById("live-waiting");
  const topic = document.getElementById("live-topic");
  const host = document.getElementById("live-host");
  const refresh = document.getElementById("live-refresh");
  const join = document.getElementById("live-join");
  let busy = false;

  function show(open, label) {
    active.hidden = !open;
    waiting.hidden = open;
    indicator.classList.toggle("is-open", open);
    if (indicator.textContent.trim() !== label) indicator.textContent = label;
  }
  async function update() {
    if (document.hidden || busy) return;
    busy = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(panel.dataset.liveStatus, {
        credentials: "same-origin", cache: "no-store", signal: controller.signal, headers: {"Accept": "application/json"}
      });
      if (!response.ok || response.redirected) throw new Error("Unavailable");
      const data = await response.json();
      if (data.open) {
        topic.textContent = data.topic;
        host.textContent = data.host;
        show(true, "Joining open");
      } else show(false, "Joining closed");
      refresh.firstChild.textContent = "Checks for an open lesson while this page is visible. ";
      join.removeAttribute("aria-disabled");
    } catch (_) {
      active.hidden = true;
      waiting.hidden = true;
      indicator.classList.remove("is-open");
      indicator.textContent = "Status unavailable";
      join.setAttribute("aria-disabled", "true");
      refresh.firstChild.textContent = "Could not check the live class. ";
    } finally {
      clearTimeout(timeout);
      busy = false;
    }
  }
  document.addEventListener("visibilitychange", update);
  window.addEventListener("online", update);
  update();
  setInterval(update, 30000);
})();
