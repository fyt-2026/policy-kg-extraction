/* 设置：LLM / 重排 / 向量（密钥只写不读，只显示脱敏形式）、测试连接、向量索引、今日用量。 */
(() => {
  let poll = null;
  const SEC = {
    llm: { title: 'LLM', use: '问题理解 · 生成 · 引用核对 · 摘要', providers: { bailian: '阿里云百炼', openai_compatible: 'OpenAI 兼容', off: '关闭' } },
    rerank: { title: '重排', use: '召回结果重排', providers: { bailian: '阿里云百炼', off: '关闭' } },
    embedding: { title: '向量', use: '向量召回', providers: { bailian: '阿里云百炼', openai_compatible: 'OpenAI 兼容', local: '本机 bge-small-zh' } },
  };
  const SRC = { settings: '本页', file: 'secrets 文件', none: '' };

  const field = (id, label, value, attrs = '') =>
    `<label class="field dense"><input id="${id}" value="${KG.esc(value ?? '')}" ${attrs} placeholder=" "><label for="${id}">${label}</label></label>`;
  function section(key, s) {
    const m = SEC[key];
    const state = s.ready ? `<span class="pill ok">就绪</span>` : `<span class="pill warn">${KG.esc(s.ready_message)}</span>`;
    const price = s.price_per_m;
    return `<section class="set-sec" id="sec-${key}">
      <div class="block-head"><h2 class="sec-h">${m.title}</h2><span class="muted">${m.use}</span>${state}</div>
      <div class="set-form">
        <label class="field dense"><select id="${key}-provider">${s.providers.map((p) => `<option value="${p}" ${p === s.provider ? 'selected' : ''}>${m.providers[p] || p}</option>`).join('')}</select><label>服务商</label><span class="select-arrow">${KG.icon('more', 's20')}</span></label>
        ${field(`${key}-model`, '模型', s.model, 'maxlength="80" spellcheck="false"')}
        ${key === 'embedding' ? `<label class="field dense"><select id="embedding-dim">${[256, 512, 768, 1024, 1536, 2048].map((d) => `<option ${d === s.dimensions ? 'selected' : ''}>${d}</option>`).join('')}</select><label>维度</label><span class="select-arrow">${KG.icon('more', 's20')}</span></label>` : '<span></span>'}
        <div class="span2">${field(`${key}-base`, 'Base URL', s.base_url, 'maxlength="300" spellcheck="false" class="mono"')}</div>
        <div class="span2"><label class="field dense"><input id="${key}-key" type="password" autocomplete="off" maxlength="200" placeholder=" " spellcheck="false"><label for="${key}-key">API Key</label></label></div>
      </div>
      <dl class="fields compact num">
        <div><dt>当前 Key</dt><dd>${s.key_masked ? `${KG.esc(s.key_masked)} · ${SRC[s.key_source]}` : '—'}${KG.tip('只写不读；留空不改；仅接受按量付费 key（sk-，非 sk-sp-）')}</dd></div>
        <div><dt>单价 ¥/M tok</dt><dd>入 ${price[0]}${price[1] ? ` · 出 ${price[1]}` : ''}${s.price_known ? '' : KG.tip('未知模型，按旗舰价估')}</dd></div>
      </dl>
      <div class="set-actions">
        <button class="btn btn-filled sl" data-save="${key}" type="button">保存</button>
        <button class="btn btn-outlined sl" data-test="${key}" type="button">测试连接</button>
        ${s.key_source === 'settings' ? `<button class="btn btn-text sl" data-clear="${key}" type="button">清除本页 Key</button>` : ''}
        <span class="test-out num" id="${key}-test"></span>
      </div>
      ${key === 'embedding' ? '<div id="index-state"></div>' : ''}
    </section>`;
  }

  function indexState(view, e) {
    const st = e.index_state, est = st.estimate, meta = st.meta, job = st.job;
    const el = KG.$('#index-state', view);
    const seg = (attr, cur, opts) => `<div class="seg compact">${opts.map(([v, l]) => `<button class="seg-btn sl ${cur === v ? 'selected' : ''}" data-${attr}="${v}" type="button">${l}</button>`).join('')}</div>`;
    el.innerHTML = `<div class="index-box">
      <div class="block-head"><h3 class="sec-h">全库向量索引</h3>${KG.tip('更换模型或维度后须重建，否则查询向量与段落向量不可比')}</div>
      <dl class="fields compact num">
        <div><dt>使用中</dt><dd>${st.in_use === 'remote' ? KG.esc(e.model) : KG.esc(st.local_model)}</dd></div>
        <div><dt>已建</dt><dd>${meta ? `${KG.esc(meta.model)} · ${meta.dim}d · ${KG.fmt(meta.n_chunks)} 段 · ${KG.esc(meta.built_at)}` : '—'}</dd></div>
        <div><dt>重建估算</dt><dd>${KG.fmt(est.tokens)} tok · ¥${est.cost_cny} · ~${Math.ceil(est.minutes)} min${est.calibrated ? KG.tip(`字数→token 比 ${est.ratio}（30 段实测）`) : ''}</dd></div>
      </dl>
      <div class="seg-row"><span class="muted">索引来源</span>${seg('index', e.index, [['auto', '自动'], ['local', '本机']])}
        <span class="muted">检索方式</span>${seg('ann', e.ann, [['hnsw', 'HNSW ef=64'], ['exact', '精确']])}</div>
      ${job.running ? `<div class="job"><div class="linear det" style="--p:${(job.done / job.total * 100).toFixed(1)}%"></div><span class="num muted">${KG.fmt(job.done)} / ${KG.fmt(job.total)}</span></div>`
        : `${job.error ? `<div class="err">上次失败：${KG.esc(job.error)}</div>` : ''}<button class="btn btn-tonal sl" id="reindex" type="button" ${e.ready ? '' : 'disabled'}>重建索引</button>`}
    </div>`;
    KG.$$('[data-index]', el).forEach((b) => b.onclick = async () => { await save(view, { embedding: { index: b.dataset.index } }); });
    KG.$$('[data-ann]', el).forEach((b) => b.onclick = async () => { await save(view, { embedding: { ann: b.dataset.ann } }); });
    const rb = KG.$('#reindex', el);
    if (rb) rb.onclick = async () => {
      const ok = await KG.dialog('重建全库向量索引', `<span class="num">${KG.esc(e.model)} · ${KG.fmt(est.chunks)} 段 · ${KG.fmt(est.tokens)} tok · ¥${est.cost_cny} · ~${Math.ceil(est.minutes)} min</span>`, [['取消', false], ['重建', true, 'btn-filled']]);
      if (!ok) return;
      try { await KG.api('/api/reindex', { method: 'POST', body: { confirm_cost: est.cost_cny } }); KG.snack('重建已开始'); load(view); }
      catch (err) { KG.snack(err.message); }
    };
    clearInterval(poll);
    if (job.running) poll = setInterval(async () => {
      const j = await KG.api('/api/reindex');
      const bar = KG.$('.job .linear', el);
      if (bar) { bar.style.setProperty('--p', `${(j.done / j.total * 100).toFixed(1)}%`); KG.$('.job span', el).textContent = `${KG.fmt(j.done)} / ${KG.fmt(j.total)}`; }
      if (!j.running) { clearInterval(poll); load(view); }
    }, 2000);
  }

  function usage(view, s) {
    const u = s.usage, L = s.limits;
    const kinds = { chat: 'LLM', embed: '向量', rerank: '重排' };
    KG.$('#usage', view).innerHTML = `<section class="set-sec">
      <div class="block-head"><h2 class="sec-h">用量</h2><span class="muted num">${KG.esc(u.day)}</span>${KG.tip('logs/llm_usage.jsonl：仅记模型、token、耗时，不记内容和密钥；批处理不占每日额度')}</div>
      <table class="tbl num"><thead><tr><th>类型</th><th class="r">调用</th><th class="r">token</th><th class="r">花费</th></tr></thead><tbody>
        ${Object.entries(u.by_kind).map(([k, v]) => `<tr><td>${kinds[k] || k}</td><td class="r">${KG.fmt(v.calls)}</td><td class="r">${KG.fmt(v.tokens)}</td><td class="r">¥${v.cost_cny.toFixed(3)}</td></tr>`).join('')}
        <tr class="best"><td>今日合计</td><td class="r">${KG.fmt(u.calls)}</td><td class="r">${KG.fmt(u.prompt_tokens + u.completion_tokens)}</td><td class="r">¥${u.cost_cny.toFixed(2)}</td></tr></tbody></table>
      <dl class="fields compact num">
        <div><dt>网页今日</dt><dd>${KG.fmt(u.online_calls)} / ${L.daily_calls} 次 · ¥${u.online_cost_cny.toFixed(2)} / ${L.daily_cost_cny}</dd></div>
        <div><dt>累计</dt><dd>¥${u.total_cost_cny.toFixed(2)} / ${L.budget_cny}</dd></div>
        <div><dt>限流</dt><dd>${L.per_session_per_min} 次/分/会话 · 问题 ≤${L.max_question_chars} 字</dd></div>
      </dl>
      <div class="linear det" style="--p:${Math.min(100, u.total_cost_cny / L.budget_cny * 100).toFixed(1)}%"></div>
    </section>`;
  }

  async function save(view, patch) {
    try { const s = await KG.api('/api/settings', { method: 'PUT', body: patch }); fill(view, s); KG.snack('已保存'); KG.refreshStatus(); return true; }
    catch (e) { KG.snack(e.message, 6000); return false; }
  }
  function collect(view, key) {
    const p = { provider: KG.$(`#${key}-provider`, view).value, model: KG.$(`#${key}-model`, view).value.trim(), base_url: KG.$(`#${key}-base`, view).value.trim() };
    const k = KG.$(`#${key}-key`, view).value.trim();
    if (k) p.api_key = k;
    if (key === 'embedding') p.dimensions = +KG.$('#embedding-dim', view).value;
    return p;
  }
  const KIND = { access_denied: '403 无模型权限', rate_limited: '429 限流', auth: '401 Key 无效', timeout: '超时', network: '网络错误', not_configured: '未配置', limit: '已达用量上限' };

  function fill(view, s) {
    KG.$('#set-secs', view).innerHTML = ['llm', 'rerank', 'embedding'].map((k) => section(k, s[k])).join('');
    indexState(view, s.embedding);
    usage(view, s);
    KG.$$('[data-save]', view).forEach((b) => b.onclick = () => save(view, { [b.dataset.save]: collect(view, b.dataset.save) }));
    KG.$$('[data-clear]', view).forEach((b) => b.onclick = () => save(view, { [b.dataset.clear]: { clear_key: true } }));
    KG.$$('[data-test]', view).forEach((b) => b.onclick = async () => {
      const key = b.dataset.test, out = KG.$(`#${key}-test`, view);
      b.disabled = true; out.className = 'test-out num'; out.innerHTML = '<span class="spinner"></span>';
      try {
        const r = await KG.api('/api/settings/test', { method: 'POST', body: { section: key } });
        out.className = `test-out num ${r.ok ? 'ok' : r.kind === 'rate_limited' ? 'warn' : 'err'}`;
        out.innerHTML = r.ok ? `${KG.icon('check', 's16')}${KG.esc(r.model)} · ${r.ms} ms · ${KG.esc(r.detail)}`
          : `${KG.icon(r.kind === 'rate_limited' ? 'warn' : 'error', 's16')}${KIND[r.kind] || '失败'} · ${KG.esc(r.message)}`;
        KG.refreshStatus();
      } catch (e) { out.className = 'test-out err'; out.textContent = e.message; }
      b.disabled = false;
    });
  }

  async function load(view) { fill(view, await KG.api('/api/settings')); }

  KG.pages.settings = {
    async render(view) {
      view.innerHTML = `<div class="settings-page"><div id="set-secs"><div class="skeleton" style="height:320px"></div></div><div id="usage"></div></div>`;
      await load(view);
    },
    leave() { clearInterval(poll); },
  };
})();
