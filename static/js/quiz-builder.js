(() => {
  const list = document.getElementById('question-list');
  const add = document.getElementById('add-question');
  const count = document.getElementById('question-count');
  const blank = list.firstElementChild.cloneNode(true);
  function update() {
    const rows = Array.from(list.children);
    rows.forEach((row, i) => {
      row.querySelector('legend').textContent = 'Question ' + (i + 1);
      row.querySelector('.remove-question').disabled = rows.length === 1;
    });
    add.disabled = rows.length >= 30;
    count.textContent = rows.length + ' / 30 questions';
  }
  add.addEventListener('click', () => {
    if (list.children.length >= 30) return;
    const row = blank.cloneNode(true);
    row.querySelectorAll('input, textarea, select').forEach(el => { el.value = ''; });
    list.append(row);
    update();
    row.querySelector('textarea').focus();
  });
  list.addEventListener('click', e => {
    if (e.target.matches('.remove-question') && list.children.length > 1) {
      e.target.closest('fieldset').remove();
      update();
    }
  });
  update();
})();
