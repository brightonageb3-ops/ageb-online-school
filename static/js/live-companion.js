(() => {
  "use strict";
  const root = document.querySelector("[data-companion]");
  if (!root) return;
  const pick = (selector) => root.querySelector(selector);
  const status = pick("[data-status]");
  const manages = root.dataset.manage === "yes";
  let busy = false, stopped = false, queueSignature = "", resourceSignature = "";
  let timer;
  function text(selector, value) {
    const node = pick(selector);
    if (node && node.textContent !== value) node.textContent = value;
  }
  function hide(selector, value) {
    const node = pick(selector);
    if (node) node.hidden = value;
  }
  function disable(selector, value) {
    const node = pick(selector);
    if (node) node.disabled = value;
  }
  function element(tag, textValue, className) {
    const node = document.createElement(tag);
    node.textContent = textValue;
    if (className) node.className = className;
    return node;
  }
  function hidden(form, name, value) {
    const input = document.createElement("input");
    input.type = "hidden"; input.name = name; input.value = value;
    form.append(input);
  }
  function actionForm(item, action, label) {
    const form = document.createElement("form");
    form.method = "post";
    hidden(form, "csrf_token", root.dataset.csrf);
    hidden(form, "lesson_id", root.dataset.lessonId);
    hidden(form, "learner_id", String(item.id));
    const button = element("button", label, "button secondary");
    button.type = "submit"; button.name = "action"; button.value = action;
    form.append(button);
    return form;
  }
  function updateQueue(queue) {
    const signature = JSON.stringify(queue);
    if (signature === queueSignature || pick("[data-queue]").contains(document.activeElement)) return;
    queueSignature = signature;
    const list = pick("[data-queue]");
    const fragment = document.createDocumentFragment();
    if (!queue.length) fragment.append(element("p", "No pending requests.", "muted"));
    for (const item of queue) {
      const card = element("article", "", "companion-request");
      card.append(element("h3", item.name));
      if (item.hand) card.append(element("p", "Hand raised"), actionForm(item, "lower", "Acknowledge hand"));
      if (item.pending) card.append(element("p", item.question, "companion-question"), actionForm(item, "answer", "Mark addressed"));
      fragment.append(card);
    }
    list.replaceChildren(fragment);
  }
  function updateResources(resources) {
    const list = pick("[data-shared-resources]");
    if (!list || list.contains(document.activeElement)) return;
    const signature = JSON.stringify(resources);
    if (signature === resourceSignature) return;
    resourceSignature = signature;
    const fragment = document.createDocumentFragment();
    for (const resource of resources || []) {
      if (!/^\/library\/[1-9][0-9]*\/read$/.test(resource.url)) continue;
      const link = element("a", "Read " + resource.title + " ↗", "button secondary");
      link.href = resource.url; link.target = "_blank"; link.rel = "noopener";
      const p = document.createElement("p"); p.append(link); fragment.append(p);
    }
    list.replaceChildren(fragment);
  }
  function updateMine(mine) {
    text("[data-checkin]", mine.checked_in ? "Check-in recorded. Your teacher confirms attendance." : "Check in when you are ready to participate.");
    disable("[data-checkin-button]", mine.checked_in);
    text("[data-hand]", mine.hand ? "Your hand is raised." : "Your hand is not raised.");
    disable("[data-raise]", mine.hand);
    disable("[data-lower]", !mine.hand);
    hide("[data-own-question]", !mine.question);
    text("[data-question-text]", mine.question);
    text("[data-question-status]", mine.pending ? "Waiting for the teacher" : "Teacher marked this question addressed");
    hide("[data-withdraw]", !mine.pending);
    // Never destroy an in-progress draft; forms are simply hidden when pending.
    hide("[data-question-form]", mine.pending);
  }
  function close() {
    stopped = true;
    clearInterval(timer);
    hide("[data-ended]", false);
    hide("[data-content]", true);
    disable("[data-refresh]", true);
    status.textContent = "This lesson is no longer active.";
  }
  async function refresh() {
    if (busy || stopped || document.hidden) return;
    busy = true;
    try {
      const response = await fetch(root.dataset.stateUrl, {
        credentials: "same-origin", cache: "no-store", headers: {"Accept": "application/json"}
      });
      if (response.redirected || response.status === 403 || response.status === 401) {
        close();
        status.textContent = "Your access changed. Return to the classroom or sign in again.";
        return;
      }
      if (!response.ok) throw new Error("Unavailable");
      const data = await response.json();
      if (!data.open || String(data.lesson_id) !== root.dataset.lessonId) {
        close(); return;
      }
      text("[data-board]", data.board || "Your teacher has not published notes yet.");
      updateResources(data.resources);
      if (manages) updateQueue(data.queue);
      else updateMine(data.mine);
      status.textContent = "Notes and participation updated. Refreshes about every 25 seconds while visible.";
    } catch (_) {
      status.textContent = "Connection interrupted. The last notes are shown; use Refresh notes to try again.";
    } finally {
      busy = false;
    }
  }
  pick("[data-refresh]").addEventListener("click", refresh);
  document.addEventListener("visibilitychange", refresh);
  timer = setInterval(refresh, 25000);
  refresh();
})();
