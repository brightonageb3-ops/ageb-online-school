(() => {
  const button = document.querySelector("[data-reader-copy]");
  const status = document.querySelector("[data-reader-status]");
  if (!button || !status || !navigator.clipboard) return;
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      status.textContent = "Link copied. Access still requires an approved account and permission.";
    } catch (_) {
      status.textContent = "Copy the address from your browser to share this reading page.";
    }
  });
})();
