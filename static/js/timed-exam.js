/* Server enforces deadline and versions. Client timer is advisory only. */
(() => {
  const form = document.getElementById('exam-attempt');
  if (!form || !window.fetch || !window.FormData) return;
  const clock = document.getElementById('exam-clock');
  const status = document.getElementById('exam-save-status');
  const count = document.getElementById('exam-answer-count');
  const radios = [...form.querySelectorAll('input[type=radio]')];
  const buttons = [...form.querySelectorAll('button[type=submit]')];
  const revision = form.elements.namedItem('revision');
  const limit = performance.now() + Number(form.dataset.remaining || 0) * 1000;
  let busy = false, pending = null, ended = form.dataset.expired === 'yes', conflict = false, redirected = false, delay;
  const say = message => { if (status) status.textContent = message; };
  function updateCount() {
    if (count) {
      const all = new Set(radios.map(r => r.name));
      const answered = radios.filter(r => r.checked && r.value !== '').length;
      count.textContent = `${answered} / ${all.size} answered`;
    }
  }
  function controls(lock) {
    radios.forEach(r => { r.disabled = lock; });
    buttons.forEach(b => { b.disabled = lock; });
  }
  async function pump() {
    if (busy || !pending || redirected || (conflict && !ended)) return;
    let action = ended ? 'expire' : pending;
    pending = null;
    busy = true;
    // Serialize snapshots before disabling controls; do not send late answers.
    const data = action === 'expire' ? new FormData() : new FormData(form);
    if (action === 'expire') data.set('csrf_token', form.elements.namedItem('csrf_token').value);
    data.set('action', action);
    if (action === 'submit' || action === 'expire') controls(true);
    say(action === 'expire' ? 'Finalizing previously saved answers…' : 'Saving answers…');
    try {
      const res = await fetch(form.action, {method:'POST', body:data, credentials:'same-origin',
        headers:{'X-AGEB-Autosave':'1','Accept':'application/json'}, redirect:'error'});
      const result = await res.json();
      if (res.status === 409) {
        conflict = true;
        say(result.error || 'Refresh to continue.');
        if (!ended) controls(true);
        else setTimeout(() => { conflict=false; pending='expire'; pump(); }, 2500);
      } else if (!res.ok) {
        throw new Error('Save failed');
      } else if (result.finished) {
        redirected = true;
        say('Examination submitted.');
        location.reload();
      } else {
        revision.value = String(result.revision);
        if (!ended && !pending) say('Answers saved on server.');
        if (action === 'submit' && !ended) controls(false);
      }
    } catch (_) {
      if (ended) {
        say('Time expired. Saved answers are protected; reconnect to finalize.');
        setTimeout(() => { if (!redirected) { pending='expire'; pump(); } }, 5000);
      } else {
        say('Not saved. Check your connection and use Save answers. Do not close this page.');
        if (action==='submit') controls(false);
      }
    } finally {
      busy = false;
      if (pending && !redirected) pump();
    }
  }
  function tick() {
    if (redirected) return;
    const secs = Math.max(0, Math.ceil((limit-performance.now())/1000));
    if (clock) clock.textContent = `${Math.floor(secs/60)}m ${String(secs%60).padStart(2,'0')}s`;
    if (!secs && !ended) {
      ended=true;clearTimeout(delay);controls(true);
      pending='expire';pump();
    }
  }
  form.addEventListener('change', evt => {
    if (ended || conflict || evt.target.type !== 'radio') return;
    updateCount();clearTimeout(delay);
    say('Saving changes…');
    delay=setTimeout(() => { if (!ended && pending !== 'submit') { pending='save';pump(); } },250);
  });
  form.addEventListener('submit', evt => {
    if (!evt.submitter) return;
    evt.preventDefault();
    if (redirected || (conflict && !ended)) return;
    let act = ended ? 'expire' : evt.submitter.value;
    if (act==='submit' && !window.confirm('Submit final answers? You cannot attempt this exam again.')) return;
    clearTimeout(delay);pending=act;pump();
  });
  updateCount();
  if (ended) { controls(true);pending='expire';pump(); }
  tick();setInterval(tick,1000);
})();
