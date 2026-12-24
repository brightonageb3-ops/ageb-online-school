(() => {
  const greeting = document.getElementById('holiday-greeting');
  if (!greeting) return;
  const end = Date.parse(greeting.dataset.expiresAt);
  const dismiss = greeting.querySelector('.holiday-dismiss');
  let timer;
  function hide() {
    greeting.hidden = true;
    if (timer !== undefined) clearTimeout(timer);
  }
  function checkExpiry() {
    if (greeting.hidden || !Number.isFinite(end)) return;
    const remaining = end - Date.now();
    if (remaining <= 0) hide();
    else {
      if (timer !== undefined) clearTimeout(timer);
      // Bound the browser timeout and recheck when a suspended tab returns.
      timer = setTimeout(checkExpiry, Math.min(remaining, 2147483647));
    }
  }
  if (dismiss) {
    dismiss.hidden = false;
    dismiss.addEventListener('click', hide);
  }
  window.addEventListener('pageshow', checkExpiry);
  document.addEventListener('visibilitychange', checkExpiry);
  checkExpiry();
})();
