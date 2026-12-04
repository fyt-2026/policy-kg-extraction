/* 路由 + 导航栏 + 页面切换动效（M3 fade through：旧页 100ms 淡出，新页 250ms 淡入并从 96% 放大）。 */
(() => {
  const NAV = [
    { id: 'ask', label: '问答', icon: 'ask', title: '问答', sub: '' },
    { id: 'docs', label: '文件库', icon: 'doc', title: '文件库', sub: '' },
    { id: 'graph', label: '知识图谱', icon: 'graph', title: '知识图谱', sub: '' },
    { id: 'eval', label: '效果评测', icon: 'eval', title: '效果评测', sub: '' },
    { id: 'monitor', label: '运行监控', icon: 'speed', title: '运行监控', sub: '' },
    { id: 'settings', label: '设置', icon: 'settings', title: '设置', sub: '' },
  ];
  const PAGES = { ask: KG.pages.ask, docs: KG.pages.docs, doc: KG.pages.doc, graph: KG.pages.graph, eval: KG.pages.eval, monitor: KG.pages.monitor, settings: KG.pages.settings };
  const rail = KG.$('#rail-items');
  rail.innerHTML = NAV.map((n) => `<a class="rail-item sl" href="#/${n.id}" data-id="${n.id}">
      <span class="rail-ind">${KG.icon(n.icon)}</span><span class="label-medium">${n.label}</span></a>`).join('');

  let current = null, token = 0;
  function parse() {
    const h = location.hash.replace(/^#\/?/, '') || 'ask';
    const [path, qs] = h.split('?');
    const [name, ...rest] = path.split('/');
    return { name: PAGES[name] ? name : 'ask', arg: decodeURIComponent(rest.join('/')), params: new URLSearchParams(qs || '') };
  }
  async function go() {
    const r = parse();
    const my = ++token;
    const navId = r.name === 'doc' ? 'docs' : r.name;
    KG.$$('.rail-item[data-id]').forEach((a) => a.classList.toggle('active', a.dataset.id === navId));
    const meta = NAV.find((n) => n.id === navId);
    if (KG.sheet.isOpen()) KG.sheet.close();
    const view = KG.$('#view');
    const same = current && current.name === r.name && PAGES[r.name].update;
    if (same) { PAGES[r.name].update(r); return; }
    if (current && PAGES[current.name].leave) PAGES[current.name].leave();
    if (!KG.reduced() && view.firstElementChild) { view.classList.add('out'); await new Promise((ok) => setTimeout(ok, 100)); }
    if (my !== token) return;
    view.classList.remove('out');
    view.innerHTML = '';
    view.dataset.page = r.name;
    KG.$('#page-title').textContent = meta.title;
    KG.$('#page-sub').textContent = meta.sub;
    document.title = `${meta.title} · 政策文件数据图谱`;
    current = r;
    view.classList.add('in');
    requestAnimationFrame(() => requestAnimationFrame(() => view.classList.remove('in')));
    try { await PAGES[r.name].render(view, r); }
    catch (e) { view.innerHTML = KG.stateBox('载入失败', KG.esc(e.message), '<button class="btn btn-tonal sl" onclick="location.reload()">重新载入</button>'); }
  }
  KG.setPageTitle = (title, sub) => { KG.$('#page-title').textContent = title; if (sub != null) KG.$('#page-sub').textContent = sub; };
  window.addEventListener('hashchange', go);

  KG.refreshStatus = async () => {
    try {
      const s = await KG.api('/api/settings');
      KG.settingsCache = s;
      const el = KG.$('#model-status');
      const ok = s.llm.ready;
      el.className = `status-chip sl ${ok ? 'ok' : 'warn'}`;
      el.innerHTML = ok ? `<span class="dot"></span><span class="label-large">${KG.esc(s.llm.model)}</span>`
        : `${KG.icon('warn', 's18')}<span class="label-large">${KG.esc(s.llm.key_state === 'missing' ? '未配置模型密钥' : s.llm.ready_message)}</span>`;
      el.title = ok ? `今日 ${s.usage.online_calls} 次 · ¥${s.usage.online_cost_cny.toFixed(2)}` : '设置';
    } catch { /* 状态条拿不到不影响页面 */ }
  };

  KG.$('#logout').onclick = async () => { await fetch('/api/logout', { method: 'POST' }); location.href = '/login'; };
  KG.$('#sheet-close').onclick = () => KG.sheet.close();
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && KG.sheet.isOpen()) KG.sheet.close(); });
  KG.refreshStatus();
  go();
})();
