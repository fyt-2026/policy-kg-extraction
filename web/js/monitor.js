/* 运行监控：离线命中率、最近请求各步耗时、模型用量、进程资源、索引。每 10 秒刷新。 */
(() => {
  let timer = null;
  const STAGE = [['understand', '问题理解'], ['recall', '召回'], ['rerank', '重排'], ['validity', '失效文件识别'], ['generate', '生成'], ['verify', '引用核对'], ['total', '合计'], ['first_token', '首字']];
  const up = (s) => s > 86400 ? `${Math.floor(s / 86400)} d ${Math.floor(s % 86400 / 3600)} h` : s > 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min` : `${Math.floor(s / 60)} min`;
  const metric = (label, value, sub) => `<div class="metric"><span class="m-label">${label}</span><span class="m-value num">${value}</span><span class="m-sub num">${sub}</span></div>`;

  function draw(view, d) {
    const L = d.latency, U = d.usage, R = d.resources, O = d.offline, H = d.hnsw, Lm = d.limits;
    const hb = H.in_use === 'text-embedding-v4_1024' ? H.bench.bailian_text_embedding_v4 : H.bench.local_bge_small_zh;
    const m = O.modes;
    const top = m.hybrid_graph_rerank || m.hybrid_graph;
    view.innerHTML = `<div class="monitor-page">
      <section class="metric-row">
        ${metric(`Hit@1 · test ${O.n_test}${KG.tip('离线评测：三路召回 + 图谱 + 重排')}`, KG.pct(top?.['hit@1'], 1), `BM25 ${KG.pct(m.bm25?.['hit@1'], 1)}`)}
        ${metric(`P50 耗时 · 近 ${L.n} 次`, KG.ms(L.stages.total?.p50), `P95 ${KG.ms(L.stages.total?.p95)}`)}
        ${metric('模型调用 · 今日网页', `${KG.fmt(U.online_calls)}`, `¥${U.online_cost_cny.toFixed(2)} / 上限 ${Lm.daily_calls} 次 · ¥${Lm.daily_cost_cny}`)}
        ${metric('累计花费', `¥${U.total_cost_cny.toFixed(2)}`, `上限 ¥${Lm.budget_cny}`)}
        ${metric('进程内存', `${KG.fmt(R.rss_mb)} MB`, `CPU ${R.cpu_percent}% · ${R.cpu_count} 核 · 运行 ${up(R.uptime_s)}`)}
      </section>
      <div class="mon-grid">
        <section class="eval-sec">
          <div class="block-head"><h2 class="sec-h">各步耗时</h2><span class="muted num">${L.n ? `近 ${L.n} 次 · 自 ${KG.esc(L.since.replace('T', ' '))}` : '无请求记录'}</span></div>
          <table class="tbl num"><thead><tr><th>步骤</th><th class="r">P50</th><th class="r">P95</th><th class="r">次数</th></tr></thead><tbody>
            ${STAGE.filter(([k]) => L.stages[k]).map(([k, l]) => `<tr class="${k === 'total' ? 'best' : ''}"><td>${l}</td><td class="r">${KG.ms(L.stages[k].p50)}</td><td class="r">${KG.ms(L.stages[k].p95)}</td><td class="r">${L.stages[k].n}</td></tr>`).join('') || '<tr><td colspan="4" class="muted">—</td></tr>'}
          </tbody></table>
        </section>
        <section class="eval-sec">
          <div class="block-head"><h2 class="sec-h">今日用量</h2><span class="muted num">${KG.fmt(U.calls)} 次 · ${KG.fmt(U.prompt_tokens + U.completion_tokens)} tok · ¥${U.cost_cny.toFixed(2)}</span></div>
          <table class="tbl num"><thead><tr><th>类型</th><th class="r">调用</th><th class="r">token</th><th class="r">花费</th></tr></thead><tbody>
            ${Object.entries(U.by_kind).map(([k, v]) => `<tr><td>${{ chat: 'LLM', embed: '向量', rerank: '重排' }[k] || k}</td><td class="r">${KG.fmt(v.calls)}</td><td class="r">${KG.fmt(v.tokens)}</td><td class="r">¥${v.cost_cny.toFixed(3)}</td></tr>`).join('') || '<tr><td colspan="4" class="muted">—</td></tr>'}
          </tbody></table>
        </section>
        <section class="eval-sec">
          <div class="block-head"><h2 class="sec-h">向量检索</h2><span class="tag">${H.mode === 'hnsw' ? 'HNSW ef=64' : '精确'}</span></div>
          ${hb ? `<table class="tbl num"><tbody>
            <tr><td>Recall@10 vs 精确</td><td class="r b">${KG.pct(hb.ef[64]['recall@10'], 2)}</td></tr>
            <tr><td>查询 P50：HNSW / 精确</td><td class="r">${hb.ef[64].ms.p50} / ${hb.exact_ms.p50} ms</td></tr>
            <tr><td>向量数 × 维度</td><td class="r">${KG.fmt(hb.n)} × ${hb.dim}</td></tr>
            <tr><td>参数</td><td class="r">M=${hb.M} · efC=${hb.efConstruction}</td></tr>
            <tr><td>构建</td><td class="r">${hb.build_s} s</td></tr></tbody></table>` : '<div class="muted">—</div>'}
        </section>
        <section class="eval-sec">
          <div class="block-head"><h2 class="sec-h">索引</h2><span class="muted num">载入 ${d.load_s} s</span></div>
          <table class="tbl num"><tbody>${d.indexes.map((x) => `<tr><td>${KG.esc(x.label)}</td><td class="r">${x.mb} MB</td></tr>`).join('')}</tbody></table>
        </section>
      </div>
    </div>`;
  }

  KG.pages.monitor = {
    async render(view) {
      view.innerHTML = '<div class="monitor-page"><div class="skeleton" style="height:120px"></div></div>';
      const tick = async () => { try { draw(view, await KG.api('/api/monitor')); } catch (e) { view.innerHTML = KG.stateBox('监控数据载入失败', KG.esc(e.message)); } };
      await tick();
      timer = setInterval(tick, 10000);
    },
    leave() { clearInterval(timer); },
  };
})();
