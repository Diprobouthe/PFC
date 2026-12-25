(() => {
  const panel = document.getElementById('smart-preferences');
  if (!panel) return;
  const pages = [...panel.querySelectorAll('[data-preference-page]')];
  const next = document.getElementById('preference-next');
  const back = document.getElementById('preference-back');
  const stop = document.getElementById('preference-stop');
  const status = document.getElementById('preference-status');
  const answers = JSON.parse(document.getElementById('smart-preference-data').textContent);
  const continueLabel = next.textContent;
  let page = 0, pending = false;
  function show() {
    pages.forEach((p,i) => p.hidden = i !== page);
    back.hidden = page === 0;
    next.textContent = page === pages.length-1 ? next.dataset.finish : continueLabel;
  }
  function paint(field) {
    field.querySelectorAll('[data-value]').forEach(b => {
      const active = b.dataset.value !== '' && Number(b.dataset.value) === answers[field.dataset.preferenceKey];
      b.classList.toggle('active', active);
      b.setAttribute('aria-pressed', String(active));
    });
  }
  panel.querySelectorAll('[data-preference-key]').forEach(paint);
  document.querySelector('a[href="#smart-preferences"]').addEventListener('click', e => {
    e.preventDefault(); show();
  });
  next.onclick = () => { if (!pending) { if (page === pages.length-1) panel.dispatchEvent(new CustomEvent('smart-preferences-done', {bubbles:true})); else { page++; show(); } } };
  back.onclick = () => { if (!pending && page > 0) { page--; show(); } };
  stop.onclick = () => { if (!pending) panel.dispatchEvent(new CustomEvent('smart-preferences-done', {bubbles:true})); };
  panel.addEventListener('click', async e => {
    const b = e.target.closest('[data-value]');
    if (!b || pending) return;
    const field = b.closest('[data-preference-key]');
    const key = field.dataset.preferenceKey;
    const selected = Number(b.dataset.value);
    const value = b.dataset.value === '' || answers[key] === selected ? null : selected;
    pending = true;
    panel.querySelectorAll('button').forEach(x => x.disabled = true);
    status.textContent = '';
    try {
      const response = await fetch(panel.dataset.url, {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('[name=csrfmiddlewaretoken]').value}, body:JSON.stringify({key,value})});
      if (!response.ok || !(await response.json()).ok) throw Error();
      if (value === null) delete answers[key]; else answers[key] = value;
      paint(field);
    } catch (_) { status.textContent = status.dataset.error; }
    finally { pending = false; panel.querySelectorAll('button').forEach(x => x.disabled = false); }
  });
  show();
})();
