/* 知识图谱页：全局关系网（预先算好布局的 2,208 个点）+ 单份文件的一跳关系图。 */
(() => {
  let gv = null, map = null, mode = 'global', overlay = null, filters = null;
  const GROUPS = [
    { id: 'cite', label: '引用', rels: ['引用'], tip: '引用' },
    { id: 'basis', label: '依据', rels: ['依据'], tip: '依据' },
    { id: 'change', label: '修订·废止·批准·答复', rels: ['修订', '废止', '批准', '答复'], tip: '修订 / 废止 / 批准 / 答复' },
    { id: 'org', label: '机关', rels: ['牵头', '负责', '主送', '转发'], tip: '牵头 / 负责 / 主送 / 转发', nodeType: 'org' },
    { id: 'topic', label: '主题', rels: ['涉及主题'], tip: '涉及主题', nodeType: 'topic' },
  ];

  function shell(view) {
    view.innerHTML = `<div class="graph-page">
      <div class="graph-canvas" id="graph-canvas"><div class="graph-loading" id="graph-loading"><div class="linear"></div></div></div>
      <div class="comm-labels" id="comm-labels" aria-hidden="true"></div>
      <section class="graph-panel card-elevated" id="graph-panel">
        <div class="seg" role="tablist">
          <button class="seg-btn sl" data-mode="global" role="tab">全局</button>
          <button class="seg-btn sl" data-mode="ego" role="tab">邻居</button>
        </div>
        <div id="panel-body"></div>
      </section>
      <div class="zoom-ctl card-elevated">
        <button class="icon-btn sl" id="z-in" aria-label="放大">${KG.icon('plus')}</button>
        <button class="icon-btn sl" id="z-out" aria-label="缩小">${KG.icon('minus')}</button>
        <button class="icon-btn sl" id="z-reset" aria-label="回到全图">${KG.icon('focus')}</button>
      </div>
    </div>`;
    KG.$('#z-in', view).onclick = () => gv && gv.zoom(1.6);
    KG.$('#z-out', view).onclick = () => gv && gv.zoom(1 / 1.6);
    KG.$('#z-reset', view).onclick = () => gv && gv.reset();
    KG.$$('.seg-btn', view).forEach((b) => b.onclick = () => {
      if (b.dataset.mode === 'global') location.hash = '#/graph';
      else { const sel = gv && gv.state.selected; location.hash = `#/graph?node=${encodeURIComponent(sel || map?.communities[0].hub || '')}&ego=1`; }
    });
  }
  const setSeg = (m) => KG.$$('.seg-btn').forEach((b) => { b.classList.toggle('selected', b.dataset.mode === m); b.setAttribute('aria-selected', b.dataset.mode === m); });

  function searchBox() {
    return `<div class="graph-search"><label class="field dense" style="--field-bg: var(--md-sys-color-surface-container-low)">
        <input id="g-q" maxlength="60" autocomplete="off" placeholder=" "><label for="g-q">检索节点：题名 / 文号 / 机关 / 主题</label></label>
        <div class="g-results card-elevated" id="g-results" hidden></div></div>`;
  }
  function bindSearch(view) {
    const inp = KG.$('#g-q', view), box = KG.$('#g-results', view);
    let t;
    inp.oninput = () => {
      clearTimeout(t);
      const q = inp.value.trim();
      if (!q) { box.hidden = true; return; }
      t = setTimeout(async () => {
        const res = await KG.api(`/api/graph/search?q=${encodeURIComponent(q)}&limit=8`);
        box.hidden = false;
        box.innerHTML = res.length ? res.map((n) => `<button class="g-res sl" data-id="${KG.esc(n.id)}" data-in="${n.in_map ? 1 : 0}" type="button">
            <span class="body-medium">${KG.esc(n.label)}</span><span class="body-small on-variant">${KG.TYPE_LABEL[n.type] || n.type}${n.wenhao ? ' · ' + KG.esc(n.wenhao) : ''}${n.in_map ? '' : ' · 邻居图'}</span></button>`).join('')
          : '<p class="muted" style="padding:8px 12px">无结果</p>';
        KG.$$('.g-res', box).forEach((b) => b.onclick = () => { box.hidden = true; inp.value = ''; location.hash = `#/graph?node=${encodeURIComponent(b.dataset.id)}${b.dataset.in === '1' ? '' : '&ego=1'}`; });
      }, 200);
    };
  }

  /* ---------------- 全局关系网 ---------------- */
  async function global(view, focus) {
    mode = 'global'; setSeg('global');
    if (!map) map = await KG.api('/api/graph/map');
    const comm = Object.fromEntries(map.communities.map((c) => [c.id, c]));
    const years = map.nodes.filter((n) => n.year).map((n) => +n.year);
    const ymin = Math.min(...years), ymax = Math.max(...years);
    filters = filters || { groups: new Set(GROUPS.map((g) => g.id)), comm: null, y0: ymin, y1: ymax };
    const body = KG.$('#panel-body', view);
    body.innerHTML = `
      <div class="panel-stats num">节点 <b>${KG.fmt(map.nodes.length)}</b> · 边 <b>${KG.fmt(map.edges.length)}</b> · 社区 <b>${map.communities.length}</b> Louvain${KG.tip(`模块度 ${map.modularity} · 布局 ForceAtlas2（构建时）· 节点大小 ∝ √度 · 未含国务院 / 国务院办公厅`)}</div>
      ${searchBox()}
      <div class="sub">关系类型</div>
      <div class="chip-set" id="g-groups">${GROUPS.map((g) => `<button class="chip sl ${filters.groups.has(g.id) ? 'selected' : ''}" data-g="${g.id}" title="${g.tip}" type="button">${filters.groups.has(g.id) ? KG.icon('check', 's18') : ''}${g.label}</button>`).join('')}</div>
      <div class="sub">成文年份</div>
      <div class="year-row"><label class="field dense"><select id="g-y0">${range(ymin, ymax).map((y) => `<option ${y === filters.y0 ? 'selected' : ''}>${y}</option>`).join('')}</select><label>从</label><span class="select-arrow">${KG.icon('more', 's20')}</span></label>
        <label class="field dense"><select id="g-y1">${range(ymin, ymax).map((y) => `<option ${y === filters.y1 ? 'selected' : ''}>${y}</option>`).join('')}</select><label>到</label><span class="select-arrow">${KG.icon('more', 's20')}</span></label></div>
      <div class="sub">社区 <span class="muted num">文件数</span></div>
      <div class="comm-list" id="g-comms">${map.communities.map((c) => `<button class="comm sl ${filters.comm === c.id ? 'selected' : ''}" data-c="${c.id}" type="button"><span class="dot" style="background:${KG.dataColor(c.id)}"></span><span class="body-medium">${KG.esc(c.name)}</span><span class="num muted">${c.docs}</span></button>`).join('')}</div>
      <div class="muted num graph-foot">小社区（灰色）${map.other_nodes} 节点</div>`;
    bindSearch(view);
    if (!gv || gv.kind !== 'global') {
      const { Graph } = window.KGLib;
      const g = new Graph({ type: 'directed', multi: false });
      for (const n of map.nodes) g.addNode(n.id, { x: n.x, y: n.y, size: n.size, color: KG.dataColor(n.c), label: ownCommLabel(n), full: n.label, ntype: n.type, c: n.c, year: n.year ? +n.year : null, deg: n.deg });
      for (const e of map.edges) if (!g.hasEdge(e.s, e.t)) g.addEdge(e.s, e.t, { rel: e.rel, size: e.w >= 2 ? 2.4 : 1.8 });
      const top = map.nodes.slice(0, 300).map((n) => KG.shortLabel(n.label, n.type)).concat(map.communities.map((c) => c.name));
      await KG.loadLabelFont(top);
      gv && gv.kill();
      const canvas = KG.$('#graph-canvas', view);
      KG.$('#graph-loading', view)?.remove();
      gv = KG.makeGraph(canvas, g, {
        labelThreshold: 9, labelDensity: 0.5, labelGrid: 160, edgeAlpha: 0.3, padding: 90,
        edgeFilter: (a) => { const grp = GROUPS.find((x) => x.rels.includes(a.rel)); return !grp || filters.groups.has(grp.id); },
        onClick: (n) => nodeSheet(n), onStage: () => KG.sheet.close(),
      });
      gv.kind = 'global';
      communityLabels(view, comm);
      canvas.classList.add('ready');
    }
    applyFilters();
    KG.$$('#g-groups .chip', view).forEach((b) => b.onclick = () => {
      const id = b.dataset.g; filters.groups.has(id) ? filters.groups.delete(id) : filters.groups.add(id);
      b.classList.toggle('selected'); b.innerHTML = (filters.groups.has(id) ? KG.icon('check', 's18') : '') + GROUPS.find((x) => x.id === id).label; applyFilters();
    });
    KG.$$('#g-comms .comm', view).forEach((b) => b.onclick = () => {
      const c = +b.dataset.c; filters.comm = filters.comm === c ? null : c;
      KG.$$('#g-comms .comm', view).forEach((x) => x.classList.toggle('selected', +x.dataset.c === filters.comm));
      applyFilters();
      if (filters.comm != null) { gv.flyTo(comm[c].hub, 0.5); }
    });
    KG.$('#g-y0', view).onchange = (e) => { filters.y0 = +e.target.value; applyFilters(); };
    KG.$('#g-y1', view).onchange = (e) => { filters.y1 = +e.target.value; applyFilters(); };
    if (focus && gv.graph.hasNode(focus)) { setTimeout(() => { gv.select(focus); gv.flyTo(focus, 0.35); nodeSheet(focus); }, 300); }
  }
  // 标签等于或包含在本社区名里（如"药品"之于"人口与药品"）就不画，悬停仍显示全名
  function ownCommLabel(n) {
    const s = KG.shortLabel(n.label, n.type, 12);
    const c = n.c >= 0 && map.communities[n.c];
    return c && c.name.includes(s) ? '' : s;
  }
  const range = (a, b) => Array.from({ length: b - a + 1 }, (_, i) => a + i);

  function applyFilters() {
    const off = new Set(GROUPS.filter((g) => g.nodeType && !filters.groups.has(g.id)).map((g) => g.nodeType));
    gv.setFilter((n, a) => !off.has(a.ntype) && (filters.comm == null || a.c === filters.comm)
      && (a.ntype !== 'doc' || a.year == null || (a.year >= filters.y0 && a.year <= filters.y1)));
    updateCommLabels();
  }

  function communityLabels(view, comm) {
    overlay = KG.$('#comm-labels', view);
    overlay.innerHTML = map.communities.map((c) => `<span class="comm-label title-small" data-c="${c.id}" style="--c:${KG.dataColor(c.id)}">${KG.esc(c.name)}</span>`).join('');
    gv.sigma.on('beforeRender', updateCommLabels);  // 先定社区标签位置，节点标签再据此避让
    updateCommLabels();
  }
  function updateCommLabels() {
    if (!overlay || !gv || gv.kind !== 'global') return;
    const ratio = gv.sigma.getCamera().ratio;
    const show = ratio > 0.32 && !gv.state.hovered;
    const placed = [];  // 大的文件群先放，和已放标签重叠的就不显示，避免标签挤在一起
    for (const el of overlay.children) {
      const c = map.communities[+el.dataset.c];
      const p = gv.sigma.graphToViewport({ x: c.x, y: c.y });
      el.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, -50%)`;
      const w = el._w || (el._w = el.offsetWidth), h = el._h || (el._h = el.offsetHeight);
      const r = { x0: p.x - w / 2 - 6, x1: p.x + w / 2 + 6, y0: p.y - h / 2 - 4, y1: p.y + h / 2 + 4 };
      const clash = placed.some((q) => r.x0 < q.x1 && r.x1 > q.x0 && r.y0 < q.y1 && r.y1 > q.y0);
      const vis = show && !clash && (filters.comm == null || filters.comm === c.id);
      if (vis) placed.push(r);
      el.classList.toggle('hide', !vis);
    }
    gv.state.avoid = placed;
  }

  async function nodeSheet(id) {
    const body = KG.sheet.open('正在载入…', '<div class="linear"></div>');
    try {
      const d = await KG.api(`/api/graph/node?id=${encodeURIComponent(id)}&limit=40`);
      const n = d.node;
      KG.$('#sheet-title').textContent = KG.TYPE_LABEL[n.type] || '节点';
      const a = gv && gv.graph.hasNode(id) ? gv.graph.getNodeAttributes(id) : null;
      const c = a && a.c >= 0 && map ? map.communities[a.c] : null;
      const rc = Object.entries(n.rel_counts || {}).sort((x, y) => y[1] - x[1]);
      const nb = d.nodes.filter((x) => x.id !== id).slice(0, 10);
      const f = (k, v) => v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : '';
      body.innerHTML = `<div class="sheet-title">${KG.esc(n.label)}</div>
        <dl class="fields compact num">${f('文号', KG.esc(n.wenhao || ''))}${f('成文日期', KG.esc(n.date || ''))}${f('发文机关', KG.esc(n.issuer || ''))}
          ${f('社区', c ? `<span class="dot inline" style="background:${KG.dataColor(c.id)}"></span>${KG.esc(c.name)}` : '')}${f('度', KG.fmt(n.degree))}</dl>
        <div class="sub">关系</div>
        <div class="chip-set">${rc.slice(0, 8).map(([r, k]) => `<span class="tag">${KG.esc(r)} <b class="num">${k}</b></span>`).join('')}</div>
        <div class="sub">邻居</div>
        <table class="tbl"><tbody>${nb.map((x) => `<tr><td><a href="#/graph?node=${encodeURIComponent(x.id)}${gv && gv.graph.hasNode(x.id) && mode === 'global' ? '' : '&ego=1'}">${KG.esc(KG.shortLabel(x.label, x.type, 20) || x.label)}</a></td><td class="muted">${KG.TYPE_LABEL[x.type]}</td></tr>`).join('')}</tbody></table>
        <div class="sheet-actions">
          ${id.startsWith('doc:') ? `<a class="btn btn-filled sl" href="#/doc/${encodeURIComponent(id.slice(4))}">打开文件</a>` : ''}
          <a class="btn btn-tonal sl" href="#/graph?node=${encodeURIComponent(id)}&ego=1">邻居图</a>
          ${id.startsWith('doc:') ? `<a class="btn btn-text sl" href="#/ask?q=${encodeURIComponent((n.wenhao || '《' + n.label + '》') + '讲的是什么？')}">提问</a>` : ''}
        </div>`;
      KG.sheet.onclose = () => gv && gv.select(null);
    } catch (e) { body.innerHTML = `<p class="state-msg">${KG.esc(e.message)}</p>`; }
  }

  /* ---------------- 单份文件的一跳关系 ---------------- */
  async function ego(view, id) {
    mode = 'ego'; setSeg('ego');
    const body = KG.$('#panel-body', view);
    body.innerHTML = `<div class="linear"></div>`;
    const d = await KG.api(`/api/graph/node?id=${encodeURIComponent(id)}&limit=60`);
    const n = d.node;
    const g = KG.egoGraph(d);
    await KG.loadLabelFont(g.mapNodes((k, a) => a.label).concat(['引用依据修订废止批准答复牵头负责主送转发发布涉及主题地区属于分类']));
    gv && gv.kill(); overlay && (overlay.innerHTML = '');
    KG.$('#graph-loading', view)?.remove();
    gv = KG.makeGraph(KG.$('#graph-canvas', view), g, { edgeLabels: true, labelThreshold: 2, labelDensity: 1, labelGrid: 60, labelSize: 13, edgeAlpha: 0.4, padding: 90,
      onClick: (k) => nodeSheet(k), onStage: () => KG.sheet.close() });
    gv.kind = 'ego';
    const types = {};
    for (const x of d.nodes) if (x.id !== id) types[x.type] = (types[x.type] || 0) + 1;
    body.innerHTML = `<div class="sheet-title">${KG.esc(n.label)}</div>
      <div class="panel-stats num">邻居 <b>${d.nodes.length - 1}</b>${d.truncated ? ` / ${d.total_neighbors}` : ''}${KG.tip('红色边：修订 / 废止 / 依据 / 批准 / 答复；邻居超过上限时按关系优先级截取')}</div>
      ${searchBox()}
      <div class="chip-set">${Object.entries(types).map(([t, k]) => `<span class="tag">${KG.TYPE_LABEL[t]} <b class="num">${k}</b></span>`).join('')}</div>
      <div class="sheet-actions">${id.startsWith('doc:') ? `<a class="btn btn-tonal sl" href="#/doc/${encodeURIComponent(id.slice(4))}">打开文件</a>` : ''}
        ${map && map.nodes.some((x) => x.id === id) ? `<a class="btn btn-text sl" href="#/graph?node=${encodeURIComponent(id)}">全局定位</a>` : ''}</div>`;
    bindSearch(view);
  }

  async function render(view, r) {
    if (!KG.$('.graph-page', view)) shell(view);
    const node = r.params.get('node');
    try {
      if (node && r.params.get('ego')) await ego(view, node);
      else await global(view, node);
    } catch (e) {
      KG.$('#panel-body', view).innerHTML = KG.stateBox('图谱载入失败', KG.esc(e.message), '<a class="btn btn-tonal sl" href="#/graph">全局图</a>');
    }
  }
  KG.pages.graph = {
    render, update(r) { return render(KG.$('#view'), r); },
    leave() { gv && gv.kill(); gv = null; overlay = null; },
  };
})();
