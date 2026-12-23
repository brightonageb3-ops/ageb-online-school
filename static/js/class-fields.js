(() => {
  const schoolLevels = { Primary: 'primary', "O'Level": 'olevel', "A'Level": 'alevel' };
  for (const source of document.querySelectorAll('select[data-class-source]')) {
    const target = source.form && source.form.querySelector('select[data-class-target]');
    if (!target) continue;
    function sync() {
      const type = source.dataset.classSource;
      const group = type === 'level' ? schoolLevels[source.value] : source.value;
      const isAdminRole = type === 'role';
      const school = ['primary','olevel','alevel'].includes(group);
      const available = isAdminRole ? source.value === 'learner' : school;
      for (const optgroup of target.querySelectorAll('optgroup[data-class-group]')) {
        const enabled = available && (isAdminRole || optgroup.dataset.classGroup === group);
        optgroup.disabled = !enabled;
        optgroup.hidden = !enabled;
      }
      const current = target.selectedOptions[0];
      if (!available || (current && current.parentElement.disabled)) target.value = '';
      target.disabled = !available;
      target.required = available;
    }
    source.addEventListener('change', sync);
    sync();
  }
})();
