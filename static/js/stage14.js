(() => {
  const panel = document.querySelector('.portal-sidebar');
  const toggle = document.querySelector('.portal-nav-toggle');
  if (panel && toggle) {
    panel.classList.add('nav-enhanced');
    toggle.hidden = false;
    toggle.addEventListener('click', () => {
      const open = toggle.getAttribute('aria-expanded') !== 'true';
      toggle.setAttribute('aria-expanded', String(open));
      panel.classList.toggle('nav-expanded', open);
    });
  }
  const finder = document.querySelector('.tool-finder');
  const search = document.getElementById('dashboard-search');
  if (finder && search) {
    finder.hidden = false;
    const sections = document.querySelectorAll('.portal-sections .portal-section');
    const status = finder.querySelector('.search-status');
    search.addEventListener('input', () => {
      const query = search.value.trim().toLowerCase();
      let count = 0;
      sections.forEach(section => {
        let visible = 0;
        section.querySelectorAll('article.tile').forEach(card => {
          const match = card.textContent.toLowerCase().includes(query);
          card.hidden = !match;
          if (match) visible++;
        });
        section.hidden = visible === 0;
        count += visible;
      });
      status.textContent = query ? (count ? count + ' matching tools' : 'No matching tools. Try another search.') : '';
    });
  }
})();
