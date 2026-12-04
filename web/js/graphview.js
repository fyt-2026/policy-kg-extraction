/* sigma.js v3 + graphology 的薄封装：标签带底色描边、悬停高亮邻居并淡化其余、筛选渐变、相机飞到节点。
   全局地图和单份文件的关系图都用它。 */
(() => {
  const { Graph, Sigma, forceAtlas2 } = window.KGLib;

  // M3 emphasized 缓动 cubic-bezier(0.2, 0, 0, 1) 的数值解，给 sigma 相机动画用
  function bezier(x1, y1, x2, y2) {
    const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
    const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
    const X = (t) => ((ax * t + bx) * t + cx) * t, Y = (t) => ((ay * t + by) * t + cy) * t, dX = (t) => (3 * ax * t + 2 * bx) * t + cx;
    return (x) => { let t = x; for (let i = 0; i < 6; i++) { const d = dX(t); if (Math.abs(d) < 1e-6) break; t -= (X(t) - x) / d; } return Y(Math.min(1, Math.max(0, t))); };
  }
  KG.emphasized = bezier(0.2, 0, 0, 1);

  KG.shortLabel = (label, type, max = 16) => {
    let s = String(label || '');
    if (type === 'doc' || type === 'extdoc') {
      s = s.replace(/^(国务院办公厅|国务院)(关于)?(印发|转发)?/, '').replace(/(的通知|的批复|的意见|的决定|的函)$/, '').replace(/^中华人民共和国/, '');
    }
    if (s.length > max) s = s.slice(0, max - 1) + '…';
    return s;
  };

  function drawLabelFactory(getHalo, getAvoid, getFrame) {
    return function drawLabel(ctx, data, settings) {
      if (!data.label) return;
      const size = data.labelSize || settings.labelSize;
      ctx.font = `${data.labelWeight || settings.labelWeight} ${size}px ${settings.labelFont}`;
      // 标签默认画在点的右边；放不下（会被画布右边缘切掉）就画到左边
      const w = ctx.measureText(data.label).width;
      const fr = getFrame ? getFrame() : null;
      // 可用宽度：画布宽度；侧边面板打开时只到面板左缘
      const cw = fr && fr.limitX != null ? fr.limitX : ctx.canvas.width / (window.devicePixelRatio || 1);
      let x = data.x + data.size + 4;
      if (x + w > cw - 6) x = data.x - data.size - 4 - w;
      const y = data.y + size / 3;
      if (!data.hoverLabel) {
        const ch = ctx.canvas.height / (window.devicePixelRatio || 1);
        if (x < 4 || x + w > cw - 4 || y - size < 2 || y + 4 > ch) return;  // 放不进可见区域就不画
        const r = { x0: x - 2, x1: x + w + 2, y0: y - size - 1, y1: y + 4 };
        const hit = (q) => r.x0 < q.x1 && r.x1 > q.x0 && r.y0 < q.y1 && r.y1 > q.y0;
        const avoid = getAvoid ? getAvoid() : null;
        if (avoid && avoid.some(hit)) return;  // 和社区标签重叠
        if (fr) {  // 贪心避让：sigma 按节点大小从大到小画标签，先画的占位，后画的撞上就跳过
          if (fr.placed.some(hit)) return;
          fr.placed.push(r);
        }
      }
      ctx.lineJoin = 'round'; ctx.lineWidth = 4; ctx.strokeStyle = getHalo(); ctx.strokeText(data.label, x, y);
      ctx.fillStyle = data.labelColor || settings.labelColor.color; ctx.fillText(data.label, x, y);
    };
  }

  KG.makeGraph = (container, graph, opts = {}) => {
    const surface = KG.role('surface'), onSurface = KG.role('on-surface'), primary = KG.role('primary');
    const halo = KG.alpha(KG.role('surface-container-lowest'), 0.92);
    const edgeBase = KG.mix(KG.role('outline'), surface, 1 - (opts.edgeAlpha ?? 0.16));  // 不透明混色，见 egoGraph 的说明
    const edgeHi = KG.mix(primary, surface, 0.2);
    const st = { hovered: null, nb: new Set(), selected: null, visible: null, prevVisible: null, ft: 1, hf: 0 };
    const frame = { placed: [], limitX: null };
    const drawLabel = drawLabelFactory(() => halo, () => st.avoid, () => frame);
    const sigma = new Sigma(graph, container, {
      renderEdgeLabels: !!opts.edgeLabels, labelFont: '"Noto Sans SC", "Roboto Flex", sans-serif', labelWeight: '500',
      labelSize: opts.labelSize || 12, labelColor: { color: onSurface }, edgeLabelFont: '"Noto Sans SC", sans-serif', edgeLabelSize: 11,
      edgeLabelColor: { color: KG.role('on-surface-variant') }, edgeLabelWeight: '400',
      labelDensity: opts.labelDensity ?? 0.6, labelGridCellSize: opts.labelGrid ?? 140, labelRenderedSizeThreshold: opts.labelThreshold ?? 7,
      stagePadding: opts.padding ?? 30, defaultEdgeColor: edgeBase, defaultNodeColor: KG.role('outline'), zIndex: true, minCameraRatio: 0.03, maxCameraRatio: 3,
      defaultDrawNodeLabel: drawLabel,
      // 边标签：水平画在中点，带底色；和已放的标签重叠或超出可见区域就跳过
      defaultDrawEdgeLabel: (ctx, ed, sd, td, settings) => {
        if (!ed.label) return;
        const size = settings.edgeLabelSize || 11;
        ctx.font = `${settings.edgeLabelWeight || '400'} ${size}px ${settings.edgeLabelFont}`;
        const w = ctx.measureText(ed.label).width;
        const cx = (sd.x + td.x) / 2, cy = (sd.y + td.y) / 2;
        const x = cx - w / 2, y = cy + size / 3;
        const cw = frame.limitX != null ? frame.limitX : ctx.canvas.width / (window.devicePixelRatio || 1);
        if (x < 4 || x + w > cw - 4) return;
        const r = { x0: x - 2, x1: x + w + 2, y0: y - size - 1, y1: y + 3 };
        const hit = (q) => r.x0 < q.x1 && r.x1 > q.x0 && r.y0 < q.y1 && r.y1 > q.y0;
        if (frame.placed.some(hit) || (st.avoid && st.avoid.some(hit))) return;
        frame.placed.push(r);
        ctx.lineJoin = 'round'; ctx.lineWidth = 4; ctx.strokeStyle = halo; ctx.strokeText(ed.label, x, y);
        ctx.fillStyle = settings.edgeLabelColor.color; ctx.fillText(ed.label, x, y);
      },
      defaultDrawNodeHover: (ctx, data, settings) => {
        ctx.beginPath(); ctx.arc(data.x, data.y, data.size + 3, 0, Math.PI * 2); ctx.lineWidth = 2; ctx.strokeStyle = primary; ctx.stroke();
        // 悬停时显示完整题名
        drawLabel(ctx, { ...data, hoverLabel: true, label: data.full || data.label, labelSize: (settings.labelSize || 12) + 2, labelWeight: '700' }, settings);
      },
      nodeReducer: (node, data) => {
        const r = { ...data };
        const inNew = !st.visible || st.visible(node, data), inOld = !st.prevVisible || st.prevVisible(node, data);
        let fade = 0;
        if (!inNew && !inOld) { r.hidden = true; return r; }
        if (!inNew) { if (st.ft >= 1) { r.hidden = true; return r; } fade = st.ft; r.label = ''; }
        else if (!inOld) fade = 1 - st.ft;
        if (st.hovered && node !== st.hovered && !st.nb.has(node)) { fade = Math.max(fade, 0.86 * st.hf); if (st.hf > 0.5) r.label = ''; }
        if (st.hovered && (node === st.hovered || st.nb.has(node))) { r.zIndex = 2; if (node === st.hovered || data.size > 4) r.forceLabel = true; }
        if (node === st.selected) { r.highlighted = true; r.forceLabel = true; r.zIndex = 3; }
        if (fade > 0) r.color = KG.mix(data.color, surface, Math.min(0.92, fade));
        return r;
      },
      edgeReducer: (edge, data) => {
        const r = { ...data };
        const [s, t] = graph.extremities(edge);
        const vis = (n) => !st.visible || st.visible(n, graph.getNodeAttributes(n));
        if (!vis(s) || !vis(t)) { if (st.ft >= 1) { r.hidden = true; return r; } }
        if (opts.edgeFilter && !opts.edgeFilter(data)) { r.hidden = true; return r; }
        if (st.hovered) {
          if (s === st.hovered || t === st.hovered) { r.color = edgeHi; r.size = (data.size || 0.5) * 2.2; r.zIndex = 2; }
          else if (st.hf > 0.5) r.hidden = true;
        }
        return r;
      },
    });

    function tween(key, to, ms) {
      if (KG.reduced()) { st[key] = to; sigma.refresh({ skipIndexation: true }); return; }
      const from = st[key], t0 = performance.now();
      const step = (now) => {
        const p = Math.min(1, (now - t0) / ms);
        st[key] = from + (to - from) * KG.emphasized(p);
        sigma.refresh({ skipIndexation: true });
        if (p < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    }

    sigma.on('beforeRender', () => {
      frame.placed = [];
      frame.limitX = null;
      const sh = document.getElementById('sheet');
      if (sh && sh.classList.contains('open')) {
        const left = sh.getBoundingClientRect().left - container.getBoundingClientRect().left;
        if (left < container.clientWidth) frame.limitX = Math.max(0, left);
      }
    });
    sigma.on('enterNode', ({ node }) => {
      st.hovered = node; st.nb = new Set(graph.neighbors(node)); container.style.cursor = 'pointer';
      tween('hf', 1, 150); opts.onHover && opts.onHover(node);
    });
    sigma.on('leaveNode', () => { container.style.cursor = ''; tween('hf', 0, 150); setTimeout(() => { if (st.hf === 0) { st.hovered = null; st.nb = new Set(); sigma.refresh({ skipIndexation: true }); } }, 170); opts.onHover && opts.onHover(null); });
    sigma.on('clickNode', ({ node }) => { st.selected = node; sigma.refresh({ skipIndexation: true }); opts.onClick && opts.onClick(node); });
    sigma.on('clickStage', () => { st.selected = null; sigma.refresh({ skipIndexation: true }); opts.onStage && opts.onStage(); });

    const onSheet = () => sigma.refresh({ skipIndexation: true });
    window.addEventListener('kg-sheet', onSheet);
    const api = {
      sigma, graph, state: st,
      setFilter(fn) { st.prevVisible = st.visible; st.visible = fn; st.ft = 0; tween('ft', 1, 300); },
      select(node) { st.selected = node; sigma.refresh({ skipIndexation: true }); },
      flyTo(node, ratio = 0.18) {
        const d = sigma.getNodeDisplayData(node);
        if (!d) return;
        sigma.getCamera().animate({ x: d.x, y: d.y, ratio }, { duration: KG.reduced() ? 1 : 700, easing: KG.emphasized });
      },
      zoom(f) { const c = sigma.getCamera(); c.animate({ ratio: c.ratio / f }, { duration: 250, easing: KG.emphasized }); },
      reset() { sigma.getCamera().animate({ x: 0.5, y: 0.5, ratio: 1, angle: 0 }, { duration: 500, easing: KG.emphasized }); },
      kill() { window.removeEventListener('kg-sheet', onSheet); sigma.kill(); },
    };
    return api;
  };

  /* 单份文件的一跳关系图（/api/graph/node 的结果） */
  KG.egoGraph = (data) => {
    const g = new Graph({ multi: true, type: 'directed' });
    const center = data.node.id;
    const typeColor = { doc: KG.role('primary'), extdoc: KG.role('tertiary'), org: KG.role('secondary'), region: KG.dataColor(7), topic: KG.dataColor(9), category: KG.role('outline') };
    const types = ['doc', 'extdoc', 'org', 'topic', 'region', 'category'];
    const byType = {};
    for (const n of data.nodes) if (n.id !== center) (byType[n.type] = byType[n.type] || []).push(n);
    let k = 0; const total = data.nodes.length - 1 || 1;
    for (const t of types) for (const n of byType[t] || []) {
      const a = (k++ / total) * Math.PI * 2;
      const r = n.type === 'doc' || n.type === 'extdoc' ? 1 : 1.5;
      g.addNode(n.id, { x: Math.cos(a) * r, y: Math.sin(a) * r, size: 6 + Math.min(8, Math.sqrt(n.degree || 1)), color: typeColor[n.type] || typeColor.category,
        label: KG.shortLabel(n.label, n.type), full: n.label, ntype: n.type });
    }
    const c = data.nodes.find((n) => n.id === center);
    g.addNode(center, { x: 0, y: 0, size: 18, color: KG.role('primary'), label: KG.shortLabel(c.label, c.type), full: c.label, ntype: c.type, forceLabel: true });
    for (const e of data.edges) {
      if (!g.hasNode(e.source) || !g.hasNode(e.target)) continue;
      const strong = ['废止', '修订', '依据', '批准', '答复'].includes(e.rel);
      // 实测（swiftshader / 部分集显）细于约 2px 的半透明线画不出来，所以用不透明的混色 + 至少 2.4px
      g.addEdge(e.source, e.target, { label: e.rel, rel: e.rel, size: strong ? 3.4 : 2.4, type: 'arrow',
        color: strong ? KG.mix(KG.role('error'), KG.role('surface'), 0.35) : KG.mix(KG.role('outline'), KG.role('surface'), 0.45) });
    }
    forceAtlas2.assign(g, { iterations: 120, settings: { gravity: 1, scalingRatio: 8, strongGravityMode: true, adjustSizes: true } });
    g.setNodeAttribute(center, 'x', 0); g.setNodeAttribute(center, 'y', 0);
    return g;
  };

  /* 让 canvas 用上 Noto Sans SC：按需加载这些字用到的 unicode-range 切片 */
  KG.loadLabelFont = (labels) => {
    const text = [...new Set(labels.join(''))].join('');
    return Promise.all(['500 12px "Noto Sans SC"', '700 14px "Noto Sans SC"'].map((f) => document.fonts.load(f, text))).catch(() => {});
  };
})();
