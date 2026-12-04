/* 文件库（检索 + 筛选 + 结果表）和文件页（著录项、时效性、摘要、正文、关联关系）。 */
(() => {
  let egoView = null;
  const sel = (id, label, opts, val) => `<label class="field dense">
      <select id="${id}"><option value="">全部</option>${opts.map(([v, n]) => `<option value="${KG.esc(v)}" ${String(v) === val ? 'selected' : ''}>${KG.esc(v)}（${n}）</option>`).join('')}</select>
      <label for="${id}">${label}</label><span class="select-arrow">${KG.icon('more', 's20')}</span></label>`;

  async function list(view, r) {
    const p = r.params;
    const q = p.get('q') || '', page = +(p.get('page') || 1);
    const qs = new URLSearchParams({ q, year: p.get('year') || '', issuer: p.get('issuer') || '', topic: p.get('topic') || '',
      doc_type: p.get('doc_type') || '', status: p.get('status') || '', page });
    if (!KG.$('.docs-page', view)) {
      view.innerHTML = `<div class="docs-page">
        <form class="searchbar compact" id="doc-form" role="search">${KG.icon('search')}
          <input id="doc-q" maxlength="80" placeholder="题名、文号或全文关键词" aria-label="检索文件" value="${KG.esc(q)}">
          <button class="btn btn-filled sl" type="submit">检索</button></form>
        <div class="docs-grid"><aside class="filters" id="filters"></aside>
          <section><div class="block-head"><span class="muted num" id="docs-meta"></span></div>
            <table class="tbl doc-tbl"><thead><tr><th>题名</th><th class="c-wh">文号</th><th class="c-is">发文机关</th><th class="c-dt">成文日期</th><th class="c-lv">效力级别</th><th class="c-tl">时效性</th></tr></thead>
            <tbody id="doc-list"></tbody></table><div class="pager" id="pager"></div></section></div></div>`;
      KG.$('#doc-form', view).onsubmit = (e) => { e.preventDefault(); nav({ q: KG.$('#doc-q', view).value.trim(), page: 1 }); };
    }
    const listEl = KG.$('#doc-list', view);
    listEl.innerHTML = '<tr><td colspan="6"><div class="skeleton" style="height:240px"></div></td></tr>';
    const d = await KG.api(`/api/docs?${qs}`);
    const f = d.facets;
    KG.$('#filters', view).innerHTML = `
      ${sel('f-status', '时效性', f.timeliness || [], p.get('status') || '')}
      ${sel('f-year', '成文年份', f.years, p.get('year') || '')}
      ${sel('f-issuer', '发文机关', f.issuers, p.get('issuer') || '')}
      ${sel('f-topic', '主题分类', f.topics, p.get('topic') || '')}
      ${sel('f-type', '文种', f.doc_types, p.get('doc_type') || '')}`;
    for (const [id, key] of [['f-status', 'status'], ['f-year', 'year'], ['f-issuer', 'issuer'], ['f-topic', 'topic'], ['f-type', 'doc_type']])
      KG.$('#' + id, view).onchange = (e) => nav({ [key]: e.target.value, page: 1 });
    KG.$('#docs-meta', view).textContent = `${KG.fmt(d.total)} 条 · ${q ? '相关度' : '发布日期 ↓'}`;
    listEl.innerHTML = d.items.length ? d.items.map((x) => `<tr class="doc-row" data-href="#/doc/${encodeURIComponent(x.doc_id)}">
        <td><a href="#/doc/${encodeURIComponent(x.doc_id)}" class="doc-link">${KG.esc(x.title)}</a></td>
        <td class="c-wh num">${KG.esc(x.wenhao || '—')}</td><td class="c-is">${KG.esc(x.issuer)}</td><td class="c-dt num">${KG.esc(x.date)}</td>
        <td class="c-lv">${KG.esc(x.level || '—')}</td><td class="c-tl">${KG.tl(x.timeliness.state, x.timeliness.text)}</td></tr>`).join('')
      : `<tr><td colspan="6" class="muted empty">无结果</td></tr>`;
    const pages = Math.ceil(d.total / d.size);
    KG.$('#pager', view).innerHTML = pages > 1 ? `<button class="btn btn-text sl" ${page <= 1 ? 'disabled' : ''} data-p="${page - 1}">上一页</button>
      <span class="num">${page} / ${pages}</span><button class="btn btn-text sl" ${page >= pages ? 'disabled' : ''} data-p="${page + 1}">下一页</button>` : '';
    KG.$$('#pager .btn', view).forEach((b) => b.onclick = () => nav({ page: +b.dataset.p }));
    KG.$$('.doc-row', view).forEach((tr) => tr.addEventListener('click', (e) => { if (!e.target.closest('a')) location.hash = tr.dataset.href; }));
  }
  function nav(patch) {
    const cur = new URLSearchParams((location.hash.split('?')[1]) || '');
    for (const [k, v] of Object.entries(patch)) { if (v === '' || v == null) cur.delete(k); else cur.set(k, v); }
    location.hash = `#/docs?${cur}`;
  }

  const REL_ORDER = ['废止', '修订', '依据', '批准', '答复', '引用', '转发', '牵头', '负责', '主送', '发布', '涉及地区', '涉及主题', '属于分类'];
  const target = (r) => `<a href="${r.in_corpus ? `#/doc/${encodeURIComponent(r.id.slice(4))}` : `#/graph?node=${encodeURIComponent(r.id)}&ego=1`}">${KG.esc(KG.shortLabel(r.label, r.type, 22) || r.label)}</a>`;

  async function docPage(view, r) {
    const id = r.arg;
    view.innerHTML = `<div class="doc-page"><div class="skeleton" style="height:32px;width:60%"></div><div class="skeleton" style="height:160px;margin-top:16px"></div></div>`;
    const d = await KG.api(`/api/doc/${encodeURIComponent(id)}`);
    KG.setPageTitle('文件', '');
    const groups = {};
    for (const x of d.relations) (groups[x.rel] = groups[x.rel] || []).push(x);
    const docRels = d.relations.filter((x) => ['废止', '修订', '依据', '引用', '批准', '答复'].includes(x.rel)).length;
    const tl = d.timeliness;
    const by = (d.validity && d.validity.by || []).filter((b) => b.in_corpus).slice(0, 2);
    const field = (k, v) => v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : '';
    view.innerHTML = `<div class="doc-page">
      <a class="btn btn-text sl has-icon back" href="#/docs">${KG.icon('back', 's18')}文件库</a>
      <h1 class="doc-title">${KG.esc(d.title)}</h1>
      <dl class="fields num">
        ${field('文号', KG.esc(d.wenhao || '—'))}${field('发文机关', KG.esc(d.issuer))}${field('成文日期', KG.esc(d.date))}
        ${field('发布日期', KG.esc(d.pub_date))}${field('效力级别', KG.esc(d.level || '—'))}${field('时效性', KG.tl(tl.state, tl.text))}
        ${field('主题分类', KG.esc(d.topic))}${field('文种', KG.esc(d.doc_type))}${field('字数', KG.fmt(d.n_chars))}
      </dl>
      ${tl.state !== 'valid' && by.length ? `<div class="status-line ${tl.state === 'repealed' ? 'repealed' : ''}">${KG.tl(tl.state)}<span>${tl.state === 'repealed' ? '废止依据' : '现行版本'}：</span>${by.map((b) => `<a href="#/doc/${encodeURIComponent(b.doc_id)}">《${KG.esc(KG.shortLabel(b.title, 'doc', 24))}》</a><span class="num muted">${KG.esc(b.date || '')}</span>`).join('　')}</div>` : ''}
      <div class="doc-actions"><a class="btn btn-tonal sl" href="#/ask?q=${encodeURIComponent(`${d.wenhao || '《' + d.title + '》'}讲的是什么？`)}">提问</a>
        <a class="btn btn-text sl" href="#/graph?node=${encodeURIComponent('doc:' + d.doc_id)}">图谱定位</a>
        <a class="btn btn-text sl" href="${KG.esc(d.url)}" target="_blank" rel="noopener">政府网原文 ${KG.icon('open', 's18')}</a></div>
      <div class="doc-grid">
        <div class="doc-main">
          <section class="summary" id="summary"></section>
          <section class="body-sec"><div class="block-head"><h2 class="sec-h">正文</h2>${d.recipients ? `<span class="muted">主送：${KG.esc(d.recipients)}</span>` : ''}</div>
            <div class="doc-body cjk-read collapsed" id="doc-body">${d.paras.map((p) => `<p>${KG.esc(p)}</p>`).join('')}</div>
            ${d.paras.length > 6 ? '<button class="btn btn-text sl" id="expand" type="button">展开全文</button>' : ''}</section>
        </div>
        <aside class="doc-side">
          <div class="block-head"><h2 class="sec-h">关联关系</h2><span class="muted num">${d.n_relations} 条 · 文件间 ${docRels}</span>${KG.tip('规则抽取，抽样准确率 93.9%；→ 本文件指向对方，← 对方指向本文件')}</div>
          <div class="ego-mini" id="ego-mini"></div>
          <table class="tbl rel-tbl"><tbody>${REL_ORDER.filter((k) => groups[k]).map((k) => groups[k].slice(0, 8).map((x, i) => `<tr title="${KG.esc(x.evidence)}">
            <td class="c-rel">${i === 0 ? `${k} <span class="muted num">${groups[k].length}</span>` : ''}</td><td class="c-dir">${x.dir === 'out' ? '→' : '←'}</td><td>${target(x)}</td></tr>`).join('')).join('')}</tbody></table>
        </aside>
      </div></div>`;
    const exp = KG.$('#expand', view);
    if (exp) exp.onclick = () => { const b = KG.$('#doc-body', view); b.classList.toggle('collapsed'); exp.textContent = b.classList.contains('collapsed') ? '展开全文' : '收起'; };
    summary(view, d);
    if (d.ego && d.ego.nodes.length > 1) {
      const g = KG.egoGraph({ node: d.ego.nodes[0], nodes: d.ego.nodes, edges: d.ego.edges });
      await KG.loadLabelFont(g.mapNodes((n, a) => a.label));
      egoView && egoView.kill();
      egoView = KG.makeGraph(KG.$('#ego-mini', view), g, { labelThreshold: 3, labelDensity: 1, edgeAlpha: 0.4, padding: 24,
        onClick: (n) => { if (n.startsWith('doc:') && n !== 'doc:' + d.doc_id) location.hash = `#/doc/${encodeURIComponent(n.slice(4))}`; } });
    }
  }

  function summary(view, d) {
    const el = KG.$('#summary', view);
    const show = (s) => {
      el.innerHTML = `<div class="block-head"><h2 class="sec-h">摘要</h2><span class="tag">${KG.esc(s.model)}</span><span class="muted num">${KG.esc(s.at)}</span>${KG.tip('依据正文前 2,400 字生成，以原文为准')}</div>
        <p class="sum-main">${KG.esc(s.one_line)}</p>
        <ol class="sum-points">${s.points.map((p) => `<li>${KG.esc(p)}</li>`).join('')}</ol>
        ${s.who ? `<div class="kv"><span>适用对象</span><span>${KG.esc(s.who)}</span></div>` : ''}`;
    };
    if (d.summary) return show(d.summary);
    el.innerHTML = `<div class="block-head"><h2 class="sec-h">摘要</h2>
      ${d.llm_ready ? '<button class="btn btn-tonal sl" id="gen-sum" type="button">生成</button>' : '<a class="btn btn-text sl" href="#/settings">未配置模型密钥</a>'}</div>`;
    const b = KG.$('#gen-sum', el);
    if (b) b.onclick = async () => {
      b.disabled = true; b.textContent = '生成中…';
      el.insertAdjacentHTML('beforeend', '<div class="linear" style="margin-top:8px"></div>');
      try { show(await KG.api(`/api/doc/${encodeURIComponent(d.doc_id)}/summary`, { method: 'POST' })); KG.refreshStatus(); }
      catch (e) { KG.snack(e.message); b.disabled = false; b.textContent = '重试'; KG.$('.linear', el)?.remove(); }
    };
  }

  KG.pages.docs = { render: list, update(r) { return list(KG.$('#view'), r); } };
  KG.pages.doc = { render: docPage, update(r) { return docPage(KG.$('#view'), r); }, leave() { egoView && egoView.kill(); egoView = null; } };
})();
