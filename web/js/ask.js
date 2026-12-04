/* 问答页：首页（检索框 + 示例 + 最近）和答案页（流式答案 | 六步流水线 | 来源 | 检索过程）。只放字段和数字。 */
(() => {
  const HKEY = 'kg.history';
  const history = () => { try { return JSON.parse(localStorage.getItem(HKEY) || '[]'); } catch { return []; } };
  const remember = (q) => { const h = history().filter((x) => x.q !== q); h.unshift({ q, t: Date.now() }); localStorage.setItem(HKEY, JSON.stringify(h.slice(0, 8))); };
  let ctrl = null;

  const STEPS = [
    { id: 'understand', title: '问题理解', tip: 'LLM 抽取实体 / 文号 / 意图并改写查询；规则实体链接并行' },
    { id: 'recall', title: '召回', tip: 'BM25、向量、图谱三路各取 ≤50 份文件，文件级加权 RRF（k=60）' },
    { id: 'rerank', title: '重排', tip: 'RRF 前 12 份文件 × 2 段；点名文件（文号 / 书名号）置顶' },
    { id: 'validity', title: '失效文件识别', tip: '按库内废止、修订边和同名新版本替换过期文件' },
    { id: 'generate', title: '生成', tip: '仅基于前 6 段，逐句标注 [n]' },
    { id: 'verify', title: '引用核对', tip: '规则预检 → LLM 逐句判定 → 字面重合度兜底' },
  ];
  const INTENT = { 问内容: '内容', 问文号: '文号', 问关系: '关系', 问日期或数字: '日期 / 数字', 其他: '其他' };
  const HOW = { 文号: '文号', 书名号题名: '书名号', 题名: '题名', '书名号题名(库外)': '库外', 机关词典: '机关', 地区词典: '地区', 地级市: '地区', 主题词典: '主题' };

  function searchbar(q = '', compact = false) {
    return `<form class="searchbar ${compact ? 'compact' : ''}" id="ask-form" role="search">
      ${KG.icon('search')}
      <input id="ask-input" name="q" maxlength="200" autocomplete="off" value="${KG.esc(q)}" placeholder="问题、文号或《题名》" aria-label="问题">
      <button class="btn btn-filled sl" type="submit">检索</button>
    </form>`;
  }
  function bindForm(view) {
    KG.$('#ask-form', view).onsubmit = (e) => {
      e.preventDefault();
      const q = KG.$('#ask-input', view).value.trim();
      if (q.length < 2) { KG.snack('至少 2 个字'); return; }
      location.hash = `#/ask?q=${encodeURIComponent(q)}`;
    };
  }

  async function home(view) {
    view.innerHTML = `<div class="ask-home">
      ${searchbar()}
      <div class="stat-line num" id="home-stats"></div>
      <div class="home-cols">
        <section><h2 class="sec-h">示例</h2><div class="rows" id="examples">${'<div class="skeleton" style="height:36px;margin-bottom:4px"></div>'.repeat(5)}</div></section>
        <section id="recent-sec" hidden><h2 class="sec-h">最近</h2><div class="rows" id="recent"></div></section>
      </div>
    </div>`;
    bindForm(view);
    KG.$('#ask-input', view).focus();
    const recent = history();
    if (recent.length) {
      KG.$('#recent-sec', view).hidden = false;
      KG.$('#recent', view).innerHTML = recent.map((x) => `<a class="row sl" href="#/ask?q=${encodeURIComponent(x.q)}"><span>${KG.esc(x.q)}</span></a>`).join('');
    }
    const h = await KG.api('/api/home');
    const f = h.facets;
    KG.$('#home-stats', view).innerHTML = `<span>文件 <b>${KG.fmt(f.n_docs)}</b></span><span>段落 <b>${KG.fmt(f.n_chunks)}</b></span>
      <span>年份 <b>${f.year_min}–${f.year_max}</b></span><span>图谱 <b>${KG.fmt(h.graph.nodes)}</b> 节点 · <b>${KG.fmt(h.graph.edges)}</b> 边</span>
      ${h.llm_ready ? '' : `<span class="warn-text">${KG.esc(h.llm_message)} · <a href="#/settings">设置</a></span>`}`;
    KG.$('#examples', view).innerHTML = h.examples.map((x) => `<a class="row sl" href="#/ask?q=${encodeURIComponent(x.q)}">
        <span class="tag">${KG.esc(x.why)}</span><span>${KG.esc(x.q)}</span></a>`).join('');
  }

  function cited(text, sources) {
    return KG.esc(text).replace(/\[(\d{1,2})\]/g, (m, n) => sources && sources[n - 1]
      ? `<button class="cite sl" type="button" data-n="${n}" title="${KG.esc(sources[n - 1].title)}">${n}</button>` : `<span class="cite bad" title="无此编号">${n}</span>`);
  }

  function stepHtml(s, i) {
    return `<li class="step pending" id="step-${s.id}">
      <div class="step-head"><span class="step-mark num">${i + 1}</span><span class="step-title">${s.title}</span>${KG.tip(s.tip)}<span class="step-ms num"></span></div>
      <div class="step-out"></div></li>`;
  }
  function setStep(view, id, state, outHtml, ms) {
    const li = KG.$(`#step-${id}`, view);
    if (!li) return;
    li.classList.remove('pending', 'running', 'done', 'warn');
    li.classList.add(state);
    const mark = KG.$('.step-mark', li);
    if (state === 'running') mark.innerHTML = '<span class="spinner"></span>';
    else if (state === 'done') mark.innerHTML = KG.icon('check', 's16');
    else if (state === 'warn') mark.innerHTML = KG.icon('warn', 's16');
    if (outHtml != null) { const o = KG.$('.step-out', li); o.innerHTML = outHtml; o.classList.add('show'); }
    if (ms != null) KG.$('.step-ms', li).textContent = KG.ms(ms);
  }
  const note = (t) => t ? `<div class="step-note">${KG.esc(t)}</div>` : '';
  const kv = (k, v) => v ? `<div class="kv"><span>${k}</span><span>${v}</span></div>` : '';
  const modelLine = (m, t) => m ? kv('模型', `${KG.esc(m)}${t ? ` · ${KG.tok(t)}` : ''}`) : '';

  async function answer(view, q) {
    remember(q);
    view.innerHTML = `<div class="ask-answer">
      ${searchbar(q, true)}
      <div class="ask-grid">
        <section class="answer-col">
          <article class="answer-block" aria-live="polite">
            <div class="block-head"><h2 class="sec-h">回答</h2><span id="answer-mode"></span></div>
            <div id="answer-note"></div>
            <div class="answer-text cjk-read" id="answer-text"><div class="skeleton" style="height:16px;width:92%"></div><div class="skeleton" style="height:16px;width:76%;margin-top:8px"></div></div>
            <div class="verify-sum" id="verify-sum"></div>
          </article>
          <section id="sources-sec" hidden>
            <div class="block-head"><h2 class="sec-h">来源</h2><span class="muted num" id="src-count"></span></div>
            <table class="tbl src-tbl"><thead><tr><th class="c-n">#</th><th>文件 / 段落</th><th class="c-tl">时效性</th><th class="c-sc">重排分</th></tr></thead><tbody id="sources"></tbody></table>
          </section>
          <details class="trace" id="trace" hidden>
            <summary class="sl"><span class="sec-h">检索过程</span><span class="muted num" id="trace-sum"></span>${KG.icon('more', 's20')}</summary>
            <div class="trace-body" id="trace-body"></div>
          </details>
        </section>
        <aside class="pipeline">
          <div class="block-head"><h2 class="sec-h">流水线</h2><span class="muted num" id="total-ms"></span></div>
          <ol class="steps">${STEPS.map(stepHtml).join('')}</ol>
        </aside>
      </div>
    </div>`;
    bindForm(view);
    ctrl && ctrl.abort();
    ctrl = new AbortController();
    const ansEl = KG.$('#answer-text', view);
    let sources = [], text = '', started = false;
    const renderText = () => { ansEl.innerHTML = cited(text, sources) + '<span class="caret"></span>'; };
    ansEl.addEventListener('click', (e) => {
      const b = e.target.closest('.cite[data-n]'); if (!b) return;
      const s = sources[b.dataset.n - 1]; const sent = b.closest('.sent');
      if (s) KG.openChunk(s.chunk, sent ? sent.dataset.clean : '');
    });
    try {
      for await (const [ev, d] of KG.sse('/api/ask/stream', { q }, ctrl.signal)) {
        if (ev === 'stage') setStep(view, d.step, 'running');
        else if (ev === 'understand') {
          const u = d.llm;
          let out = '';
          if (u) {
            out += kv('意图', KG.esc(INTENT[u.intent] || u.intent) + (u.relation ? ` · ${KG.esc(u.relation)}` : ''));
            if (u.entities.length) out += kv('实体', `<span class="chips">${u.entities.map((e) => `<span class="tag">${KG.esc(e.text)}</span>`).join('')}</span>`);
            if (u.wenhao.length) out += kv('文号', u.wenhao.map(KG.esc).join('、'));
            if (u.rewrite && u.rewrite !== q) out += kv('改写', KG.esc(u.rewrite));
          }
          if (d.links.length) out += kv('链接', `<span class="chips">${d.links.slice(0, 4).map((l) => `<span class="tag" title="${KG.esc(l.label)}">${KG.esc(KG.shortLabel(l.label, l.type, 12))} · ${HOW[l.how.replace('(大模型)', '')] || l.how}</span>`).join('')}</span>`);
          out += modelLine(d.model, d.tokens);
          setStep(view, 'understand', u ? 'done' : 'warn', out + note(d.note), d.ms);
        } else if (ev === 'recall') {
          const c = d.counts;
          const out = `<div class="route num">BM25 <b>${c.bm25 ?? 0}</b> · 向量 <b>${c.vector ?? 0}</b> · 图谱 <b>${c.graph ?? 0}</b> → RRF</div>
            ${kv('向量', `${KG.esc(d.embedding)} · ${KG.esc(d.vector_index || '')}`)}${d.graph_weight != null ? kv('图谱权重', `<span class="num">${d.graph_weight}</span>`) : ''}
            ${d.fused[0] ? kv('Top 1', `${KG.esc(KG.shortLabel(d.fused[0].title, 'doc', 18))} <span class="num muted">${d.fused[0].score}</span>`) : ''}${note(d.note)}`;
          setStep(view, 'recall', 'done', out, d.ms);
        } else if (ev === 'rerank') {
          const rows = d.after.slice(0, 6).map((a, i) => {
            const mv = a.before - (i + 1);
            const tag = mv > 0 ? `<span class="mv up">▲${mv}</span>` : mv < 0 ? `<span class="mv down">▼${-mv}</span>` : '<span class="mv">—</span>';
            return `<tr><td class="num">${i + 1}</td><td class="t">${KG.esc(KG.shortLabel(a.title, 'doc', 14))}</td><td class="num">${a.score != null ? a.score.toFixed(3) : '—'}</td><td>${tag}</td></tr>`;
          }).join('');
          const out = `<table class="tbl mini"><thead><tr><th>#</th><th>文件</th><th>分</th><th>Δ</th></tr></thead><tbody>${rows}</tbody></table>
            ${modelLine(d.model, d.tokens)}${kv('候选', `<span class="num">${d.pool} 段</span>`)}${note(d.note)}`;
          setStep(view, 'rerank', d.model ? 'done' : 'warn', out, d.ms);
        } else if (ev === 'validity') {
          const yr = (s) => String(s || '').slice(0, 4);
          const swap = (c) => {
            const cur = c.current || c.replacement;
            const old = `《${KG.esc(KG.shortLabel(c.title, 'doc', 14))}》${yr(c.date)}`;
            if (!cur) return `${old} ${KG.tl(c.state)}`;
            const same = cur.title === c.title;
            return `${old} → ${same ? '' : `《${KG.esc(KG.shortLabel(cur.title, 'doc', 14))}》`}${yr(cur.date)}`;
          };
          const out = d.changes.length ? `<ul class="swap-list num">${d.changes.slice(0, 4).map((c) => `<li>${KG.tl(c.state === 'repealed' ? 'repealed' : 'amended', c.text)}${swap(c)}</li>`).join('')}</ul>`
            : `<div class="muted num">${d.checked} 段 · 无失效</div>`;
          setStep(view, 'validity', 'done', out, d.ms);
        } else if (ev === 'sources') {
          sources = d.sources;
          KG.$('#sources-sec', view).hidden = false;
          KG.$('#src-count', view).textContent = `${sources.length} 段`;
          KG.$('#sources', view).innerHTML = sources.map((s, i) => {
            const st = s.validity ? s.validity.state : 'valid';
            return `<tr class="src-row" data-i="${i}"><td class="c-n num">${s.n}</td>
              <td><div class="src-title">${KG.esc(s.title)}${s.validity && s.validity.added_for ? ' <span class="tag">补入</span>' : ''}</div>
                <div class="src-meta num">${[s.wenhao, s.issuer, s.date].filter(Boolean).map(KG.esc).join(' · ')}</div>
                <div class="src-text">${KG.esc(s.text.slice(0, 120))}…</div></td>
              <td class="c-tl">${KG.tl(st, s.validity && s.validity.text)}</td><td class="c-sc num">${s.score != null ? s.score.toFixed(3) : '—'}</td></tr>`;
          }).join('');
          KG.$$('.src-row', view).forEach((b) => b.onclick = () => KG.openChunk(sources[b.dataset.i].chunk));
        } else if (ev === 'token') {
          if (!started) { started = true; ansEl.innerHTML = ''; }
          text += d.t; renderText();
        } else if (ev === 'token_reset') { text = ''; started = false; }
        else if (ev === 'answer') {
          text = d.text; ansEl.innerHTML = text ? cited(text, sources) : '<span class="muted">无结果</span>';
          KG.$('#answer-mode', view).innerHTML = d.mode === 'llm' ? `<span class="tag">${KG.esc(d.model)}</span>` : '<span class="tag warn">抽取式</span>';
          if (d.note) KG.$('#answer-note', view).innerHTML = `<div class="banner">${KG.icon('info', 's16')}<span>${KG.esc(d.note)}${/密钥|key/.test(d.note) ? ' · <a href="#/settings">设置</a>' : ''}</span></div>`;
          const out = d.mode === 'llm' ? `${modelLine(d.model, d.tokens)}${kv('首字', `<span class="num">${KG.ms(d.first_token_ms)}</span>`)}${kv('上下文', `<span class="num">${d.n_sources} 段</span>`)}` : note(d.note);
          setStep(view, 'generate', d.mode === 'llm' ? 'done' : 'warn', out, d.ms);
        } else if (ev === 'verify') {
          const BAD = ['unsupported', 'no_cite', 'bad_cite'];
          const bad = d.rows.filter((r) => BAD.includes(r.verdict));
          const part = d.rows.filter((r) => r.verdict === 'partial');
          const checked = d.rows.filter((r) => r.verdict !== 'skip' && r.verdict !== 'abstain');
          ansEl.innerHTML = d.rows.map((r) => /^口径[：:]/.test(r.clean)
            ? `<span class="footnote">${cited(r.text, sources)}</span>`
            : `<span class="sent v-${r.verdict}" data-clean="${KG.esc(r.clean)}" title="${KG.esc(r.reason)}">${cited(r.text, sources)}${BAD.includes(r.verdict) ? KG.icon('warn', 's16 flag') : ''}</span>`).join('');
          const ok = checked.length - bad.length - part.length;
          KG.$('#verify-sum', view).innerHTML = checked.length ? `<div class="verify-line num">
              <span class="vs ok">支撑 ${ok}</span><span class="vs part">部分 ${part.length}</span><span class="vs bad">无依据 ${bad.length}</span>
              <span class="muted">/ ${checked.length} 句</span>${KG.tip('悬停句子查看核对理由')}</div>` : '';
          const out = `<div class="route num">支撑 <b>${ok}</b> · 部分 <b>${part.length}</b> · 无依据 <b>${bad.length}</b> / ${checked.length}</div>
            ${kv('方法', d.method === 'llm' ? 'LLM 逐句' : '字面重合度')}${modelLine(d.model, d.tokens)}
            ${bad.concat(part).slice(0, 2).map((r) => `<div class="flagged">${KG.esc(r.clean.slice(0, 36))}${r.clean.length > 36 ? '…' : ''}<span class="muted">${KG.esc(r.reason)}</span></div>`).join('')}${note(d.note)}`;
          setStep(view, 'verify', bad.length ? 'warn' : 'done', out, d.ms);
        } else if (ev === 'trace') traceView(view, d);
        else if (ev === 'done') KG.$('#total-ms', view).textContent = `总耗时 ${KG.ms(d.ms.total)}`;
        else if (ev === 'error') throw new Error(d.message);
      }
      KG.refreshStatus();
    } catch (e) {
      if (e.name === 'AbortError') return;
      ansEl.innerHTML = `<div class="banner error">${KG.icon('error', 's16')}<span>${KG.esc(e.message)}</span></div>`;
      KG.$$('.step.running', view).forEach((li) => setStep(view, li.id.slice(5), 'warn', note('未完成')));
    }
  }

  function traceView(view, d) {
    const LAB = { bm25: 'BM25', vector: '向量', graph: '图谱' };
    const col = (title, list) => `<div class="trace-col"><div class="trace-h">${title}</div><ol>${list.map((h) =>
      `<li data-doc="${h.doc_id}"><span class="t">${KG.esc(KG.shortLabel(h.title, 'doc', 16))}</span><span class="num muted">${h.score}</span></li>`).join('') || '<li class="muted">—</li>'}</ol></div>`;
    const cols = Object.keys(d.stages).map((s) => col(LAB[s], d.stages[s].slice(0, 10))).join('');
    KG.$('#trace-body', view).innerHTML = `<div class="trace-cols">${cols}${col(`RRF${d.graph_weight != null ? ` · 图谱 w=${d.graph_weight}` : ''}`, d.fused.slice(0, 10))}</div>`;
    KG.$('#trace-sum', view).textContent = `Top 10 × ${Object.keys(d.stages).length + 1} 列`;
    const tb = KG.$('#trace', view); tb.hidden = false;
    tb.addEventListener('mouseover', (e) => {
      const li = e.target.closest('li[data-doc]'); KG.$$('li.same', tb).forEach((x) => x.classList.remove('same'));
      if (li) KG.$$(`li[data-doc="${li.dataset.doc}"]`, tb).forEach((x) => x.classList.add('same'));
    });
  }

  KG.pages.ask = {
    render(view, r) { const q = r.params.get('q'); return q ? answer(view, q) : home(view); },
    update(r) { const view = KG.$('#view'); return this.render(view, r); },
    leave() { ctrl && ctrl.abort(); },
  };
})();
