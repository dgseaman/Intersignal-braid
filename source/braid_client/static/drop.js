(() => {
  const standalone = ['/drop','/static/drop.html'].includes(location.pathname);
  const launcher = document.getElementById('openDrop');
  if (!standalone && !launcher) return;
  if (!standalone) {
    const style = document.createElement('link');
    style.rel = 'stylesheet';
    style.href = '/static/drop.css';
    document.head.append(style);
  }
  const panel = document.createElement('aside');
  panel.id = 'braidDrop';
  panel.setAttribute('aria-label', 'Braid Drop');
  panel.hidden = !standalone;
  panel.innerHTML = `
    <header><svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M16 4v15m-6-6 6 6 6-6M5 19v5q0 3 3 3h16q3 0 3-3v-5"/></svg>
    <h2>Braid Drop</h2><button id="floatDrop">Pop out ↗</button><button id="closeDrop" aria-label="Close Drop">×</button></header>
    <section><label for="targetDrop">LOCAL DESTINATION</label>
    <select id="targetDrop"></select><div id="routeInfo"></div>
    <button id="permitDrop"></button>
    <button id="zoneDrop" disabled><strong>Drop files here</strong><span>or choose files · 8 MiB each</span></button>
    <input id="pickDrop" type="file" multiple hidden>
    <p>Files stay on this rig. Chat and sharing are off for new drops.</p>
    <div id="statusDrop" role="status"></div></section>
    <footer><strong>Saved files</strong><button id="reloadDrop">Refresh</button></footer>
    <div id="filesDrop"></div><div class="endDrop"><span id="usageDrop"></span><button id="resetDrop">Revoke all</button></div>`;
  document.body.append(panel);
  const el = id => panel.querySelector('#'+id);
  const target = el('targetDrop'), zone = el('zoneDrop'), permit = el('permitDrop');
  let routes = [], files = [], busy = false, csrf = '', generation = 0;
  let initial = standalone ? decodeURIComponent(location.hash.slice(1)) : '';
  const selected = () => routes.find(r => key(r) === target.value);
  const key = r => r.channel + '/' + r.container;
  const status = text => { el('statusDrop').textContent = text; };
  async function api(action, params = {}) {
    if (!csrf) csrf = (await (await fetch('/api/messenger/state')).json()).csrf;
    const res = await fetch('/api/messenger/drop', {method:'POST',
      headers:{'Content-Type':'application/json','X-Braid-CSRF':csrf},
      body:JSON.stringify({...params, action})});
    const data = await res.json();
    if (!res.ok) throw Error(data.message || data.error || 'Braid is unavailable.');
    return data;
  }
  function safe(fn) {
    return async (...args) => {
      try { await fn(...args); }
      catch (err) { status(err.message); }
    };
  }
  function controls() {
    const route = selected();
    zone.disabled = busy || !route?.token;
    target.disabled = busy || !routes.length;
    permit.hidden = !route;
    permit.disabled = busy;
    permit.textContent = route?.token ? 'Revoke permission' : 'Allow local drops here';
    el('routeInfo').textContent = route ?
      (route.token ? '● Approved' : 'Permission required') + ' · ' + route.channel.slice(-8) +
      (route.container ? ' / ' + route.container.slice(-8) : '') :
      routes.length ? 'Choose a Channel or mission container.' : 'Create or resume a Channel in Braid to begin.';
  }
  function render() {
    controls();
    const list = el('filesDrop');
    list.replaceChildren();
    const visible = files.filter(f => !target.value || key(f) === target.value);
    if (!visible.length) list.textContent = 'Your local receipts will appear here.';
    el('usageDrop').textContent = (files.reduce((n,f)=>n+f.size,0)/1048576).toFixed(1)+' / 256 MiB';
    for (const f of visible) {
      const item = document.createElement('article');
      const title = document.createElement('strong'), meta = document.createElement('small');
      title.textContent = f.name;
      meta.textContent = '✓ Saved · '+f.label+' · '+f.size.toLocaleString()+' B · '+new Date(f.created*1000).toLocaleString();
      const hash = document.createElement('details');
      hash.innerHTML = '<summary>SHA-256</summary>';
      hash.append(f.digest);
      item.append(title, meta, hash);
      const add = (label, fn) => {
        const button = document.createElement('button');
        button.textContent = label;
        button.onclick = safe(async () => {
          button.disabled = true;
          try { await fn(); } finally { button.disabled = false; }
        });
        item.append(button);
      };
      add('Save copy', async () => {
        const data = await api('get',{id:f.id});
        const bytes = Uint8Array.from(atob(data.content), c=>c.charCodeAt(0));
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([bytes],{type:'application/octet-stream'}));
        a.download = data.name;
        a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),30000);
      });
      if (/\.(txt|md|csv|json)$/i.test(f.name) && f.size <= 6000) {
        add('Make capsule',async () => {
          await api('capsule',{id:f.id});
          status('Saved to '+f.label+' memory. Chat inclusion is off.');
        });
        add('Draft note',async () => {
          const detail = await api('draft',{id:f.id});
          status('Draft saved in '+f.label+' · Notes. Review there before sharing.');
          if (!standalone) {
            toggle(false);
            await window.BraidDesktop.refresh();
            window.dispatchEvent(new CustomEvent('braid:open-proposal-draft',{detail}));
          }
        });
      }
      add('Remove',async () => {
        if (!confirm('Remove '+f.name+' from Drop? Separate capsules and notes will remain.')) return;
        await api('delete',{id:f.id,confirmed:true});
        status('Removed from Drop.');
        await refresh();
      });
      list.append(item);
    }
  }
  async function refresh() {
    const seq = ++generation;
    const data = await api('list');
    if (seq !== generation) return;
    const old = target.value || initial;
    initial = '';
    routes = data.routes;
    files = data.files;
    target.replaceChildren(new Option('All files · choose destination',''));
    for (const r of routes) target.add(new Option((r.token?'✓ ':'')+r.label,key(r)));
    target.value = routes.some(r=>key(r)===old) ? old : '';
    render();
  }
  function toggle(open) {
    panel.hidden = !open;
    launcher?.setAttribute('aria-expanded',String(open));
    if (open) safe(refresh)();
    else launcher?.focus();
  }
  if (standalone) {
    el('floatDrop').hidden = el('closeDrop').hidden = true;
    safe(refresh)();
  } else {
    launcher.onclick = () => toggle(panel.hidden);
    el('closeDrop').onclick = () => toggle(false);
    el('floatDrop').onclick = () => {
      const win = window.open('/drop#'+encodeURIComponent(target.value),'_blank','popup,width=390,height=650');
      if (win) { win.focus(); toggle(false); }
      else status('Allow pop-ups for this local Braid window.');
    };
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!panel.hidden)toggle(false);});
  }
  target.onchange = () => { status(''); render(); };
  el('reloadDrop').onclick = safe(refresh);
  permit.onclick = safe(async () => {
    const r = selected();
    await api(r.token?'revoke':'approve',{...r,confirmed:true});
    status(r.token?'Permission revoked.':'Ready for local drops.');
    await refresh();
  });
  el('resetDrop').onclick = safe(async () => {
    if (!confirm('Revoke every local Drop permission? Saved files will remain.')) return;
    await api('reset',{confirmed:true});
    status('All permissions revoked.');
    await refresh();
  });
  async function ingest(batch) {
    const r = selected();
    if (busy || !r?.token || !batch.length) return;
    busy = true;
    controls();
    const errors = [];
    let saved = 0, repeated = 0;
    try {
      for (const file of batch) {
        status('Saving '+file.name+' to '+r.label+'…');
        try {
          if (!file.size || file.size > 8388608) throw Error('Choose a nonempty file up to 8 MiB.');
          const content = await new Promise((resolve,reject)=>{
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(',')[1]);
            reader.onerror = () => reject(Error('Could not read file.'));
            reader.readAsDataURL(file);
          });
          const receipt = await api('put',{...r,name:file.name,content});
          if (receipt.duplicate) repeated++; else saved++;
        } catch (err) { errors.push(file.name+' · '+err.message); }
      }
      status([saved+' saved to '+r.label, repeated ? repeated+' already saved' : '', ...errors].filter(Boolean).join('\n'));
      await refresh();
    } finally { busy=false; controls(); }
  }
  zone.onclick = () => el('pickDrop').click();
  el('pickDrop').onchange = safe(e=>{
    const batch = Array.from(e.target.files);
    e.target.value='';
    return ingest(batch);
  });
  for (const type of ['dragover','drop']) window.addEventListener(type,e=>{
    if (!panel.hidden && e.dataTransfer?.types.includes('Files')) e.preventDefault();
  });
  zone.ondragover = e=>{ e.preventDefault(); zone.classList.toggle('over',!zone.disabled); };
  zone.ondragleave = ()=>zone.classList.remove('over');
  zone.ondrop = safe(e=>{
    e.preventDefault();
    zone.classList.remove('over');
    return ingest(Array.from(e.dataTransfer.files));
  });
})();
