/* 效果评测：读 /api/eval（reports/eval_v2.json）。只放表、图和数字。 */
(() => {
  let charts = [];
  const theme = () => ({
    text: KG.role('on-surface'), sub: KG.role('on-surface-variant'), grid: KG.role('outline-variant'),
    primary: KG.role('primary'), sc: KG.role('secondary-container'), ter: KG.role('tertiary'), err: KG.role('error'),
  });
  const font = '"Roboto Flex", "Noto Sans SC", sans-serif';
  const ORDER = ['bm25', 'vector_local', 'vector_remote', 'hybrid', 'hybrid_graph_equal', 'hybrid_graph', 'hybrid_graph_rerank_nopin', 'hybrid_graph_rerank', 'full'];
  const SHORT = { bm25: 'BM25', vector_local: '向量 bge-small-zh', vector_remote: '向量 text-embedding-v4', hybrid: 'BM25 + 向量',
    hybrid_graph_equal: '+ 图谱（等权）', hybrid_graph: '+ 图谱（dev 调权）', hybrid_graph_rerank_nopin: '+ 重排（无置顶）',
    hybrid_graph_rerank: '+ 重排 qwen3-rerank', full: '+ LLM 改写' };
  const pct = (x) => x == null ? '—' : `${(x * 100).toFixed(1)}%`;
  const sec = (ms) => KG.ms(ms);

  function barChart(el, keys, modes, metric, best) {
    const t = theme();
    const c = echarts.init(el, null, { renderer: 'svg' });
    const fmt = (v) => metric === 'mrr@10' ? v.toFixed(3) : `${(v * 100).toFixed(1)}%`;
    c.setOption({
      animationDuration: 400, animationDurationUpdate: 400, animationEasingUpdate: 'cubicOut',
      grid: { left: 168, right: 64, top: 4, bottom: 20 },
      xAxis: { type: 'value', max: 1, axisLabel: { color: t.sub, fontFamily: font, fontSize: 11, formatter: (v) => metric === 'mrr@10' ? v.toFixed(1) : `${Math.round(v * 100)}%` }, splitLine: { lineStyle: { color: t.grid, opacity: 0.5 } } },
      yAxis: { type: 'category', inverse: true, data: keys.map((k) => SHORT[k]), axisLabel: { color: t.text, fontFamily: font, fontSize: 12 }, axisLine: { show: false }, axisTick: { show: false } },
      series: [{ type: 'bar', barWidth: 12, data: keys.map((k) => ({ value: modes[k].test[metric], itemStyle: { color: k === best ? t.primary : t.sc, borderRadius: [0, 2, 2, 0] } })),
        label: { show: true, position: 'right', color: t.text, fontFamily: font, fontSize: 11, formatter: (p) => fmt(p.value) } }],
      tooltip: { trigger: 'item', formatter: (p) => `${p.name}：${fmt(p.value)}` },
    });
    charts.push(c);
    return c;
  }

  async function render(view) {
    view.innerHTML = '<div class="eval-page"><div class="skeleton" style="height:320px"></div></div>';
    let d;
    try { d = await KG.api('/api/eval'); }
    catch (e) { view.innerHTML = KG.stateBox('无评测结果', KG.esc(e.message)); return; }
    const R = d.retrieval, modes = R.modes;
    const keys = ORDER.filter((k) => modes[k] && modes[k].test);
    const h1 = (k) => modes[k]?.test['hit@1'];
    const best = keys.reduce((a, k) => (h1(k) > h1(a) ? k : a), keys[0]);
    const S = R.subsets_test || {};
    const A = d.answers, J = d.judge, G = d.agreement, V = d.validity, H = d.hnsw;
    const lat = (A && A.latency_ms) || {};
    const sub = (s, k) => S[s] && S[s][k] ? S[s][k]['hit@1'] : null;
    const vc = A ? A.verify_counts : {};
    const checked = Object.entries(vc).filter(([k]) => k !== 'skip' && k !== 'abstain').reduce((s, [, v]) => s + v, 0);
    const flagged = (vc.unsupported || 0) + (vc.no_cite || 0) + (vc.bad_cite || 0);
    const hb = H && H.bailian_text_embedding_v4;

    view.innerHTML = `<div class="eval-page">
      <div class="stat-line num"><span>题集 <b>88</b></span><span>dev <b>${R.n_dev}</b> / test <b>${R.n_test}</b>${KG.tip('按子集分层随机对半，seed=2026；权重仅在 dev 上网格搜索 90 组；下列均为 test')}</span>
        <span>粒度 文件级</span><span>生成于 ${KG.esc(d.generated_at)}</span></div>

      <section class="eval-sec">
        <div class="block-head"><h2 class="sec-h">检索</h2><span class="muted">test ${R.n_test} 题</span>
          <div class="seg compact metric-seg">${[['hit@1', 'Hit@1'], ['hit@5', 'Hit@5'], ['mrr@10', 'MRR@10']].map(([m, l], i) => `<button class="seg-btn sl ${i === 0 ? 'selected' : ''}" data-m="${m}" type="button">${l}</button>`).join('')}</div></div>
        <div class="chart" id="c-modes" style="height:${keys.length * 30 + 28}px"></div>
      </section>

      <section class="eval-sec">
        <div class="block-head"><h2 class="sec-h">按题型 Hit@1</h2><span class="muted">test</span>${KG.tip('关系题金标准来自抽取结果，对图谱有利')}</div>
        <table class="tbl num"><thead><tr><th>方法</th><th class="r">手写 ${S.manual?.bm25?.n ?? ''}</th><th class="r">文号 ${S.wenhao?.bm25?.n ?? ''}</th><th class="r">关系 ${S.relation?.bm25?.n ?? ''}</th></tr></thead>
          <tbody>${keys.filter((k) => S.manual && S.manual[k]).map((k) => `<tr class="${k === best ? 'best' : ''}"><td>${SHORT[k]}</td>${['manual', 'wenhao', 'relation'].map((s) => `<td class="r"><span class="cell" style="--v:${sub(s, k) ?? 0}">${pct(sub(s, k))}</span></td>`).join('')}</tr>`).join('')}</tbody></table>
      </section>

      ${V ? `<section class="eval-sec">
        <div class="block-head"><h2 class="sec-h">失效文件识别</h2><span class="muted num">${V.n} 题 · 候选 ${V.candidates_scanned} 份旧文件</span>${KG.tip('只保留不做识别时排第一的正是过期文件的题；同一检索结果、同一模型各生成一次')}</div>
        <table class="tbl num"><thead><tr><th>指标</th><th class="r">不做</th><th class="r">做</th></tr></thead><tbody>
          <tr><td>答案引用现行文件</td><td class="r">${V.summary.without.answer_cites_current} / ${V.n}</td><td class="r b">${V.summary.with.answer_cites_current} / ${V.n}</td></tr>
          <tr><td>首段为现行文件</td><td class="r">${V.summary.without.top_is_current_valid} / ${V.n}</td><td class="r b">${V.summary.with.top_is_current_valid} / ${V.n}</td></tr>
          <tr><td>已废止类：引用废止文件</td><td class="r">${V.by_kind.repealed.without} / ${V.by_kind.repealed.n}</td><td class="r b">${V.by_kind.repealed.with} / ${V.by_kind.repealed.n}</td></tr>
          <tr><td>有新版本类</td><td class="r">${V.by_kind.superseded.without} / ${V.by_kind.superseded.n}</td><td class="r">${V.by_kind.superseded.with} / ${V.by_kind.superseded.n}</td></tr>
          <tr><td>已修改类</td><td class="r">${V.by_kind.amended.without} / ${V.by_kind.amended.n}</td><td class="r">${V.by_kind.amended.with} / ${V.by_kind.amended.n}</td></tr>
        </tbody></table>
      </section>` : ''}

      ${A ? `<section class="eval-sec">
        <div class="block-head"><h2 class="sec-h">回答</h2><span class="muted num">test ${A.n} 题</span></div>
        <div>
          <table class="tbl num"><tbody>
            <tr><td>上下文含金标准文件</td><td class="r b">${pct(A.gold_in_sources)}</td></tr>
            <tr><td>答案片段命中：LLM / 抽取式</td><td class="r">${A.hint_in_llm_answer}/${A.hint_n} · ${A.hint_in_extractive}/${A.hint_n}</td></tr>
            <tr><td>引用核对：支撑</td><td class="r b">${vc.supported || 0} / ${checked}</td></tr>
            <tr><td>引用核对：部分 / 无依据</td><td class="r">${vc.partial || 0} / ${flagged}</td></tr>
            ${J ? `<tr><td>LLM 裁判：正确 / 部分 / 错误${KG.tip(`裁判 ${J.model}，与生成同一模型`)}</td><td class="r">${J.correctness.correct || 0} / ${J.correctness.partial || 0} / ${J.correctness.wrong || 0}</td></tr>` : ''}
            ${G ? `<tr><td>人工复核一致率</td><td class="r b">${G.exact_correctness}/${G.n} · ${pct(G.rate_exact)}</td></tr>` : ''}
          </tbody></table>
          
        </div>
      </section>` : ''}

      ${lat.total ? `<section class="eval-sec">
        <div class="block-head"><h2 class="sec-h">耗时</h2><span class="muted num">test ${A.n} 题 · P50 / P95</span></div>
        <div class="chart" id="c-lat" style="height:300px"></div>
      </section>` : ''}

      ${hb ? `<section class="eval-sec">
        <div class="block-head"><h2 class="sec-h">向量索引 HNSW</h2><span class="muted num">${KG.fmt(hb.n)} × ${hb.dim} · ${hb.n_queries} 查询 · M=${hb.M} · efC=${hb.efConstruction}</span></div>
        <table class="tbl num"><thead><tr><th>方式</th><th class="r">Recall@10</th><th class="r">P50</th><th class="r">P95</th></tr></thead><tbody>
          ${Object.entries(hb.ef).map(([ef, x]) => `<tr><td>HNSW ef=${ef}${ef === '64' ? ' <span class="tag">线上</span>' : ''}</td><td class="r">${pct(x['recall@10'])}</td><td class="r">${x.ms.p50} ms</td><td class="r">${x.ms.p95} ms</td></tr>`).join('')}
          <tr><td>精确</td><td class="r">100.0%</td><td class="r">${hb.exact_ms.p50} ms</td><td class="r">${hb.exact_ms.p95} ms</td></tr></tbody></table>
      </section>` : ''}
    </div>`;

    const mc = barChart(KG.$('#c-modes', view), keys, modes, 'hit@1', best);
    KG.$$('.metric-seg .seg-btn', view).forEach((b) => b.onclick = () => {
      KG.$$('.metric-seg .seg-btn', view).forEach((x) => x.classList.toggle('selected', x === b));
      const m = b.dataset.m; const t = theme();
      const bm = keys.reduce((a, k) => (modes[k].test[m] > modes[a].test[m] ? k : a), keys[0]);
      mc.setOption({ series: [{ data: keys.map((k) => ({ value: modes[k].test[m], itemStyle: { color: k === bm ? t.primary : t.sc, borderRadius: [0, 2, 2, 0] } })),
        label: { formatter: (p) => m === 'mrr@10' ? p.value.toFixed(3) : `${(p.value * 100).toFixed(1)}%` } }],
        xAxis: { axisLabel: { formatter: (v) => m === 'mrr@10' ? v.toFixed(1) : `${Math.round(v * 100)}%` } } });
    });
    if (J && KG.$('#c-judge', view)) {
      const t = theme(); const c = echarts.init(KG.$('#c-judge', view), null, { renderer: 'svg' });
      const cats = [['correct', '正确', t.primary], ['partial', '部分', t.ter], ['wrong', '错误', t.err]];
      c.setOption({ grid: { left: 0, right: 0, top: 4, bottom: 4 }, xAxis: { type: 'value', show: false, max: J.n }, yAxis: { type: 'category', show: false, data: ['j'] },
        series: cats.map(([k, l, col]) => ({ type: 'bar', stack: 'a', name: l, barWidth: 24, data: [J.correctness[k] || 0], itemStyle: { color: col },
          label: { show: (J.correctness[k] || 0) > 0, color: KG.role('on-primary'), fontFamily: font, fontSize: 11, formatter: `${l} {c}` } })) });
      charts.push(c);
    }
    if (lat.total && KG.$('#c-lat', view)) {
      const t = theme(); const c = echarts.init(KG.$('#c-lat', view), null, { renderer: 'svg' });
      const st = [['understand', '问题理解'], ['recall', '召回'], ['rerank', '重排'], ['validity', '失效文件识别'], ['generate', '生成'], ['verify', '引用核对'], ['total', '合计']].filter(([k]) => lat[k]);
      c.setOption({ grid: { left: 96, right: 64, top: 20, bottom: 4 }, legend: { top: 0, right: 0, itemWidth: 10, itemHeight: 8, textStyle: { color: t.sub, fontFamily: font, fontSize: 11 }, data: ['P50', 'P95'] },
        xAxis: { type: 'value', show: false }, yAxis: { type: 'category', inverse: true, data: st.map((x) => x[1]), axisLabel: { color: t.text, fontFamily: font, fontSize: 12 }, axisLine: { show: false }, axisTick: { show: false } },
        series: [
          { name: 'P50', type: 'bar', barGap: '30%', barWidth: 11, data: st.map(([k]) => lat[k].p50), itemStyle: { color: t.primary }, label: { show: true, position: 'right', color: t.text, fontFamily: font, fontSize: 11, formatter: (p) => sec(p.value) } },
          { name: 'P95', type: 'bar', barWidth: 11, data: st.map(([k]) => lat[k].p95), itemStyle: { color: t.sc }, label: { show: true, position: 'right', color: t.sub, fontFamily: font, fontSize: 11, formatter: (p) => sec(p.value) } }] });
      charts.push(c);
    }
    window.addEventListener('resize', resize);
  }
  const resize = () => charts.forEach((c) => c.resize());
  KG.pages.eval = { render, leave() { charts.forEach((c) => c.dispose()); charts = []; window.removeEventListener('resize', resize); } };
})();
