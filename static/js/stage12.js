(() => {
  const toggle = document.querySelector('.menu-toggle');
  const nav = document.getElementById('main-navigation');
  if (!toggle || !nav) return;
  toggle.hidden = false;
  nav.classList.add('collapsible-nav');
  toggle.addEventListener('click', () => {
    const open = toggle.getAttribute('aria-expanded') !== 'true';
    toggle.setAttribute('aria-expanded', String(open));
    nav.classList.toggle('nav-open', open);
  });
})();
